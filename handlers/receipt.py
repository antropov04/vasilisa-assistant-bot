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
