from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.db.models import User

router = Router(name="commands")


@router.message(CommandStart())
async def cmd_start(message: Message, db_user: User) -> None:
    await message.answer(
        f"Вітаю, <b>{db_user.name}</b>! 👋\n\n"
        "Сервіс сімейного бюджету готовий до роботи.\n"
        "Просто напишіть витрату або дохід у чат (наприклад: <i>«Кава 85, Сільпо 640»</i>) "
        "або надішліть голосове повідомлення.",
        parse_mode="HTML",
    )
