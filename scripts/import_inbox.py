"""Process import_inbox/: unpack archives and load all nested .md into the knowledge base.

Usage:
  python scripts/import_inbox.py
  python scripts/import_inbox.py --concurrency 12
  python scripts/import_inbox.py --force

All files go into ONE knowledge base (data/kb.db).
Title = file name without extension. Requires OPENROUTER_API_KEY in .env.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.importer import ImportItem, import_items  # noqa: E402

INBOX = ROOT / "import_inbox"
EXTRACTED = INBOX / "_extracted"
DONE = INBOX / "_done"
ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz")


def archive_stem(path: Path) -> str:
    name = path.name
    for suffix in ARCHIVE_SUFFIXES:
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def check_members(names: list[str]) -> None:
    for name in names:
        member = Path(name)
        if member.is_absolute() or ".." in member.parts:
            raise ValueError(f"unsafe path in archive: {name}")


def extract_archive(archive: Path) -> Path:
    target = EXTRACTED / archive_stem(archive)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    if archive.name.lower().endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            check_members(zf.namelist())
            zf.extractall(target)
    else:
        with tarfile.open(archive, "r:*") as tf:
            check_members(tf.getnames())
            tf.extractall(target)
    return target


def unpack_all_archives() -> None:
    archives = sorted(
        p for p in INBOX.iterdir() if p.is_file() and p.name.lower().endswith(ARCHIVE_SUFFIXES)
    )
    for archive in archives:
        dest = extract_archive(archive)
        DONE.mkdir(exist_ok=True)
        done_path = DONE / archive.name
        if done_path.exists():
            done_path.unlink()
        shutil.move(str(archive), str(done_path))
        print(f"unpack: {archive.name} -> {dest.relative_to(ROOT)} (archive moved to _done/)")


def iter_md_files() -> list[Path]:
    files = []
    for path in INBOX.rglob("*"):
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        parts = path.relative_to(INBOX).parts
        if parts[0] == "_done" or "__MACOSX" in parts:
            continue
        files.append(path)
    return sorted(files)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Unpack archives in import_inbox/ and import all nested .md")
    parser.add_argument("--force", action="store_true", help="Import even if the title already exists")
    parser.add_argument("--concurrency", type=int, default=settings.import_concurrency)
    args = parser.parse_args()

    INBOX.mkdir(exist_ok=True)
    unpack_all_archives()
    files = iter_md_files()
    if not files:
        raise SystemExit(f"В {INBOX} нет .md файлов. Положите архив или папку и запустите снова.")
    print(f"found {len(files)} markdown file(s)")

    items = [ImportItem(p.stem, read_text(p), str(p.relative_to(INBOX))) for p in files]
    asyncio.run(import_items(items, skip_existing=not args.force, concurrency=args.concurrency))


if __name__ == "__main__":
    main()
