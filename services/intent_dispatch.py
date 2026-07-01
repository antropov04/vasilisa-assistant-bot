"""
Единый диспетчер интентов для Б1.
Транспортно-независимая бизнес-логика обработки интентов.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Optional

from services.ai_engine import translate_text
from services.web_search import search_and_verify


@dataclass
class DispatchResult:
    text: str = ""
    photo_bytes: Optional[bytes] = None
    keyboard: Any = None
    parse_mode: Optional[str] = None  # "HTML" | "MarkdownV2" | None
    extra: dict = field(default_factory=dict)


async def dispatch(
    intent_data: dict[str, Any],
    user_id: int,
    *,
    scheduler: Any = None,
    raw_text: str = "",
) -> DispatchResult:
    intent = intent_data.get("intent", "")

    if intent == "TRANSLATE":
        text = intent_data.get("text") or raw_text
        body = await translate_text(user_id, text)
        return DispatchResult(text=body, parse_mode="HTML")

    if intent == "SEARCH":
        query = intent_data.get("query") or raw_text
        body = await search_and_verify(user_id, query)
        return DispatchResult(text=body, parse_mode="HTML")

    raise NotImplementedError(f"intent {intent} not yet migrated to dispatch")
