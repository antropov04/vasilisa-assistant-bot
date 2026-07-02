import logging
from datetime import date
from typing import Any

from aiogram import F, Router
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from services.finance import get_period_analytics, add_expense, get_daily_breakdown, get_daily_total
from services.intent_router import classify
from handlers.shopping import handle_expense_with_list_ctx
from handlers.shopping import handle_closing_response as _shopping_closing_resp

logger = logging.getLogger(__name__)
router = Router()


# ─── Кастомный фильтр по интенту ─────────────────────────────────────────────

class IntentFilter(Filter):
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


# ─── Хендлер: добавление расхода (intent = EXPENSE) ──────────────────────────

@router.message(IntentFilter("EXPENSE"))
async def handle_add_expense(message: Message, intent_data: dict[str, Any]) -> None:
    from services.intent_dispatch import dispatch
    user_id = message.from_user.id

    # М2: если в режиме закрытия — сумма это итог чека для списка (pre-dispatch)
    _close_body = await _shopping_closing_resp(
        message.text or "", user_id, hint_amount=intent_data.get("amount")
    )
    if _close_body is not None:
        await message.answer(_close_body)
        return

    result = await dispatch(intent_data, user_id, raw_text=message.text or "")
    await message.answer(result.text, parse_mode=result.parse_mode)
    logger.info(
        "Expense dispatch: user=%s amount=%s description=%s",
        user_id, intent_data.get("amount"), intent_data.get("description"),
    )


# ─── Хендлер: несколько трат за раз (intent = MULTI_EXPENSE) ─────────────────

@router.message(IntentFilter("MULTI_EXPENSE"))
async def handle_add_multi_expense(message: Message, intent_data: dict[str, Any]) -> None:
    from services.intent_dispatch import dispatch
    user_id = message.from_user.id
    result = await dispatch(intent_data, user_id, raw_text=message.text or "")
    await message.answer(result.text, parse_mode=result.parse_mode)
    logger.info(
        "MultiExpense dispatch: user=%s count=%s",
        user_id, len(intent_data.get("expenses") or []),
    )


# ─── Хендлер: расходы за сегодня ─────────────────────────────────────────────

@router.message(F.text == "💰 Расходы сегодня")
async def handle_expenses_today(message: Message) -> None:
    user_id = message.from_user.id
    today   = date.today()

    breakdown = await get_daily_breakdown(user_id, target_date=today)
    daily     = await get_daily_total(user_id, target_date=today)

    date_label = today.strftime("%d.%m")

    if not breakdown:
        await message.answer(f"💰 Расходов за {date_label} нет.")
        return

    lines = [f"💰 <b>Расходы за {date_label}:</b>"]
    for exp in breakdown:
        desc = f" — {exp.description}" if exp.description else ""
        lines.append(f"• {exp.amount:.0f} руб.{desc}")
    lines.append(f"\n<b>Итого: {daily['total']:.0f} руб.</b>")

    await message.answer("\n".join(lines), parse_mode="HTML")


async def _send_analytics(message: Message, user_id: int, days: int) -> None:
    a = await get_period_analytics(user_id, days=days)
    label = "сегодня" if days == 0 else ("неделю" if days == 7 else ("месяц" if days == 30 else f"{days} дней"))
    if a["total"] == 0:
        await message.answer(f"📊 За {label} трат нет.")
        return
    lines = [f"📊 За {label}: <b>{a['total']:.0f} руб.</b>"]
    if a["change_pct"] is not None:
        sign = "+" if a["change_pct"] >= 0 else ""
        lines.append(f"{sign}{a['change_pct']}% к прошлому периоду")
    if a["categories"]:
        lines.append("")
        top = a["categories"][0]
        lines.append(f"Главная статья — {top['category']}: {top['sum']:.0f} руб.")
        for c in a["categories"][1:5]:
            lines.append(f"• {c['category']}: {c['sum']:.0f} руб.")
    await message.answer("\n".join(lines))


@router.message(F.text == "📊 Аналитика")
async def handle_analytics_button(message: Message) -> None:
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Сегодня", callback_data="analytics_0"),
        InlineKeyboardButton(text="Неделя",  callback_data="analytics_7"),
        InlineKeyboardButton(text="Месяц",   callback_data="analytics_30"),
    ]])
    await message.answer("📊 За какой период?", reply_markup=kb)


@router.callback_query(F.data.startswith("analytics_"))
async def handle_analytics_callback(callback: CallbackQuery) -> None:
    days = int(callback.data.split("_")[1])
    await _send_analytics(callback.message, callback.from_user.id, days)
    await callback.answer()


@router.message(IntentFilter("ANALYTICS"))
async def handle_analytics_intent(message: Message, intent_data: dict) -> None:
    from services.intent_dispatch import dispatch
    if "period" not in intent_data and "days" in intent_data:
        await _send_analytics(message, message.from_user.id, intent_data["days"])
        return
    result = await dispatch(intent_data, message.from_user.id, raw_text=message.text or "")
    await message.answer(result.text, parse_mode=result.parse_mode)
