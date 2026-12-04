"""Тесты серверного хранилища вложений (Шаг 16)."""

from __future__ import annotations

import pytest

from backend.app import storage

JPEG_BYTES = bytes([0xFF, 0xD8, 0xFF]) + b"jpeg-body"
PNG_BYTES = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A]) + b"png"
WEBP_BYTES = b"RIFF" + bytes([0, 0, 0, 0]) + b"WEBP" + b"webp"
PDF_BYTES = b"%PDF-1.4 test"
DOCX_BYTES = b"PK" + bytes([3, 4]) + b"docx"
XLSX_BYTES = b"PK" + bytes([3, 4]) + b"xlsx"
ZIP_BYTES = b"PK" + bytes([5, 6]) + b"zip"


def _valid_bytes(mime_type: str) -> bytes:
    if mime_type == "image/jpeg":
        return JPEG_BYTES
    if mime_type == "image/png":
        return PNG_BYTES
    if mime_type == "image/webp":
        return WEBP_BYTES
    if mime_type == "application/pdf":
        return PDF_BYTES
    if mime_type.endswith("wordprocessingml.document"):
        return DOCX_BYTES
    if mime_type.endswith("spreadsheetml.sheet"):
        return XLSX_BYTES
    if mime_type == "application/zip":
        return ZIP_BYTES
    return b"plain text"


def test_save_resolve_and_delete_roundtrip(tmp_path) -> None:
    relative_path, mime_type, size = storage.save_attachment_bytes(
        tmp_path,
        12,
        b"%PDF-1.4 test",
        filename="homework.pdf",
        mime_type="application/pdf",
    )

    assert relative_path == relative_path.replace("\\", "/")
    assert relative_path.startswith("12/")
    assert relative_path.endswith(".pdf")
    assert mime_type == "application/pdf"
    assert size == len(b"%PDF-1.4 test")

    resolved = storage.resolve_attachment_path(tmp_path, relative_path)
    assert resolved.read_bytes() == b"%PDF-1.4 test"
    assert resolved.is_relative_to(tmp_path.resolve())

    storage.delete_attachment_file(tmp_path, relative_path)
    assert not resolved.exists()
    # Повторное удаление — тихо, без исключения.
    storage.delete_attachment_file(tmp_path, relative_path)
    storage.delete_attachment_file(tmp_path, None)


def test_generated_name_ignores_client_filename(tmp_path) -> None:
    """Имя файла генерируется: клиентское имя не влияет на путь на диске."""
    first, _, _ = storage.save_attachment_bytes(
        tmp_path, 1, JPEG_BYTES, filename="../../evil.jpg", mime_type="image/jpeg"
    )
    second, _, _ = storage.save_attachment_bytes(
        tmp_path, 1, JPEG_BYTES, filename="../../evil.jpg", mime_type="image/jpeg"
    )

    assert first != second
    assert first.startswith("1/") and ".." not in first
    assert first.endswith(".jpg")


@pytest.mark.parametrize("relative_path", ["../secret.txt", "1/../../secret.txt"])
def test_resolve_rejects_path_traversal(tmp_path, relative_path) -> None:
    (tmp_path.parent / "secret.txt").write_bytes(b"secret")

    with pytest.raises(ValueError):
        storage.resolve_attachment_path(tmp_path, relative_path)


def test_resolve_missing_file_raises_file_not_found(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        storage.resolve_attachment_path(tmp_path, "1/missing.pdf")


def test_save_rejects_empty_data(tmp_path) -> None:
    with pytest.raises(ValueError):
        storage.save_attachment_bytes(
            tmp_path, 1, b"", filename="a.pdf", mime_type="application/pdf"
        )


def test_save_rejects_too_large_file(tmp_path) -> None:
    with pytest.raises(storage.FileTooLargeError):
        storage.save_attachment_bytes(
            tmp_path,
            1,
            b"x" * 11,
            filename="a.txt",
            mime_type="text/plain",
            max_bytes=10,
        )


@pytest.mark.parametrize(
    ("filename", "mime_type", "expected_mime"),
    [
        ("photo.jpg", "image/jpeg", "image/jpeg"),
        ("photo.png", "image/png", "image/png"),
        ("scan.pdf", "application/pdf", "application/pdf"),
        (
            "report.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        # Тип без расширения — расширение подбирается по MIME.
        (None, "image/webp", "image/webp"),
        # Обобщённый MIME от клиента не мешает валидному расширению.
        (
            "table.xlsx",
            "application/octet-stream",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ],
)
def test_whitelist_accepts_safe_files(
    tmp_path, filename, mime_type, expected_mime
) -> None:
    relative_path, normalized_mime, _size = storage.save_attachment_bytes(
        tmp_path,
        3,
        _valid_bytes(expected_mime),
        filename=filename,
        mime_type=mime_type,
    )

    assert normalized_mime == expected_mime
    assert storage.resolve_attachment_path(tmp_path, relative_path).exists()


@pytest.mark.parametrize(
    ("filename", "mime_type"),
    [
        ("page.html", "text/html"),
        ("page.htm", "text/html"),
        ("image.svg", "image/svg+xml"),
        ("script.js", "application/javascript"),
        ("setup.exe", "application/x-msdownload"),
        ("script.sh", "text/x-shellscript"),
        ("unknown.bin", "application/x-unknown"),
        (None, "application/x-unknown"),
        (None, None),
        # Валидное расширение, но опасный MIME — тоже отказ.
        ("fake.pdf", "text/html"),
    ],
)
def test_whitelist_rejects_unsafe_or_unknown_files(
    tmp_path, filename, mime_type
) -> None:
    with pytest.raises(storage.UnsupportedFileTypeError):
        storage.save_attachment_bytes(
            tmp_path, 1, b"data", filename=filename, mime_type=mime_type
        )

    assert not (tmp_path / "1").exists()


@pytest.mark.parametrize(
    ("data", "mime_type"),
    [
        (b"not a pdf", "application/pdf"),
        (b"<html>", "image/png"),
        (b"GIF89a", "image/jpeg"),
        (b"RIFFxxxxNOPE", "image/webp"),
        (b"not a zip", "application/zip"),
        (b"text" + bytes([0]) + b"with-null", "text/plain"),
    ],
)
def test_magic_bytes_reject_mismatched_content(data, mime_type) -> None:
    with pytest.raises(storage.InvalidFileContentError):
        storage.validate_file_magic_bytes(data, mime_type)


@pytest.mark.parametrize(
    ("data", "mime_type"),
    [
        (JPEG_BYTES, "image/jpeg"),
        (PNG_BYTES, "image/png"),
        (WEBP_BYTES, "image/webp"),
        (PDF_BYTES, "application/pdf"),
        (DOCX_BYTES, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        (XLSX_BYTES, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        (ZIP_BYTES, "application/zip"),
        ("привет".encode(), "text/plain"),
        (("a,b" + chr(10) + "1,2").encode(), "text/csv"),
        ("привет".encode("cp1251"), "text/plain"),
    ],
)
def test_magic_bytes_accept_valid_content(data, mime_type) -> None:
    storage.validate_file_magic_bytes(data, mime_type)


@pytest.mark.parametrize(
    ("mime_type", "expected"),
    [
        ("image/jpeg", True),
        ("image/png; charset=binary", True),
        ("image/webp", True),
        ("image/svg+xml", False),
        ("application/pdf", False),
        (None, False),
    ],
)
def test_is_inline_mime(mime_type, expected) -> None:
    assert storage.is_inline_mime(mime_type) is expected


# --- S3-режим (Шаг 26.1) ------------------------------------------------


@pytest.fixture
def s3_store(monkeypatch):
    """S3-режим с настоящим S3Client, но in-memory хранилищем вместо сети."""
    import httpx

    from backend.app.config import get_settings
    from backend.app.s3_client import S3Client

    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://storage.example")
    monkeypatch.setenv("S3_BUCKET", "miracle")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "key")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("S3_PREFIX", "attachments")
    get_settings.cache_clear()

    store: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        # path-style: /<bucket>/<key>
        key = request.url.path.split("/", 2)[2]
        if request.method == "PUT":
            store[key] = request.content
            return httpx.Response(200)
        if request.method == "GET":
            if key not in store:
                return httpx.Response(404)
            return httpx.Response(200, content=store[key])
        if request.method == "DELETE":
            store.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(405)

    client = S3Client(
        endpoint_url="https://storage.example",
        bucket="miracle",
        access_key_id="key",
        secret_access_key="secret",
        # In-memory обработчик ниже разбирает path-style URL.
        addressing_style="path",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    storage.set_s3_client(client)
    try:
        yield store
    finally:
        storage.set_s3_client(None)
        get_settings.cache_clear()


def test_s3_roundtrip_save_read_delete(tmp_path, s3_store) -> None:
    key, mime_type, size = storage.save_attachment_bytes(
        tmp_path,
        12,
        PDF_BYTES,
        filename="task.pdf",
        mime_type="application/pdf",
    )

    assert key.startswith("attachments/12/")
    assert key.endswith(".pdf")
    assert mime_type == "application/pdf"
    assert size == len(PDF_BYTES)
    assert s3_store[key] == PDF_BYTES
    # В режиме s3 на диск ничего не пишется.
    assert list(tmp_path.iterdir()) == []

    assert storage.read_attachment_bytes(tmp_path, key) == PDF_BYTES

    storage.delete_attachment_file(tmp_path, key)
    assert key not in s3_store
    # Повторное удаление — идемпотентно.
    storage.delete_attachment_file(tmp_path, key)


def test_s3_read_missing_object_raises_file_not_found(tmp_path, s3_store) -> None:
    with pytest.raises(FileNotFoundError):
        storage.read_attachment_bytes(tmp_path, "attachments/12/missing.pdf")


def test_s3_checks_magic_bytes_before_upload(tmp_path, s3_store) -> None:
    """Подмена содержимого отклоняется ДО отправки в бакет."""
    with pytest.raises(storage.InvalidFileContentError):
        storage.save_attachment_bytes(
            tmp_path,
            1,
            PNG_BYTES,
            filename="fake.pdf",
            mime_type="application/pdf",
        )
    assert s3_store == {}


def test_s3_checks_type_before_upload(tmp_path, s3_store) -> None:
    with pytest.raises(storage.UnsupportedFileTypeError):
        storage.save_attachment_bytes(
            tmp_path,
            1,
            b"<html></html>",
            filename="evil.html",
            mime_type="text/html",
        )
    assert s3_store == {}


def test_s3_missing_configuration_raises_value_error(monkeypatch) -> None:
    from backend.app.config import get_settings

    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://storage.example")
    monkeypatch.setenv("S3_BUCKET", "")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError):
            storage.get_s3_client()
    finally:
        storage.set_s3_client(None)
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "relative_key", ["../secret.pdf", "12/../../secret.pdf", "/12/a.pdf"]
)
def test_build_s3_key_strips_leading_slash_and_rejects_traversal(
    relative_key: str,
) -> None:
    if relative_key == "/12/a.pdf":
        assert storage.build_s3_key("attachments", relative_key) == (
            "attachments/12/a.pdf"
        )
        return
    with pytest.raises(ValueError):
        storage.build_s3_key("attachments", relative_key)


def test_build_s3_key_handles_empty_prefix() -> None:
    assert storage.build_s3_key("", "12/a.pdf") == "12/a.pdf"
