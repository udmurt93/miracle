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
