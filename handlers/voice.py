import base64
import io
import logging
from typing import Any

import httpx
from aiogram import Bot, F, Router
from aiogram.types import Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import USER_CONFIG
from scheduler.jobs import schedule_task_reminder
from services.ai_engine import call_claude, get_mode, translate_text
from services.intent_router import classify, classify_multiple, smart_classify
from services.task_manager import create_task, get_tasks
from services.notes import create_note, save_last_action, set_kind, get_last_action, get_list, add_item, get_list_with_counts, get_items, get_by_seq, toggle_item_by_text, delete_by_seq, update_title, delete_item_by_text
from services.web_search import search_and_verify
from services.memory import save_correction

logger = logging.getLogger(__name__)
router = Router()


# ─── Транскрипция через OpenRouter Whisper (base64 JSON) ─────────────────────

async def transcribe_voice(audio_bytes: bytes, api_key: str) -> str:
    """
    Отправляет аудио в OpenRouter Whisper-large-v3 через base64 JSON.
    Возвращает текст транскрипции. Бросает ValueError при ошибке API.
    """
    audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")

    _WHISPER_MODELS = [
        "openai/whisper-large-v3-turbo",
        "groq/whisper-large-v3",
    ]
    last_error: Exception = ValueError("No transcription models available")
    async with httpx.AsyncClient(timeout=30) as client:
        for model in _WHISPER_MODELS:
            response = await client.post(
                "https://openrouter.ai/api/v1/audio/transcriptions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "input_audio": {
                        "data": audio_b64,
                        "format": "ogg",
                    },
                    "language": "ru",
                },
            )
            if response.status_code == 200:
                return response.json().get("text", "")
            last_error = ValueError(f"Whisper error ({model}): {response.json()}")
            logger.warning("Whisper model %s failed: %s", model, response.status_code)
    raise last_error


async def synthesize_voice(text: str, api_key: str) -> bytes | None:
    """
    Озвучивает текст через OpenRouter TTS (GPT-4o Mini TTS).
    Возвращает mp3-байты или None при ошибке (тогда отвечаем текстом).
    """
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/audio/speech",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "google/gemini-3.1-flash-tts-preview",
                    "input": text,
                    "voice": "Despina",
                    "response_format": "mp3",
                },
            )
            if response.status_code == 200:
                return response.content
            logger.warning("TTS failed: %s %s", response.status_code, response.text[:200])
            return None
    except Exception as e:
        logger.warning("TTS exception: %s", e)
        return None


# ─── Маршрутизация по интенту ────────────────────────────────────────────────

async def _route_intent(
    message: Message,
    intent_data: dict[str, Any],
    transcript: str,
    user_id: int,
    bot: Bot,
    scheduler: AsyncIOScheduler | None,
) -> str:
    """
    Вызывает нужный сервис в зависимости от интента.
    Возвращает текст ответа (строку).
    """
    intent = intent_data.get("intent")

    if intent == "TASK":
        text      = intent_data.get("text") or transcript
        remind_at = intent_data.get("remind_at")
        task = await create_task(user_id=user_id, text=text, remind_at=remind_at)
        await save_last_action(user_id, "task", task.id, transcript)
        if scheduler and task.remind_at:
            schedule_task_reminder(scheduler, bot, task)  # sync, без await
        if task.remind_at:
            body = f"✅ Задача записана. Напомню в {task.remind_at.strftime('%d.%m в %H:%M')}"
        else:
            body = "✅ Задача записана"

    elif intent == "EXPENSE":
        from services.finance import add_expense, get_daily_total
        amount      = intent_data.get("amount", 0)
        description = intent_data.get("description")
        if not amount or amount <= 0:
            body = "⚠️ Не смог распознать сумму. Попробуй ещё раз."
        else:
            from services.intent_router import _guess_category
            expense = await add_expense(user_id=user_id, amount=amount, description=description, category=_guess_category(description))
            daily   = await get_daily_total(user_id)
            body = f"💰 Записал: {expense.amount:.0f} руб."
            if expense.description:
                body += f" — {expense.description}"
            if expense.category:
                body += f"\n📂 {expense.category}"
            body += f"\nСегодня потрачено: {daily['total']:.0f} руб."

    elif intent == "SEARCH":
        query = intent_data.get("query") or transcript
        body  = await search_and_verify(user_id=user_id, query=query)

    elif intent == "TRANSLATE":
        text = intent_data.get("text") or transcript
        body = await translate_text(user_id=user_id, text=text)

    elif intent == "REPORT":
        from handlers.tasks import _format_task_list
        tasks = await get_tasks(user_id)
        body  = _format_task_list(tasks)

    elif intent == "QUERY_NOTES":
        rows = await get_list_with_counts(user_id)
        if not rows:
            body = "📝 Заметок пока нет."
        else:
            _ls = []
            for r in rows:
                if r["kind"] == "list":
                    _prev = ", ".join(r["preview"])
                    if r["count"] > 3:
                        _prev += "…"
                    _prev = _prev or "пусто"
                    _ls.append(f"📋 {r['seq_num']}. {_prev} · {r['date']} ({r['count']})")
                else:
                    _ls.append(f"📝 {r['seq_num']}. {r['title']}")
            body = "Твои записи:\n" + "\n".join(_ls)

    elif intent == "NOTE":
        _title = intent_data.get("title") or (intent_data.get("text") or transcript)
        _body = intent_data.get("text") or transcript
        note = await create_note(user_id, _title, body=_body)
        await save_last_action(user_id, "note", note.seq_num, transcript)
        body = f"📝 Заметка {note.seq_num} сохранена: {note.title}"

    elif intent == "LIST":
        title = intent_data.get("title") or "список"
        items = intent_data.get("items") or []
        note = await create_note(user_id, title, kind="list")
        await save_last_action(user_id, "list", note.seq_num, transcript)
        for it in items:
            await add_item(user_id, note.seq_num, it)
        if items:
            body = f"📋 Список {note.seq_num} «{note.title}»:\n" + "\n".join(f"☐ {x}" for x in items)
        else:
            body = f"📋 Список {note.seq_num} «{note.title}» создан (пустой)"

    elif intent == "OPEN_LIST":
        seq = intent_data.get("seq_num")
        if seq is None:
            body = "Укажи номер записи, например: список 10"
        else:
            note = await get_by_seq(user_id, seq)
            if note is None:
                body = f"Запись {seq} не найдена."
            elif note.kind == "list":
                items = await get_items(user_id, seq)
                if not items:
                    body = f"📋 {note.title} (№{seq}) — пусто"
                else:
                    _ls = [f"{'☑' if it.checked else '☐'} {i+1}. {it.text}" for i, it in enumerate(items)]
                    body = f"📋 {note.title} (№{seq}):\n" + "\n".join(_ls)
            else:
                body = f"📝 Заметка {seq}: {note.title}\n{note.text}"

    elif intent == "CHECK_ITEM":
        seq = intent_data.get("seq_num")
        word = intent_data.get("item")
        if seq is None or not word:
            body = "Уточни: отметь <что> в списке <номер>"
        else:
            ok, txt = await toggle_item_by_text(user_id, seq, word)
            body = f"☑ Отмечено: {txt}" if ok else f"Не нашёл «{word}» в списке {seq}"

    elif intent == "DELETE_NOTE":
        seq = intent_data.get("seq_num")
        if seq is None:
            body = "Укажи номер: удали заметку <номер>"
        else:
            ok = await delete_by_seq(user_id, seq)
            body = f"🗑 Запись {seq} удалена." if ok else f"Запись {seq} не найдена."

    elif intent == "RENAME_NOTE":
        seq = intent_data.get("seq_num")
        new_title = intent_data.get("title")
        if seq is None or not new_title:
            body = "Уточни: переименуй заметку <номер> в <название>"
        else:
            ok = await update_title(user_id, seq, new_title)
            body = f"✏️ Заголовок {seq} изменён на «{new_title}»" if ok else f"Запись {seq} не найдена."

    elif intent == "DEL_ITEM":
        seq = intent_data.get("seq_num")
        word = intent_data.get("item")
        if seq is None or not word:
            body = "Уточни: удали <что> из списка <номер>"
        else:
            ok, txt = await delete_item_by_text(user_id, seq, word)
            body = f"🗑 Удалён пункт: {txt}" if ok else f"Не нашёл «{word}» в списке {seq}"

    elif intent == "SMART_QUERY":
        from handlers.ai_chat import _extract_query_params
        from services.notes import smart_search
        raw = intent_data.get("raw") or transcript or ""
        keywords, date_from, date_to = await _extract_query_params(user_id, raw)
        res = await smart_search(user_id, keywords, date_from, date_to)
        notes, tasks = res["notes"], res["tasks"]
        if not notes and not tasks:
            body = f"По запросу «{raw}» ничего не нашёл."
        else:
            _lines = []
            if notes:
                _lines.append("📝 Заметки/списки:")
                for n in notes:
                    _lines.append(f"• {n.seq_num}. {n.title}")
            if tasks:
                _lines.append("✅ Задачи:")
                for t in tasks:
                    _when = f" [{t.remind_at.strftime('%d.%m %H:%M')}]" if t.remind_at else ""
                    _lines.append(f"• {t.text}{_when}")
            body = "\n".join(_lines)
    elif intent == "CORRECTION":
        target = intent_data.get("target")
        la = await get_last_action(user_id)
        if not la:
            body = "Не помню последнюю запись — нечего поправлять."
        else:
            old_kind = la.get("kind")
            ref = la.get("ref")
            la_text = la.get("text") or ""
            _imap = {"note": "NOTE", "list": "LIST", "task": "TASK"}
            wrong_intent = _imap.get(old_kind, "?")
            right_intent = _imap.get(target, target.upper() if target else "?")
            moved = False
            if old_kind in ("note", "list") and target in ("note", "list"):
                moved = await set_kind(user_id, ref, target)
                if la_text:
                    await save_correction(user_id, la_text, wrong_intent, right_intent)
                _label = "заметку" if target == "note" else "список"
                body = f"✏️ Перенёс в {_label} №{ref}. Запомнил." if moved else "Не нашёл запись для переноса."
            elif old_kind in ("note", "list") and target == "task":
                n = await get_by_seq(user_id, ref)
                src = n.text if n else la_text
                task = await create_task(user_id=user_id, text=src or la_text)
                await delete_by_seq(user_id, ref)
                if la_text:
                    await save_correction(user_id, la_text, wrong_intent, right_intent)
                body = f"✏️ Перенёс в задачи (№{task.id}). Запомнил."
            elif old_kind == "task" and target in ("note", "list"):
                from services.task_manager import delete_task_by_id
                new_note = await create_note(user_id, la_text, kind=target)
                await delete_task_by_id(user_id, ref)
                if la_text:
                    await save_correction(user_id, la_text, wrong_intent, right_intent)
                _lbl = "заметку" if target == "note" else "список"
                body = f"✏️ Перенёс в {_lbl} №{new_note.seq_num}. Запомнил."
            else:
                if la_text:
                    await save_correction(user_id, la_text, wrong_intent, right_intent)
                body = "Поправку запомнил."

    elif intent == "DELETE_EXPENSE":
        from services.finance import find_expenses_today, delete_expense, get_daily_total
        amount = intent_data.get("amount", 0)
        if not amount or amount <= 0:
            body = "⚠️ Не смог распознать сумму."
        else:
            found = await find_expenses_today(user_id, amount)
            if not found:
                body = f"Не нашёл трату {amount:.0f} руб. за сегодня."
            elif len(found) > 1:
                lines = ", ".join(e.description or "(без описания)" for e in found)
                body = f"Нашёл {len(found)} траты по {amount:.0f} руб.: {lines}. Уточни описание."
            else:
                e = found[0]
                await delete_expense(user_id, e.id)
                daily = await get_daily_total(user_id)
                body = f"🗑 Удалил: {amount:.0f} руб."
                if e.description:
                    body += f" — {e.description}"
                body += f" Сегодня потрачено: {daily['total']:.0f} руб."

    elif intent == "EDIT_EXPENSE":
        from services.finance import find_expenses_today, update_expense, get_daily_total
        old_amount = intent_data.get("old_amount", 0)
        new_amount = intent_data.get("new_amount", 0)
        if not old_amount or not new_amount or new_amount <= 0:
            body = "⚠️ Не смог распознать суммы."
        else:
            found = await find_expenses_today(user_id, old_amount)
            if not found:
                body = f"Не нашёл трату {old_amount:.0f} руб. за сегодня."
            elif len(found) > 1:
                lines = ", ".join(e.description or "(без описания)" for e in found)
                body = f"Нашёл {len(found)} траты по {old_amount:.0f} руб.: {lines}. Уточни описание."
            else:
                e = found[0]
                await update_expense(user_id, e.id, new_amount)
                daily = await get_daily_total(user_id)
                body = f"✏️ Изменил: {old_amount:.0f} → {new_amount:.0f} руб."
                if e.description:
                    body += f" — {e.description}"
                body += f" Сегодня потрачено: {daily['total']:.0f} руб."

    else:  # AI_CHAT / fallback
        mode = get_mode(transcript)
        body = await call_claude(user_id=user_id, text=transcript, mode=mode)

    return body


# ─── Хендлер голосового сообщения ────────────────────────────────────────────

@router.message(F.voice)
async def handle_voice(
    message: Message,
    bot: Bot,
    scheduler: AsyncIOScheduler,
) -> None:
    user_id = message.from_user.id
    config  = USER_CONFIG.get(user_id)

    if not config:
        await message.answer("⛔ Нет API-ключа для твоего аккаунта")
        return

    # 1. Скачиваем аудио из Telegram → bytes
    file_buf = io.BytesIO()
    await bot.download(message.voice, destination=file_buf)
    audio_bytes = file_buf.getvalue()

    # 2. Транскрибируем через Whisper (base64 JSON)
    try:
        transcript = await transcribe_voice(audio_bytes, api_key=config["key"])
    except Exception as e:
        logger.error("Voice transcription failed: user=%s error=%s", user_id, e)
        await message.answer("🎤 Не удалось распознать голос, попробуй ещё раз")
        return

    if not transcript or not transcript.strip():
        await message.answer("🎤 Не удалось распознать голос, попробуй ещё раз")
        return

    transcript = transcript.strip()
    logger.info("Voice transcribed: user=%s len=%d text=%r",
                user_id, len(transcript), transcript[:80])

    try:
        await bot.send_chat_action(chat_id=message.chat.id, action="typing")
    except Exception:
        pass

    # 3. Классифицируем текст и вызываем нужный сервис
    intents = classify_multiple(transcript)

    prefix = f"<i>Распознал: {transcript}</i>\n\n"
    try:
        if len(intents) > 1 and all(item["intent"] == "TASK" for item in intents):
            lines = []
            for item in intents:
                task = await create_task(user_id=user_id, text=item["text"], remind_at=item["remind_at"])
                if scheduler and task.remind_at:
                    schedule_task_reminder(scheduler, bot, task)
                    time_str = task.remind_at.strftime('%H:%M')
                    lines.append(f"• напомню в {time_str}")
                else:
                    lines.append(f"• {task.text}")
            body = f"✅ Записал {len(intents)} задачи:\n" + "\n".join(lines)
        else:
            _fast = classify(transcript)
            if _fast["intent"] in ("QUERY_NOTES", "REPORT", "CANCEL_TASK", "CHECK_ITEM", "DELETE_NOTE", "CORRECTION", "MARK_DONE", "SMART_QUERY", "DELETE_EXPENSE", "EDIT_EXPENSE"):
                intent_data = _fast
            else:
                intent_data = await smart_classify(transcript, user_id)
            logger.info("Voice intent: user=%s intent=%s", user_id, intent_data["intent"])
            body = await _route_intent(message, intent_data, transcript, user_id, bot, scheduler)
    except Exception as e:
        logger.error(
            "Voice route failed: user=%s intent=%s error=%s",
            user_id, intent_data.get("intent"), e,
            exc_info=True,
        )
        body = "⚠️ Не удалось обработать запрос, попробуй ещё раз."

    await message.answer(prefix + body, parse_mode="HTML")
