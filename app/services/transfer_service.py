from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Account,
    AccountType,
    DebtDetail,
    DebtStatus,
    Transaction,
    TransactionItem,
    TransactionType,
)
from app.services.currency_service import CurrencyService


class TransferService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.currency_service = CurrencyService(session)

    async def create_transfer(
        self,
        from_account_id: int,
        to_account_id: int,
        user_id: int,
        amount_from: Decimal,
        amount_to: Decimal | None = None,
        comment: str | None = None,
        created_at: datetime | None = None,
    ) -> Transaction:
        if from_account_id == to_account_id:
            raise ValueError("Source and destination accounts must be different.")
        if amount_from <= Decimal("0.00"):
            raise ValueError("Transfer amount_from must be positive.")

        from_acc = await self._get_account_or_raise(from_account_id)
        to_acc = await self._get_account_or_raise(to_account_id)

        if from_acc.currency == to_acc.currency:
            resolved_amount_to = amount_from
        else:
            if amount_to is None or amount_to <= Decimal("0.00"):
                raise ValueError("Multicurrency transfer requires positive amount_to.")
            resolved_amount_to = amount_to

        base_amount = await self.currency_service.convert_to_uah(
            amount_from, from_acc.currency
        )

        tx = Transaction(
            account_id=from_acc.id,
            to_account_id=to_acc.id,
            user_id=user_id,
            type=TransactionType.TRANSFER,
            amount_from=amount_from,
            amount_to=resolved_amount_to,
            base_currency_amount=base_amount,
            comment=comment.strip() if comment else None,
            created_at=created_at or datetime.now(),
        )
        self.session.add(tx)

        from_acc.balance -= amount_from
        to_acc.balance += resolved_amount_to

        await self._sync_debt_status(from_acc)
        await self._sync_debt_status(to_acc)

        await self.session.flush()
        return tx

    async def open_debt(
        self,
        counterparty_name: str,
        real_account_id: int,
        user_id: int,
        amount: Decimal,
        is_lent: bool,
        due_date: date | None = None,
        description: str | None = None,
        owner_id: int | None = None,
        is_private: bool = False,
    ) -> tuple[Account, Transaction]:
        if amount <= Decimal("0.00"):
            raise ValueError("Debt amount must be positive.")

        real_acc = await self._get_account_or_raise(real_account_id)

        debt_acc = Account(
            name=counterparty_name.strip(),
            type=AccountType.DEBT,
            currency=real_acc.currency,
            balance=Decimal("0.00"),
            owner_id=owner_id,
            is_private=is_private,
            is_archived=False,
        )
        self.session.add(debt_acc)
        await self.session.flush()

        detail = DebtDetail(
            account_id=debt_acc.id,
            due_date=due_date,
            description=description.strip() if description else None,
            status=DebtStatus.ACTIVE,
        )
        self.session.add(detail)

        if is_lent:
            tx = await self.create_transfer(
                from_account_id=real_acc.id,
                to_account_id=debt_acc.id,
                user_id=user_id,
                amount_from=amount,
                comment=description or f"Надано в борг: {counterparty_name}",
            )
        else:
            tx = await self.create_transfer(
                from_account_id=debt_acc.id,
                to_account_id=real_acc.id,
                user_id=user_id,
                amount_from=amount,
                comment=description or f"Отримано в борг від: {counterparty_name}",
            )

        return debt_acc, tx
    
    async def repay_debt(
        self,
        debt_account_id: int,
        real_account_id: int,
        user_id: int,
        debt_amount_repaid: Decimal,
        real_amount_paid: Decimal | None = None,
        comment: str | None = None,
    ) -> Transaction:
        debt_acc = await self._get_account_or_raise(debt_account_id)
        if debt_acc.type != AccountType.DEBT:
            raise ValueError("Target account is not a debt account.")
        if debt_acc.balance == Decimal("0.00"):
            raise ValueError("This debt is already closed.")

        real_acc = await self._get_account_or_raise(real_account_id)

        if debt_acc.balance > Decimal("0.00"):
            return await self.create_transfer(
                from_account_id=debt_acc.id,
                to_account_id=real_acc.id,
                user_id=user_id,
                amount_from=debt_amount_repaid,
                amount_to=real_amount_paid,
                comment=comment or f"Повернення боргу від {debt_acc.name}",
            )

        actual_paid = real_amount_paid if real_amount_paid is not None else debt_amount_repaid
        return await self.create_transfer(
            from_account_id=real_acc.id,
            to_account_id=debt_acc.id,
            user_id=user_id,
            amount_from=actual_paid,
            amount_to=debt_amount_repaid,
            comment=comment or f"Повернення боргу для {debt_acc.name}",
        )

    async def write_off_debt(
        self,
        debt_account_id: int,
        user_id: int,
        expense_category_id: int,
        comment: str | None = None,
    ) -> Transaction:
        debt_acc = await self._get_account_or_raise(debt_account_id)
        if debt_acc.type != AccountType.DEBT:
            raise ValueError("Target account is not a debt account.")
        if debt_acc.balance <= Decimal("0.00"):
            raise ValueError("Only positive receivables (money owed to us) can be written off as expense.")

        write_off_amount = debt_acc.balance
        base_amount = await self.currency_service.convert_to_uah(
            write_off_amount, debt_acc.currency
        )

        tx = Transaction(
            account_id=debt_acc.id,
            user_id=user_id,
            type=TransactionType.EXPENSE,
            amount_from=write_off_amount,
            base_currency_amount=base_amount,
            comment=comment or f"Списання безнадійного боргу: {debt_acc.name}",
        )
        self.session.add(tx)
        await self.session.flush()

        tx_item = TransactionItem(
            transaction_id=tx.id,
            category_id=expense_category_id,
            item_name=f"Списання боргу ({debt_acc.name})",
            quantity=Decimal("1.000"),
            price=write_off_amount,
        )
        self.session.add(tx_item)

        debt_acc.balance = Decimal("0.00")
        await self._sync_debt_status(debt_acc)

        await self.session.flush()
        return tx

    async def _sync_debt_status(self, account: Account) -> None:
        if account.type != AccountType.DEBT:
            return

        stmt = select(DebtDetail).where(DebtDetail.account_id == account.id)
        result = await self.session.execute(stmt)
        detail = result.scalar_one_or_none()
        if detail is None:
            return

        if account.balance == Decimal("0.00"):
            detail.status = DebtStatus.CLOSED
        else:
            detail.status = DebtStatus.ACTIVE

    async def _get_account_or_raise(self, account_id: int) -> Account:
        stmt = select(Account).where(Account.id == account_id)
        result = await self.session.execute(stmt)
        account = result.scalar_one_or_none()
        if account is None:
            raise ValueError(f"Account with id={account_id} not found.")
        return account
