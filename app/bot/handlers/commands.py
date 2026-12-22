from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.bot.keyboards.reply import (
    BTN_QUICK_EXPENSE,
    BTN_SCAN_QR,
    get_main_reply_keyboard,
)
from app.db.models import User

router = Router(name="commands")


@router.message(CommandStart())
async def cmd_start(message: Message, db_user: User) -> None:
    await message.answer(
        f"Вітаю, <b>{db_user.name}</b>! 👋\n\n"
        "Сервіс сімейного бюджету готовий до роботи.\n"
        "Просто напишіть витрату або дохід у чат (наприклад: <i>«Кава 85, Сільпо 640»</i>) "
        "або надішліть голосове повідомлення.",
        reply_markup=get_main_reply_keyboard(),
        parse_mode="HTML",
    )


@router.message(F.text == BTN_QUICK_EXPENSE)
async def handle_quick_expense_hint(message: Message) -> None:
    await message.answer(
        "✍️ <b>Швидкий ввід операцій</b>\n\n"
        "Напишіть одним повідомленням або надиктуйте голосом:\n"
        "• <code>Таксі 210</code>\n"
        "• <code>АТБ 540, аптека 320, кава 90</code>\n"
        "• <code>Зарплата 35000</code>",
        parse_mode="HTML",
    )


@router.message(F.text == BTN_SCAN_QR)
async def handle_scan_qr_hint(message: Message) -> None:
    await message.answer(
        "📷 <b>Сканування чеків</b>\n\n"
        "Просто надішліть у цей чат <b>фото</b>, <b>скріншот</b> або <b>PDF-файл</b> чека чи квитанції — "
        "бот автоматично розпізнає всі позиції та розподілить їх за категоріями.",
        parse_mode="HTML",
    )
