from pathlib import Path
from typing import Annotated, Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE_PATH = BASE_DIR / ".env"


class Settings(BaseSettings):
    bot_token: str
    admin_id: int
    allowed_telegram_ids: Annotated[list[int], NoDecode]

    # Час автовидалення повідомлень у приватному чаті бота (у секундах)
    bot_auto_delete_seconds: int = 120
    favicon_path: Path = BASE_DIR / "app" / "web" / "static" / "favicon.svg"
    webapp_url: str = "http://localhost:8000"
    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = f"sqlite+aiosqlite:///{BASE_DIR / 'app' / 'data' / 'budget.db'}"

    gemini_api_key: str

    google_credentials_path: str
    google_drive_folder_id: str = ""
    backup_encryption_password: str = ""

    secret_key: str
    web_invite_code: str

    @field_validator("allowed_telegram_ids", mode="before")
    @classmethod
    def parse_allowed_ids(cls, value: Any) -> list[int]:
        if isinstance(value, list):
            return [int(item) for item in value]
        if isinstance(value, int):
            return [value]
        if isinstance(value, str):
            cleaned = value.strip().strip("[]")
            if not cleaned:
                return []
            return [int(item.strip()) for item in cleaned.split(",") if item.strip()]
        raise ValueError("Invalid format for allowed_telegram_ids")

    model_config = SettingsConfigDict(
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()  # type: ignore
