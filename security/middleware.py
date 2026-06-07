import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update

from config import ALLOWED_USER_IDS

logger = logging.getLogger(__name__)


class AuthMiddleware(BaseMiddleware):
    """Пропускает только пользователей из ALLOWED_USER_IDS."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # Извлекаем user_id из Update
        user_id: int | None = None
        if isinstance(event, Update):
            if event.message:
                user_id = event.message.from_user.id if event.message.from_user else None
            elif event.callback_query:
                user_id = event.callback_query.from_user.id
            elif event.inline_query:
                user_id = event.inline_query.from_user.id

        if user_id is None:
            # Не можем определить пользователя — пропускаем без проверки
            return await handler(event, data)

        if user_id not in ALLOWED_USER_IDS:
            logger.warning("Unauthorized access attempt: user_id=%s", user_id)
            # Отвечаем только на сообщения и callback-и
            if isinstance(event, Update):
                if event.message:
                    await event.message.answer("⛔ Доступ запрещён")
                elif event.callback_query:
                    await event.callback_query.answer("⛔ Доступ запрещён", show_alert=True)
            return  # прерываем цепочку

        return await handler(event, data)
