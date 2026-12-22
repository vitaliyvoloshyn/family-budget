import io
import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.inline import (
    ReceiptAccountCallback,
    ReceiptActionCallback,
    ReceiptItemCategoryCallback,
    ReceiptItemEditCallback,
    get_receipt_account_keyboard,
    get_receipt_category_keyboard,
    get_receipt_items_keyboard,
    get_receipt_preview_keyboard,
)
from app.bot.utils.auto_delete import schedule_dict_cleanup
from app.db.models import (
    Account,
    AccountType,
    Category,
    Transaction,
    TransactionSource,
    TransactionType,
    User,
)
from app.services.account_service import AccountService
from app.services.budget_service import BudgetService
from app.services.gemini_service import GeminiService
from app.services.transaction_service import (
    BotDailyLimitExceededError,
    TransactionCreateInput,
    TransactionItemInput,
    TransactionService,
)

router = Router(name="receipts")
gemini_service = GeminiService()


@dataclass(slots=True)
class ReceiptItemDraft:
    name: str
    quantity: Decimal
    price: Decimal
    category_id: int


@dataclass(slots=True)
class ReceiptDraft:
    user_id: int
    account_id: int
    receipt_url: str
    merchant: str
    total_amount: Decimal
    items: list[ReceiptItemDraft]


RECEIPT_DRAFTS: dict[str, ReceiptDraft] = {}


@router.message(F.photo)
async def handle_receipt_photo(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    db_user: User,
) -> None:
    if not message.photo:
        return

    tx_service = TransactionService(session)
    try:
        await tx_service.ensure_bot_daily_limit(db_user.id, incoming_count=1)
    except BotDailyLimitExceededError as exc:
        await message.answer(f"⛔ {exc}")
        return

    wait_msg = await message.answer("🤖 Розпізнаю чек на фото...")
    buffer = io.BytesIO()
    await bot.download(message.photo[-1], destination=buffer)

    await _process_receipt_media(
        status_msg=wait_msg,
        session=session,
        db_user=db_user,
        file_bytes=buffer.getvalue(),
        mime_type="image/jpeg",
    )


@router.message(F.document)
async def handle_receipt_document(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    db_user: User,
) -> None:
    doc = message.document
    if doc is None:
        return

    mime = (doc.mime_type or "").lower()
    file_name = (doc.file_name or "").lower()
    is_pdf = mime == "application/pdf" or file_name.endswith(".pdf")
    is_image = mime.startswith("image/")

    if not is_pdf and not is_image:
        return

    tx_service = TransactionService(session)
    try:
        await tx_service.ensure_bot_daily_limit(db_user.id, incoming_count=1)
    except BotDailyLimitExceededError as exc:
        await message.answer(f"⛔ {exc}")
        return

    resolved_mime = "application/pdf" if is_pdf else (mime or "image/jpeg")
    wait_msg = await message.answer("🤖 Розпізнаю чек у документі...")
    buffer = io.BytesIO()
    await bot.download(doc, destination=buffer)

    await _process_receipt_media(
        status_msg=wait_msg,
        session=session,
        db_user=db_user,
        file_bytes=buffer.getvalue(),
        mime_type=resolved_mime,
    )


async def _process_receipt_media(
    status_msg: Message,
    session: AsyncSession,
    db_user: User,
    file_bytes: bytes,
    mime_type: str,
) -> None:
    categories_res = await session.execute(select(Category))
    categories = list(categories_res.scalars().all())

    try:
        vision_result = await gemini_service.parse_receipt_media(
            file_bytes=file_bytes,
            mime_type=mime_type,
            categories=categories,
        )
    except Exception as exc:  # noqa: BLE001
        await status_msg.edit_text(f"⚠️ Помилка розпізнавання чека: {exc}")
        return

    if not vision_result.is_receipt or not vision_result.items:
        await status_msg.edit_text(
            "⚠️ Не вдалося розпізнати чек. Переконайтеся, що на фото чітко видно назву магазину, товари та суми."
        )
        return

    receipt_key = f"vision:{vision_result.fiscal_id}"
    dup_stmt = select(Transaction.id).where(Transaction.receipt_url == receipt_key)
    dup_res = await session.execute(dup_stmt)
    if dup_res.scalar_one_or_none() is not None:
        await status_msg.edit_text("⛔ Цей чек уже був доданий раніше.")
        return

    acc_service = AccountService(session)
    accounts = await acc_service.get_visible_accounts(
        user_id=db_user.id,
        account_types=[AccountType.CARD, AccountType.CASH],
    )
    if not accounts:
        await status_msg.edit_text(
            "⚠️ Спочатку створіть хоча б один рахунок (картку або готівку) у веб-кабінеті."
        )
        return

    default_account = next((a for a in accounts if a.currency == "UAH"), accounts[0])
    draft_items = [
        ReceiptItemDraft(
            name=item.clean_name,
            quantity=Decimal(str(item.quantity)),
            price=Decimal(str(item.price)).quantize(Decimal("0.01")),
            category_id=item.category_id,
        )
        for item in vision_result.items
    ]

    items_sum = sum((i.price for i in draft_items), Decimal("0.00"))
    parsed_total = Decimal(str(vision_result.total_amount)).quantize(Decimal("0.01"))
    total_amount = parsed_total if parsed_total > Decimal("0.00") else items_sum

    draft_id = uuid.uuid4().hex[:10]
    RECEIPT_DRAFTS[draft_id] = ReceiptDraft(
        user_id=db_user.id,
        account_id=default_account.id,
        receipt_url=receipt_key,
        merchant=vision_result.merchant or "Магазин",
        total_amount=total_amount,
        items=draft_items,
    )
    schedule_dict_cleanup(RECEIPT_DRAFTS, draft_id)

    text = _render_receipt_summary(
        RECEIPT_DRAFTS[draft_id], default_account, categories
    )
    await status_msg.edit_text(
        text,
        reply_markup=get_receipt_preview_keyboard(draft_id),
        parse_mode="HTML",
    )


@router.callback_query(ReceiptActionCallback.filter())
async def handle_receipt_action(
    callback: CallbackQuery,
    callback_data: ReceiptActionCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = RECEIPT_DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка чека застаріла.", show_alert=True)
        return

    action = callback_data.action
    if action == "cancel":
        RECEIPT_DRAFTS.pop(callback_data.draft_id, None)
        if callback.message:
            await callback.message.edit_text("❌ Чек видалено.")  # type: ignore
        await callback.answer()
        return

    if action == "account":
        acc_service = AccountService(session)
        accounts = await acc_service.get_visible_accounts(
            user_id=db_user.id,
            account_types=[AccountType.CARD, AccountType.CASH],
        )
        if callback.message:
            await callback.message.edit_reply_markup(  # type: ignore
                reply_markup=get_receipt_account_keyboard(
                    callback_data.draft_id, accounts
                )
            )
        await callback.answer()
        return

    if action == "details":
        labels = [
            (idx, f"{item.name} — {item.price:.2f} ₴")
            for idx, item in enumerate(draft.items)
        ]
        if callback.message:
            await callback.message.edit_text(  # type: ignore
                "📋 <b>Оберіть товар, щоб змінити його категорію:</b>",
                reply_markup=get_receipt_items_keyboard(callback_data.draft_id, labels),
                parse_mode="HTML",
            )
        await callback.answer()
        return

    if action == "back":
        await _refresh_receipt_preview(callback, callback_data.draft_id, draft, session)
        await callback.answer()
        return

    if action == "save":
        await _commit_receipt(callback, callback_data.draft_id, draft, session, db_user)


@router.callback_query(ReceiptAccountCallback.filter())
async def handle_receipt_account_select(
    callback: CallbackQuery,
    callback_data: ReceiptAccountCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = RECEIPT_DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка чека застаріла.", show_alert=True)
        return

    draft.account_id = callback_data.account_id
    await _refresh_receipt_preview(callback, callback_data.draft_id, draft, session)
    await callback.answer("Рахунок оновлено")


@router.callback_query(ReceiptItemEditCallback.filter())
async def handle_receipt_item_edit(
    callback: CallbackQuery,
    callback_data: ReceiptItemEditCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = RECEIPT_DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка чека застаріла.", show_alert=True)
        return

    item = draft.items[callback_data.item_index]
    cat_res = await session.execute(select(Category))
    categories = list(cat_res.scalars().all())

    if callback.message:
        await callback.message.edit_text(  # type: ignore
            f"Товар: <b>{item.name}</b> ({item.price:.2f} UAH)\nОберіть нову категорію:",
            reply_markup=get_receipt_category_keyboard(
                callback_data.draft_id, callback_data.item_index, categories
            ),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(ReceiptItemCategoryCallback.filter())
async def handle_receipt_item_category(
    callback: CallbackQuery,
    callback_data: ReceiptItemCategoryCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = RECEIPT_DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка чека застаріла.", show_alert=True)
        return

    draft.items[callback_data.item_index].category_id = callback_data.category_id
    await _refresh_receipt_preview(callback, callback_data.draft_id, draft, session)
    await callback.answer("Категорію змінено")


async def _refresh_receipt_preview(
    callback: CallbackQuery,
    draft_id: str,
    draft: ReceiptDraft,
    session: AsyncSession,
) -> None:
    acc_service = AccountService(session)
    account = await acc_service.get_by_id(draft.account_id)
    cat_res = await session.execute(select(Category))
    categories = list(cat_res.scalars().all())

    if callback.message and account:
        await callback.message.edit_text(  # type: ignore
            _render_receipt_summary(draft, account, categories),
            reply_markup=get_receipt_preview_keyboard(draft_id),
            parse_mode="HTML",
        )


async def _commit_receipt(
    callback: CallbackQuery,
    draft_id: str,
    draft: ReceiptDraft,
    session: AsyncSession,
    db_user: User,
) -> None:
    tx_service = TransactionService(session)
    budget_service = BudgetService(session)

    try:
        await tx_service.ensure_bot_daily_limit(db_user.id, incoming_count=1)
    except BotDailyLimitExceededError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    tx_items = [
        TransactionItemInput(
            category_id=item.category_id,
            item_name=item.name,
            quantity=item.quantity,
            price=item.price,
        )
        for item in draft.items
    ]

    await tx_service.create_transaction(
        TransactionCreateInput(
            account_id=draft.account_id,
            user_id=db_user.id,
            tx_type=TransactionType.EXPENSE,
            source=TransactionSource.BOT,
            amount=draft.total_amount,
            merchant=draft.merchant,
            receipt_url=draft.receipt_url,
            items=tx_items,
        )
    )

    warnings: list[str] = []
    for cat_id in {item.category_id for item in draft.items}:
        status = await budget_service.get_category_status(cat_id)
        if status and status.percent_used >= Decimal("100.0"):
            warnings.append(f"🚨 Ліміт категорії «{status.category_name}» вичерпано!")
        elif status and status.percent_used >= Decimal("80.0"):
            warnings.append(
                f"⚠️ Використано понад 80% бюджету «{status.category_name}»."
            )

    await session.commit()
    RECEIPT_DRAFTS.pop(draft_id, None)

    used_today = await tx_service.get_bot_daily_tx_count(db_user.id)
    msg_text = (
        f"✅ <b>Чек збережено!</b> (операцій сьогодні: {used_today}/10)\n"
        f"🏪 {draft.merchant} — <b>-{draft.total_amount:.2f} UAH</b> "
        f"({len(draft.items)} поз.)"
    )
    if warnings:
        msg_text += "\n\n" + "\n".join(warnings)

    if callback.message:
        await callback.message.edit_text(msg_text, parse_mode="HTML")  # type: ignore
    await callback.answer("Чек збережено!")


def _render_receipt_summary(
    draft: ReceiptDraft,
    account: Account,
    categories: list[Category],
) -> str:
    cat_map = {c.id: c for c in categories}
    grouped: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for item in draft.items:
        grouped[item.category_id] += item.price

    lines: list[str] = [
        f"🧾 <b>Чек: {draft.merchant}</b>",
        f"💳 Рахунок: <b>{account.name}</b> ({account.currency})\n",
        f"💰 Сума до сплати: <b>{draft.total_amount:.2f} UAH</b>\n",
        "📊 <b>Розподіл за категоріями:</b>",
    ]
    for cat_id, subtotal in grouped.items():
        cat = cat_map.get(cat_id)
        label = f"{cat.icon} {cat.name}" if cat else "Інше"
        lines.append(f"• {label}: <b>{subtotal:.2f} UAH</b>")

    return "\n".join(lines)
