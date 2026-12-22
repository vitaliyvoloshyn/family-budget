import asyncio
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import distinct, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, ExchangeRate, ExchangeRateHistory

NBU_API_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json"
NBU_ARCHIVE_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"

MONOBANK_API_URL = "https://monobank.ua/bank/currency"

DEFAULT_CURRENCIES = {"USD", "EUR"}
ISO_CURRENCY_MAP = {840: "USD", 978: "EUR", 985: "PLN", 826: "GBP", 756: "CHF"}
UAH_ISO_CODE = 980
FALLBACK_RATES = {
    "USD": Decimal("41.5000"),
    "EUR": Decimal("45.0000"),
}


class CurrencyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_system_currencies(self) -> set[str]:
        stmt = select(distinct(Account.currency)).where(Account.currency != "UAH")
        db_currencies = {
            c.upper().strip()
            for c in (await self.session.execute(stmt)).scalars().all()
            if c
        }
        return (DEFAULT_CURRENCIES | db_currencies) - {"UAH"}

    async def sync_rates(self) -> dict[str, Decimal]:
        target_currencies = await self.get_system_currencies()
        rates = await self._fetch_from_nbu(target_currencies)
        source = "NBU"

        if not rates:
            rates = await self._fetch_from_monobank(target_currencies)
            source = "Monobank"

        if not rates:
            return await self.get_cached_rates()

        today = datetime.now(ZoneInfo("Europe/Kyiv")).date()
        for currency_code, rate in rates.items():
            await self._upsert_rate(currency_code, rate, source)
            await self._upsert_history_point(currency_code, today, rate, source)

        await self.session.flush()
        return rates

    async def ensure_history_backfilled(self, days: int = 365) -> None:
        """Дозаповнює історію курсів з архівного API НБУ, якщо записів ще мало."""
        target_currencies = await self.get_system_currencies()
        today = datetime.now(ZoneInfo("Europe/Kyiv")).date()

        for code in target_currencies:
            count_stmt = (
                select(ExchangeRateHistory.id)
                .where(ExchangeRateHistory.currency_code == code)
                .limit(10)
            )
            existing_count = len((await self.session.execute(count_stmt)).all())
            if existing_count >= 10:
                continue

            await self._backfill_currency_from_nbu(code, days=days, end_date=today)

        await self.session.flush()

    async def _backfill_currency_from_nbu(
        self, currency_code: str, days: int, end_date: date
    ) -> None:
        # Крок 3 дні для швидкого завантаження річного графіка
        step = 3 if days > 90 else 1
        dates_to_fetch = [
            end_date - timedelta(days=offset) for offset in range(days, -1, -step)
        ]

        # Обмежуємо до 10 одночасних запитів, щоб НБУ не відхиляв з'єднання
        semaphore = asyncio.Semaphore(10)

        async def fetch_single_date(
            client: httpx.AsyncClient, dt: date
        ) -> tuple[date, Decimal] | None:
            date_str = dt.strftime("%Y%m%d")
            async with semaphore:
                try:
                    resp = await client.get(
                        NBU_ARCHIVE_URL,
                        params={"valcode": currency_code, "date": date_str, "json": ""},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    if (
                        data
                        and isinstance(data, list)
                        and data[0].get("rate") is not None
                    ):
                        rate = Decimal(str(data[0]["rate"])).quantize(
                            Decimal("0.0001"), rounding=ROUND_HALF_UP
                        )
                        return dt, rate
                except Exception:  # noqa: BLE001
                    return None
            return None

        # 1. Паралельно завантажуємо всі курси по мережі
        async with httpx.AsyncClient(timeout=10.0) as client:
            tasks = [fetch_single_date(client, dt) for dt in dates_to_fetch]
            results = await asyncio.gather(*tasks)

        # 2. Послідовно і швидко зберігаємо в SQLite (без помилок блокування БД)
        for item in results:
            if item is not None:
                dt, rate = item
                await self._upsert_history_point(currency_code, dt, rate, "NBU")

    async def get_rate_to_uah(self, currency_code: str) -> Decimal:
        code = currency_code.upper().strip()
        if code == "UAH":
            return Decimal("1.0000")

        stmt = select(ExchangeRate).where(ExchangeRate.currency_code == code)
        result = await self.session.execute(stmt)
        rate_record = result.scalar_one_or_none()

        if rate_record is not None:
            return rate_record.rate_to_uah

        synced = await self.sync_rates()
        if code in synced:
            return synced[code]

        if code in FALLBACK_RATES:
            return FALLBACK_RATES[code]

        raise ValueError(f"Exchange rate for currency '{code}' is unavailable.")

    async def convert_to_uah(self, amount: Decimal, currency_code: str) -> Decimal:
        rate = await self.get_rate_to_uah(currency_code)
        converted = amount * rate
        return converted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    async def get_cached_rates(self) -> dict[str, Decimal]:
        stmt = select(ExchangeRate)
        result = await self.session.execute(stmt)
        records = result.scalars().all()
        rates = {"UAH": Decimal("1.0000")}
        for record in records:
            rates[record.currency_code] = record.rate_to_uah
        return rates

    async def _upsert_rate(
        self, currency_code: str, rate: Decimal, source: str
    ) -> None:
        stmt = select(ExchangeRate).where(ExchangeRate.currency_code == currency_code)
        result = await self.session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is not None:
            existing.rate_to_uah = rate
            existing.source = source
            existing.updated_at = datetime.now()
            return

        new_rate = ExchangeRate(
            currency_code=currency_code,
            rate_to_uah=rate,
            source=source,
        )
        self.session.add(new_rate)

    async def _upsert_history_point(
        self, currency_code: str, rate_date: date, rate: Decimal, source: str
    ) -> None:
        stmt = select(ExchangeRateHistory).where(
            ExchangeRateHistory.currency_code == currency_code,
            ExchangeRateHistory.rate_date == rate_date,
        )
        existing = (await self.session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            existing.rate_to_uah = rate
            existing.source = source
            return

        self.session.add(
            ExchangeRateHistory(
                currency_code=currency_code,
                rate_date=rate_date,
                rate_to_uah=rate,
                source=source,
            )
        )

    async def _fetch_from_nbu(self, target_currencies: set[str]) -> dict[str, Decimal]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(NBU_API_URL)
                response.raise_for_status()
                data = response.json()
        except Exception:  # noqa: BLE001
            return {}

        rates: dict[str, Decimal] = {}
        for item in data:
            code = item.get("cc")
            raw_rate = item.get("rate")
            if code in target_currencies and raw_rate is not None:
                rates[code] = Decimal(str(raw_rate)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
        return rates

    async def _fetch_from_monobank(
        self, target_currencies: set[str]
    ) -> dict[str, Decimal]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(MONOBANK_API_URL)
                response.raise_for_status()
                data = response.json()
        except Exception:  # noqa: BLE001
            return {}

        rates: dict[str, Decimal] = {}
        for item in data:
            code_a = item.get("currencyCodeA")
            code_b = item.get("currencyCodeB")
            if code_a not in ISO_CURRENCY_MAP or code_b != UAH_ISO_CODE:
                continue

            currency = ISO_CURRENCY_MAP[code_a]
            if currency not in target_currencies:
                continue

            raw_rate = item.get("rateSell") or item.get("rateCross")
            if raw_rate is not None:
                rates[currency] = Decimal(str(raw_rate)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
        return rates
