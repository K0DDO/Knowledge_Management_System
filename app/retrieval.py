import re
import threading
from dataclasses import dataclass

import numpy as np

from app.ai_client import embed_query, embed_texts
from app.chunking import split_into_snippets
from app.config import get_settings
from app.db import db_session, decode_vector, iter_snippets, snippets_fingerprint


@dataclass
class RetrievedSnippet:
    number: int
    document_id: str
    snippet_text: str
    score: float


def embedding_input(title: str, snippet: str) -> str:
    return f"{title}\n{snippet}"


async def build_snippets(title: str, text: str) -> list[tuple[str, list[float]]]:
    """Chunk a document and embed every snippet (title is prepended for context)."""
    snippets = split_into_snippets(text)
    if not snippets:
        return []
    batch_size = max(1, get_settings().embed_batch_size)
    paired: list[tuple[str, list[float]]] = []
    for i in range(0, len(snippets), batch_size):
        batch = snippets[i : i + batch_size]
        vectors = await embed_texts([embedding_input(title, s) for s in batch])
        paired.extend(zip(batch, vectors))
    return paired


class VectorIndex:
    """All snippet vectors as one normalized float32 matrix, reloaded when the table changes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fingerprint: tuple[int, int] | None = None
        self._matrix = np.zeros((0, 0), dtype=np.float32)
        self._doc_ids: list[str] = []
        self._texts: list[str] = []
        self.skipped_wrong_dim = 0

    def _reload(self, conn, fingerprint: tuple[int, int]) -> None:
        dim = get_settings().embed_dimensions
        vectors: list[np.ndarray] = []
        doc_ids: list[str] = []
        texts: list[str] = []
        skipped = 0
        for row in iter_snippets(conn):
            vec = decode_vector(row["embedding"])
            if vec.shape[0] != dim:
                skipped += 1
                continue
            vectors.append(vec)
            doc_ids.append(row["document_id"])
            texts.append(row["snippet_text"])
        if vectors:
            matrix = np.vstack(vectors)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            matrix = matrix / norms
        else:
            matrix = np.zeros((0, dim), dtype=np.float32)
        self._matrix = matrix.astype(np.float32, copy=False)
        self._doc_ids = doc_ids
        self._texts = texts
        self._fingerprint = fingerprint
        self.skipped_wrong_dim = skipped

    def ensure_fresh(self) -> None:
        with self._lock, db_session() as conn:
            fingerprint = snippets_fingerprint(conn)
            if fingerprint != self._fingerprint:
                self._reload(conn, fingerprint)

    def search(self, query_vec: list[float], top_k: int) -> list[tuple[int, float]]:
        with self._lock:
            if self._matrix.shape[0] == 0:
                return []
            q = np.asarray(query_vec, dtype=np.float32)
            if q.shape[0] != self._matrix.shape[1]:
                return []
            q = q / (np.linalg.norm(q) or 1.0)
            scores = self._matrix @ q
            k = min(top_k, scores.shape[0])
            idx = np.argpartition(-scores, k - 1)[:k]
            idx = idx[np.argsort(-scores[idx])]
            return [(int(i), float(scores[i])) for i in idx]

    def snippet(self, i: int) -> tuple[str, str]:
        return self._doc_ids[i], self._texts[i]

    @property
    def size(self) -> int:
        return self._matrix.shape[0]


index = VectorIndex()


@dataclass
class RetrievalResult:
    snippets: list[RetrievedSnippet]
    best_score: float
    indexed: int


async def retrieve_relevant_snippets(question: str) -> RetrievalResult:
    settings = get_settings()
    index.ensure_fresh()
    if index.size == 0:
        return RetrievalResult([], 0.0, 0)
    query_vec = await embed_query(question)
    hits = index.search(query_vec, settings.retrieval_top_k)
    best = hits[0][1] if hits else 0.0
    snippets = []
    for i, score in hits:
        if score < settings.retrieval_min_score:
            continue
        doc_id, text = index.snippet(i)
        snippets.append(RetrievedSnippet(len(snippets) + 1, doc_id, text, score))
    return RetrievalResult(snippets, best, index.size)


def build_context(snippets: list[RetrievedSnippet], titles: dict[str, str]) -> str:
    return "\n\n".join(
        f"[{s.number}] Документ: {titles.get(s.document_id, s.document_id)}\n{s.snippet_text}"
        for s in snippets
    )


def normalize_for_match(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[*_`«»\"“”„]", "", text)
    return re.sub(r"\s+", " ", text).strip(" .,;:—-")


def quote_in_text(quote: str, text: str) -> bool:
    q = normalize_for_match(quote)
    return len(q) >= 8 and q in normalize_for_match(text)


def attach_sources(
    quotes: list[tuple[str, int | None]],
    snippets: list[RetrievedSnippet],
) -> list[dict[str, str]]:
    """
    Keep only quotes that literally occur in a retrieved snippet and attach that
    snippet's document_id. Unverifiable quotes are dropped, never substituted.
    """
    by_number = {s.number: s for s in snippets}
    sources: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for quote, fragment in quotes:
        candidates = [by_number[fragment]] if fragment in by_number else []
        candidates += [s for s in snippets if s not in candidates]
        match = next((s for s in candidates if quote_in_text(quote, s.snippet_text)), None)
        if match is None:
            continue
        key = (match.document_id, normalize_for_match(quote))
        if key in seen:
            continue
        seen.add(key)
        sources.append({"document_id": match.document_id, "quote": quote.strip()})
    return sources
