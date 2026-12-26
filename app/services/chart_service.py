import asyncio
import io
from datetime import datetime
from decimal import Decimal

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Category,
    Transaction,
    TransactionItem,
    TransactionType,
)


class ChartService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def generate_monthly_expense_chart(
        self,
        year: int | None = None,
        month: int | None = None,
    ) -> tuple[bytes | None, str]:
        now = datetime.now()
        target_year = year or now.year
        target_month = month or now.month

        cat_res = await self.session.execute(select(Category))
        categories = {c.id: c for c in cat_res.scalars().all()}

        stmt = (
            select(
                TransactionItem.category_id,
                func.sum(TransactionItem.price).label("total_spent"),
            )
            .join(Transaction, TransactionItem.transaction_id == Transaction.id)
            .where(
                Transaction.type == TransactionType.EXPENSE,
                extract("year", Transaction.created_at) == target_year,
                extract("month", Transaction.created_at) == target_month,
            )
            .group_by(TransactionItem.category_id)
        )
        result = await self.session.execute(stmt)
        rows = result.all()

        if not rows:
            return (
                None,
                f"За {target_month:02d}.{target_year} витрат ще не зафіксовано.",
            )

        grouped_by_root: dict[str, Decimal] = {}
        for cat_id, raw_total in rows:
            amount = Decimal(str(raw_total))
            if amount <= Decimal("0.00"):
                continue
            cat = categories.get(cat_id)
            root_cat = categories.get(cat.parent_id) if (cat and cat.parent_id) else cat
            name = root_cat.name if root_cat else "Інше"
            grouped_by_root[name] = grouped_by_root.get(name, Decimal("0.00")) + amount

        if not grouped_by_root:
            return (
                None,
                f"За {target_month:02d}.{target_year} витрат ще не зафіксовано.",
            )

        sorted_items = sorted(grouped_by_root.items(), key=lambda x: x[1], reverse=True)
        total_sum = sum((val for _, val in sorted_items), Decimal("0.00"))

        labels = [name for name, _ in sorted_items]
        values = [float(val) for _, val in sorted_items]

        png_bytes = await asyncio.to_thread(
            self._render_donut_png,
            labels,
            values,
            float(total_sum),
            f"{target_month:02d}.{target_year}",
        )

        lines = [
            f"📈 <b>Витрати за {target_month:02d}.{target_year}: {total_sum:,.2f} UAH</b>\n"
        ]
        for name, val in sorted_items:
            pct = (val / total_sum * Decimal(100)).quantize(Decimal("0.1"))
            lines.append(f"• {name}: <b>{val:,.2f} UAH</b> ({pct}%)")

        return png_bytes, "\n".join(lines)

    def _render_donut_png(
        self,
        labels: list[str],
        values: list[float],
        total_sum: float,
        period_label: str,
    ) -> bytes:
        fig, ax = plt.subplots(figsize=(8, 5), dpi=140)
        cmap = plt.get_cmap("Set3")
        colors = [cmap(i % cmap.N) for i in range(len(values))]

        wedges, _ = ax.pie(
            values,
            startangle=140,
            colors=colors,
            wedgeprops={"width": 0.42, "edgecolor": "white", "linewidth": 2},
        )

        ax.text(
            0,
            0,
            f"Разом\n{total_sum:,.0f} ₴",
            ha="center",
            va="center",
            fontsize=12,
            fontweight="bold",
            color="#1f2937",
        )

        legend_labels = [
            f"{lbl} — {val:,.0f} ₴ ({val / total_sum * 100:.1f}%)"
            for lbl, val in zip(labels, values)
        ]
        ax.legend(
            wedges,
            legend_labels,
            loc="center left",
            bbox_to_anchor=(0.95, 0.5),
            frameon=False,
            fontsize=9,
        )
        ax.set_title(
            f"Структура витрат ({period_label})",
            fontsize=14,
            fontweight="bold",
            pad=12,
        )

        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format="png", bbox_inches="tight")
        plt.close(fig)
        buf.seek(0)
        return buf.getvalue()
