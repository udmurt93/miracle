"""Тесты лёгкого S3-клиента (Шаг 26.1). Сеть не используется."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from backend.app.s3_client import (
    ALGORITHM,
    EMPTY_SHA256,
    S3Client,
    StorageError,
)

ENDPOINT = "https://storage.railway.app"
BUCKET = "miracle"
FIXED_NOW = datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def _make_client(handler, *, now=FIXED_NOW, region="auto", endpoint=ENDPOINT):
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)
    return S3Client(
        endpoint_url=endpoint,
        bucket=BUCKET,
        access_key_id="AKIDEXAMPLE",
        secret_access_key="secret",
        region=region,
        client=http_client,
        now_utc=lambda: now,
    )


def test_put_request_is_signed_with_sigv4() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200)

    client = _make_client(handler)
    client.put_object("attachments/12/file.pdf", b"%PDF-1.4", "application/pdf")

    request = captured["request"]
    headers = request.headers
    assert request.method == "PUT"
    # Path-style URL: endpoint/bucket/key, сегменты закодированы.
    assert str(request.url) == f"{ENDPOINT}/{BUCKET}/attachments/12/file.pdf"
    assert headers["host"] == "storage.railway.app"
    assert headers["x-amz-date"] == "20240102T030405Z"
    assert headers["x-amz-content-sha256"] == (
        "e16fa5d9b51928755db85b917f0297babaf22c7a47e97d9212adab56e61ba04e"
    )
    assert headers["content-type"] == "application/pdf"
    authorization = headers["Authorization"]
    assert authorization.startswith(
        f"{ALGORITHM} Credential=AKIDEXAMPLE/20240102/auto/s3/aws4_request, "
    )
    assert "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, " in (
        authorization
    )
    assert authorization.rstrip().endswith("Signature=" + _signature_of(authorization))
    assert len(_signature_of(authorization)) == 64
    int(_signature_of(authorization), 16)


def _signature_of(authorization: str) -> str:
    return authorization.rsplit("Signature=", 1)[1]


def test_signature_is_deterministic_for_fixed_now() -> None:
    def make_request() -> str:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["request"] = request
            return httpx.Response(200)

        _make_client(handler).put_object("attachments/1/a.png", b"png", "image/png")
        return captured["request"].headers["Authorization"]

    first = make_request()
    second = make_request()
    assert first == second
    # Подпись фиксирована для этих входных данных: изменение алгоритма
    # (или порядка заголовков) сломает тест.
    assert _signature_of(first) == EXPECTED_SIGNATURE


# Значение посчитано для FIXED_NOW, ключей и тела из теста выше.
EXPECTED_SIGNATURE = "ce20f42871fb3ebd5cdedbc8c6a5698bf6009d65236092bc9ce9dd2cc188e2ca"


def test_get_sends_empty_payload_hash() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200, content=b"payload")

    client = _make_client(handler)
    assert client.get_object("attachments/1/a.pdf") == b"payload"
    assert captured["request"].headers["x-amz-content-sha256"] == EMPTY_SHA256
    assert "content-type" not in captured["request"].headers


def test_key_segments_are_url_encoded() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200)

    client = _make_client(handler)
    client.put_object("attachments/12/file name+1.pdf", b"x", "application/pdf")
    assert (
        str(captured["request"].url)
        == f"{ENDPOINT}/{BUCKET}/attachments/12/file%20name%2B1.pdf"
    )


def test_non_default_port_is_part_of_host_header() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request"] = request
        return httpx.Response(200)

    client = _make_client(handler, endpoint="http://localhost:9000")
    client.put_object("attachments/1/a.pdf", b"x", "application/pdf")
    assert captured["request"].headers["host"] == "localhost:9000"


def test_put_non_2xx_raises_storage_error() -> None:
    client = _make_client(lambda request: httpx.Response(500))
    with pytest.raises(StorageError):
        client.put_object("attachments/1/a.pdf", b"x", "application/pdf")


def test_get_404_raises_file_not_found() -> None:
    client = _make_client(lambda request: httpx.Response(404))
    with pytest.raises(FileNotFoundError):
        client.get_object("attachments/1/missing.pdf")


def test_get_server_error_raises_storage_error() -> None:
    client = _make_client(lambda request: httpx.Response(503))
    with pytest.raises(StorageError):
        client.get_object("attachments/1/a.pdf")


@pytest.mark.parametrize("status", [200, 204, 404])
def test_delete_is_idempotent(status: int) -> None:
    client = _make_client(lambda request: httpx.Response(status))
    client.delete_object("attachments/1/a.pdf")


def test_delete_server_error_raises_storage_error() -> None:
    client = _make_client(lambda request: httpx.Response(500))
    with pytest.raises(StorageError):
        client.delete_object("attachments/1/a.pdf")


def test_network_error_becomes_storage_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = _make_client(handler)
    with pytest.raises(StorageError):
        client.get_object("attachments/1/a.pdf")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"endpoint_url": ""},
        {"bucket": ""},
        {"access_key_id": ""},
        {"secret_access_key": ""},
    ],
)
def test_missing_configuration_raises_value_error(kwargs: dict) -> None:
    base = {
        "endpoint_url": ENDPOINT,
        "bucket": BUCKET,
        "access_key_id": "key",
        "secret_access_key": "secret",
    }
    base.update(kwargs)
    with pytest.raises(ValueError):
        S3Client(**base)


def test_invalid_endpoint_raises_value_error() -> None:
    with pytest.raises(ValueError):
        S3Client(
            endpoint_url="storage.railway.app",
            bucket=BUCKET,
            access_key_id="key",
            secret_access_key="secret",
        )


@pytest.mark.parametrize("key", ["../secret", "attachments/../../secret", ""])
def test_invalid_key_is_rejected(key: str) -> None:
    client = _make_client(lambda request: httpx.Response(200))
    with pytest.raises(ValueError):
        client.get_object(key)
