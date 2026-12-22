import html
import logging
from zoneinfo import ZoneInfo

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.db.base import AsyncSessionLocal
from app.services.analytics_service import AnalyticsService
from app.services.backup_service import BackupService
from app.services.currency_service import CurrencyService

logger = logging.getLogger(__name__)

KYIV_TZ = ZoneInfo("Europe/Kyiv")


async def sync_daily_currencies_job() -> None:
    async with AsyncSessionLocal() as session:
        try:
            currency_service = CurrencyService(session)
            await currency_service.sync_rates()

            analytics_service = AnalyticsService(session)
            await analytics_service.create_net_worth_snapshot()

            await session.commit()
            logger.info("Щоденні курси валют успішно оновлено.")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Помилка щоденного оновлення курсів: %s", exc)


async def daily_backup_job(bot: Bot) -> None:
    try:
        backup_service = BackupService(retention_days=30)
        await backup_service.create_and_upload_backup()
    except Exception as exc:  # noqa: BLE001
        logger.error("Помилка створення бекапу: %s", exc)

        # Отримуємо ID адміна (підставте вашу назву поля з config.py)
        admin_id = settings.admin_id

        if admin_id:
            safe_error = html.escape(str(exc))
            text = (
                "🚨 <b>Помилка нічного бекапу бази даних!</b>\n\n"
                f"<code>{safe_error}</code>"
            )
            try:
                await bot.send_message(
                    chat_id=admin_id,
                    text=text,
                    parse_mode="HTML",
                )
            except Exception as notify_exc:  # noqa: BLE001
                logger.error(
                    "Не вдалося надіслати сповіщення в Telegram: %s", notify_exc
                )


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=KYIV_TZ)

    scheduler.add_job(
        sync_daily_currencies_job,
        trigger=CronTrigger(hour=9, minute=5, timezone=KYIV_TZ),
        id="daily_currency_sync",
        replace_existing=True,
    )

    scheduler.add_job(
        daily_backup_job,
        kwargs={"bot": bot},
        trigger=CronTrigger(hour=3, minute=0, timezone=KYIV_TZ),
        id="daily_db_backup",
        replace_existing=True,
    )

    return scheduler
