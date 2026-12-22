from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Account,
    AccountType,
    Transaction,
    TransactionType,
)
from app.services.currency_service import CurrencyService


class AccountService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.currency_service = CurrencyService(session)

    async def get_visible_accounts(
        self,
        user_id: int,
        include_archived: bool = False,
        account_types: list[AccountType] | None = None,
    ) -> list[Account]:
        stmt = select(Account).where(
            or_(Account.is_private.is_(False), Account.owner_id == user_id)
        )
        if not include_archived:
            stmt = stmt.where(Account.is_archived.is_(False))
        if account_types:
            stmt = stmt.where(Account.type.in_(account_types))

        stmt = stmt.order_by(Account.type, Account.id)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id(self, account_id: int) -> Account | None:
        stmt = select(Account).where(Account.id == account_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_account(
        self,
        name: str,
        account_type: AccountType,
        currency: str = "UAH",
        initial_balance: Decimal = Decimal("0.00"),
        owner_id: int | None = None,
        is_private: bool = False,
    ) -> Account:
        if is_private and owner_id is None:
            raise ValueError("Private account must have an owner_id.")

        account = Account(
            name=name.strip(),
            type=account_type,
            currency=currency.upper().strip(),
            balance=initial_balance,
            owner_id=owner_id,
            is_private=is_private,
            is_archived=False,
        )
        self.session.add(account)
        await self.session.flush()
        return account

    async def update_account(
        self,
        account_id: int,
        name: str | None = None,
        is_private: bool | None = None,
        owner_id: int | None = None,
        is_archived: bool | None = None,
    ) -> Account:
        account = await self._get_or_raise(account_id)

        if name is not None:
            account.name = name.strip()
        if owner_id is not None:
            account.owner_id = owner_id
        if is_private is not None:
            if is_private and account.owner_id is None:
                raise ValueError("Cannot make account private without an owner_id.")
            account.is_private = is_private
        if is_archived is not None:
            account.is_archived = is_archived

        await self.session.flush()
        return account

    async def delete_or_archive(self, account_id: int) -> str:
        account = await self._get_or_raise(account_id)

        tx_count_stmt = select(func.count(Transaction.id)).where(
            or_(
                Transaction.account_id == account_id,
                Transaction.to_account_id == account_id,
            )
        )
        result = await self.session.execute(tx_count_stmt)
        tx_count = result.scalar_one()

        if tx_count > 0:
            account.is_archived = True
            await self.session.flush()
            return "archived"

        await self.session.delete(account)
        await self.session.flush()
        return "deleted"

    async def adjust_balance(
        self,
        account_id: int,
        new_balance: Decimal,
        user_id: int,
        comment: str | None = None,
    ) -> Transaction | None:
        account = await self._get_or_raise(account_id)
        diff = new_balance - account.balance

        if diff == Decimal("0.00"):
            return None

        base_amount = await self.currency_service.convert_to_uah(
            abs(diff), account.currency
        )
        if diff < Decimal("0.00"):
            base_amount = -base_amount

        account.balance = new_balance

        adjustment_tx = Transaction(
            account_id=account.id,
            user_id=user_id,
            type=TransactionType.ADJUSTMENT,
            amount_from=diff,
            base_currency_amount=base_amount,
            comment=comment or f"Коригування балансу ({account.name})",
        )
        self.session.add(adjustment_tx)
        await self.session.flush()
        return adjustment_tx

    async def _get_or_raise(self, account_id: int) -> Account:
        account = await self.get_by_id(account_id)
        if account is None:
            raise ValueError(f"Account with id={account_id} not found.")
        return account
