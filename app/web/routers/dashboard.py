from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Account,
    AccountType,
    Category,
    Goal,
    NetWorthSnapshot,
    Project,
    RecurringPayment,
    TransactionType,
    User,
)
from app.db.base import get_db_session
from app.services.analytics_service import AnalyticsService
from app.services.transaction_service import (
    TransactionCreateInput,
    TransactionItemInput,
    TransactionService,
)
from app.web.routers.auth import get_current_webapp_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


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


@router.get("/overview")
async def get_overview(
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict:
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
        .limit(60)
    )
    snapshots = list((await session.execute(snap_stmt)).scalars().all())

    goals = list((await session.execute(select(Goal))).scalars().all())
    projects = list(
        (await session.execute(select(Project).where(Project.is_active.is_(True))))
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

    return {
        "user": {"id": current_user.id, "name": current_user.name, "role": current_user.role.value},
        "capital": {
            "liquid_cash_uah": float(capital.liquid_cash_uah),
            "savings_uah": float(capital.savings_uah),
            "assets_uah": float(capital.assets_uah),
            "receivables_uah": float(capital.receivables_uah),
            "payables_uah": float(capital.payables_uah),
            "own_free_funds_uah": float(capital.own_free_funds_uah),
            "total_net_worth_uah": float(capital.total_net_worth_uah),
        },
        "accounts": [
            {
                "id": a.id,
                "name": a.name,
                "type": a.type.value,
                "currency": a.currency,
                "balance": float(a.balance),
                "is_private": a.is_private,
                "due_date": a.due_date.isoformat() if a.due_date else None, # type: ignore
            }
            for a in accounts
        ],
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
        "projects": [{"id": p.id, "name": p.name} for p in projects],
        "categories": [
            {"id": c.id, "name": c.name, "parent_id": c.parent_id, "type": c.type.value}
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
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    tx_service = TransactionService(session)
    items: list[TransactionItemInput] = []
    if payload.tx_type in (TransactionType.EXPENSE, TransactionType.INCOME):
        items.append(
            TransactionItemInput(
                item_name=payload.comment or payload.merchant or "Операція з WebApp",
                price=payload.amount_from,
                category_id=payload.category_id,
                project_id=payload.project_id,
            )
        )

    try:
        tx_data = TransactionCreateInput(
            account_id=payload.account_id,
            user_id=current_user.id,
            tx_type=payload.tx_type,
            amount=payload.amount_from,
            items=items,
            to_account_id=payload.to_account_id,
            amount_to=payload.amount_to,
            project_id=payload.project_id,
            merchant=payload.merchant,
            comment=payload.comment,
            created_at=payload.created_at,
        )
        tx = await tx_service.create_transaction(tx_data)
        await session.commit()
        return {"status": "ok", "transaction_id": tx.id}
    except Exception as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/debts")
async def create_debt(
    payload: DebtCreatePayload,
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    signed_amount = (
        abs(payload.amount) if payload.direction == "receivable" else -abs(payload.amount)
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
        tx_service = TransactionService(session)
        if payload.direction == "receivable":
            tx_data = TransactionCreateInput(
                account_id=payload.linked_account_id,
                user_id=current_user.id,
                tx_type=TransactionType.TRANSFER,
                amount=abs(payload.amount),
                items=[],
                to_account_id=debt_acc.id,
                comment=f"Позика для {payload.counterparty_name}",
            )
        else:
            tx_data = TransactionCreateInput(
                account_id=debt_acc.id,
                user_id=current_user.id,
                tx_type=TransactionType.TRANSFER,
                amount=abs(payload.amount),
                items=[],
                to_account_id=payload.linked_account_id,
                comment=f"Отримано позику від {payload.counterparty_name}",
            )
        await tx_service.create_transaction(tx_data)
    else:
        debt_acc.balance = signed_amount

    await session.commit()
    return {"status": "ok", "debt_account_id": debt_acc.id}

@router.post("/goals")
async def create_goal(
    payload: GoalCreatePayload,
    _current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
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
