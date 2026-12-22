import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime
from datetime import time as dt_time
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import get_db_session
from app.db.models import Transaction, TransactionSource, User, UserRole
from app.services.transaction_service import BOT_DAILY_TX_LIMIT

router = APIRouter(prefix="/api/auth", tags=["auth"])

TOKEN_TTL_SECONDS = 30 * 24 * 3600  # 30 днів


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000
    )
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    try:
        _, salt, expected_hex = stored_hash.split("$", 2)
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except ValueError:
        return False


def create_access_token(user_id: int) -> str:
    payload = {"sub": user_id, "exp": int(time.time()) + TOKEN_TTL_SECONDS}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        settings.secret_key.encode("utf-8"), b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{b64}.{sig}"


def decode_access_token(token: str) -> int | None:
    if "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        settings.secret_key.encode("utf-8"), b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        )
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return int(payload["sub"])
    except Exception:  # noqa: BLE001
        return None


async def get_current_web_user(
    authorization: Annotated[str | None, Header()] = None,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Необхідна авторизація."
        )
    token = authorization.removeprefix("Bearer ").strip()
    user_id = decode_access_token(token)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Сесія недійсна або завершена.",
        )
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Користувача не знайдено."
        )
    return user


class RegisterPayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    invite_code: str = Field(..., min_length=1)
    telegram_id: int | None = None


class LoginPayload(BaseModel):
    email: str
    password: str


class ProfileUpdatePayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    telegram_id: int | None = None
    new_password: str | None = Field(default=None, min_length=6, max_length=128)


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "telegram_id": user.telegram_id,
        "role": user.role.value if hasattr(user.role, "value") else str(user.role),
        "is_bot_blocked": bool(user.is_bot_blocked),
    }


@router.post("/register")
async def register_user(
    payload: RegisterPayload,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    if not hmac.compare_digest(payload.invite_code.strip(), settings.web_invite_code):
        raise HTTPException(status_code=403, detail="Невірний код запрошення сім'ї.")

    normalized_email = payload.email.strip().lower()
    existing_email = (
        await session.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if existing_email:
        raise HTTPException(
            status_code=400, detail="Користувач із таким email уже зареєстрований."
        )

    # Якщо користувач раніше натиснув /start у боті і вказав свій telegram_id — прив'язуємо до існуючого запису,
    # щоб зберегти всю історію його транзакцій і рахунків!
    user: User | None = None
    if payload.telegram_id:
        user = (
            await session.execute(
                select(User).where(User.telegram_id == payload.telegram_id)
            )
        ).scalar_one_or_none()
        if user and user.email:
            raise HTTPException(
                status_code=400,
                detail="Цей Telegram ID уже прив'язаний до іншого акаунту.",
            )

    total_users = (await session.execute(select(func.count(User.id)))).scalar_one()

    if user is not None:
        user.name = payload.name.strip()
        user.email = normalized_email
        user.password_hash = hash_password(payload.password)
    else:
        if total_users >= 4:
            raise HTTPException(
                status_code=403, detail="Досягнуто ліміт учасників сім'ї (4 особи)."
            )
        user = User(
            name=payload.name.strip(),
            email=normalized_email,
            password_hash=hash_password(payload.password),
            telegram_id=payload.telegram_id,
            role=UserRole.ADMIN if total_users == 0 else UserRole.MEMBER,
        )
        session.add(user)

    await session.commit()
    await session.refresh(user)
    return {
        "access_token": create_access_token(user.id),
        "user": _serialize_user(user),
    }


@router.post("/login")
async def login_user(
    payload: LoginPayload,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    normalized_email = payload.email.strip().lower()
    user = (
        await session.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Невірний email або пароль.")

    return {
        "access_token": create_access_token(user.id),
        "user": _serialize_user(user),
    }


@router.get("/me")
async def get_me(current_user: Annotated[User, Depends(get_current_web_user)]) -> dict:
    return _serialize_user(current_user)


@router.patch("/me")
async def update_me(
    payload: ProfileUpdatePayload,
    current_user: Annotated[User, Depends(get_current_web_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    current_user.name = payload.name.strip()

    if payload.telegram_id != current_user.telegram_id:
        if payload.telegram_id is not None:
            conflict = (
                await session.execute(
                    select(User).where(
                        User.telegram_id == payload.telegram_id,
                        User.id != current_user.id,
                    )
                )
            ).scalar_one_or_none()
            if conflict:
                raise HTTPException(
                    status_code=400,
                    detail="Цей Telegram ID вже використовується іншим учасником.",
                )
        current_user.telegram_id = payload.telegram_id

    if payload.new_password:
        current_user.password_hash = hash_password(payload.new_password)

    await session.commit()
    await session.refresh(current_user)
    return _serialize_user(current_user)


async def get_current_admin_user(
    current_user: Annotated[User, Depends(get_current_web_user)],
) -> User:
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступ дозволено лише адміністратору сім'ї.",
        )
    return current_user


class BotBlockPayload(BaseModel):
    is_bot_blocked: bool


@router.get("/users")
async def list_family_users(
    admin_user: Annotated[User, Depends(get_current_admin_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> list[dict]:
    now_kyiv = datetime.now(ZoneInfo("Europe/Kyiv"))
    start_of_day = datetime.combine(now_kyiv.date(), dt_time.min)

    users_res = await session.execute(select(User).order_by(User.id.asc()))
    users = list(users_res.scalars().all())

    counts_stmt = (
        select(Transaction.user_id, func.count(Transaction.id))
        .where(
            Transaction.source == TransactionSource.BOT,
            Transaction.created_at >= start_of_day,
        )
        .group_by(Transaction.user_id)
    )
    counts_map = dict((await session.execute(counts_stmt)).all())

    return [
        {
            **_serialize_user(u),
            "bot_tx_today": int(counts_map.get(u.id, 0)),
            "bot_daily_limit": BOT_DAILY_TX_LIMIT,
        }
        for u in users
    ]


@router.patch("/users/{user_id}/bot-block")
async def toggle_user_bot_block(
    user_id: int,
    payload: BotBlockPayload,
    admin_user: Annotated[User, Depends(get_current_admin_user)],
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> dict:
    target_user = await session.get(User, user_id)
    if target_user is None:
        raise HTTPException(status_code=404, detail="Користувача не знайдено.")

    target_user.is_bot_blocked = payload.is_bot_blocked
    await session.commit()
    await session.refresh(target_user)
    return _serialize_user(target_user)
