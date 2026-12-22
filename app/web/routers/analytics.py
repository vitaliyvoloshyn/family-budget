from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db_session
from app.db.models import (
    Budget,
    ExchangeRate,
    ExchangeRateHistory,
    Project,
    Transaction,
    TransactionType,
    User,
)
from app.services.analytics_service import AnalyticsService
from app.services.currency_service import CurrencyService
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


@router.get("/currencies")
async def get_currencies_overview(
    _current_user: Annotated[User, Depends(get_current_web_user)],
    period: str = Query(default="1m", pattern="^(7d|1m|3m|1y|all)$"),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[dict]:
    currency_service = CurrencyService(session)
    system_codes = sorted(await currency_service.get_system_currencies())

    rates_stmt = select(ExchangeRate).where(
        ExchangeRate.currency_code.in_(system_codes)
    )
    current_rates = {
        r.currency_code: r for r in (await session.execute(rates_stmt)).scalars().all()
    }

    days_map = {"7d": 7, "1m": 30, "3m": 90, "1y": 365, "all": 3650}
    date_from = date.today() - timedelta(days=days_map[period])

    results = []
    for code in system_codes:
        rate_obj = current_rates.get(code)
        if not rate_obj:
            continue

        hist_stmt = (
            select(ExchangeRateHistory)
            .where(
                ExchangeRateHistory.currency_code == code,
                ExchangeRateHistory.rate_date >= date_from,
            )
            .order_by(ExchangeRateHistory.rate_date.asc())
        )
        history_rows = list((await session.execute(hist_stmt)).scalars().all())
        history_points = [
            {
                "date": h.rate_date.isoformat(),
                "rate": float(h.rate_to_uah),
            }
            for h in history_rows
        ]

        current_val = float(rate_obj.rate_to_uah)
        first_val = history_points[0]["rate"] if history_points else current_val
        diff = round(current_val - first_val, 4)
        diff_pct = round((diff / first_val) * 100, 2) if first_val else 0.0

        results.append(
            {
                "currency_code": code,
                "rate_to_uah": current_val,
                "source": rate_obj.source,
                "updated_at": rate_obj.updated_at.isoformat(),
                "change_abs": diff,
                "change_pct": diff_pct,
                "history": history_points,
            }
        )

    return results


@router.post("/currencies/sync")
async def force_sync_currencies(
    _current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    currency_service = CurrencyService(session)
    rates = await currency_service.sync_rates()
    await currency_service.ensure_history_backfilled(days=365)
    await session.commit()
    return {"status": "ok", "synced": {k: float(v) for k, v in rates.items()}}


@router.get("/pnl")
async def get_pnl_analytics(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    exclude_projects: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    now = datetime.now()
    target_year = year or now.year
    target_month = month or now.month
    analytics = AnalyticsService(session)
    return await analytics.get_pnl_report(
        viewer_user_id=current_user.id,
        year=target_year,
        month=target_month,
        exclude_projects=exclude_projects,
    )


@router.get("/category-matrix")
async def get_category_matrix_report(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    tx_type: TransactionType = Query(default=TransactionType.EXPENSE),  # noqa: B008
    exclude_projects: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    target_year = year or datetime.now().year
    analytics = AnalyticsService(session)
    return await analytics.get_category_monthly_matrix(
        viewer_user_id=current_user.id,
        year=target_year,
        tx_type=tx_type,
        exclude_projects=exclude_projects,
    )


@router.get("/top-expenses")
async def get_top_expenses_report(
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    exclude_projects: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    target_year = year or datetime.now().year
    analytics = AnalyticsService(session)
    return await analytics.get_top_expenses_pareto(
        viewer_user_id=current_user.id,
        year=target_year,
        month=month,
        exclude_projects=exclude_projects,
    )


@router.get("/top-expenses/{category_id}/drilldown")
async def get_top_expense_category_drilldown(
    category_id: int,
    current_user: Annotated[User, Depends(get_current_web_user)],
    year: int | None = Query(default=None, ge=2020, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    exclude_projects: bool = Query(default=False),
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    target_year = year or datetime.now().year
    analytics = AnalyticsService(session)
    return await analytics.get_category_drilldown(
        viewer_user_id=current_user.id,
        root_category_id=category_id,
        year=target_year,
        month=month,
        exclude_projects=exclude_projects,
    )
