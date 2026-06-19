import base64
import io
import logging

from aiogram import Bot, F, Router
from aiogram.types import Message

from config import USER_CONFIG
from services.ai_engine import ocr_receipt
from services.finance import add_expense

logger = logging.getLogger(__name__)
router = Router()


@router.message(F.photo)
async def handle_receipt_photo(message: Message, bot: Bot) -> None:
    user_id = message.from_user.id
    if user_id not in USER_CONFIG:
        await message.answer("⛔ Нет API-ключа для твоего аккаунта")
        return

    await message.answer("🔍 Распознаю чек...")

    buf = io.BytesIO()
    await bot.download(message.photo[-1], destination=buf)
    image_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    data = await ocr_receipt(user_id, image_b64)

    # М4: закрытие списка чеком
    from services.notes import get_closing_list
    closing_seq = await get_closing_list(user_id)
    if closing_seq is not None:
        if not data or not data.get("items"):
            await message.answer("Не смог распознать чек, назови сумму или попробуй фото чётче.")
            return
        await message.answer(await _close_list_with_receipt(user_id, closing_seq, data))
        return

    # Обычный путь (без режима закрытия)
    if not data:
        await message.answer("❌ Не удалось распознать чек. Попробуй фото чётче.")
        return

    from services.intent_router import _guess_category
    shop = data.get("shop")
    items = data.get("items", [])
    if not items:
        await message.answer("Не смог распознать позиции чека.")
        return
    total = 0.0
    lines_out = [f"✅ Чек{(' — ' + shop) if shop else ''}:"]
    cat_sum = {}
    for it in items:
        cat = _guess_category(it["name"])
        await add_expense(user_id=user_id, amount=it["amount"], description=it["name"], category=cat)
        total += it["amount"]
        cat_sum[cat] = cat_sum.get(cat, 0) + it["amount"]
        lines_out.append(f"• {it['name']} — {it['amount']:.2f} 📂 {cat}")
    lines_out.append(f"\nИтого: {total:.2f} руб.")
    if len(cat_sum) > 1:
        lines_out.append("По категориям: " + "; ".join(f"{c}: {s:.0f}" for c, s in cat_sum.items()))
    logger.info("Receipt OCR: user=%s items=%d total=%.2f", user_id, len(items), total)
    await message.answer("\n".join(lines_out))


async def _close_list_with_receipt(user_id: int, closing_seq: int, data: dict) -> str:
    """Записывает позиции чека, архивирует список, очищает Redis."""
    from services.notes import get_by_seq, archive_list, clear_closing_list, clear_active_list
    from services.finance import get_daily_total
    from services.intent_router import _guess_category

    note = await get_by_seq(user_id, closing_seq)
    title = note.title if note else f"№{closing_seq}"
    shop = data.get("shop")
    items = data.get("items", [])

    total = 0.0
    cat_sum: dict[str, float] = {}
    lines_out = [
        f"🔒 Список №{closing_seq} «{title}» закрыт по чеку",
        f"🧾 {shop or 'Чек'}:",
    ]
    for it in items:
        cat = _guess_category(it["name"])
        await add_expense(user_id=user_id, amount=it["amount"], description=it["name"], category=cat)
        total += it["amount"]
        cat_sum[cat] = cat_sum.get(cat, 0) + it["amount"]
        lines_out.append(f"• {it['name']} — {it['amount']:.0f} руб 📂 {cat}")

    lines_out.append(f"Итого: {total:.0f} руб.")
    if len(cat_sum) > 1:
        lines_out.append("📊 По категориям: " + "; ".join(f"{c} {s:.0f}" for c, s in cat_sum.items()))

    await archive_list(user_id, closing_seq)
    await clear_closing_list(user_id)
    await clear_active_list(user_id)

    daily = await get_daily_total(user_id)
    lines_out.append(f"Сегодня потрачено: {daily['total']:.0f} руб.")

    logger.info("Receipt close list: user=%s seq=%d items=%d total=%.2f", user_id, closing_seq, len(items), total)
    return "\n".join(lines_out)
