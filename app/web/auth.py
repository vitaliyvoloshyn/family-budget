import hashlib
import hmac
import json
from urllib.parse import parse_qsl

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import get_db_session
from app.db.models import User


def validate_telegram_init_data(init_data: str, bot_token: str) -> dict:
    if not init_data:
        raise ValueError("Empty initData")

    parsed_pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed_pairs.pop("hash", None)
    if not received_hash:
        raise ValueError("Missing hash in initData")

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(parsed_pairs.items())
    )
    secret_key = hmac.new(
        key=b"WebAppData",
        msg=bot_token.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()

    calculated_hash = hmac.new(
        key=secret_key,
        msg=data_check_string.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise ValueError("Invalid initData signature")

    user_raw = parsed_pairs.get("user")
    if not user_raw:
        raise ValueError("Missing user payload in initData")

    return json.loads(user_raw)


async def get_current_web_user(
    x_telegram_init_data: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    if not x_telegram_init_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Telegram-Init-Data header",
        )

    try:
        tg_user = validate_telegram_init_data(
            x_telegram_init_data, settings.bot_token
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Telegram auth failed: {exc}",
        ) from exc

    tg_id = int(tg_user.get("id", 0))
    if tg_id not in settings.allowed_telegram_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied for this Telegram user",
        )

    stmt = select(User).where(User.telegram_id == tg_id)
    result = await session.execute(stmt)
    db_user = result.scalar_one_or_none()
    if db_user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User not initialized in database",
        )

    return db_user
