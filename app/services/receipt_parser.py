import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlparse

import cv2
import fitz  # pymupdf
import numpy as np
from playwright.async_api import async_playwright
from pyzbar.pyzbar import decode as pyzbar_decode


class ReceiptParseError(Exception):
    """Базова помилка обробки фіскального чека."""


class ReceiptNotReadyError(ReceiptParseError):
    """Чек ще не фіскалізовано на сервері ДПС (потрібен повтор)."""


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


class ReceiptParser:
    ALLOWED_DOMAINS = ("cabinet.tax.gov.ua",)

    def extract_url_from_image_bytes(self, image_bytes: bytes) -> str:
        np_arr = np.frombuffer(image_bytes, np.uint8)
        image = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
        if image is None:
            raise ReceiptParseError("Не вдалося прочитати зображення.")

        url = self._decode_qr_from_cv_image(image)
        if url:
            return self._validate_tax_url(url)

        raise ReceiptParseError("QR-код не знайдено на зображенні.")

    def extract_url_from_pdf_bytes(self, pdf_bytes: bytes) -> str:
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        except Exception as exc:
            raise ReceiptParseError(f"Помилка відкриття PDF: {exc}") from exc

        try:
            for page_index in range(min(len(doc), 3)):
                page = doc[page_index]
                pix = page.get_pixmap(dpi=250)
                img_data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                    pix.height, pix.width, pix.n
                )
                if pix.n == 4:
                    cv_img = cv2.cvtColor(img_data, cv2.COLOR_RGBA2BGR)
                else:
                    cv_img = cv2.cvtColor(img_data, cv2.COLOR_RGB2BGR)

                url = self._decode_qr_from_cv_image(cv_img)
                if url:
                    return self._validate_tax_url(url)
        finally:
            doc.close()

        raise ReceiptParseError("QR-код не знайдено у PDF-документі.")

    def _decode_qr_from_cv_image(self, image: np.ndarray) -> str | None:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        candidates = [
            image,
            gray,
            cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1],
        ]

        qr_detector = cv2.QRCodeDetector()
        for img_variant in candidates:
            decoded_objects = pyzbar_decode(img_variant)
            for obj in decoded_objects:
                raw_text = obj.data.decode("utf-8", errors="ignore").strip()
                if raw_text.startswith("http"):
                    return raw_text

            data, _, _ = qr_detector.detectAndDecode(img_variant)
            if data and data.strip().startswith("http"):
                return data.strip()

        return None

    def _validate_tax_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.netloc.lower() not in self.ALLOWED_DOMAINS:
            raise ReceiptParseError(
                f"QR-код веде на сторонній ресурс ({parsed.netloc}), а не на чек ДПС."
            )
        return url

    async def fetch_and_parse(self, receipt_url: str) -> ParsedReceiptData:
        validated_url = self._validate_tax_url(receipt_url)

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                context = await browser.new_context(
                    locale="uk-UA",
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                )
                page = await context.new_page()
                await page.goto(validated_url, wait_until="networkidle", timeout=25000)
                await page.wait_for_timeout(1200)
                body_text = await page.inner_text("body")
            except Exception as exc:
                raise ReceiptParseError(f"Помилка завантаження сторінки ДПС: {exc}") from exc
            finally:
                await browser.close()

        return self._parse_receipt_text(validated_url, body_text)

    def _parse_receipt_text(self, receipt_url: str, raw_text: str) -> ParsedReceiptData:
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        full_text_lower = raw_text.lower()

        not_found_markers = (
            "чек не знайдено",
            "не знайдено чек",
            "інформація відсутня",
            "дані не знайдено",
        )
        if any(marker in full_text_lower for marker in not_found_markers):
            raise ReceiptNotReadyError("Чек ще не фіскалізовано на сервері ДПС.")

        merchant = self._extract_merchant(lines)
        items = self._extract_items(lines)
        total_amount = self._extract_total(lines, items)

        if not items and total_amount <= Decimal("0.00"):
            raise ReceiptNotReadyError("Сторінка чека ДПС повернула порожні дані.")

        if not items and total_amount > Decimal("0.00"):
            items = [
                RawReceiptItem(
                    name=f"Покупка ({merchant})",
                    quantity=Decimal("1.000"),
                    price=total_amount,
                )
            ]

        items = self._reconcile_items_with_total(items, total_amount)
        return ParsedReceiptData(
            receipt_url=receipt_url,
            merchant=merchant,
            total_amount=total_amount,
            items=items,
        )

    def _extract_merchant(self, lines: list[str]) -> str:
        skip_prefixes = ("фіскальний", "чек", "кабінет", "пошук", "id ", "пн ", "ід ")
        for line in lines[:12]:
            lower = line.lower()
            if any(lower.startswith(p) for p in skip_prefixes):
                continue
            if len(line) >= 3 and not line.replace(" ", "").isdigit():
                return line[:150]
        return "Магазин (чек ДПС)"

    def _extract_items(self, lines: list[str]) -> list[RawReceiptItem]:
        items: list[RawReceiptItem] = []
        qty_price_pattern = re.compile(
            r"(\d+(?:[.,]\d+)?)\s*[xх*×]\s*(\d+(?:[.,]\d+)?)"
        )
        end_sum_pattern = re.compile(r"(\d+(?:[.,]\d{2}))\s*[А-ЯA-Z]?$")

        for idx, line in enumerate(lines):
            match = qty_price_pattern.search(line)
            if not match:
                continue

            qty = Decimal(match.group(1).replace(",", "."))
            unit_price = Decimal(match.group(2).replace(",", "."))

            sum_match = end_sum_pattern.search(line[match.end() :])
            if sum_match:
                line_total = Decimal(sum_match.group(1).replace(",", "."))
            else:
                line_total = (qty * unit_price).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

            item_name = line[: match.start()].strip()
            if not item_name and idx > 0:
                item_name = lines[idx - 1].strip()

            if item_name and line_total > Decimal("0.00"):
                items.append(
                    RawReceiptItem(
                        name=item_name[:250],
                        quantity=qty.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP),
                        price=line_total,
                    )
                )
        return items

    def _extract_total(self, lines: list[str], items: list[RawReceiptItem]) -> Decimal:
        total_keywords = ("до сплати", "сума", "всього", "разом", "оплата")
        amount_pattern = re.compile(r"(\d+(?:[.,]\d{2}))")

        for line in reversed(lines):
            lower = line.lower()
            if "пдв" in lower or "акциз" in lower or "решта" in lower:
                continue
            if any(kw in lower for kw in total_keywords):
                matches = amount_pattern.findall(line)
                if matches:
                    val = Decimal(matches[-1].replace(",", "."))
                    if val > Decimal("0.00"):
                        return val

        return sum((item.price for item in items), Decimal("0.00"))

    def _reconcile_items_with_total(
        self,
        items: list[RawReceiptItem],
        total_amount: Decimal,
    ) -> list[RawReceiptItem]:
        if total_amount <= Decimal("0.00") or not items:
            return items

        items_sum = sum((item.price for item in items), Decimal("0.00"))
        diff = total_amount - items_sum

        if diff == Decimal("0.00"):
            return items

        # Корекція копійчаного заокруглення або списання бонусів магазину
        if abs(diff) <= Decimal("1.00"):
            last_item = items[-1]
            if last_item.price + diff > Decimal("0.00"):
                last_item.price += diff
                return items

        if diff < Decimal("0.00"):
            items.append(
                RawReceiptItem(
                    name="Знижка / Списання бонусів",
                    quantity=Decimal("1.000"),
                    price=diff,
                )
            )
        else:
            items.append(
                RawReceiptItem(
                    name="Додаткові нарахування / Пакет",
                    quantity=Decimal("1.000"),
                    price=diff,
                )
            )
        return items
