from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Account,
    Transaction,
    TransactionItem,
    TransactionSource,
    TransactionType,
)
from app.services.currency_service import CurrencyService

BOT_DAILY_TX_LIMIT = 10
KYIV_TZ = ZoneInfo("Europe/Kyiv")


class BotDailyLimitExceededError(ValueError):
    pass


def get_local_now() -> datetime:
    return datetime.now(ZoneInfo("Europe/Kyiv")).replace(tzinfo=None)


@dataclass(slots=True)
class TransactionItemInput:
    category_id: int
    item_name: str
    price: Decimal
    quantity: Decimal = Decimal("1.000")
    project_id: int | None = None


@dataclass(slots=True)
class TransactionCreateInput:
    account_id: int
    user_id: int
    tx_type: TransactionType
    amount: Decimal
    items: list[TransactionItemInput]
    to_account_id: int | None = None
    amount_to: Decimal | None = None
    project_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    receipt_url: str | None = None
    created_at: datetime | None = None
    source: TransactionSource = TransactionSource.WEB


class TransactionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.currency_service = CurrencyService(session)

    async def create_transaction(self, data: TransactionCreateInput) -> Transaction:
        if data.tx_type not in (TransactionType.INCOME, TransactionType.EXPENSE):
            raise ValueError(
                "Use TransferService for transfers and AccountService for adjustments."
            )
        if data.amount <= Decimal("0.00"):
            raise ValueError("Transaction amount must be positive.")

        if data.source == TransactionSource.BOT:
            await self.ensure_bot_daily_limit(data.user_id, incoming_count=1)

        account = await self._get_account_or_raise(data.account_id)
        base_amount = await self.currency_service.convert_to_uah(
            data.amount, account.currency
        )
        created_at = data.created_at
        if created_at is not None and created_at.tzinfo is not None:
            created_at = created_at.astimezone(KYIV_TZ).replace(tzinfo=None)

        tx = Transaction(
            account_id=account.id,
            to_account_id=data.to_account_id,
            user_id=data.user_id,
            project_id=data.project_id,
            type=data.tx_type,
            source=data.source,
            amount_from=data.amount,
            amount_to=data.amount_to,
            base_currency_amount=base_amount,
            merchant=data.merchant.strip() if data.merchant else None,
            comment=data.comment.strip() if data.comment else None,
            receipt_url=data.receipt_url,
            created_at=created_at or get_local_now(),
        )

        self.session.add(tx)
        await self.session.flush()

        for item in data.items:
            tx_item = TransactionItem(
                transaction_id=tx.id,
                category_id=item.category_id,
                project_id=item.project_id
                if item.project_id is not None
                else data.project_id,
                item_name=item.item_name.strip(),
                quantity=item.quantity,
                price=item.price,
            )
            self.session.add(tx_item)

        self._apply_balance_delta(account, data.tx_type, data.amount)
        await self.session.flush()
        return tx

    async def create_batch(
        self, items: list[TransactionCreateInput]
    ) -> list[Transaction]:
        created: list[Transaction] = []
        for entry in items:
            tx = await self.create_transaction(entry)
            created.append(tx)
        return created

    async def update_transaction(
        self,
        transaction_id: int,
        account_id: int | None = None,
        amount: Decimal | None = None,
        project_id: int | None = None,
        merchant: str | None = None,
        comment: str | None = None,
        created_at: datetime | None = None,
        items: list[TransactionItemInput] | None = None,
    ) -> Transaction:
        tx = await self._get_transaction_or_raise(transaction_id)
        if tx.type not in (TransactionType.INCOME, TransactionType.EXPENSE):
            raise ValueError(
                "Only income and expense transactions can be updated here."
            )

        old_account = await self._get_account_or_raise(tx.account_id)
        self._revert_balance_delta(old_account, tx.type, tx.amount_from)

        target_account = old_account
        if account_id is not None and account_id != tx.account_id:
            target_account = await self._get_account_or_raise(account_id)
            tx.account_id = target_account.id

        new_amount = amount if amount is not None else tx.amount_from
        if new_amount <= Decimal("0.00"):
            raise ValueError("Transaction amount must be positive.")

        tx.amount_from = new_amount
        tx.base_currency_amount = await self.currency_service.convert_to_uah(
            new_amount, target_account.currency
        )

        if project_id is not None:
            tx.project_id = project_id
        if merchant is not None:
            tx.merchant = merchant.strip() or None
        if comment is not None:
            tx.comment = comment.strip() or None
        if created_at is not None:
            tx.created_at = created_at

        if items is not None:
            tx.items.clear()
            await self.session.flush()
            for item in items:
                tx.items.append(
                    TransactionItem(
                        transaction_id=tx.id,
                        category_id=item.category_id,
                        project_id=item.project_id
                        if item.project_id is not None
                        else tx.project_id,
                        item_name=item.item_name.strip(),
                        quantity=item.quantity,
                        price=item.price,
                    )
                )

        self._apply_balance_delta(target_account, tx.type, new_amount)
        await self.session.flush()
        return tx

    async def delete_transaction(self, transaction_id: int) -> None:
        tx = await self._get_transaction_or_raise(transaction_id)
        account = await self._get_account_or_raise(tx.account_id)

        if tx.type in (TransactionType.INCOME, TransactionType.EXPENSE):
            self._revert_balance_delta(account, tx.type, tx.amount_from)
        elif tx.type == TransactionType.ADJUSTMENT:
            account.balance -= tx.amount_from
        elif tx.type == TransactionType.TRANSFER:
            if tx.to_account_id is None or tx.amount_to is None:
                raise ValueError("Corrupted transfer transaction.")
            to_account = await self._get_account_or_raise(tx.to_account_id)
            account.balance += tx.amount_from
            to_account.balance -= tx.amount_to

        await self.session.delete(tx)
        await self.session.flush()

    def _apply_balance_delta(
        self, account: Account, tx_type: TransactionType, amount: Decimal
    ) -> None:
        if tx_type == TransactionType.INCOME:
            account.balance += amount
        elif tx_type == TransactionType.EXPENSE:
            account.balance -= amount

    def _revert_balance_delta(
        self, account: Account, tx_type: TransactionType, amount: Decimal
    ) -> None:
        if tx_type == TransactionType.INCOME:
            account.balance -= amount
        elif tx_type == TransactionType.EXPENSE:
            account.balance += amount

    async def _get_account_or_raise(self, account_id: int) -> Account:
        stmt = select(Account).where(Account.id == account_id)
        result = await self.session.execute(stmt)
        account = result.scalar_one_or_none()
        if account is None:
            raise ValueError(f"Account with id={account_id} not found.")
        return account

    async def _get_transaction_or_raise(self, transaction_id: int) -> Transaction:
        stmt = (
            select(Transaction)
            .options(selectinload(Transaction.items))
            .where(Transaction.id == transaction_id)
        )
        result = await self.session.execute(stmt)
        tx = result.scalar_one_or_none()
        if tx is None:
            raise ValueError(f"Transaction with id={transaction_id} not found.")
        return tx

    async def get_bot_daily_tx_count(self, user_id: int) -> int:
        now_kyiv = get_local_now()
        start_of_day = datetime.combine(now_kyiv.date(), time.min)
        stmt = select(func.count(Transaction.id)).where(
            Transaction.user_id == user_id,
            Transaction.source == TransactionSource.BOT,
            Transaction.created_at >= start_of_day,
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one() or 0)

    async def ensure_bot_daily_limit(
        self, user_id: int, incoming_count: int = 1
    ) -> None:
        used = await self.get_bot_daily_tx_count(user_id)
        if used + incoming_count > BOT_DAILY_TX_LIMIT:
            raise BotDailyLimitExceededError(
                f"Перевищено денний ліміт операцій через бот ({used}/{BOT_DAILY_TX_LIMIT}). "
                f"Спробуйте завтра або додайте запис через веб-кабінет."
            )
