import re

from app.config import get_settings

FRONT_MATTER_RE = re.compile(r"\A\ufeff?---\s*\n.*?\n---\s*(\n|\Z)", re.DOTALL)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
RULE_RE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
# A paragraph needs at least this many letters/digits to be worth a snippet on its own
MIN_CONTENT_CHARS = 25


def _content_len(text: str) -> int:
    return len(re.findall(r"\w", text))


def _blocks(text: str) -> list[tuple[list[str], str]]:
    """Split text into (heading_path, paragraph) blocks; code fences stay whole."""
    headings: list[str] = []
    blocks: list[tuple[list[str], str]] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        para = "\n".join(buf).strip()
        buf.clear()
        if para:
            blocks.append((list(headings), para))

    text = FRONT_MATTER_RE.sub("", text.replace("\r\n", "\n"), count=1)
    for line in text.split("\n"):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            buf.append(line)
            continue
        if in_fence:
            buf.append(line)
            continue
        heading = HEADING_RE.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            headings[:] = headings[: level - 1] + [heading.group(2).strip()]
            continue
        if RULE_RE.match(line):
            flush()
            continue
        if not line.strip():
            flush()
            continue
        buf.append(line)
    flush()
    return blocks


def _split_long(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    units = paragraph.split("\n")
    if len(units) == 1:
        units = re.split(r"(?<=[.!?…])\s+", paragraph)
    parts: list[str] = []
    buf = ""
    for unit in units:
        while len(unit) > max_chars:
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(unit[:max_chars])
            unit = unit[max_chars:]
        if buf and len(buf) + len(unit) + 1 > max_chars:
            parts.append(buf)
            buf = unit
        else:
            buf = f"{buf}\n{unit}" if buf else unit
    if buf:
        parts.append(buf)
    return parts


def split_into_snippets(text: str) -> list[str]:
    """
    Paragraph-based chunking: paragraphs of one section are merged up to
    chunk_target_chars, and each snippet is prefixed with its heading path so
    headings never become content-less snippets of their own.
    """
    settings = get_settings()
    target = settings.chunk_target_chars
    max_chars = settings.chunk_max_chars

    snippets: list[str] = []
    current_path: list[str] | None = None
    current: list[str] = []

    def emit() -> None:
        body = "\n\n".join(current).strip()
        current.clear()
        if _content_len(body) < MIN_CONTENT_CHARS:
            return
        header = " / ".join(current_path or [])
        snippets.append(f"{header}\n{body}" if header else body)

    for path, para in _blocks(text):
        for piece in _split_long(para, max_chars):
            size = sum(len(p) for p in current)
            if current and (path != current_path or size + len(piece) > target):
                emit()
            current_path = path
            current.append(piece)
    emit()

    if not snippets and _content_len(text) > 0:
        snippets = _split_long(text.strip(), max_chars)
    return snippets
