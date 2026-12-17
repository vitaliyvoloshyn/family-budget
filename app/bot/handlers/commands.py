from collections import defaultdict
from decimal import Decimal

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from aiogram.types import BufferedInputFile, Message
from app.services.chart_service import ChartService
from app.bot.keyboards.reply import (
    BTN_BALANCES,
    BTN_DEBTS,
    BTN_MONTHLY_REPORT,
    BTN_QUICK_EXPENSE,
    BTN_SCAN_QR,
    get_main_reply_keyboard,
)
from app.db.models import Account, AccountType, DebtStatus, User
from app.services.account_service import AccountService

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




@router.message(F.text == BTN_MONTHLY_REPORT)
async def handle_monthly_report(
    message: Message,
    session: AsyncSession,
) -> None:
    wait_msg = await message.answer("📊 Формую графічний звіт за поточний місяць...")
    chart_service = ChartService(session)
    png_bytes, caption = await chart_service.generate_monthly_expense_chart()

    await wait_msg.delete()
    if png_bytes is None:
        await message.answer(caption, parse_mode="HTML")
        return

    photo = BufferedInputFile(png_bytes, filename="monthly_report.png")
    await message.answer_photo(photo=photo, caption=caption, parse_mode="HTML")



@router.message(F.text == BTN_BALANCES)
async def handle_balances(
    message: Message,
    session: AsyncSession,
    db_user: User,
) -> None:
    acc_service = AccountService(session)
    accounts = await acc_service.get_visible_accounts(
        user_id=db_user.id,
        account_types=[AccountType.CARD, AccountType.CASH, AccountType.SAVINGS],
    )

    if not accounts:
        await message.answer("Активних рахунків поки немає.")
        return

    totals_by_currency: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    lines: list[str] = ["💰 <b>Поточні баланси рахунків:</b>\n"]

    type_icons = {
        AccountType.CARD: "💳",
        AccountType.CASH: "💵",
        AccountType.SAVINGS: "🏦",
    }

    for acc in accounts:
        icon = type_icons.get(acc.type, "🔹")
        privacy_mark = " 🔒" if acc.is_private else ""
        lines.append(
            f"{icon} {acc.name}{privacy_mark}: <b>{acc.balance:,.2f} {acc.currency}</b>"
        )
        totals_by_currency[acc.currency] += acc.balance

    lines.append("\n📊 <b>Разом за валютами:</b>")
    for currency, total in totals_by_currency.items():
        lines.append(f"• {currency}: <b>{total:,.2f}</b>")

    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(F.text == BTN_DEBTS)
async def handle_debts(
    message: Message,
    session: AsyncSession,
    db_user: User,
) -> None:
    stmt = (
        select(Account)
        .options(selectinload(Account.debt_detail))
        .where(
            Account.type == AccountType.DEBT,
            Account.is_archived.is_(False),
            Account.balance != Decimal("0.00"),
            (Account.is_private.is_(False)) | (Account.owner_id == db_user.id),
        )
    )
    result = await session.execute(stmt)
    debt_accounts = list(result.scalars().all())

    if not debt_accounts:
        await message.answer("🤝 Активних боргів немає — усе по нулях!")
        return

    owed_to_us: list[str] = []
    we_owe: list[str] = []

    for acc in debt_accounts:
        if acc.debt_detail and acc.debt_detail.status == DebtStatus.CLOSED:
            continue
        due_str = ""
        if acc.debt_detail and acc.debt_detail.due_date:
            due_str = f" (до {acc.debt_detail.due_date.strftime('%d.%m.%Y')})"

        if acc.balance > Decimal("0.00"):
            owed_to_us.append(
                f"• <b>{acc.name}</b>: +{acc.balance:,.2f} {acc.currency}{due_str}"
            )
        else:
            we_owe.append(
                f"• <b>{acc.name}</b>: {abs(acc.balance):,.2f} {acc.currency}{due_str}"
            )

    lines: list[str] = ["🤝 <b>Активні борги:</b>\n"]
    if owed_to_us:
        lines.append("🟢 <b>Нам винні:</b>")
        lines.extend(owed_to_us)
        lines.append("")
    if we_owe:
        lines.append("🔴 <b>Ми винні:</b>")
        lines.extend(we_owe)

    await message.answer("\n".join(lines), parse_mode="HTML")
