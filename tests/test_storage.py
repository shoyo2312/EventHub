"""Poster storage against MinIO from docker-compose.yml (the eventhub-media-test bucket)."""

import uuid

import httpx
import pytest
from botocore.exceptions import EndpointConnectionError

from app import storage
from app.config import settings
from app.errors import AppError
from app.storage import delete_public, save_public

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100


class FakeS3:
    """Records calls, or fails every call like an unreachable endpoint."""

    def __init__(self, down: bool = False):
        self.down, self.calls = down, []

    def _call(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.down:
            raise EndpointConnectionError(endpoint_url="http://down")

    def put_object(self, **kwargs):
        self._call("put_object", **kwargs)

    def delete_object(self, **kwargs):
        self._call("delete_object", **kwargs)


def _key() -> str:
    return f"posters/test-{uuid.uuid4().hex}.png"


async def test_saved_file_is_public_and_cached_for_a_year():
    key = _key()
    url = await save_public(key, PNG, "image/png")
    assert url == f"{settings.media_base_url}/{key}"
    async with httpx.AsyncClient() as http:
        r = await http.get(url)
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_delete_removes_the_file():
    url = await save_public(_key(), PNG, "image/png")
    await delete_public(url)
    async with httpx.AsyncClient() as http:
        assert (await http.get(url)).status_code == 404


async def test_delete_ignores_urls_it_did_not_store(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(storage, "_s3", fake)
    await delete_public(None)
    await delete_public("http://localhost:8000/uploads/posters/old.png")
    assert fake.calls == []


async def test_delete_failure_is_logged_not_raised(monkeypatch, caplog):
    monkeypatch.setattr(storage, "_s3", FakeS3(down=True))
    await delete_public(f"{settings.media_base_url}/posters/x.png")
    assert "posters/x.png" in caplog.text


async def test_storage_down_is_503(monkeypatch):
    monkeypatch.setattr(storage, "_s3", FakeS3(down=True))
    with pytest.raises(AppError) as e:
        await save_public("posters/x.png", PNG, "image/png")
    assert (e.value.status, e.value.code) == (503, "SERVICE_UNAVAILABLE")
