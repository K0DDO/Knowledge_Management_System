import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_settings

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}

# Qwen3-Embedding expects an instruction on the query side only
QUERY_INSTRUCTION = (
    "Instruct: Given a question from a team member, retrieve passages of the "
    "team knowledge base that answer it\nQuery: "
)

SYSTEM_PROMPT = """Ты — помощник по внутренней базе знаний команды.
Отвечаешь на вопрос ТОЛЬКО по фрагментам из context. Никаких знаний «из головы».

Как писать answer:
- Собери связный, понятный ответ-конспект: объедини факты из всех подходящих фрагментов,
  сгруппируй их (короткие абзацы, списки через «- »), сохрани конкретику: числа, сроки, шаги, формулировки.
- Не отправляй читать документы самостоятельно и не пиши мета-фразы
  («в базе есть упоминания…», «в контексте описано…») — сразу излагай суть.
- Можно перефразировать, но каждое утверждение должно опираться на context.
- Если context отвечает только на часть вопроса — ответь на эту часть и поставь confidence="medium".
- Если в context нет ответа на вопрос (фрагменты про другое, ответ пришлось бы додумать) —
  answer="Данных недостаточно для ответа по базе знаний.", sources=[], confidence="low", needs_review=true.

sources: 1–6 цитат. quote — ДОСЛОВНАЯ подстрока фрагмента (скопируй символ в символ, 1–2 предложения),
fragment — номер фрагмента [N], из которого цитата.

confidence: "high" — ответ прямо есть в context; "medium" — частично; "low" — нет ответа.
needs_review=true, если confidence="low" или ответ требует домыслов.

Верни СТРОГО один JSON-объект без markdown-обёртки:
{"answer": "string", "sources": [{"quote": "string", "fragment": 1}], "confidence": "high|medium|low", "needs_review": false}
"""


class OpenRouterError(RuntimeError):
    pass


_clients: dict[int, httpx.AsyncClient] = {}


def _client() -> httpx.AsyncClient:
    # One pooled client per event loop (the server, scripts and tests use different loops)
    loop_id = id(asyncio.get_running_loop())
    client = _clients.get(loop_id)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            base_url=OPENROUTER_BASE,
            timeout=httpx.Timeout(120.0, connect=15.0),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
        _clients[loop_id] = client
    return client


async def close_clients() -> None:
    for client in list(_clients.values()):
        await client.aclose()
    _clients.clear()


def _headers() -> dict[str, str]:
    settings = get_settings()
    if not settings.openrouter_api_key:
        raise OpenRouterError(
            "OPENROUTER_API_KEY не задан. Скопируйте .env.example в .env и укажите ключ."
        )
    return {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "HTTP-Referer": settings.openrouter_http_referer,
        "X-Title": settings.openrouter_app_title,
    }


async def _post(path: str, payload: dict[str, Any], attempts: int = 4) -> httpx.Response:
    delay = 1.0
    last_error = ""
    for attempt in range(attempts):
        try:
            response = await _client().post(path, headers=_headers(), json=payload)
        except httpx.TransportError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code not in RETRYABLE_STATUS:
                return response
            last_error = f"HTTP {response.status_code}: {response.text[:300]}"
        if attempt < attempts - 1:
            await asyncio.sleep(delay)
            delay *= 2
    raise OpenRouterError(f"{path} failed after {attempts} attempts: {last_error}")


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    settings = get_settings()
    response = await _post(
        "/embeddings",
        {
            "model": settings.openrouter_embed_model,
            "input": texts,
            "dimensions": settings.embed_dimensions,
        },
    )
    if response.status_code >= 400:
        raise OpenRouterError(f"Embeddings error {response.status_code}: {response.text[:500]}")
    items = sorted(response.json().get("data", []), key=lambda x: x.get("index", 0))
    if len(items) != len(texts):
        raise OpenRouterError(f"Ожидали {len(texts)} embeddings, получили {len(items)}")
    return [item["embedding"] for item in items]


async def embed_query(question: str) -> list[float]:
    return (await embed_texts([QUERY_INSTRUCTION + question]))[0]


@dataclass
class ModelAnswer:
    answer: str
    sources: list[tuple[str, int | None]]
    confidence: str
    needs_review: bool


def _extract_json(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise OpenRouterError("Модель не вернула валидный JSON")


def _parse_model_answer(payload: dict[str, Any]) -> ModelAnswer:
    confidence = str(payload.get("confidence", "low")).strip().lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"
    sources: list[tuple[str, int | None]] = []
    raw_sources = payload.get("sources")
    for item in raw_sources if isinstance(raw_sources, list) else []:
        if isinstance(item, dict) and str(item.get("quote", "")).strip():
            fragment = item.get("fragment")
            try:
                fragment = int(fragment) if fragment is not None else None
            except (TypeError, ValueError):
                fragment = None
            sources.append((str(item["quote"]).strip(), fragment))
        elif isinstance(item, str) and item.strip():
            sources.append((item.strip(), None))
    return ModelAnswer(
        answer=str(payload.get("answer", "")).strip(),
        sources=sources,
        confidence=confidence,
        needs_review=bool(payload.get("needs_review", confidence == "low")),
    )


async def generate_answer(question: str, context: str) -> ModelAnswer:
    settings = get_settings()
    payload: dict[str, Any] = {
        "model": settings.openrouter_chat_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"question:\n{question}\n\ncontext:\n{context}"},
        ],
        "temperature": 0.1,
        "max_tokens": 2000,
        "response_format": {"type": "json_object"},
    }
    response = await _post("/chat/completions", payload)
    if response.status_code == 400 and "response_format" in response.text:
        payload.pop("response_format")
        response = await _post("/chat/completions", payload)
    if response.status_code >= 400:
        raise OpenRouterError(f"Chat error {response.status_code}: {response.text[:500]}")

    data = response.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise OpenRouterError(f"Неожиданный ответ chat API: {str(data)[:300]}") from exc
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return _parse_model_answer(_extract_json(str(content or "")))
