import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP

from openpyxl import Workbook
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Account,
    AccountType,
    Category,
    NetWorthSnapshot,
    Project,
    Transaction,
    TransactionItem,
    TransactionType,
)
from app.services.currency_service import CurrencyService


@dataclass(slots=True)
class CapitalSummary:
    liquid_cash_uah: Decimal       # Доступні гроші (картки + готівка)
    savings_uah: Decimal           # Накопичення / депозити / ОВДП
    assets_uah: Decimal            # Неліквідні активи (нерухомість, авто)
    receivables_uah: Decimal       # Нам винні (активні дебіторські борги)
    payables_uah: Decimal          # Ми винні (кредиторські борги)
    own_free_funds_uah: Decimal    # Власні вільні кошти (доступні + накопичення - ми винні)
    total_net_worth_uah: Decimal   # Чистий капітал (усі активи + дебіторка - кредиторка)


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.currency_service = CurrencyService(session)

    async def get_capital_summary(
        self,
        user_id: int | None = None,
        include_private: bool = True,
    ) -> CapitalSummary:
        stmt = select(Account).where(Account.is_archived.is_(False))
        if not include_private:
            stmt = stmt.where(Account.is_private.is_(False))
        elif user_id is not None:
            stmt = stmt.where(
                or_(Account.is_private.is_(False), Account.owner_id == user_id)
            )

        result = await self.session.execute(stmt)
        accounts = list(result.scalars().all())

        rates = await self.currency_service.get_cached_rates()
        liquid = Decimal("0.00")
        savings = Decimal("0.00")
        assets = Decimal("0.00")
        receivables = Decimal("0.00")
        payables = Decimal("0.00")

        for acc in accounts:
            rate = rates.get(acc.currency)
            if rate is None:
                rate = await self.currency_service.get_rate_to_uah(acc.currency)
            uah_val = (acc.balance * rate).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            if acc.type in (AccountType.CARD, AccountType.CASH):
                liquid += uah_val
            elif acc.type == AccountType.SAVINGS:
                savings += uah_val
            elif acc.type == AccountType.ASSET:
                assets += uah_val
            elif acc.type == AccountType.DEBT:
                if uah_val > Decimal("0.00"):
                    receivables += uah_val
                elif uah_val < Decimal("0.00"):
                    payables += abs(uah_val)

        own_free = liquid + savings - payables
        net_worth = liquid + savings + assets + receivables - payables

        return CapitalSummary(
            liquid_cash_uah=liquid,
            savings_uah=savings,
            assets_uah=assets,
            receivables_uah=receivables,
            payables_uah=payables,
            own_free_funds_uah=own_free,
            total_net_worth_uah=net_worth,
        )

    async def create_net_worth_snapshot(
        self, snapshot_date: date | None = None
    ) -> NetWorthSnapshot:
        target_date = snapshot_date or date.today()
        summary = await self.get_capital_summary(user_id=None, include_private=True)
        debts_net = summary.receivables_uah - summary.payables_uah

        stmt = select(NetWorthSnapshot).where(
            NetWorthSnapshot.snapshot_date == target_date
        )
        res = await self.session.execute(stmt)
        existing = res.scalar_one_or_none()

        if existing is not None:
            existing.liquid_cash_uah = summary.liquid_cash_uah
            existing.savings_uah = summary.savings_uah
            existing.assets_uah = summary.assets_uah
            existing.debts_net_uah = debts_net
            existing.total_net_worth_uah = summary.total_net_worth_uah
            await self.session.flush()
            return existing

        snapshot = NetWorthSnapshot(
            snapshot_date=target_date,
            liquid_cash_uah=summary.liquid_cash_uah,
            savings_uah=summary.savings_uah,
            assets_uah=summary.assets_uah,
            debts_net_uah=debts_net,
            total_net_worth_uah=summary.total_net_worth_uah,
        )
        self.session.add(snapshot)
        await self.session.flush()
        return snapshot
    
    async def get_filtered_transactions(
        self,
        viewer_user_id: int,
        date_from: date | None = None,
        date_to: date | None = None,
        filter_user_id: int | None = None,
        account_id: int | None = None,
        project_id: int | None = None,
        exclude_projects: bool = False,
        tx_types: list[TransactionType] | None = None,
    ) -> list[Transaction]:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )

        conditions = [
            or_(
                Transaction.account_id.in_(visible_acc_stmt),
                Transaction.to_account_id.in_(visible_acc_stmt),
            )
        ]

        if date_from is not None:
            conditions.append(
                Transaction.created_at >= datetime.combine(date_from, datetime.min.time())
            )
        if date_to is not None:
            conditions.append(
                Transaction.created_at <= datetime.combine(date_to, datetime.max.time())
            )
        if filter_user_id is not None:
            conditions.append(Transaction.user_id == filter_user_id)
        if account_id is not None:
            conditions.append(
                or_(
                    Transaction.account_id == account_id,
                    Transaction.to_account_id == account_id,
                )
            )
        if exclude_projects:
            conditions.append(Transaction.project_id.is_(None))
        elif project_id is not None:
            conditions.append(Transaction.project_id == project_id)

        if tx_types:
            conditions.append(Transaction.type.in_(tx_types))

        stmt = (
            select(Transaction)
            .options(
                selectinload(Transaction.items),
                selectinload(Transaction.account),
                selectinload(Transaction.to_account),
                selectinload(Transaction.user),
            )
            .where(and_(*conditions))
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_project_pnl_and_roi(
        self,
        project_id: int,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> dict:
        proj_stmt = (
            select(Project)
            .options(selectinload(Project.linked_asset))
            .where(Project.id == project_id)
        )
        proj_res = await self.session.execute(proj_stmt)
        project = proj_res.scalar_one_or_none()
        if project is None:
            raise ValueError(f"Project id={project_id} not found.")

        conditions = [
            Transaction.type.in_([TransactionType.INCOME, TransactionType.EXPENSE]),
            or_(
                Transaction.project_id == project_id,
                TransactionItem.project_id == project_id,
            ),
        ]
        if date_from is not None:
            conditions.append(
                Transaction.created_at >= datetime.combine(date_from, datetime.min.time())
            )
        if date_to is not None:
            conditions.append(
                Transaction.created_at <= datetime.combine(date_to, datetime.max.time())
            )

        stmt = (
            select(Transaction.type, TransactionItem.price, Transaction.account_id, Transaction.amount_from, Transaction.base_currency_amount)
            .join(TransactionItem, TransactionItem.transaction_id == Transaction.id)
            .where(and_(*conditions))
        )
        rows = (await self.session.execute(stmt)).all()

        income_uah = Decimal("0.00")
        expense_uah = Decimal("0.00")

        for tx_type, item_price, _acc_id, amount_from, base_amount in rows:
            ratio = (
                (base_amount / amount_from)
                if amount_from and amount_from != Decimal("0.00")
                else Decimal("1.00")
            )
            item_uah = (Decimal(str(item_price)) * ratio).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if tx_type == TransactionType.INCOME:
                income_uah += item_uah
            else:
                expense_uah += item_uah

        net_profit_uah = income_uah - expense_uah
        roi_percent: Decimal | None = None

        if project.linked_asset and project.linked_asset.balance > Decimal("0.00"):
            asset_uah = await self.currency_service.convert_to_uah(
                project.linked_asset.balance, project.linked_asset.currency
            )
            if asset_uah > Decimal("0.00"):
                days_count = 365
                if date_from and date_to and date_to >= date_from:
                    days_count = max((date_to - date_from).days + 1, 1)
                annualized_profit = net_profit_uah * Decimal(365) / Decimal(days_count)
                roi_percent = (annualized_profit / asset_uah * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

        return {
            "project_id": project.id,
            "name": project.name,
            "is_active": project.is_active,
            "income_uah": float(income_uah),
            "expense_uah": float(expense_uah),
            "net_profit_uah": float(net_profit_uah),
            "roi_percent": float(roi_percent) if roi_percent is not None else None,
        }

    async def search_receipt_items(
        self,
        query_text: str,
        viewer_user_id: int,
    ) -> list[dict]:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )
        stmt = (
            select(TransactionItem, Transaction)
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(
                Transaction.account_id.in_(visible_acc_stmt),
                TransactionItem.item_name.ilike(f"%{query_text.strip()}%"),
            )
            .order_by(Transaction.created_at.desc())
            .limit(100)
        )
        rows = (await self.session.execute(stmt)).all()

        return [
            {
                "date": tx.created_at.strftime("%Y-%m-%d"),
                "merchant": tx.merchant or "—",
                "item_name": item.item_name,
                "quantity": float(item.quantity),
                "price": float(item.price),
            }
            for item, tx in rows
        ]

    async def export_transactions_to_excel(
        self,
        transactions: list[Transaction],
    ) -> bytes:
        cat_res = await self.session.execute(select(Category))
        categories = {c.id: c.name for c in cat_res.scalars().all()}

        wb = Workbook()
        ws = wb.active
        ws.title = "Транзакції"

        headers = [
            "ID",
            "Дата",
            "Тип",
            "Рахунок",
            "Валюта",
            "Сума",
            "Еквівалент UAH",
            "Категорії / Позиції",
            "Магазин / Контрагент",
            "Коментар",
            "Учасник",
        ]
        ws.append(headers)

        for tx in transactions:
            items_desc = "; ".join(
                f"{item.item_name} [{categories.get(item.category_id, 'Інше')}]: {item.price}"
                for item in tx.items
            )
            ws.append(
                [
                    tx.id,
                    tx.created_at.strftime("%Y-%m-%d %H:%M"),
                    tx.type.value,
                    tx.account.name if tx.account else "",
                    tx.account.currency if tx.account else "UAH",
                    float(tx.amount_from),
                    float(tx.base_currency_amount),
                    items_desc,
                    tx.merchant or "",
                    tx.comment or "",
                    tx.user.name if tx.user else "",
                ]
            )

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return buf.getvalue()
