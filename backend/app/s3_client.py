"""Компактный S3-клиент с подписью AWS Signature Version 4.

Зачем свой клиент: на Railway Bucket (и MinIO/R2) нужны только три операции —
положить, прочитать, удалить. Полный `boto3` тянет десятки зависимостей,
поэтому здесь только стандартная библиотека (`hmac`, `hashlib`,
`urllib.parse`) и уже установленный `httpx`.

Используются два стиля адресации (параметр `addressing_style`):

- `virtual` (по умолчанию) — virtual-hosted-style, как требуют новые Railway
  Storage Buckets: `<scheme>://<bucket>.<endpoint_host>/<key>`;
- `path` — path-style `<scheme>://<endpoint_host>/<bucket>/<key>` для старых
  бакетов, MinIO и Cloudflare R2.

Подпись — ровно та, что описана в AWS S3 API:

    CanonicalRequest = METHOD \\n URI \\n QUERY \\n CanonicalHeaders \\n
                       SignedHeaders \\n PayloadHash
    StringToSign     = "AWS4-HMAC-SHA256" \\n amz_date \\n scope \\n
                       SHA256(CanonicalRequest)
    SigningKey       = HMAC(HMAC(HMAC(HMAC("AWS4"+secret, date), region), "s3"),
                            "aws4_request")

Сеть в тестах не нужна: конструктор принимает готовый `httpx.Client` (или
`httpx.MockTransport`), поэтому запросы перехватываются без монкипатчинга.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx

ALGORITHM = "AWS4-HMAC-SHA256"
SERVICE = "s3"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

AddressingStyle = Literal["virtual", "path"]
ADDRESSING_STYLES: frozenset[str] = frozenset({"virtual", "path"})


class StorageError(RuntimeError):
    """Ошибка обращения к S3-хранилищу (сеть, подпись, ответ сервера)."""


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac_sha256(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def _quote_segment(segment: str) -> str:
    """URL-кодирование одного сегмента пути (пробел → %20, слеш не кодируется)."""
    return quote(segment, safe="-_.~")


def _encode_key(key: str) -> str:
    """Безопасный путь объекта: без `..`, ведущих слешей и пустых сегментов."""
    segments = [
        segment
        for segment in key.replace("\\", "/").split("/")
        if segment not in ("", ".")
    ]
    if not segments or any(segment == ".." for segment in segments):
        raise ValueError(f"Invalid S3 object key: {key!r}")
    return "/".join(_quote_segment(segment) for segment in segments)


class S3Client:
    """PUT/GET/DELETE объекта в S3-совместимом хранилище.

    `addressing_style="virtual"` (по умолчанию) ставит бакет в поддомен
    (`<bucket>.<endpoint_host>`), `"path"` — в путь (`/<bucket>/<key>`).
    """

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
        addressing_style: AddressingStyle = "virtual",
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        now_utc: Callable[[], datetime] | None = None,
    ) -> None:
        missing = [
            name
            for name, value in (
                ("S3_ENDPOINT_URL", endpoint_url),
                ("S3_BUCKET", bucket),
                ("S3_ACCESS_KEY_ID", access_key_id),
                ("S3_SECRET_ACCESS_KEY", secret_access_key),
            )
            if not (value or "").strip()
        ]
        if missing:
            raise ValueError(
                "S3 storage is selected but required settings are empty: "
                + ", ".join(missing)
            )

        parsed = urlsplit(endpoint_url.strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"S3_ENDPOINT_URL must be an absolute http(s) URL, got {endpoint_url!r}"
            )
        if addressing_style not in ADDRESSING_STYLES:
            raise ValueError(
                f"addressing_style must be 'virtual' or 'path', got {addressing_style!r}"
            )

        bucket_name = bucket.strip()
        self._scheme = parsed.scheme
        self._addressing_style: AddressingStyle = addressing_style
        self._host = self._resolve_host(parsed.netloc, bucket_name)
        # Endpoint может содержать префикс пути (например, reverse-proxy).
        self._base_path = parsed.path.rstrip("/")
        self._bucket = bucket_name
        self._access_key_id = access_key_id.strip()
        self._secret_access_key = secret_access_key
        self._region = region or "auto"
        self._now_utc = now_utc or (lambda: datetime.now(timezone.utc))
        self._client = client or httpx.Client(
            timeout=timeout, transport=transport
        )

    def _resolve_host(self, endpoint_host: str, bucket: str) -> str:
        """Хост для заголовка `host` и URL с учётом стиля адресации.

        В virtual-style бакет уходит в поддомен; порт сохраняется, потому что
        он часть `netloc`. Если endpoint уже начинается с `<bucket>.`, префикс
        не дублируется.
        """
        if self._addressing_style == "path":
            return endpoint_host
        prefix = f"{bucket}."
        if endpoint_host.lower().startswith(prefix.lower()):
            return endpoint_host
        return prefix + endpoint_host

    # --- подпись -------------------------------------------------------

    def _canonical_uri(self, encoded_key: str) -> str:
        if self._addressing_style == "virtual":
            return f"{self._base_path}/{encoded_key}"
        return f"{self._base_path}/{_quote_segment(self._bucket)}/{encoded_key}"

    def _sign_headers(
        self,
        method: str,
        canonical_uri: str,
        payload_hash: str,
        content_type: str | None,
    ) -> dict[str, str]:
        """Собрать заголовки запроса, включая `Authorization`."""
        now = self._now_utc()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        datestamp = now.strftime("%Y%m%d")

        headers = {
            "host": self._host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type is not None:
            headers["content-type"] = content_type

        names = sorted(headers)
        signed_headers = ";".join(names)
        canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in names)
        canonical_request = "\n".join(
            [
                method,
                canonical_uri,
                "",  # query string: у нас его нет
                canonical_headers,
                signed_headers,
                payload_hash,
            ]
        )

        scope = f"{datestamp}/{self._region}/{SERVICE}/aws4_request"
        string_to_sign = "\n".join(
            [ALGORITHM, amz_date, scope, _sha256_hex(canonical_request.encode())]
        )

        signing_key = _hmac_sha256(
            _hmac_sha256(
                _hmac_sha256(
                    _hmac_sha256(
                        ("AWS4" + self._secret_access_key).encode("utf-8"),
                        datestamp,
                    ),
                    self._region,
                ),
                SERVICE,
            ),
            "aws4_request",
        )
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        headers["Authorization"] = (
            f"{ALGORITHM} Credential={self._access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return headers

    # --- запросы -------------------------------------------------------

    def _request(
        self,
        method: str,
        key: str,
        *,
        data: bytes = b"",
        content_type: str | None = None,
    ) -> httpx.Response:
        encoded_key = _encode_key(key)
        canonical_uri = self._canonical_uri(encoded_key)
        payload_hash = _sha256_hex(data) if data else EMPTY_SHA256
        headers = self._sign_headers(
            method, canonical_uri, payload_hash, content_type
        )
        url = f"{self._scheme}://{self._host}{canonical_uri}"
        try:
            return self._client.request(
                method, url, content=data, headers=headers
            )
        except httpx.HTTPError as exc:
            raise StorageError(f"S3 {method} {key} failed: {exc}") from exc

    def put_object(self, key: str, data: bytes, content_type: str) -> None:
        response = self._request(
            "PUT", key, data=data, content_type=content_type
        )
        if not 200 <= response.status_code < 300:
            raise StorageError(
                f"S3 PUT {key} failed: {response.status_code}"
            )

    def get_object(self, key: str) -> bytes:
        response = self._request("GET", key)
        if response.status_code == 404:
            raise FileNotFoundError(key)
        if not 200 <= response.status_code < 300:
            raise StorageError(
                f"S3 GET {key} failed: {response.status_code}"
            )
        return response.content

    def delete_object(self, key: str) -> None:
        response = self._request("DELETE", key)
        # 404 — объект уже удалён: удаление идемпотентно.
        if response.status_code in (200, 204, 404):
            return
        raise StorageError(
            f"S3 DELETE {key} failed: {response.status_code}"
        )
