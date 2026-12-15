from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.models import Account


class DraftActionCallback(CallbackData, prefix="draft"):
    action: str  # save | change_acc | cancel
    draft_id: str


class SelectAccountCallback(CallbackData, prefix="sel_acc"):
    draft_id: str
    account_id: int


def get_draft_confirmation_keyboard(draft_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Зберегти все",
                    callback_data=DraftActionCallback(
                        action="save", draft_id=draft_id
                    ).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💳 Змінити рахунок",
                    callback_data=DraftActionCallback(
                        action="change_acc", draft_id=draft_id
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="❌ Скасувати",
                    callback_data=DraftActionCallback(
                        action="cancel", draft_id=draft_id
                    ).pack(),
                ),
            ],
        ]
    )


def get_account_selection_keyboard(
    draft_id: str,
    accounts: list[Account],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for acc in accounts:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{acc.name} ({acc.balance:.2f} {acc.currency})",
                    callback_data=SelectAccountCallback(
                        draft_id=draft_id, account_id=acc.id
                    ).pack(),
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=DraftActionCallback(
                    action="back", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
