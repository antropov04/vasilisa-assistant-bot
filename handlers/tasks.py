import logging
from typing import Any

from aiogram import F, Router
from aiogram.filters import Filter
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from services.intent_router import classify
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from scheduler.jobs import schedule_task_reminder
from services.task_manager import create_task, delete_all_tasks, get_tasks, mark_done

logger = logging.getLogger(__name__)
router = Router()


# ─── Кастомный фильтр по интенту ─────────────────────────────────────────────

class IntentFilter(Filter):
    """
    Классифицирует текст сообщения через intent_router.
    Если интент совпадает — возвращает {"intent_data": <dict>},
    который автоматически инжектируется в kwargs хендлера.
    """

    def __init__(self, intent: str) -> None:
        self.intent = intent

    async def __call__(self, message: Message) -> bool | dict[str, Any]:
        if not message.text:
            return False
        if message.text.strip()[:1] in "📋🔄🌐💰🧠✅❌📊⚙️📝":
            return False
        from handlers.ai_chat import _get_intent
        data = await _get_intent(message)
        if data["intent"] == self.intent:
            return {"intent_data": data}
        return False


# ─── Форматирование списка задач ──────────────────────────────────────────────

def _fmt_task(task) -> str:
    line = f"• {task.text}"
    if task.remind_at:
        line += f" [{task.remind_at.strftime('%d.%m в %H:%M')}]"
    return line


def _format_task_list(tasks) -> str:
    if not tasks:
        return "📋 Задач пока нет."

    new     = [t for t in tasks if t.status == "new"]
    done    = [t for t in tasks if t.status == "done"]
    overdue = [t for t in tasks if t.status == "overdue"]

    lines = ["📋 <b>Твои задачи:</b>"]

    if new:
        lines.append("")
        lines.append(f"🟡 <b>Новые ({len(new)}):</b>")
        lines.extend(_fmt_task(t) for t in new)

    if done:
        lines.append("")
        lines.append(f"✅ <b>Выполнено ({len(done)}):</b>")
        lines.extend(_fmt_task(t) for t in done)

    if overdue:
        lines.append("")
        lines.append(f"❌ <b>Просрочено ({len(overdue)}):</b>")
        lines.extend(_fmt_task(t) for t in overdue)

    return "\n".join(lines)


# ─── Хендлер: отмена/удаление задач (intent = CANCEL_TASK) ─────────────────

@router.message(IntentFilter("CANCEL_TASK"))
async def handle_cancel_task(message: Message, intent_data: dict[str, Any], scheduler: AsyncIOScheduler) -> None:
    user_id = message.from_user.id
    if intent_data.get("all"):
        deleted_ids = await delete_all_tasks(user_id)
        for _tid in deleted_ids:
            try:
                scheduler.remove_job(f"reminder_{_tid}")
            except Exception:
                pass
        if deleted_ids:
            await message.answer(f"✅ Все активные задачи удалены ({len(deleted_ids)} шт.)")
        else:
            await message.answer("📋 Активных задач нет.")
    else:
        # Для одиночной отмены показываем список задач для выбора
        await _show_new_tasks_keyboard(message)


# ─── Хендлер: создание задачи (intent = MULTI_TASK, от smart_classify) ────────

@router.message(IntentFilter("MULTI_TASK"))
async def handle_smart_multiple_tasks(
    message: Message,
    intent_data: dict[str, Any],
    scheduler: AsyncIOScheduler,
) -> None:
    user_id = message.from_user.id
    tasks_list = intent_data.get("tasks", [])
    lines = []
    for item in tasks_list:
        task = await create_task(user_id=user_id, text=item["text"], remind_at=item["remind_at"])
        logger.info("Smart multi-task created: user=%s task_id=%s", user_id, task.id)
        if task.remind_at:
            schedule_task_reminder(scheduler, message.bot, task)
            lines.append(f"• {task.text} — {task.remind_at.strftime('%d.%m в %H:%M')}")
        else:
            lines.append(f"• {task.text}")
    summary = "\n".join(lines)
    await message.answer(f"✅ Записал {len(tasks_list)} задачи:\n{summary}")


# ─── Хендлер: создание задачи (intent = TASK) ────────────────────────────────

@router.message(IntentFilter("TASK"))
async def handle_create_task(message: Message, intent_data: dict[str, Any], scheduler: AsyncIOScheduler) -> None:
    user_id   = message.from_user.id
    text      = intent_data.get("text") or message.text
    remind_at = intent_data.get("remind_at")

    if text and len(text) > 350:
        await message.answer(
            "⚠️ Текст слишком длинный для задачи ("
            + str(len(text)) + " символов). Похоже на заметку или статью, "
            "а не на напоминание. Сформулируй задачу короче."
        )
        return

    task = await create_task(user_id=user_id, text=text, remind_at=remind_at)
    logger.info("Task created: user=%s task_id=%s", user_id, task.id)
    from services.notes import save_last_action
    await save_last_action(user_id, "task", task.id, (message.text or task.text))

    if task.remind_at:
        schedule_task_reminder(scheduler, message.bot, task)
        time_str = task.remind_at.strftime("%d.%m в %H:%M")
        await message.answer(f"✅ Задача записана. Напомню в {time_str}")
    else:
        await message.answer("✅ Задача записана")


# ─── Хендлер: список всех задач ──────────────────────────────────────────────

@router.message(F.text == "📋 Все задачи")
async def handle_all_tasks(message: Message) -> None:
    tasks = await get_tasks(message.from_user.id)
    await message.answer(_format_task_list(tasks), parse_mode="HTML")


@router.message(IntentFilter("REPORT"))
async def handle_report_intent(message: Message, intent_data: dict[str, Any]) -> None:
    tasks = await get_tasks(message.from_user.id)
    await message.answer(_format_task_list(tasks), parse_mode="HTML")


@router.message(IntentFilter("MARK_DONE"))
async def handle_mark_done_text(message: Message, intent_data: dict[str, Any]) -> None:
    from services.task_manager import mark_done_by_text
    phrase = intent_data.get("text") or ""
    if not phrase:
        await message.answer("Уточни, какую задачу отметить выполненной.")
        return
    ok, txt = await mark_done_by_text(message.from_user.id, phrase)
    await message.answer(f"✅ Отметил выполненной: {txt}" if ok else f"Не нашёл задачу «{phrase}» среди новых.")



# ─── Хендлер: меню "Сделано / Не сделано" ────────────────────────────────────

async def _show_new_tasks_keyboard(message: Message) -> None:
    """Выводит inline-кнопки для всех 'new' задач."""
    new_tasks = await get_tasks(message.from_user.id, status="new")

    if not new_tasks:
        await message.answer("🟡 Нет активных задач.")
        return

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text=t.text[:60] + ("…" if len(t.text) > 60 else ""),
                callback_data=f"mark_done_{t.id}",
            )]
            for t in new_tasks
        ]
    )
    await message.answer(
        "Выбери задачу, которую хочешь отметить выполненной:",
        reply_markup=keyboard,
    )


@router.message(F.text == "✅ Сделано")
async def handle_done_button(message: Message) -> None:
    await _show_new_tasks_keyboard(message)


@router.message(F.text == "❌ Не сделано")
async def handle_not_done_button(message: Message) -> None:
    await _show_new_tasks_keyboard(message)


# ─── Callback: mark_done_{task_id} ───────────────────────────────────────────

@router.callback_query(F.data.startswith("mark_done_"))
async def handle_mark_done_callback(callback: CallbackQuery, scheduler: AsyncIOScheduler) -> None:
    try:
        task_id = int(callback.data.split("_")[2])
    except (IndexError, ValueError):
        await callback.answer("Неверный ID задачи", show_alert=True)
        return

    task = await mark_done(user_id=callback.from_user.id, task_id=task_id)

    if task is None:
        await callback.answer("⚠️ Задача не найдена", show_alert=True)
        return

    try:
        scheduler.remove_job(f"reminder_{task_id}")
    except Exception:
        pass
    logger.info("Task marked done: user=%s task_id=%s", callback.from_user.id, task_id)
    await callback.message.edit_text(f"✅ Выполнено: {task.text}")
    await callback.answer()
