from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Project, TransactionType, User
from app.db.base import get_db_session
from app.services.analytics_service import AnalyticsService
from app.web.routers.auth import get_current_webapp_user

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/transactions")
async def list_transactions(
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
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
    _current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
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
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    q: str = Query(min_length=2),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    analytics = AnalyticsService(session)
    return await analytics.search_receipt_items(query_text=q, viewer_user_id=current_user.id)


@router.get("/export.xlsx")
async def export_excel(
    current_user: Annotated[User, Depends(get_current_webapp_user)],
    session: AsyncSession = Depends(get_db_session),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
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
