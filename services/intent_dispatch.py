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
from services.finance import add_expense, get_daily_total
from services.intent_router import _guess_category
from handlers.shopping import handle_expense_with_list_ctx
from services.task_manager import create_task
from services.notes import save_last_action, create_note, add_item
from datetime import datetime as _dt
from zoneinfo import ZoneInfo as _ZI


@dataclass
class DispatchResult:
    text: str = ""
    photo_bytes: Optional[bytes] = None
    keyboard: Any = None
    parse_mode: Optional[str] = None  # "HTML" | "MarkdownV2" | None
    post_actions: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)


async def dispatch(
    intent_data: dict[str, Any],
    user_id: int,
    *,
    scheduler: Any = None,
    bot: Any = None,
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


    if intent == "EXPENSE":
        description = intent_data.get("description")
        amount = intent_data.get("amount")
        list_resp = await handle_expense_with_list_ctx(intent_data, user_id)
        if list_resp is not None:
            return DispatchResult(text=list_resp, parse_mode="HTML")
        if amount is None:
            return DispatchResult(
                text="Не могу распознать сумму. Попробуй: «потратил 150 рублей на кофе»",
                parse_mode="HTML",
            )
        category = intent_data.get("category") or _guess_category(description)
        expense = await add_expense(user_id, amount, description or None, category)
        daily = await get_daily_total(user_id)
        today_str = _dt.now(tz=_ZI("Europe/Chisinau")).strftime("%d.%m")
        seq_str = f" №{expense.day_seq} · {today_str}:" if expense.day_seq else ""
        desc_str = f" — {expense.description}" if expense.description else ""
        cat_str = f"\n📂 {expense.category}" if expense.category else ""
        hint = "\n(сумму уточни позже)" if expense.amount == 0 else ""
        body = (
            f"💰 Записал{seq_str} {expense.amount:.0f} руб.{desc_str}{cat_str}{hint}\n"
            f"Сегодня потрачено: {daily['total']:.0f} руб."
        )
        return DispatchResult(text=body, parse_mode="HTML")

    if intent == "MULTI_EXPENSE":
        expenses_list = intent_data.get("expenses") or []
        created = []
        for e in expenses_list:
            if not isinstance(e, dict):
                continue
            amt = e.get("amount")
            if amt is None or amt <= 0:
                continue
            desc = e.get("description") or None
            cat = e.get("category") or _guess_category(desc)
            exp = await add_expense(user_id, amt, desc, cat)
            created.append(exp)
        daily = await get_daily_total(user_id)
        today_str = _dt.now(tz=_ZI("Europe/Chisinau")).strftime("%d.%m")
        lines = [f"💰 Записано трат: {len(created)}"]
        for exp in created:
            seq_str = f"№{exp.day_seq} · {today_str}:" if exp.day_seq else ""
            desc_str = f" — {exp.description}" if exp.description else ""
            cat_str = f" [{exp.category}]" if exp.category else ""
            lines.append(f"• {seq_str} {exp.amount:.0f} руб.{desc_str}{cat_str}")
        lines.append(f"Сегодня потрачено: {daily['total']:.0f} руб.")
        return DispatchResult(text="\n".join(lines), parse_mode="HTML")


    if intent == "TASK":
        text = (intent_data.get("text") or raw_text or "").strip()
        if len(text) > 350:
            return DispatchResult(text=f"⚠️ Слишком длинный текст задачи ({len(text)} символов). Сократи.")
        remind_at = intent_data.get("remind_at")
        task = await create_task(user_id, text, remind_at)
        await save_last_action(user_id, "task", task.id, raw_text or task.text)
        actions = []
        if task.remind_at:
            actions.append({"type": "schedule_reminder", "task": task})
            when = f". Напомню в {task.remind_at.strftime('%d.%m в %H:%M')}"
        else:
            when = ""
        return DispatchResult(text=f"✅ Задача записана{when}", post_actions=actions)

    if intent == "MULTI_TASK":
        tasks_list = intent_data.get("tasks") or []
        created = []
        actions = []
        for t in tasks_list:
            t_text = (t.get("text") if isinstance(t, dict) else str(t)).strip()
            if not t_text or len(t_text) > 350:
                continue
            t_remind = t.get("remind_at") if isinstance(t, dict) else None
            task = await create_task(user_id, t_text, t_remind)
            created.append(task)
            if task.remind_at:
                actions.append({"type": "schedule_reminder", "task": task})
        if created:
            await save_last_action(user_id, "task", created[-1].id, raw_text)
        lines = [f"✅ Записано задач: {len(created)}"]
        for task in created:
            when = f" — {task.remind_at.strftime('%d.%m в %H:%M')}" if task.remind_at else ""
            lines.append(f"• {task.text}{when}")
        return DispatchResult(text="\n".join(lines), post_actions=actions)


    if intent == "NOTE":
        title = intent_data.get("title") or (intent_data.get("text") or raw_text)
        body_text = intent_data.get("text") or raw_text
        note = await create_note(user_id, title, body=body_text)
        await save_last_action(user_id, "note", note.seq_num, raw_text or title)
        return DispatchResult(text=f"📝 Заметка {note.seq_num} сохранена: {note.title}")

    if intent == "LIST":
        title = intent_data.get("title") or "список"
        items = intent_data.get("items") or []
        note = await create_note(user_id, title, kind="list")
        await save_last_action(user_id, "list", note.seq_num, raw_text or title)
        for it in items:
            await add_item(user_id, note.seq_num, it)
        if items:
            body = f"📋 Список {note.seq_num} «{note.title}»:\n" + "\n".join(f"☐ {x}" for x in items)
        else:
            body = f"📋 Список {note.seq_num} «{note.title}» создан (пустой)"
        return DispatchResult(text=body)

    raise NotImplementedError(f"intent {intent} not yet migrated to dispatch")
