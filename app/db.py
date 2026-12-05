import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import numpy as np

from app.config import get_settings


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def get_connection() -> sqlite3.Connection:
    settings = get_settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(settings.db_path), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                title TEXT NOT NULL,
                text TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snippets (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                document_id TEXT NOT NULL,
                snippet_text TEXT NOT NULL,
                embedding BLOB NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS qa_runs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                needs_review INTEGER NOT NULL,
                error TEXT
            );

            CREATE TABLE IF NOT EXISTS audit_runs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                action TEXT NOT NULL,
                input TEXT,
                output TEXT,
                status TEXT NOT NULL,
                error TEXT,
                duration_ms INTEGER
            );

            CREATE INDEX IF NOT EXISTS idx_snippets_document_id ON snippets(document_id);
            CREATE INDEX IF NOT EXISTS idx_qa_runs_created_at ON qa_runs(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_audit_runs_created_at ON audit_runs(created_at DESC);
            """
        )


def encode_vector(vector: list[float]) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def decode_vector(raw: bytes | str) -> np.ndarray:
    # Databases created before the BLOB format stored JSON text
    if isinstance(raw, str):
        return np.asarray(json.loads(raw), dtype=np.float32)
    return np.frombuffer(raw, dtype=np.float32)


def insert_document_with_snippets(
    conn: sqlite3.Connection,
    title: str,
    text: str,
    snippets: list[tuple[str, list[float]]],
) -> dict[str, Any]:
    doc_id = new_id()
    created_at = utc_now()
    conn.execute(
        "INSERT INTO documents (id, created_at, title, text) VALUES (?, ?, ?, ?)",
        (doc_id, created_at, title, text),
    )
    replace_snippets(conn, doc_id, snippets)
    return {"id": doc_id, "created_at": created_at, "title": title}


def replace_snippets(
    conn: sqlite3.Connection,
    document_id: str,
    snippets: list[tuple[str, list[float]]],
) -> None:
    conn.execute("DELETE FROM snippets WHERE document_id = ?", (document_id,))
    now = utc_now()
    conn.executemany(
        """
        INSERT INTO snippets (id, created_at, document_id, snippet_text, embedding)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (new_id(), now, document_id, snippet_text, encode_vector(vector))
            for snippet_text, vector in snippets
        ],
    )


def list_documents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, title, created_at FROM documents ORDER BY created_at DESC, title"
    ).fetchall()
    return [dict(r) for r in rows]


def list_documents_full(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, title, text FROM documents").fetchall()
    return [dict(r) for r in rows]


def document_titles(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM documents")}


def get_document(conn: sqlite3.Connection, document_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, title, created_at, text FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    return dict(row) if row else None


def snippets_fingerprint(conn: sqlite3.Connection) -> tuple[int, int]:
    row = conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM snippets").fetchone()
    return int(row[0]), int(row[1])


def iter_snippets(conn: sqlite3.Connection) -> Iterator[sqlite3.Row]:
    yield from conn.execute("SELECT document_id, snippet_text, embedding FROM snippets")


def insert_qa_run(
    conn: sqlite3.Connection,
    question: str,
    answer: str,
    sources: list[dict[str, Any]],
    needs_review: bool,
    error: str | None = None,
) -> str:
    qa_id = new_id()
    conn.execute(
        """
        INSERT INTO qa_runs (id, created_at, question, answer, sources_json, needs_review, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            qa_id,
            utc_now(),
            question,
            answer,
            json.dumps(sources, ensure_ascii=False),
            1 if needs_review else 0,
            error,
        ),
    )
    return qa_id


def _qa_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["needs_review"] = bool(item["needs_review"])
    item["sources"] = json.loads(item.pop("sources_json"))
    return item


def list_qa_runs(
    conn: sqlite3.Connection,
    limit: int = 100,
    needs_review: bool | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT id, created_at, question, answer, sources_json, needs_review, error FROM qa_runs"
    params: list[Any] = []
    if needs_review is not None:
        sql += " WHERE needs_review = ?"
        params.append(1 if needs_review else 0)
    sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
    params.append(limit)
    return [_qa_row(r) for r in conn.execute(sql, params).fetchall()]


def get_qa_run(conn: sqlite3.Connection, qa_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT id, created_at, question, answer, sources_json, needs_review, error
        FROM qa_runs WHERE id = ?
        """,
        (qa_id,),
    ).fetchone()
    return _qa_row(row) if row else None


def insert_audit_run(
    conn: sqlite3.Connection,
    action: str,
    input_data: Any,
    output_data: Any,
    status: str,
    error: str | None,
    duration_ms: int,
) -> str:
    audit_id = new_id()
    conn.execute(
        """
        INSERT INTO audit_runs (id, created_at, action, input, output, status, error, duration_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audit_id,
            utc_now(),
            action,
            json.dumps(input_data, ensure_ascii=False) if input_data is not None else None,
            json.dumps(output_data, ensure_ascii=False) if output_data is not None else None,
            status,
            error,
            duration_ms,
        ),
    )
    return audit_id


def list_audit_runs(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, created_at, action, input, output, status, error, duration_ms
        FROM audit_runs ORDER BY created_at DESC, rowid DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
