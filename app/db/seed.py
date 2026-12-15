import asyncio
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import AsyncSessionLocal
from app.db.models import (
    Account,
    AccountType,
    Category,
    CategoryType,
    User,
    UserRole,
)

DEFAULT_CATEGORIES: list[dict] = [
    {
        "name": "Продукти та супермаркети",
        "type": CategoryType.EXPENSE,
        "icon": "🛒",
        "children": [
            {"name": "Супермаркет", "icon": "🛍️"},
            {"name": "Овочі та фрукти", "icon": "🍎"},
            {"name": "М'ясо та риба", "icon": "🥩"},
            {"name": "Вода та напої", "icon": "💧"},
            {"name": "Солодощі та випічка", "icon": "🥐"},
        ],
    },
    {
        "name": "Кафе та ресторани",
        "type": CategoryType.EXPENSE,
        "icon": "☕",
        "children": [
            {"name": "Кав'ярні", "icon": "🥤"},
            {"name": "Ресторани та доставка", "icon": "🍕"},
        ],
    },
    {
        "name": "Дім та побут",
        "type": CategoryType.EXPENSE,
        "icon": "🏠",
        "children": [
            {"name": "Комунальні послуги", "icon": "💡"},
            {"name": "Інтернет та зв'язок", "icon": "🌐"},
            {"name": "Побутова хімія", "icon": "🧼"},
            {"name": "Товари для дому", "icon": "🛋️"},
        ],
    },
    {
        "name": "Транспорт та авто",
        "type": CategoryType.EXPENSE,
        "icon": "🚗",
        "children": [
            {"name": "Пальне (АЗС)", "icon": "⛽"},
            {"name": "Обслуговування та мийка", "icon": "🔧"},
            {"name": "Таксі та громадський транспорт", "icon": "🚕"},
        ],
    },
    {
        "name": "Здоров'я та краса",
        "type": CategoryType.EXPENSE,
        "icon": "💊",
        "children": [
            {"name": "Аптека", "icon": "🩹"},
            {"name": "Лікарі та аналізи", "icon": "🩺"},
            {"name": "Догляд та косметика", "icon": "🧴"},
        ],
    },
    {
        "name": "Одяг та взуття",
        "type": CategoryType.EXPENSE,
        "icon": "👕",
        "children": [],
    },
    {
        "name": "Дозвілля та підписки",
        "type": CategoryType.EXPENSE,
        "icon": "🎬",
        "children": [
            {"name": "Цифрові підписки", "icon": "📱"},
            {"name": "Розваги та відпочинок", "icon": "🎟️"},
            {"name": "Подарунки", "icon": "🎁"},
        ],
    },
    {
        "name": "Інші витрати",
        "type": CategoryType.EXPENSE,
        "icon": "📦",
        "children": [],
    },
    {
        "name": "Зарплата та аванс",
        "type": CategoryType.INCOME,
        "icon": "💰",
        "children": [],
    },
    {
        "name": "Додатковий дохід",
        "type": CategoryType.INCOME,
        "icon": "💸",
        "children": [
            {"name": "Кешбек та відсотки", "icon": "🏦"},
            {"name": "Подарунки та продажі", "icon": "🏷️"},
        ],
    },
]


async def seed_users(session: AsyncSession) -> None:
    existing_result = await session.execute(select(User.telegram_id))
    existing_ids = set(existing_result.scalars().all())

    for idx, tg_id in enumerate(settings.allowed_telegram_ids, start=1):
        if tg_id in existing_ids:
            continue
        role = UserRole.ADMIN if tg_id == settings.admin_id else UserRole.MEMBER
        user = User(
            telegram_id=tg_id,
            name=f"Учасник {idx}",
            role=role,
        )
        session.add(user)


async def seed_categories(session: AsyncSession) -> None:
    existing_result = await session.execute(select(Category.id).limit(1))
    if existing_result.scalar_one_or_none() is not None:
        return

    system_cat = Category(
        name="Коригування балансу",
        type=CategoryType.SYSTEM,
        icon="⚖️",
    )
    session.add(system_cat)

    for cat_data in DEFAULT_CATEGORIES:
        parent = Category(
            name=cat_data["name"],
            type=cat_data["type"],
            icon=cat_data["icon"],
        )
        session.add(parent)
        await session.flush()

        for child_data in cat_data["children"]:
            child = Category(
                parent_id=parent.id,
                name=child_data["name"],
                type=cat_data["type"],
                icon=child_data["icon"],
            )
            session.add(child)


async def seed_default_accounts(session: AsyncSession) -> None:
    existing_result = await session.execute(select(Account.id).limit(1))
    if existing_result.scalar_one_or_none() is not None:
        return

    default_accounts = [
        Account(
            name="Спільна картка UAH",
            type=AccountType.CARD,
            currency="UAH",
            balance=Decimal("0.00"),
            owner_id=None,
            is_private=False,
        ),
        Account(
            name="Готівка UAH",
            type=AccountType.CASH,
            currency="UAH",
            balance=Decimal("0.00"),
            owner_id=None,
            is_private=False,
        ),
    ]
    session.add_all(default_accounts)


async def run_seed() -> None:
    async with AsyncSessionLocal() as session:
        await seed_users(session)
        await seed_categories(session)
        await seed_default_accounts(session)
        await session.commit()


if __name__ == "__main__":
    asyncio.run(run_seed())
    print("Database seeded successfully.")
