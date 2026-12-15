from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import select

from app.config import settings
from app.db.base import AsyncSessionLocal
from app.db.models import User, UserRole


class AuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or tg_user.id not in settings.allowed_telegram_ids:
            if isinstance(event, Message):
                await event.answer("⛔ Доступ заборонено. Це приватний бот сім'ї.")
            elif isinstance(event, CallbackQuery):
                await event.answer("⛔ Доступ заборонено.", show_alert=True)
            return None

        async with AsyncSessionLocal() as session:
            stmt = select(User).where(User.telegram_id == tg_user.id)
            result = await session.execute(stmt)
            db_user = result.scalar_one_or_none()

            if db_user is None:
                role = UserRole.ADMIN if tg_user.id == settings.admin_id else UserRole.MEMBER
                db_user = User(
                    telegram_id=tg_user.id,
                    name=tg_user.full_name or f"User {tg_user.id}",
                    role=role,
                )
                session.add(db_user)
                await session.commit()
                await session.refresh(db_user)

            data["session"] = session
            data["db_user"] = db_user
            return await handler(event, data)
