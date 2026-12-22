import hashlib
from decimal import Decimal
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.config import settings
from app.db.models import Category, CategoryType
from app.services.receipt_parser import RawReceiptItem


class VisionReceiptItem(BaseModel):
    clean_name: str = Field(
        description="Зрозуміла нормалізована назва товару чи послуги українською мовою без касових скорочень."
    )
    quantity: float = Field(
        default=1.0, description="Кількість товару (за замовчуванням 1.0)."
    )
    price: float = Field(
        description="Загальна вартість цієї позиції (ціна * кількість з урахуванням знижок)."
    )
    category_id: int = Field(
        description="ID найбільш підходящої категорії витрат зі списку доступних категорій."
    )


class VisionReceiptResult(BaseModel):
    is_receipt: bool = Field(
        description="True, якщо на зображенні/документі дійсно є фіскальний чек, квитанція або сліп оплати."
    )
    merchant: str = Field(
        default="Магазин",
        description="Назва магазину, мережі, закладу або банку/обмінника.",
    )
    fiscal_id: str | None = Field(
        default=None,
        description="Фіскальний номер чека (ФН ПРРО / ФН РРО та номер чека), якщо видно на чеку.",
    )
    total_amount: float = Field(
        default=0.0, description="Загальна сума до сплати за чеком."
    )
    items: list[VisionReceiptItem] = Field(
        default_factory=list, description="Список усіх товарів/послуг у чеку."
    )


class ParsedOperation(BaseModel):
    type: Literal["expense", "income"] = Field(
        description="Тип операції: expense (витрата) або income (дохід)."
    )
    amount: float = Field(..., ge=0.01, description="Сума операції (більше нуля)")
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


class CategorizedReceiptItem(BaseModel):
    index: int = Field(
        description="Порядковий індекс товару зі вхідного списку (починаючи з 0)."
    )
    clean_name: str = Field(
        description="Зрозуміла нормалізована назва товару українською мовою без касових скорочень."
    )
    category_id: int = Field(
        description="ID найбільш підходящої категорії витрат зі списку доступних категорій."
    )


class CategorizedReceiptResult(BaseModel):
    items: list[CategorizedReceiptItem] = Field(
        default_factory=list,
        description="Список усіх оброблених позицій чека.",
    )


class GeminiService:
    def __init__(self) -> None:
        self.client = genai.Client(api_key=settings.gemini_api_key)
        self.model_name = "gemini-3.5-flash-lite"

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

    async def parse_receipt_media(
        self,
        file_bytes: bytes,
        mime_type: str,
        categories: list[Category],
    ) -> VisionReceiptResult:
        expense_categories = [
            cat for cat in categories if cat.type == CategoryType.EXPENSE
        ]
        cat_map = {cat.id: cat for cat in expense_categories}
        valid_ids = set(cat_map.keys())
        fallback_id = next(iter(valid_ids), 1)

        cat_lines: list[str] = []
        for cat in expense_categories:
            prefix = ""
            if cat.parent_id and cat.parent_id in cat_map:
                prefix = f"{cat_map[cat.parent_id].name} -> "
            cat_lines.append(f"- ID: {cat.id} | {prefix}{cat.name}")

        system_prompt = (
            "Ти — фінансовий OCR-парсер чеків і квитанцій.\n"
            "Проаналізуй надане зображення або PDF-документ:\n"
            "1. Якщо це не чек і не квитанція про оплату — встанови is_receipt = false.\n"
            "2. Витягни назву магазину/закладу (merchant), фіскальний номер (fiscal_id, якщо є) та загальну суму (total_amount).\n"
            "3. Розпізнай усі позиції товарів або послуг. Для кожної позиції:\n"
            "   - Нормалізуй скорочену фіскальну назву у зрозумілу назву українською мовою.\n"
            "   - Вкажи підсумкову ціну позиції (price) з урахуванням знижок, якщо такі є.\n"
            "   - Підбери найбільш точний category_id витрат із довідника нижче (надавай перевагу підкатегоріям).\n"
            "4. Якщо у чеку вказана лише загальна сума без переліку товарів (наприклад, сліп терміналу або квитанція), "
            "створи одну позицію з назвою операції/закладу та сумою total_amount.\n\n"
            "Доступні категорії витрат:\n" + "\n".join(cat_lines)
        )

        response = await self.client.aio.models.generate_content(
            model=self.model_name,
            contents=[
                types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
                "Розпізнай усі дані з цього чека.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                response_schema=VisionReceiptResult,
                temperature=0.1,
            ),
        )

        if not response.text:
            return VisionReceiptResult(is_receipt=False)

        parsed = VisionReceiptResult.model_validate_json(response.text)
        if not parsed.is_receipt:
            return parsed

        for item in parsed.items:
            if item.category_id not in valid_ids:
                item.category_id = fallback_id

        if not parsed.fiscal_id:
            digest = hashlib.sha256(file_bytes).hexdigest()[:16]
            parsed.fiscal_id = f"photo:{digest}"

        return parsed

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

    async def categorize_receipt_items(
        self,
        merchant: str,
        raw_items: list[RawReceiptItem],
        categories: list[Category],
    ) -> list[CategorizedReceiptItem]:
        expense_categories = [
            cat for cat in categories if cat.type == CategoryType.EXPENSE
        ]
        cat_map = {cat.id: cat for cat in expense_categories}
        valid_ids = set(cat_map.keys())
        fallback_id = next(iter(valid_ids), None)

        if fallback_id is None or not raw_items:
            return []

        cat_lines: list[str] = []
        for cat in expense_categories:
            prefix = ""
            if cat.parent_id and cat.parent_id in cat_map:
                prefix = f"{cat_map[cat.parent_id].name} -> "
            cat_lines.append(f"- ID: {cat.id} | {prefix}{cat.name}")

        items_lines = [
            f"[{idx}] {item.name} (сума: {item.price} UAH)"
            for idx, item in enumerate(raw_items)
        ]

        system_prompt = (
            "Ти — фінансовий асистент, який розбирає позиції з фіскального чека магазину.\n"
            "Твоє завдання для кожної позиції:\n"
            "1. Розшифрувати скорочену фіскальну назву у зрозумілу назву товару (напр., 'МОЛ.СЕЛ.2,5% 900Г' -> 'Молоко Селянське 2.5%').\n"
            "2. Підібрати найбільш точний category_id витрат із довідника нижче (надавай перевагу підкатегоріям).\n"
            "3. Повернути результат для кожного індексу без пропуску позицій.\n\n"
            f"Магазин: {merchant}\n\n"
            "Доступні категорії витрат:\n" + "\n".join(cat_lines)
        )

        response = await self.client.aio.models.generate_content(
            model=self.model_name,
            contents="Позиції чека:\n" + "\n".join(items_lines),
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                response_schema=CategorizedReceiptResult,
                temperature=0.1,
            ),
        )

        if not response.text:
            return [
                CategorizedReceiptItem(
                    index=idx,
                    clean_name=item.name,
                    category_id=fallback_id,
                )
                for idx, item in enumerate(raw_items)
            ]

        parsed = CategorizedReceiptResult.model_validate_json(response.text)
        by_index = {item.index: item for item in parsed.items}

        result: list[CategorizedReceiptItem] = []
        for idx, raw_item in enumerate(raw_items):
            matched = by_index.get(idx)
            if matched is None:
                result.append(
                    CategorizedReceiptItem(
                        index=idx,
                        clean_name=raw_item.name,
                        category_id=fallback_id,
                    )
                )
                continue

            cat_id = (
                matched.category_id if matched.category_id in valid_ids else fallback_id
            )
            result.append(
                CategorizedReceiptItem(
                    index=idx,
                    clean_name=matched.clean_name.strip() or raw_item.name,
                    category_id=cat_id,
                )
            )
        return result
