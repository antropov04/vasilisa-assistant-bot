import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from sqlalchemy import select

from config import ALLOWED_USER_IDS, TIMEZONE
from db.database import AsyncSessionLocal
from db.models import Task
from services.finance import get_daily_breakdown, get_daily_total
from services.task_manager import get_summary, mark_done
from storage.s3_reports import save_daily_snapshot

logger = logging.getLogger(__name__)

CHISINAU = ZoneInfo("Europe/Chisinau")


# ─── 1. Отправка напоминания ──────────────────────────────────────────────────

async def send_reminder(
    bot, user_id: int, task_id: int, task_text: str, remind_time: datetime
) -> None:
    """Отправляет напоминание и помечает задачу как просроченную если не выполнена."""
    try:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Выполнено", callback_data=f"mark_done_{task_id}")
        ]])
        await bot.send_message(
            user_id,
            f"⏰ Напоминание: {task_text}\nЗапланировано на {remind_time.strftime('%H:%M')}",
            reply_markup=kb,
        )
        logger.info("Reminder sent: user=%s task_id=%s", user_id, task_id)
    except Exception as e:
        logger.error("Failed to send reminder: user=%s task_id=%s error=%s", user_id, task_id, e)


# ─── 2. Планирование напоминания для задачи ───────────────────────────────────

def schedule_task_reminder(scheduler: AsyncIOScheduler, bot, task: Task) -> None:
    """
    Добавляет одноразовый job в APScheduler если у задачи есть remind_at в будущем.
    job_id = "reminder_{task.id}"

    Delta вычисляется в момент вызова в timezone Europe/Chisinau:
      now   = datetime.now(tz=CHISINAU)
      delta = remind_at_aware - now

    Naive remind_at из БД → дополняем CHISINAU tzinfo через .replace(tzinfo=CHISINAU).

    Логика упреждения (delta > 0):
      delta > 15 мин  → run_at = remind_at − 15 мин
      5 < delta ≤ 15  → run_at = remind_at − 5 мин
      0 < delta ≤ 5   → run_at = now + 30 сек
    """
    if not task.remind_at:
        return

    # Вычисляем delta в момент вызова
    now = datetime.now(tz=CHISINAU)

    # remind_at из БД — naive (TIMESTAMP WITHOUT TIME ZONE хранит Chisinau-локаль)
    # Делаем aware через replace, не через astimezone
    if task.remind_at.tzinfo is None:
        remind_at = task.remind_at.replace(tzinfo=CHISINAU)
    else:
        remind_at = task.remind_at

    delta = remind_at - now

    if delta.total_seconds() <= 0:
        logger.debug(
            "Skipping past reminder: task_id=%s remind_at=%s", task.id, remind_at
        )
        return

    job_id = f"reminder_{task.id}"

    # Избегаем дублей
    if scheduler.get_job(job_id):
        logger.debug("Job already scheduled: %s", job_id)
        return

    delta_minutes = delta.total_seconds() / 60

    if delta_minutes > 15:
        run_at = remind_at - timedelta(minutes=15)
    elif delta_minutes > 5:
        run_at = remind_at - timedelta(minutes=5)
    else:
        run_at = now + timedelta(seconds=30)

    scheduler.add_job(
        send_reminder,
        trigger=DateTrigger(run_date=run_at),
        id=job_id,
        args=[bot, task.user_id, task.id, task.text, remind_at],
        misfire_grace_time=300,
        replace_existing=True,
    )
    logger.info(
        "Reminder scheduled: task_id=%s remind_at=%s run_at=%s",
        task.id, remind_at, run_at,
    )


# ─── 3. Ежедневный отчёт ─────────────────────────────────────────────────────

async def daily_report(bot) -> None:
    """Собирает сводку и отправляет каждому пользователю из ALLOWED_USER_IDS."""
    for user_id in ALLOWED_USER_IDS:
        try:
            summary   = await get_summary(user_id)
            breakdown = await get_daily_breakdown(user_id)
            daily     = await get_daily_total(user_id)

            lines = [
                "📊 <b>Ежедневный отчёт:</b>",
                "",
                f"Задачи: ✅ выполнено {summary['done']}  "
                f"🟡 новых {summary['new']}  "
                f"❌ просрочено {summary['overdue']}",
            ]

            if breakdown:
                lines.append("")
                lines.append(f"💰 <b>Расходы за день:</b>")
                for exp in breakdown:
                    desc = exp.description or "без описания"
                    lines.append(f"• {desc} — {exp.amount:.0f} руб.")
                lines.append(f"Итого: {daily['total']:.0f} руб.")
            else:
                lines.append("")
                lines.append("💰 Расходов за день нет.")

            await bot.send_message(user_id, "\n".join(lines), parse_mode="HTML")
            logger.info("Daily report sent: user=%s", user_id)
            await save_daily_snapshot(user_id)

        except Exception as e:
            logger.error("Daily report error: user=%s error=%s", user_id, e)



async def monthly_report(bot) -> None:
    """1-го числа: итог закрытого месяца обоим юзерам + снапшот в S3."""
    from services.finance import get_month_analytics, _today_chisinau
    from storage.s3_reports import save_monthly_snapshot
    today = _today_chisinau()
    if today.month == 1:
        year, month = today.year - 1, 12
    else:
        year, month = today.year, today.month - 1
    mnames = ["", "январь", "февраль", "март", "апрель", "май", "июнь",
              "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
    for user_id in ALLOWED_USER_IDS:
        try:
            a = await get_month_analytics(user_id, year, month)
            lines = [f"📊 <b>Итоги за {mnames[month]} {year}</b>", ""]
            lines.append(f"Всего потрачено: <b>{a['total']:.2f}</b>")
            if a["change_pct"] is not None:
                sign = "+" if a["change_pct"] >= 0 else ""
                lines.append(f"К прошлому месяцу: {sign}{a['change_pct']}%")
            if a["categories"]:
                lines.append("")
                lines.append("<b>По категориям:</b>")
                for c in a["categories"]:
                    lines.append(f"• {c['category']}: {c['sum']:.2f}")
            await bot.send_message(user_id, "\n".join(lines), parse_mode="HTML")
            await save_monthly_snapshot(user_id, year, month)
            logger.info("Monthly report sent: user=%s %d-%02d", user_id, year, month)
        except Exception as e:
            logger.error("monthly_report failed: user=%s %s", user_id, e, exc_info=True)


# ─── 4. Инициализация планировщика ───────────────────────────────────────────

async def setup_scheduler(bot) -> AsyncIOScheduler:
    """
    Создаёт и запускает AsyncIOScheduler:
    - CronTrigger daily_report каждый день в 23:00 (Europe/Chisinau)
    - Загружает из БД все "new" задачи с remind_at в будущем и планирует их
    """
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)

    # Ежедневный отчёт в 23:00
    scheduler.add_job(
        daily_report,
        trigger=CronTrigger(hour=23, minute=0, timezone=TIMEZONE),
        id="daily_report",
        args=[bot],
        replace_existing=True,
        misfire_grace_time=300,
    )
    logger.info("Daily report job scheduled at 23:00 %s", TIMEZONE)

    # Месячный отчёт 1-го числа в 00:30
    scheduler.add_job(
        monthly_report,
        trigger=CronTrigger(day=1, hour=0, minute=30, timezone=TIMEZONE),
        id="monthly_report",
        args=[bot],
        replace_existing=True,
        misfire_grace_time=3600,
    )
    logger.info("Monthly report job scheduled at 1st 00:30 %s", TIMEZONE)

    # Загружаем активные задачи с remind_at в будущем.
    # БД хранит naive CHISINAU-локаль → сравниваем с naive now
    now_naive = datetime.now(tz=CHISINAU).replace(tzinfo=None)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Task).where(
                Task.status == "new",
                Task.remind_at.isnot(None),
                Task.remind_at > now_naive,
            )
        )
        pending_tasks = result.scalars().all()

    for task in pending_tasks:
        schedule_task_reminder(scheduler, bot, task)

    logger.info("Loaded %d pending reminders from DB", len(pending_tasks))

    scheduler.start()
    logger.info("Scheduler started")
    return scheduler
