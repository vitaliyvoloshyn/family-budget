from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.methods import SendMediaGroup, TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import Message, TelegramObject

from app.bot.utils.auto_delete import schedule_message_deletion
from app.config import settings


class IncomingAutoDeleteMiddleware(BaseMiddleware):
    def __init__(self, delay: int = settings.bot_auto_delete_seconds) -> None:
        self.delay = delay

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        bot: Bot | None = data.get("bot")
        if (
            bot is not None
            and isinstance(event, Message)
            and event.chat.type == "private"
        ):
            schedule_message_deletion(
                bot=bot,
                chat_id=event.chat.id,
                message_id=event.message_id,
                delay=self.delay,
            )

        return await handler(event, data)


class OutgoingAutoDeleteMiddleware(BaseRequestMiddleware):
    def __init__(self, delay: int = settings.bot_auto_delete_seconds) -> None:
        self.delay = delay

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> TelegramType:
        result = await make_request(bot, method)

        # Ігноруємо редагування існуючих повідомлень (вони вже стоять у черзі на видалення)
        if getattr(method, "__api_method__", "").startswith("editMessage"):
            return result  # pyright: ignore[reportReturnType]

        if isinstance(result, Message) and result.chat.type == "private":
            schedule_message_deletion(
                bot=bot,
                chat_id=result.chat.id,
                message_id=result.message_id,
                delay=self.delay,
            )
        elif isinstance(method, SendMediaGroup) and isinstance(result, list):
            for msg in result:
                if isinstance(msg, Message) and msg.chat.type == "private":
                    schedule_message_deletion(
                        bot=bot,
                        chat_id=msg.chat.id,
                        message_id=msg.message_id,
                        delay=self.delay,
                    )

        return result  # pyright: ignore[reportReturnType]
