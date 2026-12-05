"""Bulk import used by the CLI scripts: parallel embeddings, one transaction per document."""

import asyncio
from dataclasses import dataclass

from app.config import get_settings
from app.db import (
    db_session,
    init_db,
    insert_document_with_snippets,
    list_documents,
    list_documents_full,
    replace_snippets,
)
from app.retrieval import build_snippets


@dataclass
class ImportItem:
    title: str
    text: str
    label: str


def require_api_key() -> None:
    if not get_settings().openrouter_api_key:
        raise SystemExit("OPENROUTER_API_KEY не задан. Скопируйте .env.example в .env и укажите ключ.")


async def _run_parallel(jobs, concurrency: int):
    sem = asyncio.Semaphore(max(1, concurrency))

    async def guarded(job):
        async with sem:
            return await job()

    return await asyncio.gather(*(guarded(j) for j in jobs))


async def import_items(items: list[ImportItem], skip_existing: bool, concurrency: int) -> dict[str, int]:
    require_api_key()
    settings = get_settings()
    init_db()
    with db_session() as conn:
        existing = {d["title"] for d in list_documents(conn)}

    stats = {"loaded": 0, "skipped": 0, "failed": 0, "snippets": 0}
    todo: list[ImportItem] = []
    for item in items:
        title, text = item.title.strip()[: settings.max_title_length], item.text.strip()
        if not title or not text:
            print(f"fail empty: {item.label}")
            stats["failed"] += 1
        elif len(text) > settings.max_text_length:
            print(f"fail too long: {item.label} ({len(text)} > {settings.max_text_length})")
            stats["failed"] += 1
        elif skip_existing and title in existing:
            stats["skipped"] += 1
        else:
            existing.add(title)
            todo.append(ImportItem(title, text, item.label))

    if stats["skipped"]:
        print(f"skip: {stats['skipped']} document(s) with already existing titles")
    print(
        f"indexing {len(todo)} document(s): concurrency={concurrency}, "
        f"model={settings.openrouter_embed_model}, dims={settings.embed_dimensions}"
    )
    done = 0
    write_lock = asyncio.Lock()

    def make_job(item: ImportItem):
        async def job():
            nonlocal done
            try:
                snippets = await build_snippets(item.title, item.text)
                if not snippets:
                    raise ValueError("no indexable text")
                async with write_lock:
                    with db_session() as conn:
                        doc = insert_document_with_snippets(conn, item.title, item.text, snippets)
                stats["loaded"] += 1
                stats["snippets"] += len(snippets)
                done += 1
                print(f"ok [{done}/{len(todo)}] {item.title} ({len(snippets)} snippets) -> {doc['id']}")
            except Exception as exc:
                stats["failed"] += 1
                done += 1
                print(f"fail [{done}/{len(todo)}] {item.label}: {exc}")

        return job

    await _run_parallel([make_job(i) for i in todo], concurrency)
    print(
        f"\ndone: loaded={stats['loaded']}, snippets={stats['snippets']}, "
        f"skipped={stats['skipped']}, failed={stats['failed']}"
    )
    print(f"база знаний: {settings.db_path}")
    return stats


async def reindex_all(concurrency: int) -> dict[str, int]:
    """Re-chunk and re-embed every stored document (after changing chunking/model/dimensions)."""
    require_api_key()
    init_db()
    with db_session() as conn:
        docs = list_documents_full(conn)
    stats = {"reindexed": 0, "failed": 0, "snippets": 0}
    done = 0
    write_lock = asyncio.Lock()

    def make_job(doc: dict):
        async def job():
            nonlocal done
            try:
                snippets = await build_snippets(doc["title"], doc["text"])
                async with write_lock:
                    with db_session() as conn:
                        replace_snippets(conn, doc["id"], snippets)
                stats["reindexed"] += 1
                stats["snippets"] += len(snippets)
                done += 1
                print(f"ok [{done}/{len(docs)}] {doc['title']} ({len(snippets)} snippets)")
            except Exception as exc:
                stats["failed"] += 1
                done += 1
                print(f"fail [{done}/{len(docs)}] {doc['title']}: {exc}")

        return job

    await _run_parallel([make_job(d) for d in docs], concurrency)
    return stats
