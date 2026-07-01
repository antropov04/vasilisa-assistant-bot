"""
Единый диспетчер интентов для Б1.
Транспортно-независимая бизнес-логика обработки интентов.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Optional

from services.ai_engine import translate_text
from services.web_search import search_and_verify
from services.finance import resolve_period, get_range_analytics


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


    if intent == "ANALYTICS":
        spec = intent_data.get("period", "week")
        if isinstance(spec, str) and spec.isdigit():
            spec = f"days={spec}"
        p = resolve_period(spec)
        span = (p["end"] - p["start"])
        prev_start = p["start"] - span
        prev_end = p["start"]
        a = await get_range_analytics(user_id, p["start"], p["end"], label=p["label"], prev_start=prev_start, prev_end=prev_end)
        lines = [f"📊 <b>Расходы {a['label']}</b>", "", f"Всего: <b>{a['total']:.2f}</b>"]
        if a["change_pct"] is not None:
            sign = "+" if a["change_pct"] >= 0 else ""
            lines.append(f"К прошлому периоду: {sign}{a['change_pct']}%")
        if a["categories"]:
            lines.append("")
            for c in a["categories"]:
                lines.append(f"• {c['category']}: {c['sum']:.2f}")
        else:
            lines.append("")
            lines.append("Трат за этот период нет.")
        return DispatchResult(text="\n".join(lines), parse_mode="HTML")

    raise NotImplementedError(f"intent {intent} not yet migrated to dispatch")
