from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from app.ai_client import OpenRouterError, generate_answer
from app.audit import AuditRecorder
from app.config import get_settings
from app.db import (
    db_session,
    document_titles,
    get_document,
    get_qa_run,
    insert_document_with_snippets,
    insert_qa_run,
    list_audit_runs,
    list_documents,
    list_qa_runs,
)
from app.export_utils import rows_to_csv, rows_to_json
from app.models import (
    AskRequest,
    AskResponse,
    AuditRunItem,
    DocumentCreate,
    DocumentCreateResponse,
    DocumentDetail,
    DocumentListItem,
    QARunDetail,
    QARunListItem,
    SourceItem,
)
from app.retrieval import attach_sources, build_context, build_snippets, retrieve_relevant_snippets
from app.review import INSUFFICIENT_ANSWER, decide

router = APIRouter(prefix="/kb", tags=["kb"])
audit_router = APIRouter(prefix="/audit", tags=["audit"])


def _reject(audit: AuditRecorder, status_code: int, message: str) -> HTTPException:
    audit.write("error", error=message)
    return HTTPException(status_code=status_code, detail=message)


@router.post("/documents", response_model=DocumentCreateResponse)
async def add_document(body: DocumentCreate) -> DocumentCreateResponse:
    settings = get_settings()
    title, text = body.title.strip(), body.text.strip()
    audit = AuditRecorder("POST /kb/documents", {"title": title, "text_length": len(text)})

    if not title or not text:
        raise _reject(audit, 422, "title и text не должны быть пустыми")
    if len(title) > settings.max_title_length:
        raise _reject(audit, 422, f"title длиннее {settings.max_title_length} символов")
    if len(text) > settings.max_text_length:
        raise _reject(audit, 422, f"text длиннее {settings.max_text_length} символов")

    try:
        snippets = await build_snippets(title, text)
    except OpenRouterError as exc:
        raise _reject(audit, 502, f"embedding_error: {exc}") from exc
    if not snippets:
        raise _reject(audit, 422, "text не содержит осмысленного текста для индексации")

    with db_session() as conn:
        doc = insert_document_with_snippets(conn, title, text, snippets)
    audit.write("ok", {"status": "ok", "document_id": doc["id"], "snippet_count": len(snippets)})
    return DocumentCreateResponse(document_id=doc["id"])


@router.get("/documents", response_model=list[DocumentListItem])
async def get_documents() -> list[DocumentListItem]:
    audit = AuditRecorder("GET /kb/documents", None)
    with db_session() as conn:
        docs = list_documents(conn)
    audit.write("ok", {"count": len(docs)})
    return [DocumentListItem(**d) for d in docs]


@router.get("/documents/{document_id}", response_model=DocumentDetail)
async def get_document_detail(document_id: str) -> DocumentDetail:
    audit = AuditRecorder("GET /kb/documents/{id}", {"document_id": document_id})
    with db_session() as conn:
        doc = get_document(conn, document_id)
    if not doc:
        raise _reject(audit, 404, "Документ не найден")
    audit.write("ok", {"document_id": document_id, "title": doc["title"]})
    return DocumentDetail(**doc)


async def _answer_question(question: str) -> tuple[AskResponse, str | None, str, dict]:
    """Returns (response, review_reason, audit_status, debug_info)."""
    settings = get_settings()

    def insufficient(reason: str, status: str, debug: dict) -> tuple[AskResponse, str, str, dict]:
        return AskResponse(answer=INSUFFICIENT_ANSWER, sources=[], needs_review=True), reason, status, debug

    try:
        retrieval = await retrieve_relevant_snippets(question)
    except OpenRouterError as exc:
        return insufficient(f"embedding_error: {exc}", "error", {})

    debug = {
        "indexed_snippets": retrieval.indexed,
        "best_score": round(retrieval.best_score, 4),
        "min_score": settings.retrieval_min_score,
        "fragments": [
            {"n": s.number, "document_id": s.document_id, "score": round(s.score, 4)}
            for s in retrieval.snippets
        ],
    }
    if retrieval.indexed == 0:
        return insufficient("knowledge_base_empty", "needs_review", debug)
    if not retrieval.snippets:
        reason = (
            f"no_relevant_snippets (best_score={retrieval.best_score:.3f} "
            f"< min_score={settings.retrieval_min_score})"
        )
        return insufficient(reason, "needs_review", debug)

    with db_session() as conn:
        titles = document_titles(conn)
    try:
        model = await generate_answer(question, build_context(retrieval.snippets, titles))
    except OpenRouterError as exc:
        return insufficient(f"llm_error: {exc}", "error", debug)

    sources = attach_sources(model.sources, retrieval.snippets)
    decision = decide(
        model.answer,
        has_sources=bool(sources),
        confidence=model.confidence,
        model_needs_review=model.needs_review,
        dropped_quotes=len(model.sources) - len(sources),
    )
    debug["confidence"] = model.confidence
    response = AskResponse(
        answer=decision.answer,
        sources=[SourceItem(**s) for s in sources],
        needs_review=decision.needs_review,
    )
    return response, decision.error, "needs_review" if decision.needs_review else "ok", debug


@router.post("/ask", response_model=AskResponse)
async def ask_kb(body: AskRequest) -> AskResponse:
    settings = get_settings()
    question = body.question.strip()
    audit = AuditRecorder("POST /kb/ask", {"question": question})

    if not question:
        raise _reject(audit, 422, "question не должен быть пустым")
    if len(question) > settings.max_question_length:
        raise _reject(audit, 422, f"question длиннее {settings.max_question_length} символов")

    try:
        response, reason, status, debug = await _answer_question(question)
    except Exception as exc:
        audit.write("error", error=f"{type(exc).__name__}: {exc}")
        raise

    sources = [s.model_dump() for s in response.sources]
    with db_session() as conn:
        insert_qa_run(conn, question, response.answer, sources, response.needs_review, reason)
    audit.write(status, {**response.model_dump(), "debug": debug}, reason)
    return response


@router.get("/qa", response_model=list[QARunListItem])
async def get_qa_history(
    limit: int = Query(default=100, ge=1, le=100),
    needs_review: bool | None = Query(default=None),
) -> list[QARunListItem]:
    audit = AuditRecorder("GET /kb/qa", {"limit": limit, "needs_review": needs_review})
    with db_session() as conn:
        rows = list_qa_runs(conn, limit=limit, needs_review=needs_review)
    audit.write("ok", {"count": len(rows)})
    return [QARunListItem(**r) for r in rows]


@router.get("/qa/{qa_id}", response_model=QARunDetail)
async def get_qa_detail(qa_id: str) -> QARunDetail:
    audit = AuditRecorder("GET /kb/qa/{id}", {"qa_id": qa_id})
    with db_session() as conn:
        row = get_qa_run(conn, qa_id)
    if not row:
        raise _reject(audit, 404, "Запись не найдена")
    audit.write("ok", {"qa_id": qa_id})
    return QARunDetail(**row)


@audit_router.get("/runs", response_model=list[AuditRunItem])
async def get_audit_runs(limit: int = Query(default=100, ge=1, le=500)) -> list[AuditRunItem]:
    with db_session() as conn:
        rows = list_audit_runs(conn, limit=limit)
    return [AuditRunItem(**r) for r in rows]


def _export_response(fmt: str, basename: str, rows: list[dict], fields: list[str]) -> Response:
    if fmt == "csv":
        return Response(
            content=rows_to_csv(rows, fields),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{basename}.csv"'},
        )
    return Response(
        content=rows_to_json(rows),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{basename}.json"'},
    )


@router.get("/export/documents")
async def export_documents(fmt: str = Query(default="json", pattern="^(json|csv)$")) -> Response:
    audit = AuditRecorder("GET /kb/export/documents", {"fmt": fmt})
    with db_session() as conn:
        rows = list_documents(conn)
    audit.write("ok", {"count": len(rows), "fmt": fmt})
    return _export_response(fmt, "documents", rows, ["id", "title", "created_at"])


@router.get("/export/qa")
async def export_qa(
    fmt: str = Query(default="json", pattern="^(json|csv)$"),
    limit: int = Query(default=100, ge=1, le=500),
    needs_review: bool | None = Query(default=None),
) -> Response:
    audit = AuditRecorder("GET /kb/export/qa", {"fmt": fmt, "limit": limit, "needs_review": needs_review})
    with db_session() as conn:
        rows = list_qa_runs(conn, limit=limit, needs_review=needs_review)
    audit.write("ok", {"count": len(rows), "fmt": fmt})
    return _export_response(
        fmt,
        "qa_runs",
        rows,
        ["id", "created_at", "question", "answer", "sources", "needs_review", "error"],
    )


@router.get("/export/audit")
async def export_audit(
    fmt: str = Query(default="json", pattern="^(json|csv)$"),
    limit: int = Query(default=100, ge=1, le=500),
) -> Response:
    audit = AuditRecorder("GET /kb/export/audit", {"fmt": fmt, "limit": limit})
    with db_session() as conn:
        rows = list_audit_runs(conn, limit=limit)
    audit.write("ok", {"count": len(rows), "fmt": fmt})
    return _export_response(
        fmt,
        "audit_runs",
        rows,
        ["id", "created_at", "action", "input", "output", "status", "error", "duration_ms"],
    )
