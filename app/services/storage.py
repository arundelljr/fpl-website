"""Small JSON store: a Cloud Storage bucket in production, a local folder otherwise."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class JSONStore(Protocol):
    async def get(self, key: str) -> dict | None: ...

    async def put(self, key: str, value: dict) -> None: ...


class LocalStore:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def _path(self, key: str) -> Path:
        return self.directory / key

    async def get(self, key: str) -> dict | None:
        path = self._path(key)
        if not path.exists():
            return None
        return json.loads(path.read_text())

    async def put(self, key: str, value: dict) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2))


class GCSStore:
    """Uses Cloud Run's own service account, so it needs no keys: give that
    account the "Storage Object User" role on the bucket."""

    def __init__(self, bucket_name: str):
        from google.cloud import storage  # imported here so local runs don't need GCP credentials

        self.bucket = storage.Client().bucket(bucket_name)

    async def get(self, key: str) -> dict | None:
        from google.api_core.exceptions import NotFound

        def read() -> dict | None:
            try:
                return json.loads(self.bucket.blob(key).download_as_text())
            except NotFound:
                return None

        return await asyncio.to_thread(read)

    async def put(self, key: str, value: dict) -> None:
        blob = self.bucket.blob(key)
        await asyncio.to_thread(blob.upload_from_string, json.dumps(value, indent=2), content_type="application/json")


def make_store(bucket: str, directory: str) -> JSONStore:
    if bucket:
        return GCSStore(bucket)
    return LocalStore(directory)
