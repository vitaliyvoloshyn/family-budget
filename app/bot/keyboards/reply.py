from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo

from app.config import settings

BTN_SCAN_QR = "📷 Сканувати чек"
BTN_QUICK_EXPENSE = "➕ Швидка витрата"
BTN_OPEN_APP = "📊 Відкрити Бюджет"
BTN_BALANCES = "💰 Баланси"
BTN_MONTHLY_REPORT = "📈 Звіт за місяць"
BTN_DEBTS = "🤝 Борги"


def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    keyboard = [
        [
            KeyboardButton(text=BTN_SCAN_QR),
            KeyboardButton(text=BTN_QUICK_EXPENSE),
        ],
        [
            KeyboardButton(
                text=BTN_OPEN_APP,
                web_app=WebAppInfo(url=settings.webapp_url),
            ),
        ],
        [
            KeyboardButton(text=BTN_BALANCES),
            KeyboardButton(text=BTN_MONTHLY_REPORT),
            KeyboardButton(text=BTN_DEBTS),
        ],
    ]
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        input_field_placeholder="Напишіть або надиктуйте витрату...",
    )
