import re
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Account,
    Category,
    Transaction,
    TransactionItem,
    TransactionType,
)
from app.services.currency_service import CurrencyService

TRANSFER_PATTERN = re.compile(
    r'^Перевод денег:\s*(Из|На)\s*"([^"]+)"$',
    re.IGNORECASE,
)


@dataclass
class RawQifRecord:
    date: datetime
    amount: Decimal
    payee: str
    category_raw: str
    memo: str
    kind: str  # income | expense | transfer_in | transfer_out | adjustment
    transfer_account_name: str | None = None


class QifImportService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def decode_bytes(raw_bytes: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-8", "cp1251"):
            try:
                return raw_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace")

    def parse_qif(self, content: str) -> list[RawQifRecord]:
        records: list[RawQifRecord] = []
        blocks = content.split("^")

        for block in blocks:
            lines = [
                line.strip() for line in block.strip().splitlines() if line.strip()
            ]
            if not lines:
                continue

            raw_date = ""
            raw_amount = ""
            payee = ""
            category_raw = ""
            memo = ""

            for line in lines:
                prefix = line[0].lower()
                value = line[1:].strip()
                if prefix == "d":
                    raw_date = value
                elif prefix == "t":
                    raw_amount = value.replace(" ", "").replace(",", ".")
                elif prefix == "p":
                    payee = value
                elif prefix == "l":
                    category_raw = value
                elif prefix == "m":
                    memo = value

            if not raw_date or not raw_amount:
                continue

            try:
                tx_date = datetime.strptime(raw_date, "%d.%m.%Y").replace(
                    hour=12, minute=0, second=0
                )
                amount = Decimal(raw_amount).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            except Exception:  # noqa: BLE001, S112
                continue

            record = self._classify_record(
                tx_date=tx_date,
                amount=amount,
                payee=payee,
                category_raw=category_raw,
                memo=memo,
            )
            records.append(record)

        return records

    @staticmethod
    def _classify_record(
        tx_date: datetime,
        amount: Decimal,
        payee: str,
        category_raw: str,
        memo: str,
    ) -> RawQifRecord:
        is_service = payee.lower() == "<служебный>"

        if is_service:
            match = TRANSFER_PATTERN.match(category_raw)
            if match:
                direction_word = match.group(1).lower()
                other_acc_name = match.group(2).strip()
                kind = "transfer_in" if direction_word == "из" else "transfer_out"
                return RawQifRecord(
                    date=tx_date,
                    amount=amount,
                    payee=payee,
                    category_raw=category_raw,
                    memo=memo,
                    kind=kind,
                    transfer_account_name=other_acc_name,
                )

            return RawQifRecord(
                date=tx_date,
                amount=amount,
                payee=payee,
                category_raw=category_raw or "Корректировка остатка",
                memo=memo,
                kind="adjustment",
            )

        clean_cat = category_raw.strip() or "Без категории"
        kind = "income" if amount >= Decimal("0.00") else "expense"
        return RawQifRecord(
            date=tx_date,
            amount=amount,
            payee=payee,
            category_raw=clean_cat,
            memo=memo,
            kind=kind,
        )

    async def build_preview(self, content: str) -> dict:
        records = self.parse_qif(content)
        if not records:
            raise ValueError("Файл порожній або не містить коректних QIF-записів.")

        categories_stat: dict[str, dict] = {}
        transfer_accounts_stat: dict[str, int] = {}
        adjustments_count = 0

        for rec in records:
            if rec.kind in ("income", "expense"):
                key = f"{rec.kind}::{rec.category_raw}"
                if key not in categories_stat:
                    categories_stat[key] = {
                        "raw_name": rec.category_raw,
                        "type": rec.kind,
                        "count": 0,
                        "total_amount": Decimal("0.00"),
                    }
                categories_stat[key]["count"] += 1
                categories_stat[key]["total_amount"] += abs(rec.amount)
            elif (
                rec.kind in ("transfer_in", "transfer_out")
                and rec.transfer_account_name
            ):
                name = rec.transfer_account_name
                transfer_accounts_stat[name] = transfer_accounts_stat.get(name, 0) + 1
            elif rec.kind == "adjustment":
                adjustments_count += 1

        dates = [r.date for r in records]
        sorted_cats = sorted(
            categories_stat.values(),
            key=lambda x: (-x["count"], x["raw_name"]),
        )

        return {
            "total_records": len(records),
            "date_from": min(dates).strftime("%Y-%m-%d"),
            "date_to": max(dates).strftime("%Y-%m-%d"),
            "adjustments_count": adjustments_count,
            "categories": [
                {
                    "raw_name": c["raw_name"],
                    "type": c["type"],
                    "count": c["count"],
                    "total_amount": float(c["total_amount"]),
                }
                for c in sorted_cats
            ],
            "transfer_accounts": [
                {"raw_name": name, "count": cnt}
                for name, cnt in sorted(
                    transfer_accounts_stat.items(), key=lambda x: (-x[1], x[0])
                )
            ],
        }

    async def commit_import(
        self,
        content: str,
        user_id: int,
        target_account_id: int,
        project_id: int | None,
        category_map: dict[str, int | None],
        account_map: dict[str, int | None],
        update_account_balance: bool = False,
        import_adjustments: bool = False,
        skip_duplicate_transfers: bool = True,
    ) -> dict:
        target_acc = await self.session.get(Account, target_account_id)
        if not target_acc:
            raise ValueError("Цільовий рахунок не знайдено.")

        records = self.parse_qif(content)
        currency_service = CurrencyService(self.session)
        rate_to_uah = await currency_service.get_rate_to_uah(target_acc.currency)

        imported_count = 0
        skipped_count = 0
        dedup_transfers_count = 0
        balance_delta = Decimal("0.00")

        for rec in records:
            abs_amt = abs(rec.amount)
            if abs_amt == Decimal("0.00"):
                skipped_count += 1
                continue

            base_uah = (abs_amt * rate_to_uah).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            if rec.kind == "adjustment":
                if not import_adjustments:
                    skipped_count += 1
                    continue

                comment_parts = [rec.category_raw, rec.memo]
                tx = Transaction(
                    account_id=target_acc.id,
                    to_account_id=None,
                    user_id=user_id,
                    project_id=None,
                    type=TransactionType.ADJUSTMENT,
                    amount_from=rec.amount,
                    amount_to=None,
                    base_currency_amount=base_uah,
                    merchant="Імпорт QIF",
                    comment=" — ".join([p for p in comment_parts if p]),
                    created_at=rec.date,
                )
                self.session.add(tx)
                balance_delta += rec.amount
                imported_count += 1
                continue

            if rec.kind in ("transfer_in", "transfer_out"):
                other_id = account_map.get(rec.transfer_account_name or "")
                if not other_id or other_id == target_acc.id:
                    skipped_count += 1
                    continue

                other_acc = await self.session.get(Account, other_id)
                if not other_acc:
                    skipped_count += 1
                    continue

                if rec.kind == "transfer_out":
                    from_acc, to_acc = target_acc, other_acc
                else:
                    from_acc, to_acc = other_acc, target_acc

                if skip_duplicate_transfers:
                    day_start = rec.date.replace(
                        hour=0, minute=0, second=0, microsecond=0
                    )
                    day_end = rec.date.replace(
                        hour=23, minute=59, second=59, microsecond=999999
                    )
                    dup_stmt = select(Transaction.id).where(
                        and_(
                            Transaction.type == TransactionType.TRANSFER,
                            Transaction.account_id == from_acc.id,
                            Transaction.to_account_id == to_acc.id,
                            Transaction.amount_from == abs_amt,
                            Transaction.created_at >= day_start,
                            Transaction.created_at <= day_end,
                        )
                    )
                    if (await self.session.execute(dup_stmt)).first() is not None:
                        dedup_transfers_count += 1
                        continue

                tx = Transaction(
                    account_id=from_acc.id,
                    to_account_id=to_acc.id,
                    user_id=user_id,
                    project_id=None,
                    type=TransactionType.TRANSFER,
                    amount_from=abs_amt,
                    amount_to=abs_amt,
                    base_currency_amount=base_uah,
                    merchant=None,
                    comment=rec.memo or f"Імпорт QIF: {rec.category_raw}",
                    created_at=rec.date,
                )
                self.session.add(tx)

                if rec.kind == "transfer_out":
                    balance_delta -= abs_amt
                    if update_account_balance:
                        other_acc.balance += abs_amt
                else:
                    balance_delta += abs_amt
                    if update_account_balance:
                        other_acc.balance -= abs_amt

                imported_count += 1
                continue

            map_key = f"{rec.kind}::{rec.category_raw}"
            mapped_cat_id = category_map.get(map_key)
            if not mapped_cat_id:
                skipped_count += 1
                continue

            category = await self.session.get(Category, mapped_cat_id)
            if not category:
                skipped_count += 1
                continue

            is_income = category.type.value == "income"
            tx_type = TransactionType.INCOME if is_income else TransactionType.EXPENSE
            comment_text = (
                " — ".join(
                    [
                        p
                        for p in [rec.memo, f"[{rec.category_raw}]" if rec.memo else ""]
                        if p
                    ]
                )
                or rec.category_raw
            )

            tx = Transaction(
                account_id=target_acc.id,
                to_account_id=None,
                user_id=user_id,
                project_id=project_id,
                type=tx_type,
                amount_from=abs_amt,
                amount_to=None,
                base_currency_amount=base_uah,
                merchant=rec.payee or None,
                comment=comment_text,
                created_at=rec.date,
            )
            self.session.add(tx)
            await self.session.flush()

            self.session.add(
                TransactionItem(
                    transaction_id=tx.id,
                    category_id=category.id,
                    project_id=project_id,
                    item_name=comment_text[:250],
                    quantity=Decimal(1),
                    price=abs_amt,
                )
            )

            balance_delta += abs_amt if is_income else -abs_amt
            imported_count += 1

        if update_account_balance:
            target_acc.balance += balance_delta

        await self.session.commit()
        return {
            "status": "ok",
            "imported": imported_count,
            "skipped": skipped_count,
            "deduplicated_transfers": dedup_transfers_count,
        }
