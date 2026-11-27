from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jwt

from app.core.config import get_settings


class StorageProvider(ABC):
    @abstractmethod
    def save_bytes(self, folder: str, filename: str, content: bytes) -> str:
        """Save file bytes and return private object key."""

    @abstractmethod
    def read_bytes(self, object_key: str) -> bytes:
        """Read private file bytes."""

    @abstractmethod
    def delete_object(self, object_key: str) -> None:
        """Delete private object."""

    def generate_signed_token(self, object_key: str, organization_id: str, ttl_seconds: int = 300) -> str:
        settings = get_settings()
        exp = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        return jwt.encode(
            {"key": object_key, "org": organization_id, "type": "file_dl", "exp": exp},
            settings.SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )

    def verify_signed_token(self, token: str) -> dict:
        settings = get_settings()
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


class LocalStorageProvider(StorageProvider):
    def __init__(self, base_dir: str) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, object_key: str) -> Path:
        target = (self.base_dir / object_key).resolve()
        if not str(target).startswith(str(self.base_dir)):
            raise ValueError("Invalid object key path traversal attempt")
        return target

    def save_bytes(self, folder: str, filename: str, content: bytes) -> str:
        safe_name = Path(filename).name.replace(" ", "_")
        object_key = f"{folder.strip('/')}/{uuid4().hex}_{safe_name}"
        target = self._safe_path(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return object_key

    def read_bytes(self, object_key: str) -> bytes:
        target = self._safe_path(object_key)
        if not target.exists():
            raise FileNotFoundError(f"Object not found: {object_key}")
        return target.read_bytes()

    def delete_object(self, object_key: str) -> None:
        target = self._safe_path(object_key)
        if target.exists():
            target.unlink()


class MinIOStorageProvider(StorageProvider):
    """Self-hosted S3-compatible MinIO storage adapter."""

    def __init__(self) -> None:
        import boto3
        from botocore.client import Config

        settings = get_settings()
        scheme = "https" if settings.MINIO_SECURE else "http"
        self.bucket = settings.MINIO_BUCKET
        self.client = boto3.client(
            "s3",
            endpoint_url=f"{scheme}://{settings.MINIO_ENDPOINT}",
            aws_access_key_id=settings.MINIO_ACCESS_KEY,
            aws_secret_access_key=settings.MINIO_SECRET_KEY,
            config=Config(signature_version="s3v4"),
            region_name="us-east-1",
        )
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            self.client.create_bucket(Bucket=self.bucket)

    def save_bytes(self, folder: str, filename: str, content: bytes) -> str:
        safe_name = Path(filename).name.replace(" ", "_")
        object_key = f"{folder.strip('/')}/{uuid4().hex}_{safe_name}"
        self.client.put_object(Bucket=self.bucket, Key=object_key, Body=content)
        return object_key

    def read_bytes(self, object_key: str) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=object_key)
        return resp["Body"].read()

    def delete_object(self, object_key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=object_key)


def get_storage_provider() -> StorageProvider:
    settings = get_settings()
    if settings.STORAGE_BACKEND == "minio":
        return MinIOStorageProvider()
    return LocalStorageProvider(settings.LOCAL_STORAGE_PATH)
