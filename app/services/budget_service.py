from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Budget,
    Category,
    Transaction,
    TransactionItem,
    TransactionType,
)


@dataclass(slots=True)
class CategoryBudgetStatus:
    category_id: int
    category_name: str
    period: str
    planned: Decimal
    spent: Decimal
    remaining: Decimal
    percent_used: Decimal


class BudgetService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_category_status(
        self,
        category_id: int,
        period: str | None = None,
    ) -> CategoryBudgetStatus | None:
        target_period = period or datetime.now().strftime("%Y-%m")
        year, month = map(int, target_period.split("-"))

        cat_stmt = select(Category).where(Category.id == category_id)
        cat_res = await self.session.execute(cat_stmt)
        category = cat_res.scalar_one_or_none()
        if category is None:
            return None

        root_category_id = category.parent_id or category.id
        root_stmt = select(Category).where(Category.id == root_category_id)
        root_res = await self.session.execute(root_stmt)
        root_category = root_res.scalar_one()

        budget_stmt = select(Budget).where(
            Budget.category_id == root_category_id,
            Budget.period == target_period,
        )
        budget_res = await self.session.execute(budget_stmt)
        budget = budget_res.scalar_one_or_none()
        if budget is None or budget.planned_amount <= Decimal("0.00"):
            return None

        sub_ids_stmt = select(Category.id).where(
            or_(Category.id == root_category_id, Category.parent_id == root_category_id)
        )

        spent_stmt = (
            select(func.coalesce(func.sum(TransactionItem.price), Decimal("0.00")))
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(
                Transaction.type == TransactionType.EXPENSE,
                TransactionItem.category_id.in_(sub_ids_stmt),
                extract("year", Transaction.created_at) == year,
                extract("month", Transaction.created_at) == month,
            )
        )
        spent_res = await self.session.execute(spent_stmt)
        spent = Decimal(str(spent_res.scalar_one()))

        remaining = budget.planned_amount - spent
        percent_used = (spent / budget.planned_amount * Decimal("100")).quantize(
            Decimal("0.1")
        )

        return CategoryBudgetStatus(
            category_id=root_category.id,
            category_name=root_category.name,
            period=target_period,
            planned=budget.planned_amount,
            spent=spent,
            remaining=remaining,
            percent_used=percent_used,
        )
