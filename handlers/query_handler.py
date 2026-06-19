"""Единый обработчик интента QUERY — диспетчеризует по scope."""
from typing import Any


async def handle_query(intent_data: dict[str, Any], user_id: int) -> str:
    scope = (intent_data.get("scope") or "all").lower()
    query = intent_data.get("query") or ""
    date_from = intent_data.get("date_from") or None
    date_to = intent_data.get("date_to") or None

    if scope == "lists":
        return await _scope_lists(user_id)
    elif scope == "expenses":
        return await _scope_expenses(user_id)
    elif scope == "notes":
        return await _scope_notes(user_id)
    elif scope == "tasks":
        return await _scope_tasks(user_id, date_from, date_to)
    else:
        return await _scope_all(user_id, query, date_from, date_to)


async def _scope_lists(user_id: int) -> str:
    from services.notes import list_shopping_lists
    rows = await list_shopping_lists(user_id)
    if not rows:
        return "Активных списков покупок нет."
    lines = ["📋 <b>Списки покупок:</b>"]
    for r in rows:
        cnt = r["count"]
        cnt_str = f" ({cnt} пункт{'ов' if cnt == 0 or cnt >= 5 else ('а' if 2 <= cnt <= 4 else '')})" if cnt else " (пусто)"
        lines.append(f"№{r['seq_num']} {r['title']}{cnt_str}")
    return "\n".join(lines)


async def _scope_expenses(user_id: int) -> str:
    from services.finance import list_today_expenses, get_daily_total
    expenses = await list_today_expenses(user_id)
    if not expenses:
        return "Сегодня трат нет."
    daily = await get_daily_total(user_id)
    lines = ["💰 <b>Траты сегодня:</b>"]
    for e in expenses:
        seq = f"№{e['day_seq']}" if e['day_seq'] else "№?"
        desc = f" · {e['description']}" if e['description'] else ""
        cat = f" 📂 {e['category']}" if e['category'] else ""
        lines.append(f"{seq} · {e['amount']:.0f} руб{desc}{cat}")
    lines.append(f"Итого: {daily['total']:.0f} руб.")
    return "\n".join(lines)


async def _scope_notes(user_id: int) -> str:
    from services.notes import list_notes_only
    rows = await list_notes_only(user_id)
    if not rows:
        return "Заметок нет."
    lines = ["📝 <b>Заметки:</b>"]
    for r in rows:
        lines.append(f"№{r['seq_num']} {r['title']}")
    return "\n".join(lines)


async def _scope_tasks(user_id: int, date_from: str | None = None, date_to: str | None = None) -> str:
    from services.task_manager import list_tasks_in_range
    from datetime import datetime
    from zoneinfo import ZoneInfo
    CHISINAU = ZoneInfo("Europe/Chisinau")

    if date_from or date_to:
        tasks = await list_tasks_in_range(user_id, date_from, date_to)
        header = "✅ <b>Задачи:</b>"
        empty = "Задач в этом периоде нет."
    else:
        tasks = await list_tasks_in_range(user_id)
        now_naive = datetime.now(tz=CHISINAU).replace(tzinfo=None)
        upcoming = [t for t in tasks if t.remind_at is None or t.remind_at >= now_naive]
        overdue = [t for t in tasks if t.remind_at is not None and t.remind_at < now_naive]
        lines = []
        if upcoming:
            lines.append("✅ <b>Задачи:</b>")
            for t in upcoming:
                when = f" [{t.remind_at.strftime('%d.%m %H:%M')}]" if t.remind_at else ""
                lines.append(f"• {t.text}{when}")
        if overdue:
            lines.append("⏰ <b>Просроченные:</b>")
            for t in overdue:
                lines.append(f"• {t.text} [{t.remind_at.strftime('%d.%m %H:%M')}]")
        return "\n".join(lines) if lines else "Активных задач нет."

    if not tasks:
        return empty
    lines = [header]
    for t in tasks:
        when = f" [{t.remind_at.strftime('%d.%m %H:%M')}]" if t.remind_at else ""
        lines.append(f"• {t.text}{when}")
    return "\n".join(lines)


async def _scope_all(user_id: int, query: str, date_from: str | None, date_to: str | None) -> str:
    from services.notes import smart_search
    keywords = [w.strip() for w in query.split() if w.strip()] if query else []
    res = await smart_search(user_id, keywords, date_from or None, date_to or None)
    notes, tasks = res["notes"], res["tasks"]
    if not notes and not tasks:
        hint = f" по «{query}»" if query else ""
        return f"Ничего не нашлось{hint}."
    lines = []
    if notes:
        lines.append("📝 <b>Заметки/списки:</b>")
        for n in notes:
            lines.append(f"• №{n.seq_num} {n.title}")
    if tasks:
        lines.append("✅ <b>Задачи:</b>")
        for t in tasks:
            when = f" [{t.remind_at.strftime('%d.%m %H:%M')}]" if t.remind_at else ""
            lines.append(f"• {t.text}{when}")
    return "\n".join(lines)
