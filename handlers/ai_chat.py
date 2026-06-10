import asyncio
import json
import logging
import re
from typing import Any

import redis.asyncio as aioredis
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Filter
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

from config import REDIS_URL, USER_CONFIG
from services.ai_engine import call_claude, get_mode, translate_text
from services.memory import ensure_collection, save_memory, save_correction
from services.task_manager import create_task
from services.notes import create_note, set_kind, save_last_action, get_last_action, get_list, add_item, get_list_with_counts, get_items, get_by_seq, toggle_item_by_text, delete_by_seq, update_title, delete_item_by_text, smart_search
from services.intent_router import classify, smart_classify
from services.web_search import search_and_verify

logger = logging.getLogger(__name__)
router = Router()

_AI_MODE_TTL       = 600  # 10 минут — флаг "спросить ассистента"
_TRANSLATE_MODE_TTL = 300
_SEARCH_MODE_TTL    = 300

# Теги которые поддерживает Telegram HTML-парсер
_TG_ALLOWED = {"b", "i", "u", "s", "code", "pre", "a", "tg-spoiler", "blockquote"}


# ─── Redis helper ─────────────────────────────────────────────────────────────

def _redis() -> aioredis.Redis:
    return aioredis.from_url(REDIS_URL, decode_responses=True)


# ─── Кеш классификации (per-message, чтобы не дублировать API-вызов) ─────────

_intent_cache: dict[tuple[int, int], dict] = {}


async def _get_intent(message: Message) -> dict:
    """smart_classify с кешем: один API-вызов на сообщение."""
    key = (message.from_user.id, message.message_id)
    if key not in _intent_cache:
        _fast = classify(message.text)
        if _fast["intent"] in ("QUERY_NOTES", "REPORT", "CANCEL_TASK", "CHECK_ITEM", "DELETE_NOTE", "CORRECTION", "MARK_DONE", "SMART_QUERY", "DELETE_EXPENSE", "EDIT_EXPENSE"):
            _intent_cache[key] = _fast
        else:
            try:
                _intent_cache[key] = await smart_classify(message.text, message.from_user.id)
            except Exception:
                _intent_cache[key] = _fast
        if len(_intent_cache) > 50:
            del _intent_cache[next(iter(_intent_cache))]
    return _intent_cache[key]


# ─── HTML-санитизация ─────────────────────────────────────────────────────────

def _sanitize_html(text: str) -> str:
    """
    Убирает HTML-теги которые Telegram не поддерживает.
    Поддерживаемые: <b> <i> <u> <s> <code> <pre> <a> <tg-spoiler> <blockquote>
    Всё остальное (<sup>, <sub>, <ul>, <li>, <h1>...) — удаляется.
    """
    def _keep_or_drop(m: re.Match) -> str:
        name = re.match(r"</?([a-zA-Z][a-zA-Z0-9-]*)", m.group(0))
        return m.group(0) if (name and name.group(1).lower() in _TG_ALLOWED) else ""
    return re.sub(r"</?[a-zA-Z][^>]*>", _keep_or_drop, text)


# ─── Утилита: индикатор набора текста ───────────────────────────────────────

async def _typing(message: Message) -> None:
    """send_chat_action — некритично, молча игнорируем ошибки сети."""
    try:
        await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    except Exception:
        pass


# ─── Утилита: безопасная отправка сообщения ──────────────────────────────────

async def _safe_answer(message: Message, text: str, **kwargs) -> None:
    for attempt in range(3):
        try:
            await message.answer(text, **kwargs)
            return
        except TelegramBadRequest as exc:
            exc_str = str(exc)
            if "can't parse entities" in exc_str or "Unsupported" in exc_str:
                clean = _sanitize_html(text)
                logger.warning(
                    "Unsupported HTML tag, sanitized: user=%s reason=%s",
                    message.from_user.id, exc_str[:120],
                )
                try:
                    await message.answer(clean, **kwargs)
                except Exception as exc2:
                    logger.error(
                        "Send failed after sanitize: user=%s error=%r",
                        message.from_user.id, exc2,
                    )
            else:
                logger.error(
                    "TelegramBadRequest: user=%s error=%r preview=%r",
                    message.from_user.id, exc, text[:200],
                )
            return
        except TelegramNetworkError:
            if attempt < 2:
                logger.warning(
                    "TelegramNetworkError attempt %d/3, retry in 2s: user=%s",
                    attempt + 1, message.from_user.id,
                )
                await asyncio.sleep(2)
                continue
            logger.error("TelegramNetworkError after 3 attempts: user=%s", message.from_user.id)
            return
        except Exception as exc:
            logger.error(
                "Send failed: user=%s error=%r preview=%r",
                message.from_user.id, exc, text[:200],
                exc_info=True,
            )
            return


# ─── Кастомный фильтр по интенту ─────────────────────────────────────────────

class IntentFilter(Filter):
    def __init__(self, intent: str) -> None:
        self.intent = intent

    async def __call__(self, message: Message) -> bool | dict[str, Any]:
        if not message.text:
            return False
        data = await _get_intent(message)
        if data["intent"] == self.intent:
            return {"intent_data": data}
        return False


# ─── Фильтры Redis-флагов ────────────────────────────────────────────────────

class AiModeFilter(Filter):
    """Проверяет Redis-флаг ai_mode:{user_id}. Если установлен — удаляет и пропускает."""

    async def __call__(self, message: Message) -> bool:
        if not message.text:
            return False
        key = f"ai_mode:{message.from_user.id}"
        async with _redis() as r:
            flag = await r.get(key)
            if flag:
                await r.delete(key)
                return True
        return False


class TranslateModeFilter(Filter):
    """Проверяет Redis-флаг translate_mode:{user_id}."""

    async def __call__(self, message: Message) -> bool:
        if not message.text:
            return False
        key = f"translate_mode:{message.from_user.id}"
        async with _redis() as r:
            flag = await r.get(key)
            if flag:
                await r.delete(key)
                return True
        return False


class SearchModeFilter(Filter):
    """Проверяет Redis-флаг search_mode:{user_id}."""

    async def __call__(self, message: Message) -> bool:
        if not message.text:
            return False
        key = f"search_mode:{message.from_user.id}"
        async with _redis() as r:
            flag = await r.get(key)
            if flag:
                await r.delete(key)
                return True
        return False


# ─── Хендлеры ────────────────────────────────────────────────────────────────
# Порядок важен:
#   1-3. Кнопки (точное совпадение) → устанавливают Redis-флаги
#   4-5. Intent-фильтры SEARCH/TRANSLATE → явный интент важнее флага
#   6-8. Redis-флаги Search/Translate/AiMode → контекст из предыдущего сообщения
#   9.   IntentFilter("AI_CHAT") → всё остальное

# 1. "🧠 Спросить ассистента" → флаг ai_mode (TTL 10 мин)
@router.message(F.text == "🧠 Спросить ассистента")
async def handle_ask_assistant(message: Message) -> None:
    key = f"ai_mode:{message.from_user.id}"
    async with _redis() as r:
        await r.set(key, "1", ex=_AI_MODE_TTL)
    await _safe_answer(message, "🧠 Слушаю. Задай вопрос:")


# 2. "🔄 Перевести" → флаг translate_mode
@router.message(F.text == "🔄 Перевести")
async def handle_translate_button(message: Message) -> None:
    key = f"translate_mode:{message.from_user.id}"
    async with _redis() as r:
        await r.set(key, "1", ex=_TRANSLATE_MODE_TTL)
    await _safe_answer(message, "🌐 Пришли текст для перевода:")


# 3. "🌐 Найти в сети" → флаг search_mode
@router.message(F.text == "🌐 Найти в сети")
async def handle_search_button(message: Message) -> None:
    key = f"search_mode:{message.from_user.id}"
    async with _redis() as r:
        await r.set(key, "1", ex=_SEARCH_MODE_TTL)
    await _safe_answer(message, "🌐 Что найти? Напиши запрос:")


# 4. IntentFilter("REMEMBER") → сохранить факт в долгосрочную память
@router.message(IntentFilter("REMEMBER"))
async def handle_remember_intent(
    message: Message, intent_data: dict[str, Any]
) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    text = intent_data.get("text") or message.text
    ensure_collection()
    ok = await save_memory(user_id, text, kind="fact")
    if ok:
        await _safe_answer(message, "✅ Запомнила.")
    else:
        await _safe_answer(message, "⚠️ Не удалось сохранить в память.")


# 10. IntentFilter("SEARCH") → явный интент поиска, приоритет над Redis-флагом
@router.message(IntentFilter("CHAT_FACT"))
async def handle_chat_fact_intent(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    fact = intent_data.get("text") or message.text
    conf = intent_data.get("confidence", 0.0)
    if conf >= 0.7:
        async with _redis() as r:
            await r.set(f"pendingfact:{user_id}", fact, ex=90)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Да", callback_data=f"fact:yes:{user_id}"),
            InlineKeyboardButton(text="❌ Нет", callback_data=f"fact:no:{user_id}"),
        ]])
        await _safe_answer(message, f"📝 Похоже на факт: {fact}", reply_markup=kb)
        return
    await _typing(message)
    text = intent_data.get("text") or message.text
    mode = get_mode(text)
    answer = await call_claude(user_id, text, mode=mode)
    await _safe_answer(message, answer)


@router.message(IntentFilter("SEARCH"))
async def handle_search_intent(
    message: Message, intent_data: dict[str, Any]
) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    query  = intent_data.get("query") or message.text
    result = await search_and_verify(user_id, query)
    await _safe_answer(message, result, parse_mode="HTML")


# 5. IntentFilter("TRANSLATE") → явный интент перевода, приоритет над Redis-флагом
@router.message(IntentFilter("TRANSLATE"))
async def handle_translate_intent(
    message: Message, intent_data: dict[str, Any]
) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    text   = intent_data.get("text") or message.text
    result = await translate_text(user_id, text)
    await _safe_answer(message, result, parse_mode="HTML")


# 6. SearchModeFilter → следующее сообщение после "🌐 Найти в сети"
@router.message(SearchModeFilter())
async def handle_search_mode(message: Message) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    result = await search_and_verify(user_id, message.text)
    await _safe_answer(message, result, parse_mode="HTML")


# 7. TranslateModeFilter → следующее сообщение после "🔄 Перевести"
@router.message(TranslateModeFilter())
async def handle_translate_mode(message: Message) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    result = await translate_text(user_id, message.text)
    await _safe_answer(message, result, parse_mode="HTML")


# 8. AiModeFilter → следующее сообщение после "🧠 Спросить ассистента"
@router.message(AiModeFilter())
async def handle_ai_mode_message(message: Message) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    mode   = get_mode(message.text)
    answer = await call_claude(user_id, message.text, mode=mode)
    await _safe_answer(message, answer)


# 9. IntentFilter("AI_CHAT") → всё остальное идёт в Claude
@router.callback_query(lambda c: c.data and c.data.startswith("fact:"))
async def handle_fact_callback(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer()
        return
    _, action, owner_id = parts
    if str(callback.from_user.id) != owner_id:
        await callback.answer("Это не твоя кнопка.", show_alert=True)
        return
    user_id = callback.from_user.id
    async with _redis() as r:
        pending = await r.get(f"pendingfact:{user_id}")
    if action == "yes" and pending:
        fact = pending.decode() if isinstance(pending, bytes) else pending
        ensure_collection()
        ok = await save_memory(user_id, fact, kind="fact")
        async with _redis() as r:
            await r.delete(f"pendingfact:{user_id}")
        text = "✅ Запомнила." if ok else "⚠️ Не удалось сохранить."
    elif action == "no":
        async with _redis() as r:
            await r.delete(f"pendingfact:{user_id}")
        text = "Ок, не сохраняю."
    else:
        text = "Факт уже не актуален."
    try:
        await callback.message.edit_text(text)
    except Exception:
        pass
    await callback.answer()


@router.message(F.text.lower().in_({"мои заметки", "заметки", "все заметки", "покажи заметки"}))
async def handle_notes_list(message: Message) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    rows = await get_list_with_counts(user_id)
    if not rows:
        await _safe_answer(message, "📝 Заметок пока нет.")
        return
    lines = []
    for r in rows:
        if r["kind"] == "list":
            _prev = ", ".join(r["preview"])
            if r["count"] > 3:
                _prev += "…"
            _prev = _prev or "пусто"
            lines.append(f"📋 {r['seq_num']}. {_prev} · {r['date']} ({r['count']})")
        else:
            lines.append(f"📝 {r['seq_num']}. {r['title']}")
    await _safe_answer(message, "<b>Твои записи:</b>\n" + "\n".join(lines))


@router.message(IntentFilter("QUERY_NOTES"))
async def handle_query_notes(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    rows = await get_list_with_counts(user_id)
    if not rows:
        await _safe_answer(message, "📝 Заметок пока нет.")
        return
    lines = []
    for r in rows:
        if r["kind"] == "list":
            _prev = ", ".join(r["preview"])
            if r["count"] > 3:
                _prev += "…"
            _prev = _prev or "пусто"
            lines.append(f"📋 {r['seq_num']}. {_prev} · {r['date']} ({r['count']})")
        else:
            lines.append(f"📝 {r['seq_num']}. {r['title']}")
    await _safe_answer(message, "<b>Твои записи:</b>\n" + "\n".join(lines))


@router.message(IntentFilter("NOTE"))
async def handle_note_intent(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    _title = intent_data.get("title") or (intent_data.get("text") or message.text)
    _body = intent_data.get("text") or message.text
    note = await create_note(user_id, _title, body=_body)
    await save_last_action(user_id, "note", note.seq_num, (message.text or _title))
    await _safe_answer(message, f"📝 Заметка {note.seq_num} сохранена: {note.title}")


@router.message(IntentFilter("LIST"))
async def handle_list_intent(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    title = intent_data.get("title") or "список"
    items = intent_data.get("items") or []
    note = await create_note(user_id, title, kind="list")
    await save_last_action(user_id, "list", note.seq_num, (message.text or title))
    for it in items:
        await add_item(user_id, note.seq_num, it)
    if items:
        body = f"📋 Список {note.seq_num} «{note.title}»:\n" + "\n".join(f"☐ {x}" for x in items)
    else:
        body = f"📋 Список {note.seq_num} «{note.title}» создан (пустой)"
    await _safe_answer(message, body)


@router.message(IntentFilter("OPEN_LIST"))
async def handle_open_list(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    seq = intent_data.get("seq_num")
    if seq is None:
        await _safe_answer(message, "Укажи номер записи, например: список 10")
        return
    note = await get_by_seq(user_id, seq)
    if note is None:
        await _safe_answer(message, f"Запись {seq} не найдена.")
        return
    if note.kind == "list":
        items = await get_items(user_id, seq)
        if not items:
            body = f"📋 <b>{note.title}</b> (№{seq}) — пусто"
        else:
            lines = [f"{'☑' if it.checked else '☐'} {i+1}. {it.text}" for i, it in enumerate(items)]
            body = f"📋 <b>{note.title}</b> (№{seq}):\n" + "\n".join(lines)
    else:
        body = f"📝 <b>Заметка {seq}: {note.title}</b>\n{note.text}"
    await _safe_answer(message, body)


@router.message(IntentFilter("CHECK_ITEM"))
async def handle_check_item(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    seq = intent_data.get("seq_num")
    word = intent_data.get("item")
    if seq is None or not word:
        await _safe_answer(message, "Уточни: отметь <что> в списке <номер>")
        return
    ok, txt = await toggle_item_by_text(user_id, seq, word)
    if ok:
        await _safe_answer(message, f"☑ Отмечено: {txt}")
    else:
        await _safe_answer(message, f"Не нашёл «{word}» в списке {seq}")


@router.message(IntentFilter("DELETE_NOTE"))
async def handle_delete_note(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    seq = intent_data.get("seq_num")
    if seq is None:
        await _safe_answer(message, "Укажи номер: удали заметку <номер>")
        return
    ok = await delete_by_seq(user_id, seq)
    await _safe_answer(message, f"🗑 Запись {seq} удалена." if ok else f"Запись {seq} не найдена.")



@router.message(IntentFilter("DELETE_EXPENSE"))
async def handle_delete_expense(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    from services.finance import find_expenses_today, delete_expense, get_daily_total
    amount = intent_data.get("amount", 0)
    if not amount or amount <= 0:
        await _safe_answer(message, "⚠️ Не смог распознать сумму.")
        return
    found = await find_expenses_today(user_id, amount)
    if not found:
        await _safe_answer(message, f"Не нашёл трату {amount:.0f} руб. за сегодня.")
        return
    if len(found) > 1:
        lines = "\n".join(f"• {e.description or '(без описания)'}" for e in found)
        await _safe_answer(message, f"Нашёл {len(found)} траты по {amount:.0f} руб.:\n{lines}\nУточни описание.")
        return
    e = found[0]
    await delete_expense(user_id, e.id)
    daily = await get_daily_total(user_id)
    text = f"🗑 Удалил: {amount:.0f} руб."
    if e.description:
        text += f" — {e.description}"
    text += f"\nСегодня потрачено: {daily['total']:.0f} руб."
    await _safe_answer(message, text)


@router.message(IntentFilter("EDIT_EXPENSE"))
async def handle_edit_expense(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    from services.finance import find_expenses_today, update_expense, get_daily_total
    old_amount = intent_data.get("old_amount", 0)
    new_amount = intent_data.get("new_amount", 0)
    if not old_amount or not new_amount or new_amount <= 0:
        await _safe_answer(message, "⚠️ Не смог распознать суммы.")
        return
    found = await find_expenses_today(user_id, old_amount)
    if not found:
        await _safe_answer(message, f"Не нашёл трату {old_amount:.0f} руб. за сегодня.")
        return
    if len(found) > 1:
        lines = "\n".join(f"• {e.description or '(без описания)'}" for e in found)
        await _safe_answer(message, f"Нашёл {len(found)} траты по {old_amount:.0f} руб.:\n{lines}\nУточни описание.")
        return
    e = found[0]
    await update_expense(user_id, e.id, new_amount)
    daily = await get_daily_total(user_id)
    text = f"✏️ Изменил: {old_amount:.0f} → {new_amount:.0f} руб."
    if e.description:
        text += f" — {e.description}"
    text += f"\nСегодня потрачено: {daily['total']:.0f} руб."
    await _safe_answer(message, text)


@router.message(IntentFilter("RENAME_NOTE"))
async def handle_rename_note(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    seq = intent_data.get("seq_num")
    new_title = intent_data.get("title")
    if seq is None or not new_title:
        await _safe_answer(message, "Уточни: переименуй заметку <номер> в <название>")
        return
    ok = await update_title(user_id, seq, new_title)
    await _safe_answer(message, f"✏️ Заголовок {seq} изменён на «{new_title}»" if ok else f"Запись {seq} не найдена.")


@router.message(IntentFilter("DEL_ITEM"))
async def handle_del_item(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    seq = intent_data.get("seq_num")
    word = intent_data.get("item")
    if seq is None or not word:
        await _safe_answer(message, "Уточни: удали <что> из списка <номер>")
        return
    ok, txt = await delete_item_by_text(user_id, seq, word)
    await _safe_answer(message, f"🗑 Удалён пункт: {txt}" if ok else f"Не нашёл «{word}» в списке {seq}")



async def _extract_query_params(user_id: int, raw: str) -> tuple[list[str], str | None, str | None]:
    from services.ai_engine import call_openrouter_raw
    from datetime import datetime, timedelta
    import json
    _now = datetime.now()
    today = _now.strftime("%Y-%m-%d")
    _wd = ["понедельник","вторник","среда","четверг","пятница","суббота","воскресенье"][_now.weekday()]
    prompt = (
        f"Сегодня {today}, день недели: {_wd}. Извлеки ключевые слова темы и диапазон дат.\n"
        "Ответь СТРОГО JSON без пояснений: "
        "{\"keywords\": [\"корень1\"], \"date_from\": \"YYYY-MM-DD или null\", \"date_to\": \"YYYY-MM-DD или null\"}.\n"
        "keywords — основы слов КОНКРЕТНОЙ темы (покупк, врач, звонк), 1-3 шт. "
        "Слова 'планы', 'дела', 'задачи', 'всё', 'что', 'напоминания' — НЕ тема, это запрос показать всё за период, для них keywords=[]. "
        "keywords=[] если конкретной темы нет.\n"
        "'сегодня'→from=to=сегодня; 'завтра'→from=to=завтра; 'через N дней'→ДИАПАЗОН from=сегодня, to=дата через N дней; "
        "'на неделю'/'на этой неделе'/'ближайшую неделю'→диапазон до ближайшего ВОСКРЕСЕНЬЯ включительно: "
        "from=сегодня, to=ближайшее воскресенье. НО если сегодня воскресенье — взять следующую полную неделю: "
        "from=завтра(понедельник), to=следующее воскресенье(+7). "
        "'на месяц'/'через месяц'→from=сегодня, to=сегодня+30; 'вчера'→from=to=вчера. "
        "Если даты в запросе нет — date_from=null, date_to=null (искать везде).\n"
        f"Запрос: {raw}\nОтвет:"
    )
    try:
        resp = await call_openrouter_raw(
            user_id,
            [{"role": "user", "content": prompt}],
            max_tokens=100,
        )
        resp = resp.strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(resp)
        kw = [str(k) for k in (data.get("keywords") or [])]
        df = data.get("date_from") if data.get("date_from") not in (None, "null", "") else None
        dt = data.get("date_to") if data.get("date_to") not in (None, "null", "") else None
        import re as _re
        _m = _re.search(r"через\s+(\d+)\s*дн", raw.lower())
        if _m:
            _n = int(_m.group(1))
            _target = _now + timedelta(days=_n)
            df = _target.strftime("%Y-%m-%d")
            if _re.search(r"и\s+(позже|дальше|далее|потом)", raw.lower()):
                _days_to_sun = (6 - _target.weekday()) % 7
                dt = (_target + timedelta(days=_days_to_sun)).strftime("%Y-%m-%d")
            else:
                dt = df
        return (kw, df, dt)
    except Exception:
        return ([], None, None)


@router.message(IntentFilter("SMART_QUERY"))
async def handle_smart_query(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    raw = intent_data.get("raw") or message.text or ""
    keywords, date_from, date_to = await _extract_query_params(user_id, raw)
    res = await smart_search(user_id, keywords, date_from, date_to)
    notes, tasks = res["notes"], res["tasks"]
    if not notes and not tasks:
        await _safe_answer(message, f"По запросу «{raw}» ничего не нашёл.")
        return
    lines = []
    if notes:
        lines.append("📝 <b>Заметки/списки:</b>")
        for n in notes:
            lines.append(f"• {n.seq_num}. {n.title}")
    if tasks:
        lines.append("\n✅ <b>Задачи:</b>")
        for t in tasks:
            when = f" [{t.remind_at.strftime('%d.%m %H:%M')}]" if t.remind_at else ""
            lines.append(f"• {t.text}{when}")
    await _safe_answer(message, "\n".join(lines))


@router.message(IntentFilter("CORRECTION"))
async def handle_correction(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    target = intent_data.get("target")
    la = await get_last_action(user_id)
    if not la:
        await _safe_answer(message, "Не помню последнюю запись — нечего поправлять.")
        return
    old_kind = la.get("kind")
    ref = la.get("ref")
    text = la.get("text") or ""
    _intent_map = {"note": "NOTE", "list": "LIST", "task": "TASK"}
    wrong_intent = _intent_map.get(old_kind, old_kind.upper() if old_kind else "?")
    right_intent = {"note": "NOTE", "list": "LIST", "task": "TASK"}.get(target, target.upper())
    if old_kind == target:
        _lbl = {"note": "заметка", "list": "список", "task": "задача"}.get(target, target)
        await _safe_answer(message, f"Это уже {_lbl} — переносить некуда.")
        return

    moved = False
    if old_kind in ("note", "list") and target in ("note", "list"):
        moved = await set_kind(user_id, ref, target)
    elif old_kind in ("note", "list") and target == "task":
        from services.notes import get_by_seq, delete_by_seq as _del
        note = await get_by_seq(user_id, ref)
        src = note.text if note else text
        task = await create_task(user_id=user_id, text=src or text)
        if note:
            await _del(user_id, ref)
        if text:
            await save_correction(user_id, text, wrong_intent, right_intent)
        await _safe_answer(message, f"✏️ Перенёс в задачи (№{task.id}). Запомнил.")
        return
    elif old_kind == "task" and target in ("note", "list"):
        from services.task_manager import delete_task_by_id
        from services.notes import create_note
        new_note = await create_note(user_id, text, kind=target)
        await delete_task_by_id(user_id, ref)
        if text:
            await save_correction(user_id, text, wrong_intent, right_intent)
        _label = "заметку" if target == "note" else "список"
        await _safe_answer(message, f"✏️ Перенёс в {_label} №{new_note.seq_num}. Запомнил.")
        return

    if text:
        await save_correction(user_id, text, wrong_intent, right_intent)

    if moved:
        _label = "заметку" if target == "note" else "список"
        await _safe_answer(message, f"✏️ Перенёс в {_label} №{ref}. Запомнил.")
    else:
        await _safe_answer(message, "Запомнил поправку на будущее.")


@router.message(IntentFilter("AI_CHAT"))
async def handle_ai_chat(message: Message, intent_data: dict[str, Any]) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await _safe_answer(message, "⛔ Нет API-ключа для твоего аккаунта")
        return
    await _typing(message)
    text   = intent_data.get("text") or message.text
    mode   = get_mode(text)
    answer = await call_claude(user_id, text, mode=mode)
    await _safe_answer(message, answer)
