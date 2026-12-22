from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import select

from app.db.base import AsyncSessionLocal
from app.db.models import User


class DatabaseAuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None:
            return None

        async with AsyncSessionLocal() as session:
            stmt = select(User).where(User.telegram_id == tg_user.id)
            db_user = (await session.execute(stmt)).scalar_one_or_none()

            if db_user is None:
                hint_text = (
                    "⛔ Ваш Telegram акаунт ще не прив'язаний до сімейного бюджету.\n\n"
                    f"Ваш Telegram ID: <code>{tg_user.id}</code>\n"
                    "Вкажіть цей ID під час реєстрації або в налаштуваннях профілю у веб-кабінеті."
                )
                if isinstance(event, Message):
                    await event.answer(hint_text, parse_mode="HTML")
                elif isinstance(event, CallbackQuery):
                    await event.answer(
                        "Акаунт не прив'язано до системи.", show_alert=True
                    )
                return None

            if db_user.is_bot_blocked:
                blocked_text = (
                    "🔒 Доступ до Telegram-бота заблоковано адміністратором сім'ї."
                )
                if isinstance(event, Message):
                    await event.answer(blocked_text)
                elif isinstance(event, CallbackQuery):
                    await event.answer(blocked_text, show_alert=True)
                return None

            data["session"] = session
            data["db_user"] = db_user
            return await handler(event, data)
