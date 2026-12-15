from decimal import Decimal
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.config import settings
from app.db.models import Category, CategoryType


class ParsedOperation(BaseModel):
    type: Literal["expense", "income"] = Field(
        description="Тип операції: expense (витрата) або income (дохід)."
    )
    amount: float = Field(
        gt=0,
        description="Сума операції (додатне число).",
    )
    currency: str = Field(
        default="UAH",
        description="Код валюти (UAH, USD, EUR). За замовчуванням UAH.",
    )
    category_id: int = Field(
        description="ID найбільш підходящої категорії зі списку доступних категорій.",
    )
    item_name: str = Field(
        description="Коротка нормалізована назва товару, послуги або джерела доходу.",
    )
    merchant: str | None = Field(
        default=None,
        description="Назва магазину, закладу чи контрагента, якщо вказано.",
    )


class ParsedMessageResult(BaseModel):
    operations: list[ParsedOperation] = Field(
        default_factory=list,
        description="Список усіх розпізнаних фінансових операцій із повідомлення.",
    )


class GeminiService:
    def __init__(self) -> None:
        self.client = genai.Client(api_key=settings.gemini_api_key)
        self.model_name = "gemini-2.5-flash"

    def _build_system_prompt(self, categories: list[Category]) -> str:
        cat_map = {cat.id: cat for cat in categories}
        lines: list[str] = []

        for cat in categories:
            if cat.type == CategoryType.SYSTEM:
                continue
            parent_prefix = ""
            if cat.parent_id and cat.parent_id in cat_map:
                parent_prefix = f"{cat_map[cat.parent_id].name} -> "
            lines.append(
                f"- ID: {cat.id} | Тип: {cat.type.value} | Назва: {parent_prefix}{cat.name}"
            )

        categories_text = "\n".join(lines)
        return (
            "Ти — фінансовий парсер сімейного бюджету. Твоє завдання — витягти всі "
            "фінансові операції (витрати або доходи) з тексту чи голосового повідомлення користувача.\n"
            "Правила:\n"
            "1. Одне повідомлення може містити одну або декілька операцій списком.\n"
            "2. Для кожної операції підбери точний category_id із наведеного нижче довідника "
            "(надавай перевагу підкатегоріям, якщо вони підходять за змістом).\n"
            "3. Якщо валюта не вказана явно — став UAH.\n"
            "4. Якщо в повідомленні немає жодної фінансової операції — поверни порожній список operations.\n\n"
            f"Доступні категорії:\n{categories_text}"
        )

    async def parse_text(
        self,
        text: str,
        categories: list[Category],
    ) -> list[ParsedOperation]:
        system_prompt = self._build_system_prompt(categories)

        response = await self.client.aio.models.generate_content(
            model=self.model_name,
            contents=text,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                response_schema=ParsedMessageResult,
                temperature=0.1,
            ),
        )

        if not response.text:
            return []

        parsed = ParsedMessageResult.model_validate_json(response.text)
        return self._filter_valid_categories(parsed.operations, categories)

    async def parse_voice(
        self,
        audio_bytes: bytes,
        mime_type: str,
        categories: list[Category],
    ) -> list[ParsedOperation]:
        system_prompt = self._build_system_prompt(categories)

        response = await self.client.aio.models.generate_content(
            model=self.model_name,
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                "Розпізнай усі фінансові операції з цього голосового повідомлення.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                response_schema=ParsedMessageResult,
                temperature=0.1,
            ),
        )

        if not response.text:
            return []

        parsed = ParsedMessageResult.model_validate_json(response.text)
        return self._filter_valid_categories(parsed.operations, categories)

    def _filter_valid_categories(
        self,
        operations: list[ParsedOperation],
        categories: list[Category],
    ) -> list[ParsedOperation]:
        valid_ids = {cat.id for cat in categories if cat.type != CategoryType.SYSTEM}
        fallback_expense = next(
            (cat.id for cat in categories if cat.type == CategoryType.EXPENSE), None
        )
        fallback_income = next(
            (cat.id for cat in categories if cat.type == CategoryType.INCOME), None
        )

        validated: list[ParsedOperation] = []
        for op in operations:
            if Decimal(str(op.amount)) <= Decimal("0.00"):
                continue
            if op.category_id not in valid_ids:
                fallback = fallback_expense if op.type == "expense" else fallback_income
                if fallback is None:
                    continue
                op.category_id = fallback
            validated.append(op)

        return validated
