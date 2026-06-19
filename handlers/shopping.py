"""Единый диспетчер сессии магазина (M1).
Вызывается из ai_chat.py и voice.py для OPEN_LIST и CHECK_ITEM.
"""
from typing import Any


async def handle_open_list(intent_data: dict[str, Any], user_id: int) -> str:
    from services.notes import get_by_seq, set_active_list, format_list_with_checks

    seq = intent_data.get("seq_num")
    if seq is None:
        return "Укажи номер записи, например: список 10"

    note = await get_by_seq(user_id, seq)
    if note is None:
        return f"Запись {seq} не найдена."

    if note.kind != "list":
        return f"📝 <b>Заметка {seq}: {note.title}</b>\n{note.text}"

    await set_active_list(user_id, seq)
    body = await format_list_with_checks(user_id, seq)
    return body or f"📋 {note.title} (№{seq}) — пусто"


async def handle_check_item(
    intent_data: dict[str, Any], user_id: int, raw_text: str = ""
) -> str | None:
    """Возвращает текст ответа или None — передать в обычную логику (трата/fallback)."""
    from services.notes import (
        get_active_list, check_item_in_list, toggle_item_by_text, get_items,
    )

    seq = intent_data.get("seq_num")
    raw_item = intent_data.get("item") or raw_text.strip()

    if not raw_item:
        return None

    # Разбиваем на список предметов (разделитель ";")
    items = [x.strip() for x in raw_item.split(";") if x.strip()]
    if not items:
        return None

    if seq is not None:
        # Номер указан явно — отмечаем в конкретном списке
        return await _check_items_in_seq(user_id, seq, items)

    # Номер не указан — ищем активный список
    active_seq = await get_active_list(user_id)
    if active_seq is None:
        # Нет активного списка — fallback только если один предмет
        # (несколько без списка = неопределённость, тоже fallback)
        return None

    return await _check_items_in_seq(user_id, active_seq, items)


async def _check_items_in_seq(user_id: int, seq: int, items: list[str]) -> str | None:
    """Отмечает каждый из items в списке seq. Возвращает сводный ответ или None если ничего не нашлось."""
    from services.notes import check_item_in_list, get_items

    found_texts = []
    not_found = []
    last_counts = (0, 0)

    for phrase in items:
        result = await check_item_in_list(user_id, seq, phrase)
        if result is not None:
            item_text, checked_count, total_count = result
            found_texts.append(item_text)
            last_counts = (checked_count, total_count)
        else:
            not_found.append(phrase)

    if not found_texts and not_found:
        # Ничего не нашли — fallback (может быть трата)
        return None

    # Строим ответ
    checked_now, total = last_counts
    if not_found:
        # Частичное совпадение — не fallback, сообщаем о том что нашли и что нет
        found_str = ", ".join(found_texts)
        nf_str = ", ".join(not_found)
        body = f"☑ Отмечено: {found_str}\n❓ Не найдено в списке: {nf_str}"
        # Пересчитываем актуальные checked/total
        all_items = await get_items(user_id, seq)
        checked_now = sum(1 for it in all_items if it.checked)
        total = len(all_items)
        body += f" ({checked_now} из {total})"
    else:
        found_str = ", ".join(found_texts)
        body = f"☑ Отмечено: {found_str} ({checked_now} из {total})"

    if total > 0 and checked_now == total:
        body += "\n✅ Всё отмечено. Скажи «закрывай список» когда будешь готов."

    return body


async def handle_expense_with_list_ctx(
    intent_data: dict,
    user_id: int,
) -> str | None:
    """Перехватчик EXPENSE при активном списке покупок.
    Возвращает текст ответа (отметка пунктов / комбо) или None (нет активного списка → обычная трата).
    """
    from services.notes import get_active_list

    active_seq = await get_active_list(user_id)
    if active_seq is None:
        return None  # нет активного списка — обычная трата

    description = intent_data.get("description") or ""
    amount = intent_data.get("amount")

    if not description:
        return None  # нет описания — не знаем что разбирать

    # Разбиваем описание на товары по "и", ",", ";"
    import re as _re
    raw_items = _re.split(r"[,;]\s*|\s+и\s+", description)
    items = [x.strip() for x in raw_items if x.strip()]
    if not items:
        return None

    return await _expense_route_items(user_id, active_seq, items, amount)


async def _expense_route_items(
    user_id: int, active_seq: int, items: list[str], amount
) -> str:
    """Для каждого товара из items: если есть в активном списке — отмечает, иначе — записывает тратой."""
    from services.notes import check_item_in_list, get_items
    from services.finance import add_expense, get_daily_total
    from services.intent_router import _guess_category

    checked_texts = []
    expense_items = []
    last_counts = (0, 0)

    for item in items:
        result = await check_item_in_list(user_id, active_seq, item)
        if result is not None:
            item_text, checked_count, total_count = result
            checked_texts.append(item_text)
            last_counts = (checked_count, total_count)
        else:
            expense_items.append(item)

    lines = []

    # Отмеченные пункты
    if checked_texts:
        checked_now, total = last_counts
        # Если были расходы тоже, пересчитываем актуальные checked/total
        if expense_items:
            all_items = await get_items(user_id, active_seq)
            checked_now = sum(1 for it in all_items if it.checked)
            total = len(all_items)
        lines.append(f"☑ Отмечено: {', '.join(checked_texts)} ({checked_now} из {total})")
        if checked_now == total and total > 0:
            lines.append("✅ Всё отмечено. Скажи «закрывай список» когда будешь готов.")

    # Товары не из списка → трата (сумму делим поровну если несколько, или 0 если не указана)
    if expense_items:
        per_item_amount = 0.0
        if amount is not None and amount > 0 and len(expense_items) > 0:
            per_item_amount = round(amount / len(expense_items), 2)
        for exp_item in expense_items:
            expense = await add_expense(
                user_id=user_id,
                amount=per_item_amount,
                description=exp_item,
                category=_guess_category(exp_item),
            )
            daily = await get_daily_total(user_id)
            seq_str = f" №{expense.day_seq}" if expense.day_seq else ""
            lines.append(f"💰 {exp_item}{seq_str} — {per_item_amount:.0f} руб. (не в списке)")
        lines.append(f"Сегодня потрачено: {daily['total']:.0f} руб.")

    return "\n".join(lines) if lines else None


# ─── М2: диалог закрытия списка ───────────────────────────────────────────────

# УСТАРЕЛО: закрытие списка теперь через Haiku-интент CLOSE_LIST (handle_close_list_intent)
# _CLOSE_TRIGGERS = (
#     "закрывай список", "закрой список", "закрываю список", "заверши список",
#     "закрыть список", "список закрывай", "список закончен", "список готов",
#     "покупки сделаны", "покупки закончены", "закончил покупки", "закончила покупки",
#     "всё куплено", "всё купил", "всё купила", "всё взял", "всё взяла",
#     "закрывай", "закрывая",
# )
# Пустой кортеж для совместимости с кодом, который ещё импортирует символ
_CLOSE_TRIGGERS = ()

import re as _RE
_AMOUNT_RE = _RE.compile(r"\d+(?:[.,]\d+)?")


def _extract_amount(text: str) -> float | None:
    m = _AMOUNT_RE.search(text)
    return float(m.group(0).replace(",", ".")) if m else None


# УСТАРЕЛО: заменено на handle_close_list_intent (интент CLOSE_LIST от Haiku)
async def maybe_start_closing(text: str, user_id: int) -> str | None:
    """Устаревший метод. Оставлен для совместимости. Всегда возвращает None."""
    return None


async def handle_close_list_intent(amount: float | None, user_id: int) -> str:
    """Обработчик интента CLOSE_LIST от Haiku-классификатора.
    CLOSE_LIST имеет приоритет над CANCEL_TASK когда активен список.
    """
    from services.notes import get_active_list, get_by_seq, set_closing_list

    active_seq = await get_active_list(user_id)
    if active_seq is None:
        return "Нет открытого списка для закрытия."

    note = await get_by_seq(user_id, active_seq)
    title = note.title if note else f"№{active_seq}"

    if amount is not None and amount > 0:
        return await _do_close_with_amount(user_id, active_seq, title, amount)

    await set_closing_list(user_id, active_seq)
    return (
        f"Закрываю список «{title}».\n"
        f"Отсканируй чек или назови итоговую сумму.\n"
        f"Скажи «удалить» — закрою без трат."
    )



async def _do_close_with_amount(
    user_id: int, seq: int, title: str, amount: float
) -> str:
    """Создаёт трату за список, архивирует, очищает Redis."""
    from services.notes import archive_list, clear_closing_list, clear_active_list
    from services.finance import add_expense, get_daily_total
    label = title if title.lower().startswith("покуп") else f"покупки: {title}"

    expense = await add_expense(
        user_id=user_id,
        amount=amount,
        description=label,
        category="продукты",
    )
    daily = await get_daily_total(user_id)
    await archive_list(user_id, seq)
    await clear_closing_list(user_id)
    await clear_active_list(user_id)
    day_seq_str = f" №{expense.day_seq}" if expense.day_seq else ""
    return (
        f"🔒 Список №{seq} «{title}» закрыт\n"
        f"💰 Трата{day_seq_str}: {amount:.0f} руб · {label}\n"
        f"Сегодня потрачено: {daily['total']:.0f} руб."
    )


async def handle_closing_response(
    text: str, user_id: int, hint_amount: float | None = None
) -> str | None:
    """Если пользователь в режиме closing_list → обрабатывает ответ.
    Возвращает текст ответа или None (не в режиме закрытия).
    """
    from services.notes import (
        get_closing_list, clear_closing_list, clear_active_list,
        get_by_seq, archive_list,
    )

    closing_seq = await get_closing_list(user_id)
    if closing_seq is None:
        return None

    lower = text.lower().strip()

    # Отмена режима закрытия — список остаётся активным
    if any(w in lower for w in ("стоп", "назад", "выйти", "не закрывай", "отстань", "отмена")):
        await clear_closing_list(user_id)
        return f"Хорошо, список №{closing_seq} остаётся открытым."

    # Удалить без трат
    if any(w in lower for w in ("удалить", "без трат", "не записывай", "не надо")):
        title = await archive_list(user_id, closing_seq)
        await clear_closing_list(user_id)
        await clear_active_list(user_id)
        return f"🔒 Список №{closing_seq} «{title or closing_seq}» закрыт без трат."

    # Извлечь сумму (hint_amount приоритетнее — он от Haiku)
    amount = hint_amount if (hint_amount is not None and hint_amount > 0) else _extract_amount(text)

    if amount is not None and amount > 0:
        note = await get_by_seq(user_id, closing_seq)
        title = note.title if note else f"список №{closing_seq}"
        return await _do_close_with_amount(user_id, closing_seq, title, amount)

    # Невнятный ответ
    return "Назови сумму числом или скажи «удалить»."
