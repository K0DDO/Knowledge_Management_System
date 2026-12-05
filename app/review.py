"""Single place for the manual-review rules from the spec."""

import re
from dataclasses import dataclass

INSUFFICIENT_ANSWER = "Данных недостаточно для ответа по базе знаний. Требуется ручная проверка."

# Phrases meaning the model could not answer from context even if it claimed otherwise
_NO_DATA_PATTERNS = [
    r"^данных недостаточно",
    r"недостаточно данных для ответа",
    r"(в|во) (предоставленном |переданном |данном )?(контексте|фрагментах) (нет|отсутству|не (содерж|указ|описан|приведен))",
    r"(контекст|фрагменты) не содерж",
    r"в базе знаний (нет|отсутству)",
]


def answer_says_no_data(answer: str) -> bool:
    text = answer.lower().replace("ё", "е")
    return any(re.search(p, text) for p in _NO_DATA_PATTERNS)


@dataclass
class ReviewDecision:
    answer: str
    needs_review: bool
    reasons: list[str]

    @property
    def error(self) -> str | None:
        return "; ".join(self.reasons) if self.reasons else None


def decide(
    answer: str,
    has_sources: bool,
    confidence: str,
    model_needs_review: bool,
    dropped_quotes: int = 0,
) -> ReviewDecision:
    """
    needs_review=true when: no sources, confidence=low, the model flagged guessing,
    or the answer itself admits missing data. In that case the answer is replaced
    by an honest "данных недостаточно" (partial grounded findings are kept below it).
    """
    reasons: list[str] = []
    if not has_sources:
        reasons.append("no_sources" + (f" (dropped_unverified_quotes={dropped_quotes})" if dropped_quotes else ""))
    if confidence == "low":
        reasons.append("confidence_low")
    if model_needs_review:
        reasons.append("model_flagged_needs_review")
    if answer_says_no_data(answer):
        reasons.append("answer_admits_missing_data")
    if not answer.strip():
        reasons.append("empty_answer")

    if not reasons:
        return ReviewDecision(answer, False, [])

    honest = INSUFFICIENT_ANSWER
    if has_sources and answer.strip() and not answer_says_no_data(answer):
        honest += "\n\nЧастично найдено (нужна проверка человеком):\n" + answer.strip()
    return ReviewDecision(honest, True, reasons)
