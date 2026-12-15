from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    bot_token: str
    admin_id: int
    allowed_telegram_ids: list[int]

    webapp_url: str = "http://localhost:8000"
    host: str = "0.0.0.0"
    port: int = 8000

    database_url: str = "sqlite+aiosqlite:///./data/budget.db"

    gemini_api_key: str

    google_credentials_path: str = "google_credentials.json"
    google_drive_folder_id: str = ""
    backup_encryption_password: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings() # type: ignore
