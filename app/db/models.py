from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class UserRole(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class AccountType(StrEnum):
    CARD = "card"
    CASH = "cash"
    SAVINGS = "savings"
    DEBT = "debt"
    ASSET = "asset"


class CategoryType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    SYSTEM = "system"


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"
    ADJUSTMENT = "adjustment"


class DebtStatus(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"


class TransactionSource(StrEnum):
    WEB = "web"
    BOT = "bot"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, index=True, nullable=True
    )
    email: Mapped[str | None] = mapped_column(
        String(255), unique=True, index=True, nullable=True
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SqlEnum(UserRole, native_enum=False, length=20),
        default=UserRole.MEMBER,
        nullable=False,
    )
    is_bot_blocked: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="0",
        nullable=False,
    )

    accounts: Mapped[list[Account]] = relationship(back_populates="owner")
    transactions: Mapped[list[Transaction]] = relationship(back_populates="user")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[AccountType] = mapped_column(
        SqlEnum(AccountType, native_enum=False, length=20),
        nullable=False,
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="UAH", nullable=False)
    balance: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    owner: Mapped[User | None] = relationship(back_populates="accounts")
    debt_detail: Mapped[DebtDetail | None] = relationship(
        back_populates="account",
        uselist=False,
        cascade="all, delete-orphan",
    )
    linked_projects: Mapped[list[Project]] = relationship(back_populates="linked_asset")


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[CategoryType] = mapped_column(
        SqlEnum(CategoryType, native_enum=False, length=20),
        nullable=False,
    )
    icon: Mapped[str] = mapped_column(String(20), default="📁", nullable=False)

    parent: Mapped[Category | None] = relationship(
        remote_side=[id],
        back_populates="subcategories",
    )
    subcategories: Mapped[list[Category]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
    )


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (
        UniqueConstraint("category_id", "period", name="uq_budget_category_period"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"),
        nullable=False,
    )
    period: Mapped[str] = mapped_column(
        String(7), index=True, nullable=False
    )  # YYYY-MM
    planned_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        default=Decimal("0.00"),
        nullable=False,
    )
    rollover: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    category: Mapped[Category] = relationship()


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    linked_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    linked_asset: Mapped[Account | None] = relationship(
        back_populates="linked_projects"
    )


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    to_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    type: Mapped[TransactionType] = mapped_column(
        SqlEnum(TransactionType, native_enum=False, length=20),
        index=True,
        nullable=False,
    )
    source: Mapped[TransactionSource] = mapped_column(
        SqlEnum(
            TransactionSource,
            native_enum=False,
            length=10,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        default=TransactionSource.WEB,
        server_default="web",
        nullable=False,
    )
    amount_from: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    amount_to: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    base_currency_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )
    merchant: Mapped[str | None] = mapped_column(String(200), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    receipt_url: Mapped[str | None] = mapped_column(
        String(500), unique=True, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=func.now(),
        index=True,
        nullable=False,
    )

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    to_account: Mapped[Account | None] = relationship(foreign_keys=[to_account_id])
    user: Mapped[User] = relationship(back_populates="transactions")
    project: Mapped[Project | None] = relationship()
    items: Mapped[list[TransactionItem]] = relationship(
        back_populates="transaction",
        cascade="all, delete-orphan",
    )


class TransactionItem(Base):
    __tablename__ = "transaction_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(
        Numeric(10, 3),
        default=Decimal("1.000"),
        nullable=False,
    )
    price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    transaction: Mapped[Transaction] = relationship(back_populates="items")
    category: Mapped[Category] = relationship()
    project: Mapped[Project | None] = relationship()


class DebtDetail(Base):
    __tablename__ = "debt_details"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    due_date: Mapped[date | None] = mapped_column(Date, index=True, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DebtStatus] = mapped_column(
        SqlEnum(DebtStatus, native_enum=False, length=20),
        default=DebtStatus.ACTIVE,
        nullable=False,
    )

    account: Mapped[Account] = relationship(back_populates="debt_detail")


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    currency_code: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    rate_to_uah: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class NetWorthSnapshot(Base):
    __tablename__ = "net_worth_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(
        Date, unique=True, index=True, nullable=False
    )
    liquid_cash_uah: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    savings_uah: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    assets_uah: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    debts_net_uah: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_net_worth_uah: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class Goal(Base):
    __tablename__ = "goals"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    current_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0.00"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(10), default="UAH", nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)


class RecurringPayment(Base):
    __tablename__ = "recurring_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id"), nullable=True
    )
    next_payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ExchangeRateHistory(Base):
    __tablename__ = "exchange_rate_history"
    __table_args__ = (
        UniqueConstraint(
            "currency_code", "rate_date", name="uq_rate_history_code_date"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    currency_code: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    rate_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    rate_to_uah: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
