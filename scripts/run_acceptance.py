"""Acceptance run against the real API (OpenRouter calls included) on a separate database.

Checks every acceptance criterion of the spec:
  1. documents from tests_data/kb_documents.jsonl are added and visible in GET /kb/documents
  2. 7 answerable questions -> needs_review=false and non-empty sources
  3. 3 unanswerable questions -> needs_review=true and honest "данных недостаточно"
  4. qa_runs/audit_runs record the requests and the review reasons
  + POST /ai/answer_with_sources returns strict JSON

Usage:
  python scripts/run_acceptance.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "data" / "acceptance.db"
os.environ["DATABASE_PATH"] = str(DB_PATH)
for suffix in ("", "-wal", "-shm"):
    Path(f"{DB_PATH}{suffix}").unlink(missing_ok=True)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)
        print(f"  FAIL: {message}")


def load_jsonl(name: str) -> list[dict]:
    path = ROOT / "tests_data" / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    documents = load_jsonl("kb_documents.jsonl")
    questions = load_jsonl("kb_questions.jsonl")

    with TestClient(app) as client:
        print("== Сценарий 1: загрузка документов")
        ids = {}
        for doc in documents:
            r = client.post("/kb/documents", json=doc)
            check(r.status_code == 200, f"POST /kb/documents {doc['title']}: {r.status_code} {r.text[:200]}")
            if r.status_code == 200:
                body = r.json()
                check(body.get("status") == "ok" and body.get("document_id"), f"bad response {body}")
                ids[body["document_id"]] = doc["title"]
        listed = client.get("/kb/documents").json()
        check({d["id"] for d in listed} == set(ids), "GET /kb/documents не показывает все документы")
        check(all({"id", "title", "created_at"} <= d.keys() for d in listed), "в витрине нет id/title/created_at")
        print(f"  загружено {len(ids)}, в витрине {len(listed)}")

        for bad in ({"title": "", "text": "x"}, {"title": "x", "text": "   "}, {"title": "x" * 500, "text": "x"}, {"title": "x"}):
            r = client.post("/kb/documents", json=bad)
            check(r.status_code in (400, 422), f"невалидный документ {str(bad)[:40]} -> {r.status_code}")

        print("\n== Сценарии 2 и 3: вопросы")
        rows = []
        for i, q in enumerate(questions, 1):
            started = time.perf_counter()
            r = client.post("/kb/ask", json={"question": q["question"]})
            elapsed = time.perf_counter() - started
            check(r.status_code == 200, f"Q{i}: HTTP {r.status_code} {r.text[:200]}")
            if r.status_code != 200:
                continue
            body = r.json()
            check(set(body) == {"answer", "sources", "needs_review"}, f"Q{i}: лишние/нет поля {set(body)}")
            nr, sources = body["needs_review"], body["sources"]
            check(not (not nr and not sources), f"Q{i}: needs_review=false при пустых sources")
            check(all(s.get("document_id") in ids and s.get("quote") for s in sources), f"Q{i}: source без document_id/quote")
            check(nr == q["expected_needs_review"], f"Q{i}: needs_review={nr}, ожидали {q['expected_needs_review']}")
            if q["expected_needs_review"]:
                check("недостаточно" in body["answer"].lower(), f"Q{i}: нет честного «данных недостаточно»")
            else:
                check(bool(sources), f"Q{i}: нет источников")
            docs = sorted({ids.get(s["document_id"], "?") for s in sources})
            rows.append((i, q["expected_needs_review"], nr, len(sources), elapsed, docs, body["answer"]))

        print(f"\n{'№':<3}{'expected':<10}{'actual':<8}{'src':<5}{'sec':<6}documents")
        for i, exp, act, n, sec, docs, _ in rows:
            mark = "ok " if exp == act else "XX "
            print(f"{mark}{i:<3}{str(exp):<10}{str(act):<8}{n:<5}{sec:<6.1f}{', '.join(docs) or '—'}")

        print("\n== /ai/answer_with_sources")
        ctx = "Команда работает с 10:00 до 19:00 по Москве в будние дни. Время ответа на внутренние запросы — до 2 часов."
        r = client.post("/ai/answer_with_sources", json={"question": "До скольки работает команда?", "context": ctx})
        body = r.json()
        check(r.status_code == 200 and set(body) == {"answer", "sources", "confidence", "needs_review"}, f"/ai: {r.status_code} {body}")
        check(body.get("needs_review") is False and body.get("sources"), f"/ai должен ответить по контексту: {body}")
        print(f"  answerable: needs_review={body.get('needs_review')} confidence={body.get('confidence')} sources={len(body.get('sources', []))}")
        r = client.post("/ai/answer_with_sources", json={"question": "Сколько стоит VPN?", "context": ctx})
        body = r.json()
        check(body.get("needs_review") is True, f"/ai вне контекста должен требовать проверки: {body}")
        print(f"  off-context: needs_review={body.get('needs_review')} confidence={body.get('confidence')}")
        r = client.post("/ai/answer_with_sources", json={"question": "x", "context": ""})
        check(r.json().get("needs_review") is True and r.json().get("sources") == [], "пустой context -> needs_review")

    print("\n== Аудит и история")
    conn = sqlite3.connect(DB_PATH)
    qa = conn.execute("SELECT needs_review, error, sources_json FROM qa_runs").fetchall()
    check(len(qa) == len(questions), f"qa_runs: {len(qa)} записей, ожидали {len(questions)}")
    for needs_review, error, sources_json in qa:
        if not json.loads(sources_json):
            check(needs_review == 1, "qa_runs: пустой sources_json при needs_review=0")
        if needs_review:
            check(bool(error), "qa_runs: needs_review без причины в error")
    actions = dict(conn.execute("SELECT action, COUNT(*) FROM audit_runs GROUP BY action").fetchall())
    for action in ("POST /kb/documents", "GET /kb/documents", "POST /kb/ask", "POST /ai/answer_with_sources"):
        check(actions.get(action, 0) > 0, f"audit_runs: нет записей {action}")
    review_audit = conn.execute(
        "SELECT COUNT(*) FROM audit_runs WHERE action='POST /kb/ask' AND status='needs_review' AND error IS NOT NULL"
    ).fetchone()[0]
    check(review_audit == sum(1 for q in questions if q["expected_needs_review"]), f"audit_runs: причин ручной проверки {review_audit}")
    print(f"  audit_runs по командам: {actions}")
    for (error,) in conn.execute("SELECT error FROM qa_runs WHERE needs_review=1"):
        print(f"  причина: {error}")
    conn.close()

    print("\n== Ответы")
    for i, exp, act, n, sec, docs, answer in rows:
        print(f"\n[{i}] {questions[i - 1]['question']}\n{answer}")

    print(f"\n{'PASSED' if not failures else f'FAILED ({len(failures)})'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
