from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.models import Account, Category, CategoryType


class DraftActionCallback(CallbackData, prefix="draft"):
    action: str  # save | change_acc | details | back | cancel
    draft_id: str


class SelectAccountCallback(CallbackData, prefix="sel_acc"):
    draft_id: str
    account_id: int


class DraftItemEditCallback(CallbackData, prefix="draft_item"):
    draft_id: str
    item_index: int


class DraftItemCategoryCallback(CallbackData, prefix="draft_cat"):
    draft_id: str
    item_index: int
    category_id: int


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
                    text="💳 Рахунок",
                    callback_data=DraftActionCallback(
                        action="change_acc", draft_id=draft_id
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="📋 Деталі / Категорії",
                    callback_data=DraftActionCallback(
                        action="details", draft_id=draft_id
                    ).pack(),
                ),
            ],
            [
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
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{acc.name} ({acc.balance:.2f} {acc.currency})",
                callback_data=SelectAccountCallback(
                    draft_id=draft_id, account_id=acc.id
                ).pack(),
            )
        ]
        for acc in accounts
    ]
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


def get_draft_items_keyboard(
    draft_id: str,
    items_labels: list[tuple[int, str]],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"✏️ {label[:45]}",
                callback_data=DraftItemEditCallback(
                    draft_id=draft_id, item_index=idx
                ).pack(),
            )
        ]
        for idx, label in items_labels
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад до запису",
                callback_data=DraftActionCallback(
                    action="back", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_draft_category_keyboard(
    draft_id: str,
    item_index: int,
    categories: list[Category],
    category_type: CategoryType,
) -> InlineKeyboardMarkup:
    filtered_cats = [
        c for c in categories if c.type == category_type and c.parent_id is None
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{cat.icon} {cat.name}",
                callback_data=DraftItemCategoryCallback(
                    draft_id=draft_id, item_index=item_index, category_id=cat.id
                ).pack(),
            )
        ]
        for cat in filtered_cats
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад до позицій",
                callback_data=DraftActionCallback(
                    action="details", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


class ReceiptActionCallback(CallbackData, prefix="rcpt"):
    action: str  # save | account | details | back | cancel
    draft_id: str


class ReceiptAccountCallback(CallbackData, prefix="rcpt_acc"):
    draft_id: str
    account_id: int


class ReceiptItemEditCallback(CallbackData, prefix="rcpt_item"):
    draft_id: str
    item_index: int


class ReceiptItemCategoryCallback(CallbackData, prefix="rcpt_cat"):
    draft_id: str
    item_index: int
    category_id: int


def get_receipt_preview_keyboard(draft_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Підтвердити",
                    callback_data=ReceiptActionCallback(
                        action="save", draft_id=draft_id
                    ).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💳 Рахунок",
                    callback_data=ReceiptActionCallback(
                        action="account", draft_id=draft_id
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="📋 Деталі по товарах",
                    callback_data=ReceiptActionCallback(
                        action="details", draft_id=draft_id
                    ).pack(),
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Видалити",
                    callback_data=ReceiptActionCallback(
                        action="cancel", draft_id=draft_id
                    ).pack(),
                ),
            ],
        ]
    )


def get_receipt_account_keyboard(
    draft_id: str,
    accounts: list[Account],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{acc.name} ({acc.balance:.2f} {acc.currency})",
                callback_data=ReceiptAccountCallback(
                    draft_id=draft_id, account_id=acc.id
                ).pack(),
            )
        ]
        for acc in accounts
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад до чека",
                callback_data=ReceiptActionCallback(
                    action="back", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_receipt_items_keyboard(
    draft_id: str,
    items_labels: list[tuple[int, str]],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"✏️ {label[:45]}",
                callback_data=ReceiptItemEditCallback(
                    draft_id=draft_id, item_index=idx
                ).pack(),
            )
        ]
        for idx, label in items_labels
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад до чека",
                callback_data=ReceiptActionCallback(
                    action="back", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_receipt_category_keyboard(
    draft_id: str,
    item_index: int,
    categories: list[Category],
) -> InlineKeyboardMarkup:
    expense_cats = [
        c for c in categories if c.type == CategoryType.EXPENSE and c.parent_id is None
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{cat.icon} {cat.name}",
                callback_data=ReceiptItemCategoryCallback(
                    draft_id=draft_id, item_index=item_index, category_id=cat.id
                ).pack(),
            )
        ]
        for cat in expense_cats
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад до товарів",
                callback_data=ReceiptActionCallback(
                    action="details", draft_id=draft_id
                ).pack(),
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
