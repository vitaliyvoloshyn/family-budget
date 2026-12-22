import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from openpyxl import Workbook
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Account,
    AccountType,
    Budget,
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
    liquid_cash_uah: Decimal  # Доступні гроші (картки + готівка)
    savings_uah: Decimal  # Накопичення / депозити / ОВДП
    assets_uah: Decimal  # Неліквідні активи (нерухомість, авто)
    receivables_uah: Decimal  # Нам винні (активні дебіторські борги)
    payables_uah: Decimal  # Ми винні (кредиторські борги)
    own_free_funds_uah: Decimal  # Власні вільні кошти (доступні + накопичення)
    total_net_worth_uah: Decimal  # Чистий капітал (усі активи + дебіторка - кредиторка)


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

        own_free = liquid + savings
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

    async def backfill_net_worth_history(self, days: int = 365) -> None:
        """Відновлює історію чистого капіталу назад по транзакціях, якщо знімків ще мало."""
        from app.db.models import ExchangeRateHistory

        count_stmt = select(func.count(NetWorthSnapshot.id))
        existing_count = (await self.session.execute(count_stmt)).scalar_one()
        if existing_count >= 5:
            return

        # Очищаємо поодинокі старі записи, щоб не було конфлікту унікальності snapshot_date
        if existing_count > 0:
            old_snaps = (
                (await self.session.execute(select(NetWorthSnapshot))).scalars().all()
            )
            for s in old_snaps:
                await self.session.delete(s)
            await self.session.flush()

        acc_stmt = select(Account).where(Account.is_archived.is_(False))
        accounts = list((await self.session.execute(acc_stmt)).scalars().all())
        if not accounts:
            return

        running_bal = {a.id: a.balance for a in accounts}
        acc_meta = {a.id: a for a in accounts}

        today = date.today()
        start_date = today - timedelta(days=days)

        # Завантажуємо транзакції за період
        tx_stmt = (
            select(Transaction)
            .where(
                Transaction.created_at
                >= datetime.combine(start_date, datetime.min.time())
            )
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        )
        txs = list((await self.session.execute(tx_stmt)).scalars().all())

        txs_by_date: dict[date, list[Transaction]] = defaultdict(list)
        for tx in txs:
            txs_by_date[tx.created_at.date()].append(tx)

        # Завантажуємо історичні та поточні курси валют
        current_rates = await self.currency_service.get_cached_rates()
        hist_stmt = select(ExchangeRateHistory).where(
            ExchangeRateHistory.rate_date >= start_date
        )
        hist_rows = (await self.session.execute(hist_stmt)).scalars().all()
        rates_by_cur_date: dict[str, dict[date, Decimal]] = defaultdict(dict)
        for h in hist_rows:
            rates_by_cur_date[h.currency_code][h.rate_date] = h.rate_to_uah

        def get_rate_on_date(cur: str, dt: date) -> Decimal:
            if cur == "UAH":
                return Decimal("1.0000")
            cur_hist = rates_by_cur_date.get(cur, {})
            # Шукаємо точну дату або найближчу за 3 дні назад (враховуючи step=3)
            for back in range(4):
                check_dt = dt - timedelta(days=back)
                if check_dt in cur_hist:
                    return cur_hist[check_dt]
            return current_rates.get(cur, Decimal("1.0000"))

        # Проходимо по днях назад і зберігаємо знімок на кінець кожного дня
        for offset in range(days + 1):
            curr_date = today - timedelta(days=offset)
            liquid = savings = assets = receivables = payables = Decimal("0.00")

            for acc_id, bal in running_bal.items():
                acc = acc_meta[acc_id]
                rate = get_rate_on_date(acc.currency, curr_date)
                uah_val = (bal * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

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

            debts_net = receivables - payables
            net_worth = liquid + savings + assets + debts_net

            self.session.add(
                NetWorthSnapshot(
                    snapshot_date=curr_date,
                    liquid_cash_uah=liquid,
                    savings_uah=savings,
                    assets_uah=assets,
                    debts_net_uah=debts_net,
                    total_net_worth_uah=net_worth,
                )
            )

            # Відкочуємо транзакції цього дня
            for tx in txs_by_date.get(curr_date, []):
                if tx.type == TransactionType.EXPENSE and tx.account_id in running_bal:
                    running_bal[tx.account_id] += tx.amount_from
                elif tx.type == TransactionType.INCOME and tx.account_id in running_bal:
                    running_bal[tx.account_id] -= tx.amount_from
                elif tx.type == TransactionType.TRANSFER:
                    if tx.account_id in running_bal:
                        running_bal[tx.account_id] += tx.amount_from
                    if tx.to_account_id and tx.to_account_id in running_bal:
                        running_bal[tx.to_account_id] -= tx.amount_to or tx.amount_from

        await self.session.flush()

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
                Transaction.created_at
                >= datetime.combine(date_from, datetime.min.time())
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
                Transaction.created_at
                >= datetime.combine(date_from, datetime.min.time())
            )
        if date_to is not None:
            conditions.append(
                Transaction.created_at <= datetime.combine(date_to, datetime.max.time())
            )

        stmt = (
            select(
                Transaction.type,
                TransactionItem.price,
                Transaction.account_id,
                Transaction.amount_from,
                Transaction.base_currency_amount,
            )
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
                roi_percent = (annualized_profit / asset_uah * Decimal(100)).quantize(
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
        ws.title = "Транзакції"  # type: ignore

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
        ws.append(headers)  # type: ignore

        for tx in transactions:
            items_desc = "; ".join(
                f"{item.item_name} [{categories.get(item.category_id, 'Інше')}]: {item.price}"
                for item in tx.items
            )
            ws.append(  # type: ignore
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

    async def get_pnl_report(
        self,
        viewer_user_id: int,
        year: int,
        month: int,
        exclude_projects: bool = False,
    ) -> dict:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )

        # Завантажуємо поточний рік та грудень попереднього року (для MoM січня)
        prev_year = year - 1
        start_dt = datetime(prev_year, 1, 1)
        end_dt = datetime(year + 1, 1, 1)

        conditions = [
            Transaction.account_id.in_(visible_acc_stmt),
            Transaction.type.in_([TransactionType.INCOME, TransactionType.EXPENSE]),
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
        ]
        if exclude_projects:
            conditions.append(Transaction.project_id.is_(None))

        stmt = (
            select(Transaction)
            .options(selectinload(Transaction.items))
            .where(and_(*conditions))
        )
        txs = list((await self.session.execute(stmt)).scalars().all())

        # Структура: agg[year][month] = {"income": Decimal, "expense": Decimal}
        agg: dict[int, dict[int, dict[str, Decimal]]] = {
            prev_year: {
                m: {"income": Decimal("0.00"), "expense": Decimal("0.00")}
                for m in range(1, 13)
            },
            year: {
                m: {"income": Decimal("0.00"), "expense": Decimal("0.00")}
                for m in range(1, 13)
            },
        }

        for tx in txs:
            y = tx.created_at.year
            m = tx.created_at.month

            if exclude_projects and tx.items:
                # Виключаємо окремі позиції чека, прив'язані до проєкту
                ratio = (
                    (tx.base_currency_amount / tx.amount_from)
                    if tx.amount_from and tx.amount_from != Decimal("0.00")
                    else Decimal("1.00")
                )
                amount_uah = sum(
                    (
                        (it.price * ratio).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        )
                        for it in tx.items
                        if it.project_id is None
                    ),
                    Decimal("0.00"),
                )
            else:
                amount_uah = tx.base_currency_amount

            if tx.type == TransactionType.INCOME:
                agg[y][m]["income"] += amount_uah
            else:
                agg[y][m]["expense"] += amount_uah

        # План по бюджетах на обраний місяць
        period_str = f"{year:04d}-{month:02d}"
        budget_stmt = select(Budget).where(Budget.period == period_str)
        budgets = list((await self.session.execute(budget_stmt)).scalars().all())
        planned_expense = sum((b.planned_amount for b in budgets), Decimal("0.00"))

        def calc_rate(inc: Decimal, exp: Decimal) -> float:
            if inc <= Decimal("0.00"):
                return 0.0
            return round(float((inc - exp) / inc * Decimal(100)), 1)

        def calc_pct_change(curr: Decimal, prev: Decimal) -> float | None:
            if prev <= Decimal("0.00"):
                return None
            return round(float((curr - prev) / prev * Decimal(100)), 1)

        # 1. Метрики обраного місяця та порівняння MoM
        cur_m = agg[year][month]
        prev_m_year, prev_m_num = (prev_year, 12) if month == 1 else (year, month - 1)
        prev_m = agg[prev_m_year][prev_m_num]

        m_inc = cur_m["income"]
        m_exp = cur_m["expense"]
        m_net = m_inc - m_exp

        # 2. Річні підсумки та порівняння YoY
        y_inc = sum((agg[year][m]["income"] for m in range(1, 13)), Decimal("0.00"))
        y_exp = sum((agg[year][m]["expense"] for m in range(1, 13)), Decimal("0.00"))
        y_net = y_inc - y_exp

        py_inc = sum(
            (agg[prev_year][m]["income"] for m in range(1, 13)), Decimal("0.00")
        )
        py_exp = sum(
            (agg[prev_year][m]["expense"] for m in range(1, 13)), Decimal("0.00")
        )

        # 3. Помісячна розбивка за обраний рік
        month_names = [
            "Січень",
            "Лютий",
            "Березень",
            "Квітень",
            "Травень",
            "Червень",
            "Липень",
            "Серпень",
            "Вересень",
            "Жовтень",
            "Листопад",
            "Грудень",
        ]
        short_names = [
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

        months_breakdown = []
        for m in range(1, 13):
            inc = agg[year][m]["income"]
            exp = agg[year][m]["expense"]
            net = inc - exp
            p_y, p_m = (prev_year, 12) if m == 1 else (year, m - 1)
            prev_exp_m = agg[p_y][p_m]["expense"]

            months_breakdown.append(
                {
                    "month": m,
                    "label": short_names[m - 1],
                    "full_name": month_names[m - 1],
                    "income": float(inc),
                    "expense": float(exp),
                    "net_savings": float(net),
                    "savings_rate": calc_rate(inc, exp),
                    "expense_mom_pct": calc_pct_change(exp, prev_exp_m),
                }
            )

        return {
            "year": year,
            "month": month,
            "exclude_projects": exclude_projects,
            "monthly": {
                "income": float(m_inc),
                "expense": float(m_exp),
                "net_savings": float(m_net),
                "savings_rate": calc_rate(m_inc, m_exp),
                "income_mom_pct": calc_pct_change(m_inc, prev_m["income"]),
                "expense_mom_pct": calc_pct_change(m_exp, prev_m["expense"]),
                "budget_planned": float(planned_expense),
                "budget_diff": float(planned_expense - m_exp)
                if planned_expense > 0
                else None,
            },
            "yearly": {
                "income": float(y_inc),
                "expense": float(y_exp),
                "net_savings": float(y_net),
                "savings_rate": calc_rate(y_inc, y_exp),
                "income_yoy_pct": calc_pct_change(y_inc, py_inc),
                "expense_yoy_pct": calc_pct_change(y_exp, py_exp),
            },
            "months": months_breakdown,
        }

    async def get_category_monthly_matrix(
        self,
        viewer_user_id: int,
        year: int,
        tx_type: TransactionType = TransactionType.EXPENSE,
        exclude_projects: bool = False,
    ) -> dict:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )

        start_dt = datetime(year, 1, 1)
        end_dt = datetime(year + 1, 1, 1)

        conditions = [
            Transaction.account_id.in_(visible_acc_stmt),
            Transaction.type == tx_type,
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
        ]
        if exclude_projects:
            conditions.append(Transaction.project_id.is_(None))
            conditions.append(TransactionItem.project_id.is_(None))

        stmt = (
            select(
                TransactionItem.category_id,
                Transaction.created_at,
                TransactionItem.price,
                Transaction.amount_from,
                Transaction.base_currency_amount,
            )
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(and_(*conditions))
        )
        rows = (await self.session.execute(stmt)).all()

        # Завантажуємо всі категорії для побудови дерева
        cat_stmt = select(Category)
        all_cats = list((await self.session.execute(cat_stmt)).scalars().all())
        cat_map = {c.id: c for c in all_cats}

        # Прямі суми по category_id та місяцю: direct[cat_id][1..12]
        direct: dict[int, list[Decimal]] = defaultdict(
            lambda: [Decimal("0.00") for _ in range(12)]
        )

        for cat_id, created_at, item_price, amount_from, base_amount in rows:
            ratio = (
                (base_amount / amount_from)
                if amount_from and amount_from != Decimal("0.00")
                else Decimal("1.00")
            )
            uah_val = (Decimal(str(item_price)) * ratio).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            m_idx = created_at.month - 1
            direct[cat_id][m_idx] += uah_val

        # Знаходимо всі категорії, які мають операції або є батьками для активних підкатегорій
        active_ids: set[int] = set(direct.keys())
        for cid in list(active_ids):
            curr = cat_map.get(cid)
            while curr and curr.parent_id:
                active_ids.add(curr.parent_id)
                curr = cat_map.get(curr.parent_id)

        children_map: dict[int | None, list[Category]] = defaultdict(list)
        for cid in active_ids:
            cat = cat_map.get(cid)
            if cat:
                children_map[cat.parent_id].append(cat)

        for pid in children_map:  # noqa: PLC0206
            children_map[pid].sort(key=lambda c: c.name.lower())

        def build_node(cat: Category, level: int = 0) -> dict:
            child_nodes = [
                build_node(ch, level + 1) for ch in children_map.get(cat.id, [])
            ]
            months_sum = list(direct[cat.id])
            for ch in child_nodes:
                for i in range(12):
                    months_sum[i] += Decimal(str(ch["months"][i]))

            total_year = sum(months_sum, Decimal("0.00"))
            active_months_cnt = sum(1 for v in months_sum if v > Decimal("0.00"))
            avg_monthly = (
                (total_year / Decimal(active_months_cnt)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if active_months_cnt > 0
                else Decimal("0.00")
            )

            return {
                "id": cat.id,
                "parent_id": cat.parent_id,
                "name": cat.name,
                "icon": cat.icon or "📁",
                "level": level,
                "has_children": len(child_nodes) > 0,
                "months": [float(v) for v in months_sum],
                "total": float(total_year),
                "avg": float(avg_monthly),
                "children": child_nodes,
            }

        root_cats = children_map.get(None, [])
        tree = [build_node(rc, 0) for rc in root_cats]
        tree.sort(key=lambda n: n["total"], reverse=True)

        # Розгортаємо дерево у плоский список рядків для зручного рендеру
        flat_rows: list[dict] = []

        def flatten(nodes: list[dict]) -> None:
            nodes.sort(key=lambda n: n["total"], reverse=True)
            for n in nodes:
                ch = n.pop("children")
                flat_rows.append(n)
                if ch:
                    flatten(ch)

        flatten(tree)

        monthly_totals = [0.0 for _ in range(12)]
        for r in flat_rows:
            if r["level"] == 0:
                for i in range(12):
                    monthly_totals[i] = round(monthly_totals[i] + r["months"][i], 2)

        grand_total = round(sum(monthly_totals), 2)
        active_all_m = sum(1 for v in monthly_totals if v > 0)
        grand_avg = round(grand_total / active_all_m, 2) if active_all_m > 0 else 0.0

        return {
            "year": year,
            "type": tx_type.value,
            "exclude_projects": exclude_projects,
            "rows": flat_rows,
            "monthly_totals": monthly_totals,
            "grand_total": grand_total,
            "grand_avg": grand_avg,
        }

    async def get_top_expenses_pareto(
        self,
        viewer_user_id: int,
        year: int,
        month: int | None = None,
        exclude_projects: bool = False,
    ) -> dict:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )

        if month is not None:
            start_dt = datetime(year, month, 1)
            end_dt = (
                datetime(year + 1, 1, 1)
                if month == 12
                else datetime(year, month + 1, 1)
            )
        else:
            start_dt = datetime(year, 1, 1)
            end_dt = datetime(year + 1, 1, 1)

        base_conditions = [
            Transaction.account_id.in_(visible_acc_stmt),
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
        ]
        if exclude_projects:
            base_conditions.append(Transaction.project_id.is_(None))
            base_conditions.append(TransactionItem.project_id.is_(None))

        # 1. Загальний дохід за період (для розрахунку % від доходу)
        inc_stmt = (
            select(
                TransactionItem.price,
                Transaction.amount_from,
                Transaction.base_currency_amount,
            )
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(and_(*base_conditions, Transaction.type == TransactionType.INCOME))
        )
        inc_rows = (await self.session.execute(inc_stmt)).all()
        total_income = Decimal("0.00")
        for item_price, amount_from, base_amount in inc_rows:
            ratio = (
                (base_amount / amount_from)
                if amount_from and amount_from != Decimal("0.00")
                else Decimal("1.00")
            )
            total_income += (Decimal(str(item_price)) * ratio).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

        # 2. Витрати по категоріях
        exp_stmt = (
            select(
                TransactionItem.category_id,
                TransactionItem.price,
                Transaction.amount_from,
                Transaction.base_currency_amount,
                Transaction.id,
            )
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(and_(*base_conditions, Transaction.type == TransactionType.EXPENSE))
        )
        exp_rows = (await self.session.execute(exp_stmt)).all()

        cat_stmt = select(Category)
        cat_map = {
            c.id: c for c in (await self.session.execute(cat_stmt)).scalars().all()
        }

        # Групуємо за кореневою категорією, щоб бачити реальні великі статті витрат
        root_totals: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
        root_tx_ids: dict[int, set[int]] = defaultdict(set)

        for cat_id, item_price, amount_from, base_amount, tx_id in exp_rows:
            ratio = (
                (base_amount / amount_from)
                if amount_from and amount_from != Decimal("0.00")
                else Decimal("1.00")
            )
            uah_val = (Decimal(str(item_price)) * ratio).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            # Піднімаємось до батьківської (кореневої) категорії
            curr = cat_map.get(cat_id)
            root_id = cat_id
            while curr and curr.parent_id:
                root_id = curr.parent_id
                curr = cat_map.get(curr.parent_id)

            root_totals[root_id] += uah_val
            root_tx_ids[root_id].add(tx_id)

        total_expense = sum(root_totals.values(), Decimal("0.00"))
        sorted_cats = sorted(root_totals.items(), key=lambda x: x[1], reverse=True)

        items_out = []
        cumulative_uah = Decimal("0.00")

        for cid, amount in sorted_cats:
            if amount <= Decimal("0.00"):
                continue
            cumulative_uah += amount
            cat = cat_map.get(cid)
            share_exp = (
                round(float(amount / total_expense * Decimal(100)), 1)
                if total_expense > Decimal("0.00")
                else 0.0
            )
            share_inc = (
                round(float(amount / total_income * Decimal(100)), 1)
                if total_income > Decimal("0.00")
                else None
            )
            cum_pct = (
                round(float(cumulative_uah / total_expense * Decimal(100)), 1)
                if total_expense > Decimal("0.00")
                else 0.0
            )

            items_out.append(
                {
                    "category_id": cid,
                    "name": cat.name if cat else "Без категорії",
                    "icon": (cat.icon or "📁") if cat else "📁",
                    "amount_uah": float(amount),
                    "tx_count": len(root_tx_ids[cid]),
                    "share_expense_pct": share_exp,
                    "share_income_pct": share_inc,
                    "cumulative_pct": cum_pct,
                    "is_pareto_80": cum_pct <= 80.0 or len(items_out) == 0,
                }
            )

        return {
            "year": year,
            "month": month,
            "total_expense_uah": float(total_expense),
            "total_income_uah": float(total_income),
            "categories": items_out,
        }

    async def get_category_drilldown(
        self,
        viewer_user_id: int,
        root_category_id: int,
        year: int,
        month: int | None = None,
        exclude_projects: bool = False,
    ) -> dict:
        visible_acc_stmt = select(Account.id).where(
            or_(Account.is_private.is_(False), Account.owner_id == viewer_user_id)
        )

        # Збираємо ID самої категорії та всіх її підкатегорій
        all_cats = list((await self.session.execute(select(Category))).scalars().all())
        cat_map = {c.id: c for c in all_cats}
        target_ids = {root_category_id}
        added = True
        while added:
            added = False
            for c in all_cats:
                if c.parent_id in target_ids and c.id not in target_ids:
                    target_ids.add(c.id)
                    added = True

        if month is not None:
            start_dt = datetime(year, month, 1)
            end_dt = (
                datetime(year + 1, 1, 1)
                if month == 12
                else datetime(year, month + 1, 1)
            )
        else:
            start_dt = datetime(year, 1, 1)
            end_dt = datetime(year + 1, 1, 1)

        conditions = [
            Transaction.account_id.in_(visible_acc_stmt),
            Transaction.type == TransactionType.EXPENSE,
            Transaction.created_at >= start_dt,
            Transaction.created_at < end_dt,
            TransactionItem.category_id.in_(target_ids),
        ]
        if exclude_projects:
            conditions.append(Transaction.project_id.is_(None))
            conditions.append(TransactionItem.project_id.is_(None))

        stmt = (
            select(
                Transaction.merchant,
                Transaction.comment,
                TransactionItem.item_name,
                TransactionItem.category_id,
                TransactionItem.price,
                Transaction.amount_from,
                Transaction.base_currency_amount,
            )
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(and_(*conditions))
        )
        rows = (await self.session.execute(stmt)).all()

        by_merchant: dict[str, dict] = defaultdict(
            lambda: {"amount": Decimal("0.00"), "count": 0}
        )
        by_item: dict[str, dict] = defaultdict(
            lambda: {"amount": Decimal("0.00"), "count": 0}
        )
        by_subcat: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
        total_uah = Decimal("0.00")

        for (
            merchant,
            comment,
            item_name,
            cid,
            item_price,
            amount_from,
            base_amount,
        ) in rows:
            ratio = (
                (base_amount / amount_from)
                if amount_from and amount_from != Decimal("0.00")
                else Decimal("1.00")
            )
            uah_val = (Decimal(str(item_price)) * ratio).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            total_uah += uah_val
            by_subcat[cid] += uah_val

            m_key = (merchant or comment or "Не вказано").strip()
            by_merchant[m_key]["amount"] += uah_val
            by_merchant[m_key]["count"] += 1

            i_key = (item_name or comment or merchant or "Без назви").strip()
            by_item[i_key]["amount"] += uah_val
            by_item[i_key]["count"] += 1

        top_merchants = [
            {"name": k, "amount_uah": float(v["amount"]), "count": v["count"]}
            for k, v in sorted(
                by_merchant.items(), key=lambda x: x[1]["amount"], reverse=True
            )[:10]
        ]
        top_items = [
            {"name": k, "amount_uah": float(v["amount"]), "count": v["count"]}
            for k, v in sorted(
                by_item.items(), key=lambda x: x[1]["amount"], reverse=True
            )[:10]
        ]
        subcategories = [
            {
                "name": cat_map[cid].name if cid in cat_map else "Інше",
                "icon": cat_map[cid].icon if cid in cat_map else "📁",
                "amount_uah": float(amt),
            }
            for cid, amt in sorted(by_subcat.items(), key=lambda x: x[1], reverse=True)
        ]

        root_cat = cat_map.get(root_category_id)
        return {
            "category_id": root_category_id,
            "category_name": root_cat.name if root_cat else "Категорія",
            "category_icon": (root_cat.icon or "📁") if root_cat else "📁",
            "total_uah": float(total_uah),
            "subcategories": subcategories,
            "top_merchants": top_merchants,
            "top_items": top_items,
        }
