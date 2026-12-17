import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.bot.handlers import commands, free_input, receipts
from app.bot.middlewares.auth import AuthMiddleware
from app.config import settings
from app.db.seed import run_seed
from app.web.routers import analytics, auth, dashboard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


def create_bot_and_dispatcher() -> tuple[Bot, Dispatcher]:
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher()

    auth_middleware = AuthMiddleware()
    dp.message.middleware(auth_middleware)
    dp.callback_query.middleware(auth_middleware)

    dp.include_router(commands.router)
    dp.include_router(receipts.router)
    dp.include_router(free_input.router)

    return bot, dp


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:  # noqa: UP043
    await run_seed()
    bot, dp = create_bot_and_dispatcher()

    polling_task = asyncio.create_task(
        dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
            handle_signals=False,
        )
    )
    logger.info("Telegram bot polling started.")

    try:
        yield
    finally:
        logger.info("Shutting down Telegram bot...")
        if dp._running:  # type: ignore
            await dp.stop_polling()
        polling_task.cancel()
        try:
            await asyncio.wait_for(polling_task, timeout=3.0)
        except asyncio.CancelledError, TimeoutError:
            pass
        await bot.session.close()


app = FastAPI(title="Family Budget Service", lifespan=lifespan)
app.include_router(dashboard.router)
app.include_router(auth.router)
app.include_router(analytics.router)

WEBAPP_HTML_PATH = Path(__file__).resolve().parent / "web" / "templates" / "index.html"


@app.get("/webapp", response_class=HTMLResponse)
async def serve_webapp() -> HTMLResponse:
    if not WEBAPP_HTML_PATH.exists():
        return HTMLResponse("<h1>WebApp template not found</h1>", status_code=404)
    return HTMLResponse(WEBAPP_HTML_PATH.read_text(encoding="utf-8"))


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
