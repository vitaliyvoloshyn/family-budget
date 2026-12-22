from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

BTN_SCAN_QR = "📷 Сканувати чек"
BTN_QUICK_EXPENSE = "➕ Швидка витрата"


def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=BTN_SCAN_QR),
                KeyboardButton(text=BTN_QUICK_EXPENSE),
            ]
        ],
        resize_keyboard=True,
        is_persistent=True,
    )
