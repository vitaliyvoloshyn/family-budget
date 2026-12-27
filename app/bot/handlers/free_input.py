import io
import uuid
from dataclasses import dataclass
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.inline import (
    DraftActionCallback,
    DraftItemCategoryCallback,
    DraftItemEditCallback,
    SelectAccountCallback,
    get_account_selection_keyboard,
    get_draft_category_keyboard,
    get_draft_confirmation_keyboard,
    get_draft_items_keyboard,
)
from app.bot.utils.auto_delete import schedule_dict_cleanup
from app.db.models import (
    Account,
    AccountType,
    Category,
    CategoryType,
    TransactionSource,
    TransactionType,
    User,
)
from app.services.account_service import AccountService
from app.services.budget_service import BudgetService
from app.services.gemini_service import GeminiService, ParsedOperation
from app.services.transaction_service import (
    BotDailyLimitExceededError,
    TransactionCreateInput,
    TransactionItemInput,
    TransactionService,
)

router = Router(name="free_input")
gemini_service = GeminiService()


@dataclass(slots=True)
class OperationDraft:
    user_id: int
    account_id: int
    operations: list[ParsedOperation]


DRAFTS: dict[str, OperationDraft] = {}


@router.message(CommandStart())
async def handle_start(message: Message, db_user: User) -> None:
    await message.answer(
        f"👋 Вітаю, <b>{db_user.name}</b>!\n"
        "Бот працює в режимі швидкого внесення витрат і доходів.\n\n"
        "• Надішліть <b>текст</b> (напр. <code>Кава 95</code> або список)\n"
        "• Запишіть <b>голосове повідомлення</b>\n"
        "• Відправте <b>фото або PDF чека</b>",
        parse_mode="HTML",
    )


@router.message(F.voice)
async def handle_voice_input(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    db_user: User,
) -> None:
    if not message.voice:
        return

    tx_service = TransactionService(session)
    try:
        await tx_service.ensure_bot_daily_limit(db_user.id, incoming_count=1)
    except BotDailyLimitExceededError as exc:
        await message.answer(f"⛔ {exc}")
        return

    wait_msg = await message.answer("🎙️ Розпізнаю голосове повідомлення...")
    try:
        buffer = io.BytesIO()
        await bot.download(message.voice, destination=buffer)
        audio_bytes = buffer.getvalue()

        categories = await _get_all_categories(session)
        operations = await gemini_service.parse_voice(
            audio_bytes=audio_bytes,
            mime_type=message.voice.mime_type or "audio/ogg",
            categories=categories,
        )
    except Exception as exc:  # noqa: BLE001
        await wait_msg.edit_text(f"⚠️ Помилка розпізнавання голосу: {exc}")
        return

    await _process_parsed_operations(wait_msg, session, db_user, operations, categories)


@router.message(F.text & ~F.text.startswith("/"))
async def handle_text_input(
    message: Message,
    session: AsyncSession,
    db_user: User,
) -> None:
    if not message.text:
        return

    tx_service = TransactionService(session)
    try:
        await tx_service.ensure_bot_daily_limit(db_user.id, incoming_count=1)
    except BotDailyLimitExceededError as exc:
        await message.answer(f"⛔ {exc}")
        return

    wait_msg = await message.answer("⏳ Аналізую запис...")
    try:
        categories = await _get_all_categories(session)
        operations = await gemini_service.parse_text(message.text, categories)
    except Exception as exc:  # noqa: BLE001
        await wait_msg.edit_text(f"⚠️ Помилка ШІ-парсера: {exc}")
        return

    await _process_parsed_operations(wait_msg, session, db_user, operations, categories)


async def _process_parsed_operations(
    status_msg: Message,
    session: AsyncSession,
    db_user: User,
    operations: list[ParsedOperation],
    categories: list[Category],
) -> None:
    if not operations:
        await status_msg.edit_text(
            "🤔 Не вдалося розпізнати фінансові операції. "
            "Спробуйте вказати назву та суму, наприклад: <code>Кава 95</code>.",
            parse_mode="HTML",
        )
        return

    tx_service = TransactionService(session)
    try:
        await tx_service.ensure_bot_daily_limit(
            db_user.id, incoming_count=len(operations)
        )
    except BotDailyLimitExceededError as exc:
        await status_msg.edit_text(f"⛔ {exc}")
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

    target_currency = operations[0].currency.upper()
    default_account = next(
        (acc for acc in accounts if acc.currency == target_currency),
        accounts[0],
    )

    draft_id = uuid.uuid4().hex[:10]
    DRAFTS[draft_id] = OperationDraft(
        user_id=db_user.id,
        account_id=default_account.id,
        operations=operations,
    )
    schedule_dict_cleanup(DRAFTS, draft_id)

    text = _render_draft_card(
        draft=DRAFTS[draft_id],
        account=default_account,
        categories=categories,
    )
    await status_msg.edit_text(
        text,
        reply_markup=get_draft_confirmation_keyboard(draft_id),
        parse_mode="HTML",
    )


@router.callback_query(DraftActionCallback.filter())
async def handle_draft_action(
    callback: CallbackQuery,
    callback_data: DraftActionCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка застаріла або недоступна.", show_alert=True)
        return

    action = callback_data.action
    if action == "cancel":
        DRAFTS.pop(callback_data.draft_id, None)
        if callback.message:
            await callback.message.edit_text("❌ Операцію скасовано.")  # type: ignore[union-attr]
        await callback.answer()
        return

    if action == "change_acc":
        acc_service = AccountService(session)
        accounts = await acc_service.get_visible_accounts(
            user_id=db_user.id,
            account_types=[AccountType.CARD, AccountType.CASH],
        )
        if callback.message:
            await callback.message.edit_reply_markup(  # type: ignore[union-attr]
                reply_markup=get_account_selection_keyboard(
                    callback_data.draft_id, accounts
                )
            )
        await callback.answer()
        return

    if action == "details":
        labels = [
            (idx, f"{op.item_name} — {Decimal(str(op.amount)):.2f}")
            for idx, op in enumerate(draft.operations)
        ]
        if callback.message:
            await callback.message.edit_text(  # type: ignore[union-attr]
                "📋 <b>Оберіть позицію, щоб змінити її категорію:</b>",
                reply_markup=get_draft_items_keyboard(callback_data.draft_id, labels),
                parse_mode="HTML",
            )
        await callback.answer()
        return

    if action == "back":
        await _refresh_draft_preview(callback, callback_data.draft_id, draft, session)
        await callback.answer()
        return

    if action == "save":
        await _commit_draft(callback, callback_data.draft_id, draft, session, db_user)


@router.callback_query(SelectAccountCallback.filter())
async def handle_select_account(
    callback: CallbackQuery,
    callback_data: SelectAccountCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка застаріла.", show_alert=True)
        return

    acc_service = AccountService(session)
    account = await acc_service.get_by_id(callback_data.account_id)
    if account is None:
        await callback.answer("Рахунок не знайдено.", show_alert=True)
        return

    draft.account_id = account.id
    await _refresh_draft_preview(callback, callback_data.draft_id, draft, session)
    await callback.answer(f"Обрано: {account.name}")


@router.callback_query(DraftItemEditCallback.filter())
async def handle_draft_item_edit(
    callback: CallbackQuery,
    callback_data: DraftItemEditCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка застаріла.", show_alert=True)
        return

    if not (0 <= callback_data.item_index < len(draft.operations)):
        await callback.answer("Позицію не знайдено.", show_alert=True)
        return

    op = draft.operations[callback_data.item_index]
    categories = await _get_all_categories(session)
    cat_type = CategoryType.EXPENSE if op.type == "expense" else CategoryType.INCOME
    amount = Decimal(str(op.amount)).quantize(Decimal("0.01"))

    if callback.message:
        await callback.message.edit_text(  # type: ignore[union-attr]
            f"Позиція: <b>{op.item_name}</b> ({amount:.2f})\nОберіть нову категорію:",
            reply_markup=get_draft_category_keyboard(
                draft_id=callback_data.draft_id,
                item_index=callback_data.item_index,
                categories=categories,
                category_type=cat_type,
            ),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(DraftItemCategoryCallback.filter())
async def handle_draft_item_category(
    callback: CallbackQuery,
    callback_data: DraftItemCategoryCallback,
    session: AsyncSession,
    db_user: User,
) -> None:
    draft = DRAFTS.get(callback_data.draft_id)
    if draft is None or draft.user_id != db_user.id:
        await callback.answer("Чернетка застаріла.", show_alert=True)
        return
    if not (0 <= callback_data.item_index < len(draft.operations)):
        await callback.answer("Позицію не знайдено.", show_alert=True)
        return
    draft.operations[callback_data.item_index].category_id = callback_data.category_id
    await _refresh_draft_preview(callback, callback_data.draft_id, draft, session)
    await callback.answer("Категорію змінено")


async def _refresh_draft_preview(
    callback: CallbackQuery,
    draft_id: str,
    draft: OperationDraft,
    session: AsyncSession,
) -> None:
    acc_service = AccountService(session)
    account = await acc_service.get_by_id(draft.account_id)
    categories = await _get_all_categories(session)
    if callback.message and account:
        await callback.message.edit_text(  # type: ignore[union-attr]
            _render_draft_card(draft, account, categories),
            reply_markup=get_draft_confirmation_keyboard(draft_id),
            parse_mode="HTML",
        )


async def _commit_draft(
    callback: CallbackQuery,
    draft_id: str,
    draft: OperationDraft,
    session: AsyncSession,
    db_user: User,
) -> None:
    tx_service = TransactionService(session)
    budget_service = BudgetService(session)
    try:
        await tx_service.ensure_bot_daily_limit(
            db_user.id, incoming_count=len(draft.operations)
        )
    except BotDailyLimitExceededError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    categories = {c.id: c for c in await _get_all_categories(session)}
    saved_lines: list[str] = []
    warnings: list[str] = []
    checked_categories: set[int] = set()
    for op in draft.operations:
        tx_type = (
            TransactionType.EXPENSE if op.type == "expense" else TransactionType.INCOME
        )
        amount = Decimal(str(op.amount)).quantize(Decimal("0.01"))
        cat = categories.get(op.category_id)
        cat_label = f"{cat.icon} {cat.name}" if cat else "Без категорії"
        await tx_service.create_transaction(
            TransactionCreateInput(
                account_id=draft.account_id,
                user_id=db_user.id,
                tx_type=tx_type,
                source=TransactionSource.BOT,
                amount=amount,
                merchant=op.merchant,
                items=[
                    TransactionItemInput(
                        category_id=op.category_id,
                        item_name=op.item_name,
                        quantity=Decimal("1.000"),
                        price=amount,
                    )
                ],
            )
        )
        sign = "-" if tx_type == TransactionType.EXPENSE else "+"
        saved_lines.append(f"• {op.item_name} ({cat_label}): {sign}{amount:.2f}")
        if (
            tx_type == TransactionType.EXPENSE
            and op.category_id not in checked_categories
        ):
            checked_categories.add(op.category_id)
            status = await budget_service.get_category_status(op.category_id)
            if status and status.percent_used >= Decimal("100.0"):
                warnings.append(
                    f"🚨 Ліміт категорії «{status.category_name}» вичерпано!"
                )
            elif status and status.percent_used >= Decimal("80.0"):
                warnings.append(
                    f"⚠️ Використано понад 80% бюджету «{status.category_name}»."
                )
    await session.commit()
    DRAFTS.pop(draft_id, None)
    used_today = await tx_service.get_bot_daily_tx_count(db_user.id)
    result_text = (
        f"✅ Збережено в бюджет (операцій сьогодні: {used_today}/10):\n\n"
        + "\n".join(saved_lines)
    )
    if warnings:
        result_text += "\n\n" + "\n".join(warnings)
    if callback.message:
        await callback.message.edit_text(result_text, parse_mode="HTML")  # type: ignore[union-attr]
    await callback.answer("Збережено!")


def _render_draft_card(
    draft: OperationDraft,
    account: Account,
    categories: list[Category],
) -> str:
    cat_map = {c.id: c for c in categories}
    lines: list[str] = [
        "🧾 Перевірте розпізнані операції:",
        f"💳 Рахунок: {account.name} ({account.currency})\n",
    ]
    for op in draft.operations:
        cat = cat_map.get(op.category_id)
        cat_name = f"{cat.icon} {cat.name}" if cat else "Без категорії"
        sign = "➖" if op.type == "expense" else "➕"
        amount = Decimal(str(op.amount)).quantize(Decimal("0.01"))
        lines.append(f"{sign} {op.item_name} — {amount:.2f} {account.currency}")
        lines.append(f"   Категорія: {cat_name}")
    return "\n".join(lines)


async def _get_all_categories(session: AsyncSession) -> list[Category]:
    result = await session.execute(select(Category))
    return list(result.scalars().all())
