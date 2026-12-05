from fastapi import APIRouter, HTTPException

from app.ai_client import OpenRouterError, generate_answer
from app.audit import AuditRecorder
from app.config import get_settings
from app.models import AIAnswerRequest, AIAnswerResponse, AISourceQuote
from app.retrieval import quote_in_text
from app.review import INSUFFICIENT_ANSWER, decide

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/answer_with_sources", response_model=AIAnswerResponse)
async def ai_answer_with_sources(body: AIAnswerRequest) -> AIAnswerResponse:
    settings = get_settings()
    question, context = body.question.strip(), body.context.strip()
    audit = AuditRecorder(
        "POST /ai/answer_with_sources",
        {"question": question, "context_length": len(context)},
    )

    def reject(status_code: int, message: str) -> HTTPException:
        audit.write("error", error=message)
        return HTTPException(status_code=status_code, detail=message)

    if not question:
        raise reject(422, "question не должен быть пустым")
    if len(question) > settings.max_question_length:
        raise reject(422, f"question длиннее {settings.max_question_length} символов")
    if len(context) > settings.max_text_length:
        raise reject(422, f"context длиннее {settings.max_text_length} символов")

    if not context:
        result = AIAnswerResponse(
            answer=INSUFFICIENT_ANSWER, sources=[], confidence="low", needs_review=True
        )
        audit.write("needs_review", result.model_dump(), "empty_context")
        return result

    try:
        model = await generate_answer(question, context)
    except OpenRouterError as exc:
        raise reject(502, f"llm_error: {exc}") from exc

    quotes = [q for q, _ in model.sources if quote_in_text(q, context)]
    decision = decide(
        model.answer,
        has_sources=bool(quotes),
        confidence=model.confidence,
        model_needs_review=model.needs_review,
        dropped_quotes=len(model.sources) - len(quotes),
    )
    result = AIAnswerResponse(
        answer=decision.answer,
        sources=[AISourceQuote(quote=q) for q in quotes],
        confidence=model.confidence if quotes else "low",
        needs_review=decision.needs_review,
    )
    audit.write("needs_review" if result.needs_review else "ok", result.model_dump(), decision.error)
    return result
