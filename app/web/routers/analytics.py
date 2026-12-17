from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db_session
from app.db.models import Budget, Project, Transaction, TransactionType, User
from app.services.analytics_service import AnalyticsService
from app.web.routers.auth import get_current_web_user

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/transactions")
async def list_transactions(
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    date_from: date | None = Query(default=None),  # noqa: B008
    date_to: date | None = Query(default=None),  # noqa: B008
    filter_user_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    project_id: int | None = Query(default=None),
    exclude_projects: bool = Query(default=False),
) -> list[dict]:
    analytics = AnalyticsService(session)
    txs = await analytics.get_filtered_transactions(
        viewer_user_id=current_user.id,
        date_from=date_from,
        date_to=date_to,
        filter_user_id=filter_user_id,
        account_id=account_id,
        project_id=project_id,
        exclude_projects=exclude_projects,
    )
    return [
        {
            "id": tx.id,
            "type": tx.type.value,
            "created_at": tx.created_at.isoformat(),
            "account_name": tx.account.name if tx.account else "",
            "currency": tx.account.currency if tx.account else "UAH",
            "amount_from": float(tx.amount_from),
            "base_currency_amount": float(tx.base_currency_amount),
            "merchant": tx.merchant,
            "comment": tx.comment,
            "user_name": tx.user.name if tx.user else "",
            "items": [
                {
                    "id": item.id,
                    "item_name": item.item_name,
                    "price": float(item.price),
                    "category_id": item.category_id,
                }
                for item in tx.items
            ],
        }
        for tx in txs
    ]


@router.get("/projects")
async def list_projects_with_pnl(
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    date_from: date | None = Query(default=None),  # noqa: B008
    date_to: date | None = Query(default=None),  # noqa: B008
) -> list[dict]:
    analytics = AnalyticsService(session)
    projects = list((await session.execute(select(Project))).scalars().all())
    results = []
    for p in projects:
        pnl = await analytics.get_project_pnl_and_roi(
            project_id=p.id, date_from=date_from, date_to=date_to
        )
        results.append(pnl)
    return results


@router.get("/search-items")
async def search_items(
    current_user: Annotated[User, Depends(get_current_web_user)],
    q: str = Query(min_length=2),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[dict]:
    analytics = AnalyticsService(session)
    return await analytics.search_receipt_items(
        query_text=q, viewer_user_id=current_user.id
    )


@router.get("/export.xlsx")
async def export_excel(
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
    date_from: date | None = Query(default=None),  # noqa: B008
    date_to: date | None = Query(default=None),  # noqa: B008
    project_id: int | None = Query(default=None),
    exclude_projects: bool = Query(default=False),
) -> Response:
    analytics = AnalyticsService(session)
    txs = await analytics.get_filtered_transactions(
        viewer_user_id=current_user.id,
        date_from=date_from,
        date_to=date_to,
        project_id=project_id,
        exclude_projects=exclude_projects,
    )
    xlsx_bytes = await analytics.export_transactions_to_excel(txs)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="family_budget.xlsx"'},
    )


@router.get("/yearly")
async def get_yearly_analytics(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    target_year = year or datetime.now().year
    start_dt = datetime(target_year, 1, 1)
    end_dt = datetime(target_year + 1, 1, 1)

    stmt = (
        select(
            func.extract("month", Transaction.created_at).label("month"),
            Transaction.type,
            func.coalesce(func.sum(Transaction.base_currency_amount), 0).label("total"),
        )
        .where(
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
            Transaction.type.in_([TransactionType.INCOME, TransactionType.EXPENSE]),
        )
        .group_by(func.extract("month", Transaction.created_at), Transaction.type)
    )
    rows = (await session.execute(stmt)).all()

    month_names = [
        "Січ",
        "Лют",
        "Бер",
        "Кві",
        "Тра",
        "Чер",
        "Лип",
        "Сер",
        "Вер",
        "Жов",
        "Лис",
        "Гру",
    ]
    monthly = {
        m: {"month": m, "label": month_names[m - 1], "income": 0.0, "expense": 0.0}
        for m in range(1, 13)
    }

    for row in rows:
        m_idx = int(row.month)
        val = round(float(row.total), 2)
        if row.type == TransactionType.INCOME:
            monthly[m_idx]["income"] = val
        elif row.type == TransactionType.EXPENSE:
            monthly[m_idx]["expense"] = val

    months_list = []
    total_income = 0.0
    total_expense = 0.0
    for m in range(1, 13):
        item = monthly[m]
        inc = item["income"]
        exp = item["expense"]
        total_income += inc
        total_expense += exp
        months_list.append(
            {
                "month": m,
                "label": item["label"],
                "income": inc,
                "expense": exp,
                "savings": round(inc - exp, 2),
            }
        )

    return {
        "year": target_year,
        "total_income": round(total_income, 2),
        "total_expense": round(total_expense, 2),
        "net_savings": round(total_income - total_expense, 2),
        "months": months_list,
    }


@router.get("/budgets")
async def get_monthly_budgets(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[dict]:
    now = datetime.now()
    target_year = year or now.year
    target_month = month or now.month
    period_str = f"{target_year:04d}-{target_month:02d}"

    stmt = select(Budget).where(Budget.period == period_str)
    budgets = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": b.id,
            "category_id": b.category_id,
            "period": b.period,
            "limit_amount": float(b.planned_amount),
            "rollover": b.rollover,
        }
        for b in budgets
    ]
