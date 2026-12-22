import asyncio
import logging
from collections.abc import MutableMapping
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from app.config import settings

logger = logging.getLogger(__name__)

_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def schedule_message_deletion(
    bot: Bot,
    chat_id: int | str,
    message_id: int,
    delay: int = settings.bot_auto_delete_seconds,
) -> None:
    if delay <= 0:
        return

    task = asyncio.create_task(
        _delete_message_after_delay(
            bot=bot,
            chat_id=chat_id,
            message_id=message_id,
            delay=delay,
        )
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def schedule_dict_cleanup(
    storage: MutableMapping[Any, Any],
    key: Any,
    delay: int = settings.bot_auto_delete_seconds,
) -> None:
    if delay <= 0:
        return

    task = asyncio.create_task(
        _remove_key_after_delay(
            storage=storage,
            key=key,
            delay=delay,
        )
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def _delete_message_after_delay(
    bot: Bot,
    chat_id: int | str,
    message_id: int,
    delay: int,
) -> None:
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except TelegramBadRequest, TelegramForbiddenError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "Не вдалося автовидалити повідомлення %s у чаті %s: %s",
            message_id,
            chat_id,
            exc,
        )


async def _remove_key_after_delay(
    storage: MutableMapping[Any, Any],
    key: Any,
    delay: int,
) -> None:
    await asyncio.sleep(delay)
    storage.pop(key, None)
