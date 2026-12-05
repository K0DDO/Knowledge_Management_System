from typing import Literal

from pydantic import BaseModel


class DocumentCreate(BaseModel):
    # Emptiness and length are checked in the route so rejections are audited too
    title: str
    text: str


class DocumentCreateResponse(BaseModel):
    status: Literal["ok"] = "ok"
    document_id: str


class DocumentListItem(BaseModel):
    id: str
    title: str
    created_at: str


class DocumentDetail(DocumentListItem):
    text: str


class AskRequest(BaseModel):
    question: str


class SourceItem(BaseModel):
    document_id: str
    quote: str


class AskResponse(BaseModel):
    answer: str
    sources: list[SourceItem]
    needs_review: bool


class AIAnswerRequest(BaseModel):
    question: str
    context: str = ""


class AISourceQuote(BaseModel):
    quote: str


class AIAnswerResponse(BaseModel):
    answer: str
    sources: list[AISourceQuote]
    confidence: Literal["high", "medium", "low"]
    needs_review: bool


class QARunListItem(BaseModel):
    id: str
    created_at: str
    question: str
    needs_review: bool


class QARunDetail(QARunListItem):
    answer: str
    sources: list[SourceItem]
    error: str | None = None


class AuditRunItem(BaseModel):
    id: str
    created_at: str
    action: str
    input: str | None
    output: str | None
    status: str
    error: str | None
    duration_ms: int | None
