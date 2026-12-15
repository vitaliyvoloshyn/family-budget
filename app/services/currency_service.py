from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ExchangeRate

NBU_API_URL = "https://bank.gov.ua"
MONOBANK_API_URL = "https://monobank.ua"
SUPPORTED_CURRENCIES = {"USD", "EUR"}
ISO_CURRENCY_MAP = {840: "USD", 978: "EUR"}
UAH_ISO_CODE = 980


class CurrencyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def sync_rates(self) -> dict[str, Decimal]:
        rates = await self._fetch_from_nbu()
        source = "NBU"

        if not rates:
            rates = await self._fetch_from_monobank()
            source = "Monobank"

        if not rates:
            return await self.get_cached_rates()

        for currency_code, rate in rates.items():
            await self._upsert_rate(currency_code, rate, source)

        await self.session.flush()
        return rates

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

    async def _upsert_rate(self, currency_code: str, rate: Decimal, source: str) -> None:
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

    async def _fetch_from_nbu(self) -> dict[str, Decimal]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(NBU_API_URL)
                response.raise_for_status()
                data = response.json()
        except Exception:
            return {}

        rates: dict[str, Decimal] = {}
        for item in data:
            code = item.get("cc")
            raw_rate = item.get("rate")
            if code in SUPPORTED_CURRENCIES and raw_rate is not None:
                rates[code] = Decimal(str(raw_rate)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
        return rates

    async def _fetch_from_monobank(self) -> dict[str, Decimal]:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(MONOBANK_API_URL)
                response.raise_for_status()
                data = response.json()
        except Exception:
            return {}

        rates: dict[str, Decimal] = {}
        for item in data:
            code_a = item.get("currencyCodeA")
            code_b = item.get("currencyCodeB")
            if code_a not in ISO_CURRENCY_MAP or code_b != UAH_ISO_CODE:
                continue

            currency = ISO_CURRENCY_MAP[code_a]
            raw_rate = item.get("rateSell") or item.get("rateCross")
            if raw_rate is not None:
                rates[currency] = Decimal(str(raw_rate)).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )
        return rates
    