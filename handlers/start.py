import logging
from datetime import datetime

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from sqlalchemy.dialects.postgresql import insert as pg_insert

from db.database import AsyncSessionLocal
from db.models import User

logger = logging.getLogger(__name__)
router = Router()

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="✅ Сделано"),       KeyboardButton(text="❌ Не сделано")],
        [KeyboardButton(text="💰 Расходы сегодня"), KeyboardButton(text="📋 Все задачи")],
        [KeyboardButton(text="🌐 Найти в сети"),   KeyboardButton(text="🔄 Перевести")],
        [KeyboardButton(text="🧠 Спросить ассистента"), KeyboardButton(text="📊 Аналитика")],
    ],
    resize_keyboard=True,
    is_persistent=True,
)


async def upsert_user(user_id: int, username: str | None) -> None:
    """Создаёт или обновляет запись пользователя через PostgreSQL-native UPSERT."""
    async with AsyncSessionLocal() as session:
        stmt = pg_insert(User).values(
            user_id=user_id,
            username=username,
            created_at=datetime.now(),
            last_seen=datetime.now(),
        ).on_conflict_do_update(
            index_elements=["user_id"],
            set_={"last_seen": datetime.now(), "username": username},
        )
        await session.execute(stmt)
        await session.commit()
    logger.info("User upserted: user_id=%s username=%s", user_id, username)


@router.message(CommandStart())
async def handle_start(message: Message) -> None:
    user = message.from_user
    await upsert_user(
        user_id=user.id,
        username=user.username,
    )
    await message.answer("...", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        "Привет! Я Василиса, твой личный ассистент. Чем могу помочь?",
        reply_markup=MAIN_KEYBOARD,
    )
