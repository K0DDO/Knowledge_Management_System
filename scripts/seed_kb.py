"""Load tests_data/kb_documents.jsonl into the knowledge base.

Usage:
  python scripts/seed_kb.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.importer import ImportItem, import_items  # noqa: E402


def main() -> None:
    path = ROOT / "tests_data" / "kb_documents.jsonl"
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            doc = json.loads(line)
            items.append(ImportItem(doc["title"], doc["text"], doc["title"]))
    asyncio.run(import_items(items, skip_existing=True, concurrency=get_settings().import_concurrency))


if __name__ == "__main__":
    main()
