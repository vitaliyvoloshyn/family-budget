import asyncio
import logging
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pyzipper
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from app.config import settings

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


class BackupService:
    def __init__(self, retention_days: int = 30) -> None:
        self.db_path = Path("./data/budget.db")
        self.credentials_path = Path(settings.google_credentials_path)
        self.folder_id = settings.google_drive_folder_id
        self.password = settings.backup_encryption_password.encode("utf-8")
        self.retention_days = retention_days

    def _get_drive_service(self):
        if not self.credentials_path.exists():
            raise FileNotFoundError(
                f"Файл OAuth токена не знайдено: {self.credentials_path.resolve()}"
            )

        creds = Credentials.from_authorized_user_file(
            str(self.credentials_path),
            scopes=SCOPES,
        )

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self.credentials_path.write_text(creds.to_json(), encoding="utf-8")

        return build("drive", "v3", credentials=creds, cache_discovery=False)

    def _create_encrypted_zip(self, temp_dir: Path) -> Path:
        """Робить безпечний знімок активної БД SQLite та шифрує його в ZIP (AES-256)."""
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Файл бази даних не знайдено: {self.db_path.resolve()}"
            )

        kyiv_tz = ZoneInfo("Europe/Kyiv")
        timestamp = datetime.now(kyiv_tz).strftime("%Y-%m-%d_%H-%M")

        raw_backup = temp_dir / f"budget_{timestamp}.db"
        zip_backup = temp_dir / f"budget_backup_{timestamp}.zip"

        with sqlite3.connect(self.db_path) as src, sqlite3.connect(raw_backup) as dst:
            src.backup(dst)

        with pyzipper.AESZipFile(
            zip_backup,
            "w",
            compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(self.password)
            zf.write(raw_backup, arcname=raw_backup.name)

        return zip_backup

    def _upload_and_cleanup_sync(self, file_path: Path) -> tuple[str, int]:
        """Завантажує новий бекап і видаляє архіви, старші за retention_days."""
        service = self._get_drive_service()

        # 1. Завантаження нового файлу
        file_metadata = {
            "name": file_path.name,
            "parents": [self.folder_id],
        }
        media = MediaFileUpload(
            str(file_path),
            mimetype="application/zip",
            resumable=True,
        )
        uploaded = (
            service.files()
            .create(body=file_metadata, media_body=media, fields="id")
            .execute()
        )
        file_id = uploaded.get("id", "")

        # 2. Пошук та видалення старих бекапів
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=self.retention_days)  # noqa: UP017
        cutoff_iso = cutoff_date.strftime("%Y-%m-%dT%H:%M:%SZ")

        query = (
            f"'{self.folder_id}' in parents "
            f"and trashed = false "
            f"and name contains 'budget_backup_' "
            f"and createdTime < '{cutoff_iso}'"
        )

        results = (
            service.files()
            .list(q=query, fields="files(id, name, createdTime)")
            .execute()
        )
        old_files = results.get("files", [])

        deleted_count = 0
        for item in old_files:
            service.files().delete(fileId=item["id"]).execute()
            logger.info("Видалено старий бекап: %s", item["name"])
            deleted_count += 1

        return file_id, deleted_count

    async def create_and_upload_backup(self) -> None:
        """Повний цикл бекапу у фоновому потоці."""
        logger.info("Починаємо створення зашифрованого бекапу БД...")
        with tempfile.TemporaryDirectory() as tmp:
            temp_dir = Path(tmp)
            zip_path = await asyncio.to_thread(self._create_encrypted_zip, temp_dir)
            file_id, deleted_count = await asyncio.to_thread(
                self._upload_and_cleanup_sync, zip_path
            )
            logger.info(
                "Бекап завантажено (ID: %s). Видалено старих копій: %d",
                file_id,
                deleted_count,
            )
