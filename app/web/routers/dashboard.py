import calendar
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.base import get_db_session
from app.db.models import (
    Account,
    AccountType,
    Budget,
    Category,
    CategoryType,
    Goal,
    NetWorthSnapshot,
    Project,
    RecurringPayment,
    Transaction,
    TransactionItem,
    TransactionType,
    User,
)
from app.services.analytics_service import AnalyticsService
from app.services.currency_service import CurrencyService
from app.services.qif_import_service import QifImportService
from app.services.transaction_service import (
    TransactionCreateInput,
    TransactionItemInput,
    TransactionService,
)
from app.services.transfer_service import TransferService
from app.web.routers.auth import get_current_web_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


class ManualTransactionItemPayload(BaseModel):
    category_id: int
    item_name: str | None = None
    price: Decimal


class ManualTransactionPayload(BaseModel):
    tx_type: TransactionType
    account_id: int
    amount_from: Decimal
    to_account_id: int | None = None
    amount_to: Decimal | None = None
    category_id: int | None = None
    project_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    created_at: datetime | None = None
    items: list[ManualTransactionItemPayload] | None = None


class DebtCreatePayload(BaseModel):
    counterparty_name: str
    direction: str  # "receivable" (нам винні) або "payable" (ми винні)
    amount: Decimal
    currency: str = "UAH"
    due_date: date | None = None
    linked_account_id: int | None = None


class GoalCreatePayload(BaseModel):
    name: str
    target_amount: Decimal
    currency: str = "UAH"
    deadline: date | None = None


class BudgetUpsertPayload(BaseModel):
    category_id: int
    year: int = Field(..., ge=2020, le=2100)
    month: int = Field(..., ge=1, le=12)
    limit_amount: Decimal = Field(..., ge=0)
    rollover: bool = False


class BalanceAdjustPayload(BaseModel):
    new_balance: Decimal
    comment: str | None = None


class TransactionMovePayload(BaseModel):
    target_account_id: int


class AccountPayload(BaseModel):
    name: str
    type: AccountType
    currency: str = "UAH"
    balance: Decimal = Decimal("0.00")
    is_private: bool = False


class AccountUpdatePayload(BaseModel):
    name: str
    type: AccountType
    balance: Decimal
    is_private: bool = False


class CategoryPayload(BaseModel):
    name: str
    type: CategoryType
    parent_id: int | None = None
    icon: str | None = None


class TransactionUpdatePayload(BaseModel):
    amount_from: Decimal
    category_id: int | None = None
    project_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    created_at: datetime | None = None
    items: list[ManualTransactionItemPayload] | None = None


class ProjectPayload(BaseModel):
    name: str
    linked_asset_id: int | None = None
    is_active: bool = True


class DebtRepayPayload(BaseModel):
    account_id: int  # грошовий рахунок (картка / готівка)
    amount: Decimal = Field(..., gt=0)  # сума погашення у валюті боргу
    account_amount: Decimal | None = None  # якщо валюти боргу і рахунку різні
    comment: str | None = None
    created_at: datetime | None = None


async def _build_daily_expenses(
    session: AsyncSession,
    year: int,
    month: int,
) -> list[dict]:
    days_in_month = calendar.monthrange(year, month)[1]
    start_dt = datetime(year, month, 1)
    end_dt = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    stmt = (
        select(
            func.extract("day", Transaction.created_at).label("day"),
            func.coalesce(func.sum(Transaction.base_currency_amount), 0).label("total"),
        )
        .where(
            Transaction.type == TransactionType.EXPENSE,
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
        )
        .group_by(func.extract("day", Transaction.created_at))
    )
    rows = (await session.execute(stmt)).all()
    by_day = {int(row.day): round(float(row.total), 2) for row in rows}
    return [
        {
            "day": d,
            "label": f"{d:02d}.{month:02d}",
            "amount": by_day.get(d, 0.0),
        }
        for d in range(1, days_in_month + 1)
    ]


@router.get("/overview")
async def get_overview(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    now = datetime.now()
    target_year = year or now.year
    target_month = month or now.month
    analytics = AnalyticsService(session)
    capital = await analytics.get_capital_summary(
        user_id=current_user.id, include_private=True
    )
    acc_stmt = (
        select(Account)
        .where(
            Account.is_archived.is_(False),
            or_(Account.is_private.is_(False), Account.owner_id == current_user.id),
        )
        .order_by(Account.type, Account.id)
    )
    accounts = list((await session.execute(acc_stmt)).scalars().all())
    snap_stmt = (
        select(NetWorthSnapshot)
        .order_by(NetWorthSnapshot.snapshot_date.asc())
        .limit(365)
    )
    snapshots = list((await session.execute(snap_stmt)).scalars().all())
    goals = list((await session.execute(select(Goal))).scalars().all())
    projects = list(
        (
            await session.execute(
                select(Project)
                .options(selectinload(Project.linked_asset))
                .order_by(Project.is_active.desc(), Project.id.desc())
            )
        )
        .scalars()
        .all()
    )
    categories = list((await session.execute(select(Category))).scalars().all())
    recurring = list(
        (
            await session.execute(
                select(RecurringPayment).where(RecurringPayment.is_active.is_(True))
            )
        )
        .scalars()
        .all()
    )
    daily_expenses = await _build_daily_expenses(session, target_year, target_month)
    currency_service = CurrencyService(session)
    accounts_out = []
    for a in accounts:
        bal_uah = await currency_service.convert_to_uah(a.balance, a.currency)
        accounts_out.append(
            {
                "id": a.id,
                "name": a.name,
                "type": a.type.value,
                "currency": a.currency,
                "balance": float(a.balance),
                "balance_uah": float(bal_uah),
                "is_private": a.is_private,
                "due_date": a.due_date.isoformat() if a.due_date else None,
            }
        )
    return {
        "user": {
            "id": current_user.id,
            "name": current_user.name,
            "email": current_user.email,
            "telegram_id": current_user.telegram_id,
        },
        "period": {"year": target_year, "month": target_month},
        "capital": {
            "liquid_cash_uah": float(capital.liquid_cash_uah),
            "savings_uah": float(capital.savings_uah),
            "assets_uah": float(capital.assets_uah),
            "receivables_uah": float(capital.receivables_uah),
            "payables_uah": float(capital.payables_uah),
            "own_free_funds_uah": float(capital.own_free_funds_uah),
            "total_net_worth_uah": float(capital.total_net_worth_uah),
        },
        "accounts": accounts_out,
        "daily_expenses": daily_expenses,
        "net_worth_history": [
            {
                "date": s.snapshot_date.isoformat(),
                "total_net_worth_uah": float(s.total_net_worth_uah),
                "liquid_cash_uah": float(s.liquid_cash_uah),
                "savings_uah": float(s.savings_uah),
            }
            for s in snapshots
        ],
        "goals": [
            {
                "id": g.id,
                "name": g.name,
                "target_amount": float(g.target_amount),
                "current_amount": float(g.current_amount),
                "currency": g.currency,
                "deadline": g.deadline.isoformat() if g.deadline else None,
            }
            for g in goals
        ],
        "projects": [
            {
                "id": p.id,
                "name": p.name,
                "linked_asset_id": p.linked_asset_id,
                "linked_asset_name": p.linked_asset.name if p.linked_asset else None,
                "is_active": p.is_active,
            }
            for p in projects
        ],
        "categories": [
            {
                "id": c.id,
                "name": c.name,
                "parent_id": c.parent_id,
                "type": c.type.value,
                "icon": c.icon,
            }
            for c in categories
        ],
        "recurring_payments": [
            {
                "id": r.id,
                "name": r.name,
                "amount": float(r.amount),
                "next_payment_date": r.next_payment_date.isoformat(),
            }
            for r in recurring
        ],
    }


@router.post("/transactions")
async def create_manual_transaction(
    payload: ManualTransactionPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    try:
        if payload.tx_type == TransactionType.TRANSFER:
            if not payload.to_account_id:
                raise ValueError("Вкажіть рахунок призначення.")
            transfer_service = TransferService(session)
            tx = await transfer_service.create_transfer(
                from_account_id=payload.account_id,
                to_account_id=payload.to_account_id,
                user_id=current_user.id,
                amount_from=payload.amount_from,
                amount_to=payload.amount_to,
                comment=payload.comment,
                created_at=payload.created_at,
            )
        else:
            tx_service = TransactionService(session)
            if payload.items:
                items = [
                    TransactionItemInput(
                        item_name=it.item_name
                        or payload.comment
                        or payload.merchant
                        or "Позиція чека",
                        price=it.price,
                        category_id=it.category_id,
                        project_id=payload.project_id,
                    )
                    for it in payload.items
                ]
                total_amount = sum((it.price for it in payload.items), Decimal("0.00"))
            else:
                total_amount = payload.amount_from
                items = [
                    TransactionItemInput(
                        item_name=payload.comment
                        or payload.merchant
                        or "Операція з WebApp",
                        price=total_amount,
                        category_id=payload.category_id or 1,
                        project_id=payload.project_id,
                    )
                ]

            tx_data = TransactionCreateInput(
                account_id=payload.account_id,
                user_id=current_user.id,
                tx_type=payload.tx_type,
                amount=total_amount,
                items=items,
                project_id=payload.project_id,
                merchant=payload.merchant,
                comment=payload.comment,
                created_at=payload.created_at,
            )
            tx = await tx_service.create_transaction(tx_data)
        analytics = AnalyticsService(session)
        await analytics.create_net_worth_snapshot()
        await session.commit()
        return {"status": "ok", "transaction_id": tx.id}
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/debts")
async def create_debt(
    payload: DebtCreatePayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    try:
        signed_amount = (
            abs(payload.amount)
            if payload.direction == "receivable"
            else -abs(payload.amount)
        )
        debt_acc = Account(
            name=f"Борг: {payload.counterparty_name}",
            type=AccountType.DEBT,
            currency=payload.currency.upper(),
            balance=Decimal("0.00"),
            owner_id=current_user.id,
            due_date=payload.due_date,
        )
        session.add(debt_acc)
        await session.flush()

        if payload.linked_account_id is not None:
            transfer_service = TransferService(session)
            if payload.direction == "receivable":
                await transfer_service.create_transfer(
                    from_account_id=payload.linked_account_id,
                    to_account_id=debt_acc.id,
                    user_id=current_user.id,
                    amount_from=abs(payload.amount),
                    comment=f"Позика для {payload.counterparty_name}",
                )
            else:
                await transfer_service.create_transfer(
                    from_account_id=debt_acc.id,
                    to_account_id=payload.linked_account_id,
                    user_id=current_user.id,
                    amount_from=abs(payload.amount),
                    comment=f"Отримано позику від {payload.counterparty_name}",
                )
        else:
            debt_acc.balance = signed_amount
        analytics = AnalyticsService(session)
        await analytics.create_net_worth_snapshot()

        await session.commit()
        return {"status": "ok", "debt_account_id": debt_acc.id}
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/goals")
async def create_goal(
    payload: GoalCreatePayload,
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    goal = Goal(
        name=payload.name,
        target_amount=payload.target_amount,
        currency=payload.currency.upper(),
        deadline=payload.deadline,
    )
    session.add(goal)
    await session.commit()
    return {"status": "ok", "goal_id": goal.id}


@router.post("/accounts")
async def create_account(
    payload: AccountPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву рахунку.")

    account = Account(
        name=clean_name,
        type=payload.type,
        currency=payload.currency.strip().upper() or "UAH",
        balance=payload.balance,
        owner_id=current_user.id if payload.is_private else None,
        is_private=payload.is_private,
        is_archived=False,
    )
    session.add(account)
    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()

    await session.commit()
    return {"status": "ok", "id": account.id}


@router.patch("/accounts/{account_id}")
async def update_account(
    account_id: int,
    payload: AccountUpdatePayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    account = await session.get(Account, account_id)
    if not account or account.is_archived:
        raise HTTPException(status_code=404, detail="Рахунок не знайдено.")
    if account.is_private and account.owner_id != current_user.id:
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву рахунку.")

    account.name = clean_name
    account.type = payload.type
    account.is_private = payload.is_private
    account.owner_id = current_user.id if payload.is_private else None

    diff = payload.balance - account.balance
    if diff != Decimal("0.00"):
        currency_service = CurrencyService(session)
        base_diff = await currency_service.convert_to_uah(abs(diff), account.currency)
        adj_tx = Transaction(
            account_id=account.id,
            user_id=current_user.id,
            type=TransactionType.ADJUSTMENT,
            amount_from=diff,
            base_currency_amount=base_diff if diff >= 0 else -base_diff,
            comment="Коригування балансу через веб-кабінет",
        )
        session.add(adj_tx)
        account.balance = payload.balance

    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()

    await session.commit()
    return {"status": "ok"}


@router.delete("/accounts/{account_id}")
async def delete_or_archive_account(
    account_id: int,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    account = await session.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Рахунок не знайдено.")
    if account.is_private and account.owner_id != current_user.id:
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    tx_count_stmt = select(func.count(Transaction.id)).where(
        (Transaction.account_id == account_id)
        | (Transaction.to_account_id == account_id)
    )
    tx_count = (await session.execute(tx_count_stmt)).scalar_one()

    if tx_count > 0:
        account.is_archived = True
        await session.commit()
        return {
            "status": "archived",
            "message": "Рахунок має історію операцій, тому його перенесено в архів.",
        }

    await session.delete(account)
    await session.commit()
    return {"status": "deleted", "message": "Рахунок видалено."}


@router.post("/categories")
async def create_category(
    payload: CategoryPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву категорії.")

    if payload.parent_id:
        parent = await session.get(Category, payload.parent_id)
        if not parent:
            raise HTTPException(
                status_code=400, detail="Батьківську категорію не знайдено."
            )

    category = Category(
        name=clean_name,
        type=payload.type,
        parent_id=payload.parent_id,
        icon=payload.icon.strip() if payload.icon else None,
    )
    session.add(category)
    await session.commit()
    return {"status": "ok", "id": category.id}


@router.patch("/categories/{category_id}")
async def update_category(
    category_id: int,
    payload: CategoryPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    category = await session.get(Category, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Категорію не знайдено.")

    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву категорії.")
    if payload.parent_id == category_id:
        raise HTTPException(
            status_code=400, detail="Категорія не може бути батьківською сама для себе."
        )

    category.name = clean_name
    category.type = payload.type
    category.parent_id = payload.parent_id
    category.icon = payload.icon.strip() if payload.icon else None  # type: ignore

    await session.commit()
    return {"status": "ok"}


@router.delete("/categories/{category_id}")
async def delete_category(
    category_id: int,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    category = await session.get(Category, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Категорію не знайдено.")

    children_stmt = select(func.count(Category.id)).where(
        Category.parent_id == category_id
    )
    if (await session.execute(children_stmt)).scalar_one() > 0:
        raise HTTPException(
            status_code=400, detail="Спочатку видаліть або перенесіть підкатегорії."
        )

    items_stmt = select(func.count(TransactionItem.id)).where(
        TransactionItem.category_id == category_id
    )
    if (await session.execute(items_stmt)).scalar_one() > 0:
        raise HTTPException(
            status_code=400,
            detail="Неможливо видалити категорію, до якої прив'язані транзакції.",
        )

    await session.delete(category)
    await session.commit()
    return {"status": "deleted"}


@router.get("/accounts/{account_id}/transactions")
async def get_account_transactions(
    account_id: int,
    current_user: Annotated[User, Depends(get_current_web_user)],
    limit: int = Query(default=100, ge=1, le=3000),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    account = await session.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Рахунок не знайдено.")
    if account.is_private and account.owner_id != current_user.id:
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    stmt = (
        select(Transaction)
        .options(
            selectinload(Transaction.user),
            selectinload(Transaction.account),
            selectinload(Transaction.to_account),
            selectinload(Transaction.items).selectinload(TransactionItem.category),
        )
        .where(
            (Transaction.account_id == account_id)
            | (Transaction.to_account_id == account_id)
        )
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(limit)
    )
    txs = list((await session.execute(stmt)).scalars().all())

    items = []
    for tx in txs:
        tx_items_list = tx.items or []
        is_split = len(tx_items_list) > 1
        first_item = tx_items_list[0] if tx_items_list else None
        first_cat = first_item.category if first_item and first_item.category else None
        is_incoming_transfer = (
            tx.type == TransactionType.TRANSFER and tx.to_account_id == account_id
        )
        display_amount = (
            float(tx.amount_to or tx.amount_from)
            if is_incoming_transfer
            else float(tx.amount_from)
        )

        if is_split:
            cat_name = f"Груповий чек ({len(tx_items_list)} поз.)"
            cat_icon = "🧾"
        elif first_cat:
            cat_name = first_cat.name
            cat_icon = first_cat.icon or "•"
        else:
            cat_name = (
                "Переказ" if tx.type == TransactionType.TRANSFER else "Коригування"
            )
            cat_icon = "⇄"

        items.append(
            {
                "id": tx.id,
                "type": tx.type.value,
                "direction": "in"
                if (tx.type == TransactionType.INCOME or is_incoming_transfer)
                else "out",
                "amount": display_amount,
                "raw_amount_from": float(tx.amount_from),
                "currency": account.currency,
                "is_split": is_split,
                "items": [
                    {
                        "category_id": it.category_id,
                        "item_name": it.item_name,
                        "price": float(it.price),
                    }
                    for it in tx_items_list
                ],
                "category_id": first_item.category_id if first_item else None,
                "category_name": cat_name,
                "category_icon": cat_icon,
                "merchant": tx.merchant or "",
                "comment": tx.comment or "",
                "user_name": tx.user.name if tx.user else "Сім'я",
                "source": tx.source.value,
                "created_at": tx.created_at.isoformat(),
                "project_id": tx.project_id,
            }
        )

    return {
        "account": {
            "id": account.id,
            "name": account.name,
            "type": account.type.value,
            "currency": account.currency,
            "balance": float(account.balance),
        },
        "transactions": items,
    }


@router.patch("/transactions/{tx_id}")
async def update_manual_transaction(
    tx_id: int,
    payload: TransactionUpdatePayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    stmt = (
        select(Transaction)
        .options(selectinload(Transaction.items))
        .where(Transaction.id == tx_id)
    )
    tx = (await session.execute(stmt)).scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Транзакцію не знайдено.")

    acc = await session.get(Account, tx.account_id)
    if acc and acc.is_private and acc.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Немає доступу.")

    if payload.items is not None:
        new_amount = sum((it.price for it in payload.items), Decimal("0.00"))
    else:
        new_amount = payload.amount_from

    diff = new_amount - tx.amount_from
    if diff != Decimal("0.00") and acc:
        if tx.type == TransactionType.EXPENSE:
            acc.balance -= diff
        elif tx.type == TransactionType.INCOME:
            acc.balance += diff
        elif tx.type == TransactionType.TRANSFER:
            acc.balance -= diff
            if tx.to_account_id:
                to_acc = await session.get(Account, tx.to_account_id)
                if to_acc and to_acc.currency == acc.currency:
                    to_acc.balance += diff
                    tx.amount_to = new_amount

        currency_service = CurrencyService(session)
        tx.base_currency_amount = await currency_service.convert_to_uah(
            abs(new_amount), acc.currency
        )

    tx.amount_from = new_amount
    tx.project_id = payload.project_id
    tx.merchant = payload.merchant
    tx.comment = payload.comment
    if payload.created_at is not None:
        tx.created_at = payload.created_at

    if payload.items is not None:
        for old_item in list(tx.items):
            await session.delete(old_item)
        await session.flush()

        for it in payload.items:
            session.add(
                TransactionItem(
                    transaction_id=tx.id,
                    category_id=it.category_id,
                    project_id=payload.project_id,
                    item_name=it.item_name
                    or payload.comment
                    or payload.merchant
                    or "Позиція чека",
                    quantity=Decimal(1),
                    price=it.price,
                )
            )
    elif tx.items:
        tx.items[0].price = new_amount
        tx.items[0].project_id = payload.project_id
        if payload.category_id is not None:
            tx.items[0].category_id = payload.category_id
        if payload.comment or payload.merchant:
            tx.items[0].item_name = (
                payload.comment or payload.merchant or tx.items[0].item_name
            )
    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()
    await session.commit()
    return {"status": "ok"}


@router.delete("/transactions/{tx_id}")
async def delete_manual_transaction(
    tx_id: int,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    tx = await session.get(Transaction, tx_id)
    if not tx:
        raise HTTPException(status_code=404, detail="Транзакцію не знайдено.")

    acc = await session.get(Account, tx.account_id)
    if acc and acc.is_private and acc.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Немає доступу.")

    if acc:
        if tx.type == TransactionType.EXPENSE:
            acc.balance += tx.amount_from
        elif tx.type == TransactionType.INCOME:
            acc.balance -= tx.amount_from
        elif tx.type == TransactionType.TRANSFER:
            acc.balance += tx.amount_from
            if tx.to_account_id:
                to_acc = await session.get(Account, tx.to_account_id)
                if to_acc:
                    to_acc.balance -= tx.amount_to or tx.amount_from

    await session.delete(tx)
    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()
    await session.commit()
    return {"status": "deleted"}


@router.post("/budgets")
async def upsert_category_budget(
    payload: BudgetUpsertPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    category = await session.get(Category, payload.category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категорію не знайдено.")
    period_str = f"{payload.year:04d}-{payload.month:02d}"
    stmt = select(Budget).where(
        Budget.category_id == payload.category_id,
        Budget.period == period_str,
    )
    budget = (await session.execute(stmt)).scalar_one_or_none()
    if budget is None:
        budget = Budget(
            category_id=payload.category_id,
            period=period_str,
            planned_amount=payload.limit_amount,
            rollover=payload.rollover,
        )
        session.add(budget)
    else:
        budget.planned_amount = payload.limit_amount
        budget.rollover = payload.rollover
    await session.commit()
    return {
        "status": "ok",
        "category_id": payload.category_id,
        "period": period_str,
        "limit_amount": float(payload.limit_amount),
    }


@router.post("/accounts/{account_id}/adjust")
async def adjust_account_balance(
    account_id: int,
    payload: BalanceAdjustPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    account = await session.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Рахунок не знайдено.")
    if account.is_private and account.owner_id != current_user.id:
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    diff = payload.new_balance - account.balance
    if diff == Decimal("0.00"):
        return {"status": "ok"}

    currency_service = CurrencyService(session)
    base_uah = await currency_service.convert_to_uah(abs(diff), account.currency)

    tx = Transaction(
        account_id=account.id,
        user_id=current_user.id,
        type=TransactionType.ADJUSTMENT,
        amount_from=abs(diff),
        base_currency_amount=base_uah,
        comment=payload.comment
        or f"Коригування балансу ({account.balance} -> {payload.new_balance})",
        created_at=datetime.now(ZoneInfo("Europe/Kyiv")).replace(tzinfo=None),
    )
    account.balance = payload.new_balance
    session.add(tx)
    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()
    await session.commit()
    return {"status": "ok", "transaction_id": tx.id}


@router.post("/transactions/{tx_id}/move")
async def move_transaction_account(
    tx_id: int,
    payload: TransactionMovePayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    tx = await session.get(Transaction, tx_id)
    if not tx:
        raise HTTPException(status_code=404, detail="Транзакцію не знайдено.")
    if tx.type == TransactionType.TRANSFER:
        raise HTTPException(
            status_code=400, detail="Перекази між рахунками не можна переміщувати."
        )

    old_acc = await session.get(Account, tx.account_id)
    new_acc = await session.get(Account, payload.target_account_id)
    if not old_acc or not new_acc:
        raise HTTPException(status_code=404, detail="Рахунок не знайдено.")
    if old_acc.id == new_acc.id:
        return {"status": "ok"}

    if (old_acc.is_private and old_acc.owner_id != current_user.id) or (
        new_acc.is_private and new_acc.owner_id != current_user.id
    ):
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    # Відкат впливу на старий рахунок і застосування на новий
    if tx.type == TransactionType.EXPENSE:
        old_acc.balance += tx.amount_from
        new_acc.balance -= tx.amount_from
    elif tx.type == TransactionType.INCOME:
        old_acc.balance -= tx.amount_from
        new_acc.balance += tx.amount_from
    elif tx.type == TransactionType.ADJUSTMENT:
        # Для коригування перевіряємо напрямок через попередній баланс не потрібно, якщо різниця фіксована
        raise HTTPException(
            status_code=400, detail="Системне коригування балансу не переміщується."
        )

    tx.account_id = new_acc.id
    if old_acc.currency != new_acc.currency:
        currency_service = CurrencyService(session)
        tx.base_currency_amount = await currency_service.convert_to_uah(
            abs(tx.amount_from), new_acc.currency
        )
    analytics = AnalyticsService(session)
    await analytics.create_net_worth_snapshot()

    await session.commit()
    return {"status": "ok"}


@router.post("/projects")
async def create_project(
    payload: ProjectPayload,
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву проєкту.")

    if payload.linked_asset_id is not None:
        asset = await session.get(Account, payload.linked_asset_id)
        if not asset or asset.type != AccountType.ASSET:
            raise HTTPException(status_code=400, detail="Обраний актив не знайдено.")

    project = Project(
        name=clean_name,
        linked_asset_id=payload.linked_asset_id,
        is_active=payload.is_active,
    )
    session.add(project)
    await session.commit()
    return {"status": "ok", "id": project.id}


@router.patch("/projects/{project_id}")
async def update_project(
    project_id: int,
    payload: ProjectPayload,
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    project = await session.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Проєкт не знайдено.")

    clean_name = payload.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Вкажіть назву проєкту.")

    if payload.linked_asset_id is not None:
        asset = await session.get(Account, payload.linked_asset_id)
        if not asset or asset.type != AccountType.ASSET:
            raise HTTPException(status_code=400, detail="Обраний актив не знайдено.")

    project.name = clean_name
    project.linked_asset_id = payload.linked_asset_id
    project.is_active = payload.is_active

    await session.commit()
    return {"status": "ok"}


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: int,
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    project = await session.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Проєкт не знайдено.")

    tx_stmt = select(func.count(Transaction.id)).where(
        Transaction.project_id == project_id
    )
    items_stmt = select(func.count(TransactionItem.id)).where(
        TransactionItem.project_id == project_id
    )
    has_txs = (await session.execute(tx_stmt)).scalar_one() > 0 or (
        await session.execute(items_stmt)
    ).scalar_one() > 0

    if has_txs:
        project.is_active = False
        await session.commit()
        return {
            "status": "archived",
            "message": "Проєкт має прив'язані транзакції, тому його переведено в архів.",
        }

    await session.delete(project)
    await session.commit()
    return {"status": "deleted", "message": "Проєкт видалено."}


@router.post("/debts/{debt_account_id}/repay")
async def repay_debt(
    debt_account_id: int,
    payload: DebtRepayPayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    debt_acc = await session.get(Account, debt_account_id)
    if not debt_acc or debt_acc.type != AccountType.DEBT or debt_acc.is_archived:
        raise HTTPException(status_code=404, detail="Активний борг не знайдено.")

    money_acc = await session.get(Account, payload.account_id)
    if not money_acc or money_acc.is_archived:
        raise HTTPException(status_code=404, detail="Грошовий рахунок не знайдено.")
    if money_acc.is_private and money_acc.owner_id != current_user.id:
        raise HTTPException(
            status_code=403, detail="Немає доступу до приватного рахунку."
        )

    remaining = abs(debt_acc.balance)
    if remaining == Decimal("0.00"):
        debt_acc.is_archived = True
        await session.commit()
        return {
            "status": "archived",
            "message": "Борг уже закрито та перенесено в архів.",
        }

    if payload.amount > remaining:
        raise HTTPException(
            status_code=400,
            detail=f"Сума погашення ({payload.amount}) перевищує залишок боргу ({remaining} {debt_acc.currency}).",
        )

    is_receivable = debt_acc.balance > Decimal("0.00")
    target_money_amount = (
        payload.account_amount
        if (
            money_acc.currency != debt_acc.currency
            and payload.account_amount is not None
        )
        else payload.amount
    )

    try:
        transfer_service = TransferService(session)
        if is_receivable:
            # Нам повертають борг: переказ З боргу НА грошовий рахунок
            await transfer_service.create_transfer(
                from_account_id=debt_acc.id,
                to_account_id=money_acc.id,
                user_id=current_user.id,
                amount_from=payload.amount,
                amount_to=target_money_amount,
                comment=payload.comment or f"Повернення боргу ({debt_acc.name})",
                created_at=payload.created_at,
            )
        else:
            # Ми віддаємо борг: переказ З грошового рахунку НА борг
            await transfer_service.create_transfer(
                from_account_id=money_acc.id,
                to_account_id=debt_acc.id,
                user_id=current_user.id,
                amount_from=target_money_amount,
                amount_to=payload.amount,
                comment=payload.comment or f"Погашення боргу ({debt_acc.name})",
                created_at=payload.created_at,
            )

        await session.refresh(debt_acc)
        archived = False
        if debt_acc.balance == Decimal("0.00"):
            debt_acc.is_archived = True
            archived = True
        analytics = AnalyticsService(session)
        await analytics.create_net_worth_snapshot()
        await session.commit()
        return {
            "status": "ok",
            "archived": archived,
            "remaining_balance": float(debt_acc.balance),
            "message": (
                "Борг повністю погашено та автоматично перенесено в архів!"
                if archived
                else f"Внесено платіж. Залишок боргу: {abs(debt_acc.balance)} {debt_acc.currency}."
            ),
        }
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/qif/preview")
async def preview_qif_import(
    _current_user: Annotated[User, Depends(get_current_web_user)],
    file: UploadFile = File(...),  # noqa: B008
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Файл порожній.")

    service = QifImportService(session)
    content = service.decode_bytes(raw_bytes)
    try:
        return await service.build_preview(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import/qif/commit")
async def commit_qif_import(
    current_user: Annotated[User, Depends(get_current_web_user)],
    file: UploadFile = File(...),  # noqa: B008
    target_account_id: int = Form(...),
    project_id: str = Form(""),
    category_map_json: str = Form("{}"),
    account_map_json: str = Form("{}"),
    update_account_balance: bool = Form(False),
    import_adjustments: bool = Form(False),
    skip_duplicate_transfers: bool = Form(True),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Файл порожній.")

    try:
        raw_cat_map: dict = json.loads(category_map_json)
        raw_acc_map: dict = json.loads(account_map_json)
        category_map = {
            str(k): (int(v) if v not in (None, "") else None)
            for k, v in raw_cat_map.items()
        }
        account_map = {
            str(k): (int(v) if v not in (None, "") else None)
            for k, v in raw_acc_map.items()
        }
        parsed_project_id = int(project_id) if project_id.strip() else None
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail="Некоректні параметри мапінгу."
        ) from exc

    service = QifImportService(session)
    content = service.decode_bytes(raw_bytes)
    try:
        return await service.commit_import(
            content=content,
            user_id=current_user.id,
            target_account_id=target_account_id,
            project_id=parsed_project_id,
            category_map=category_map,
            account_map=account_map,
            update_account_balance=update_account_balance,
            import_adjustments=import_adjustments,
            skip_duplicate_transfers=skip_duplicate_transfers,
        )

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
