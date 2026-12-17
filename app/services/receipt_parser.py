from dataclasses import dataclass
from decimal import Decimal


class ReceiptParseError(Exception):
    """Базова помилка обробки фіскального чека."""


class ReceiptNotReadyError(ReceiptParseError):
    """Чек ще не фіскалізовано (потрібен повтор)."""


@dataclass(slots=True)
class RawReceiptItem:
    name: str
    quantity: Decimal
    price: Decimal


@dataclass(slots=True)
class ParsedReceiptData:
    receipt_url: str
    merchant: str
    total_amount: Decimal
    items: list[RawReceiptItem]
