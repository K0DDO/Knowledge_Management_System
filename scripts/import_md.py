"""Import Markdown files from an arbitrary path (folder is scanned recursively).

Usage:
  python scripts/import_md.py path/to/folder
  python scripts/import_md.py path/to/file.md

Title = file name without extension. For the drop-folder workflow use scripts/import_inbox.py.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.importer import ImportItem, import_items  # noqa: E402
from scripts.import_inbox import read_text  # noqa: E402


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Import Markdown files into the knowledge base")
    parser.add_argument("path", type=Path)
    parser.add_argument("--force", action="store_true", help="Import even if the title already exists")
    parser.add_argument("--concurrency", type=int, default=settings.import_concurrency)
    args = parser.parse_args()

    target = args.path.resolve()
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(p for p in target.rglob("*") if p.is_file() and p.suffix.lower() == ".md")
    else:
        raise SystemExit(f"Path not found: {target}")
    if not files:
        raise SystemExit("No .md files found")

    items = [ImportItem(p.stem, read_text(p), p.name) for p in files]
    asyncio.run(import_items(items, skip_existing=not args.force, concurrency=args.concurrency))


if __name__ == "__main__":
    main()
