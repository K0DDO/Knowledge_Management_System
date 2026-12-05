"""Offline tests: OpenRouter is replaced by deterministic fakes."""

import hashlib
import re
import sqlite3

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import retrieval, routes_ai, routes_kb
from app.ai_client import ModelAnswer
from app.chunking import split_into_snippets
from app.config import get_settings
from app.review import decide

DIM = 1024


def fake_vector(text: str) -> list[float]:
    vec = np.zeros(DIM, dtype=np.float32)
    for word in re.findall(r"\w{3,}", text.lower()):
        vec[int(hashlib.md5(word[:6].encode()).hexdigest(), 16) % DIM] += 1.0
    return vec.tolist()


async def fake_embed_texts(texts):
    return [fake_vector(t) for t in texts]


async def fake_embed_query(question):
    return fake_vector(question)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "kb.db"))
    monkeypatch.setenv("EMBED_DIMENSIONS", str(DIM))
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.2")
    get_settings.cache_clear()
    retrieval.index.__init__()
    monkeypatch.setattr(retrieval, "embed_texts", fake_embed_texts)
    monkeypatch.setattr(retrieval, "embed_query", fake_embed_query)
    from app.main import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def set_model(monkeypatch, answer: ModelAnswer):
    async def fake_generate(question, context):
        return answer

    monkeypatch.setattr(routes_kb, "generate_answer", fake_generate)
    monkeypatch.setattr(routes_ai, "generate_answer", fake_generate)


def audit_rows(action):
    conn = sqlite3.connect(get_settings().db_path)
    rows = conn.execute("SELECT status, error FROM audit_runs WHERE action=?", (action,)).fetchall()
    conn.close()
    return rows


DOC = {
    "title": "Правила работы команды",
    "text": "Команда работает с 10:00 до 19:00 по Москве в будние дни.\n"
    "Время ответа на внутренние запросы в рабочее время — до 2 часов.",
}


def test_chunking_keeps_headings_with_content():
    text = "---\ntags: [a]\n---\n# Python\n\n## ООП\n\nКласс — чертёж объекта, объект — экземпляр класса.\n\n---\n\n## Пусто\n"
    snippets = split_into_snippets(text)
    assert snippets == ["Python / ООП\nКласс — чертёж объекта, объект — экземпляр класса."]


def test_document_is_added_and_listed(client):
    r = client.post("/kb/documents", json=DOC)
    assert r.status_code == 200 and r.json()["status"] == "ok"
    doc_id = r.json()["document_id"]
    listed = client.get("/kb/documents").json()
    assert [d["id"] for d in listed] == [doc_id]
    assert set(listed[0]) == {"id", "title", "created_at"}


@pytest.mark.parametrize(
    "body",
    [{"title": "", "text": "x"}, {"title": "x", "text": "  "}, {"title": "x" * 201, "text": "x"}, {"title": "x"}],
)
def test_invalid_document_is_rejected_and_audited(client, body):
    r = client.post("/kb/documents", json=body)
    assert r.status_code == 422
    assert audit_rows("POST /kb/documents") and audit_rows("POST /kb/documents")[0][0] == "error"


def test_ask_answers_with_verified_sources(client, monkeypatch):
    client.post("/kb/documents", json=DOC)
    set_model(monkeypatch, ModelAnswer("Команда работает с 10 до 19.", [("с 10:00 до 19:00 по Москве", 1)], "high", False))
    body = client.post("/kb/ask", json={"question": "Когда работает команда по Москве?"}).json()
    assert body["needs_review"] is False
    assert body["sources"][0]["quote"] == "с 10:00 до 19:00 по Москве"


def test_invented_quotes_force_review(client, monkeypatch):
    client.post("/kb/documents", json=DOC)
    set_model(monkeypatch, ModelAnswer("Работаем круглосуточно.", [("работаем круглосуточно без выходных", 1)], "high", False))
    body = client.post("/kb/ask", json={"question": "Когда работает команда по Москве?"}).json()
    assert body["needs_review"] is True and body["sources"] == []
    assert "недостаточно" in body["answer"].lower()
    conn = sqlite3.connect(get_settings().db_path)
    error = conn.execute("SELECT error FROM qa_runs").fetchone()[0]
    conn.close()
    assert "no_sources" in error


def test_no_relevant_snippets_gives_honest_answer(client, monkeypatch):
    client.post("/kb/documents", json=DOC)
    set_model(monkeypatch, ModelAnswer("должно не вызываться", [], "high", False))
    body = client.post("/kb/ask", json={"question": "VPN настройка из другой страны"}).json()
    assert body == {"answer": body["answer"], "sources": [], "needs_review": True}
    assert "недостаточно" in body["answer"].lower()
    status, error = audit_rows("POST /kb/ask")[0]
    assert status == "needs_review" and error.startswith("no_relevant_snippets")


def test_history_filter_and_card(client, monkeypatch):
    client.post("/kb/documents", json=DOC)
    set_model(monkeypatch, ModelAnswer("Данных недостаточно для ответа по базе знаний.", [], "low", True))
    client.post("/kb/ask", json={"question": "Когда работает команда по Москве?"})
    rows = client.get("/kb/qa", params={"needs_review": "true"}).json()
    assert len(rows) == 1 and rows[0]["needs_review"] is True
    card = client.get(f"/kb/qa/{rows[0]['id']}").json()
    assert "confidence_low" in card["error"]
    assert client.get("/kb/qa", params={"needs_review": "false"}).json() == []


def test_ai_endpoint_strict_json(client, monkeypatch):
    ctx = "Команда работает с 10:00 до 19:00 по Москве."
    set_model(monkeypatch, ModelAnswer("С 10 до 19.", [("с 10:00 до 19:00 по Москве", None)], "high", False))
    body = client.post("/ai/answer_with_sources", json={"question": "Когда?", "context": ctx}).json()
    assert set(body) == {"answer", "sources", "confidence", "needs_review"}
    assert body["sources"] == [{"quote": "с 10:00 до 19:00 по Москве"}] and body["needs_review"] is False

    body = client.post("/ai/answer_with_sources", json={"question": "Когда?", "context": ""}).json()
    assert body["needs_review"] is True and body["confidence"] == "low" and body["sources"] == []


def test_review_policy():
    assert decide("ok", True, "high", False).needs_review is False
    assert decide("ok", False, "high", False).needs_review is True
    assert decide("ok", True, "low", False).needs_review is True
    assert decide("В предоставленном контексте нет описания.", True, "high", False).needs_review is True
    assert decide("Если данных нет — уточните у клиента номер заказа.", True, "high", False).needs_review is False
