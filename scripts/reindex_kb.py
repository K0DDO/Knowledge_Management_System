"""Re-chunk and re-embed all documents already stored in the knowledge base.

Needed after changing chunking, OPENROUTER_EMBED_MODEL or EMBED_DIMENSIONS.
Documents, history and audit are kept; only the snippets table is rebuilt.

Usage:
  python scripts/reindex_kb.py
  python scripts/reindex_kb.py --concurrency 12
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.db import get_connection  # noqa: E402
from app.importer import reindex_all  # noqa: E402


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Rebuild snippets and embeddings for all documents")
    parser.add_argument("--concurrency", type=int, default=settings.import_concurrency)
    args = parser.parse_args()

    stats = asyncio.run(reindex_all(args.concurrency))
    print(f"\ndone: reindexed={stats['reindexed']}, snippets={stats['snippets']}, failed={stats['failed']}")

    conn = get_connection()
    try:
        conn.execute("VACUUM")
    finally:
        conn.close()
    size_mb = settings.db_path.stat().st_size / 1e6
    print(f"база знаний: {settings.db_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
