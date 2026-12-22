import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.bot.handlers import free_input, receipts
from app.bot.middlewares.auth import DatabaseAuthMiddleware
from app.bot.middlewares.auto_delete import (
    IncomingAutoDeleteMiddleware,
    OutgoingAutoDeleteMiddleware,
)
from app.config import settings
from app.db.base import AsyncSessionLocal
from app.db.seed import run_seed
from app.services.analytics_service import AnalyticsService
from app.services.currency_service import CurrencyService
from app.services.scheduler_service import setup_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def init_currencies_background() -> None:
    async with AsyncSessionLocal() as session:
        try:
            currency_service = CurrencyService(session)
            await currency_service.sync_rates()
            await currency_service.ensure_history_backfilled(days=365)

            analytics_service = AnalyticsService(session)
            await analytics_service.backfill_net_worth_history(days=365)
            await analytics_service.create_net_worth_snapshot()
            await session.commit()
            logger.info("Історію та курси валют синхронізовано.")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Не вдалося оновити курси валют: %s", exc)


def create_bot_and_dispatcher() -> tuple[Bot, Dispatcher]:
    bot = Bot(token=settings.bot_token)
    bot.session.middleware(OutgoingAutoDeleteMiddleware())

    dp = Dispatcher()

    dp.message.middleware(IncomingAutoDeleteMiddleware())

    auth_middleware = DatabaseAuthMiddleware()
    dp.message.middleware(auth_middleware)
    dp.callback_query.middleware(auth_middleware)

    dp.include_router(receipts.router)
    dp.include_router(free_input.router)

    return bot, dp


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:  # noqa: UP043
    await run_seed()
    asyncio.create_task(init_currencies_background())

    bot, dp = create_bot_and_dispatcher()

    polling_task = asyncio.create_task(
        dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            handle_signals=False,
        )
    )

    scheduler = setup_scheduler(bot)
    scheduler.start()
    logger.info("Telegram bot polling & APScheduler (currencies + backups) started.")

    try:
        yield
    finally:
        logger.info("Shutting down background tasks...")
        scheduler.shutdown(wait=False)
        if dp._running:  # type: ignore
            await dp.stop_polling()
        polling_task.cancel()
        try:
            await asyncio.wait_for(polling_task, timeout=3.0)
        except asyncio.CancelledError, TimeoutError:
            pass
        await bot.session.close()


app = FastAPI(
    title="Family Budget Service",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.mount("/static", StaticFiles(directory="app/web/static"), name="static")

from app.web.routers import analytics, auth, dashboard

app.include_router(dashboard.router)
app.include_router(auth.router)
app.include_router(analytics.router)

WEBAPP_HTML_PATH = Path(__file__).resolve().parent / "web" / "templates" / "index.html"


@app.get("/webapp", response_class=HTMLResponse)
async def serve_webapp() -> HTMLResponse:
    if not WEBAPP_HTML_PATH.exists():
        return HTMLResponse("<h1>WebApp template not found</h1>", status_code=404)
    return HTMLResponse(WEBAPP_HTML_PATH.read_text(encoding="utf-8"))


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    return FileResponse(settings.favicon_path, media_type="image/svg+xml")


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )
