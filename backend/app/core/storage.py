"""Design photo storage: the local disk (development) or Azure Blob Storage (production), always behind
short-lived signed links. Nothing is publicly listable or permanently linkable.

Keys look like "shop_12/345_<random>.jpg" (Design.photo_filename). Links expire after PHOTO_LINK_MINUTES and
are bucketed to the hour, so the same photo keeps the same URL for a while and the browser can cache it.

* local: GET /media/photos/<key>?e=<expiry>&s=<signature>, an HMAC made with a key derived from JWT_SECRET.
* azure: a read-only SAS link for one blob, straight from Blob Storage (the API never streams the bytes).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger("app.storage")
CONTENT_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class PhotoStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> None: ...
    def url(self, key: str) -> str: ...


def link_expiry(now: float | None = None) -> int:
    """End of the current hour plus PHOTO_LINK_MINUTES: stable within the hour, valid for at least that long."""
    now = time.time() if now is None else now
    return int(now // 3600 + 1) * 3600 + get_settings().PHOTO_LINK_MINUTES * 60


def _signing_key() -> bytes:
    return hmac.new(get_settings().JWT_SECRET.get_secret_value().encode(), b"kraftly-photo-links",
                    hashlib.sha256).digest()


def sign(key: str, expires: int) -> str:
    return hmac.new(_signing_key(), f"{key}|{expires}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(key: str, expires: int, signature: str) -> bool:
    return expires >= time.time() and hmac.compare_digest(sign(key, expires), signature or "")


class LocalStore:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("bad photo key")
        return p

    def put(self, key: str, data: bytes, content_type: str) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def delete_prefix(self, prefix: str) -> None:
        folder = self._path(prefix.rstrip("/"))
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass

    def file(self, key: str) -> Path | None:
        try:
            p = self._path(key)
        except ValueError:
            return None
        return p if p.is_file() else None

    def url(self, key: str) -> str:
        exp = link_expiry()
        return f"{get_settings().API_PUBLIC_URL.rstrip('/')}/media/photos/{key}?e={exp}&s={sign(key, exp)}"


class AzureBlobStore:
    def __init__(self, connection_string: str, container: str):
        from azure.storage.blob import BlobServiceClient

        self.service = BlobServiceClient.from_connection_string(connection_string)
        self.container = self.service.get_container_client(container)
        self.container_name = container
        self.account_key = self.service.credential.account_key if self.service.credential else None

    def put(self, key: str, data: bytes, content_type: str) -> None:
        from azure.storage.blob import ContentSettings

        self.container.upload_blob(key, data, overwrite=True,
                                   content_settings=ContentSettings(content_type=content_type,
                                                                    cache_control="private, max-age=3600"))

    def delete(self, key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.container.delete_blob(key)
        except ResourceNotFoundError:
            pass

    def delete_prefix(self, prefix: str) -> None:
        for blob in self.container.list_blobs(name_starts_with=prefix.rstrip("/") + "/"):
            self.delete(blob.name)

    def url(self, key: str) -> str:
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas

        sas = generate_blob_sas(account_name=self.service.account_name, container_name=self.container_name,
                                blob_name=key, account_key=self.account_key,
                                permission=BlobSasPermissions(read=True),
                                expiry=datetime.fromtimestamp(link_expiry(), UTC), protocol="https")
        return f"{self.container.url}/{key}?{sas}"


@lru_cache
def _store(kind: str, root: str, conn: str, container: str) -> PhotoStore:
    if kind == "azure":
        return AzureBlobStore(conn, container)
    return LocalStore(Path(root))


def photos() -> PhotoStore:
    s = get_settings()
    return _store(s.PHOTO_STORAGE, str(s.photo_dir), s.AZURE_STORAGE_CONNECTION_STRING.get_secret_value(),
                  s.AZURE_STORAGE_CONTAINER)


def content_type(key: str) -> str:
    return CONTENT_TYPES.get(key.rsplit(".", 1)[-1].lower(), "application/octet-stream")
