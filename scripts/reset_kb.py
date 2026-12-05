"""Delete the current knowledge base SQLite file completely.

Usage:
  python scripts/reset_kb.py
  python scripts/reset_kb.py --yes
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.db import init_db  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Delete KB database completely")
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Do not ask for confirmation",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Create empty tables again after delete",
    )
    args = parser.parse_args()

    db_path = get_settings().db_path
    related = [
        db_path,
        Path(str(db_path) + "-wal"),
        Path(str(db_path) + "-shm"),
        Path(str(db_path) + "-journal"),
    ]
    existing = [p for p in related if p.exists()]

    if not existing:
        print(f"База уже отсутствует: {db_path}")
        if args.recreate:
            init_db()
            print("Создана пустая схема.")
        return

    print("Будут удалены:")
    for p in existing:
        print(f"  - {p}")

    if not args.yes:
        answer = input("Удалить базу знаний полностью? [y/N]: ").strip().lower()
        if answer not in {"y", "yes", "д", "да"}:
            print("Отменено.")
            return

    for p in existing:
        p.unlink()
        print(f"deleted: {p}")

    if args.recreate:
        init_db()
        print(f"Создана пустая база: {db_path}")
    else:
        print("Готово. При следующем запуске сервера/импорта база создастся заново.")


if __name__ == "__main__":
    main()
