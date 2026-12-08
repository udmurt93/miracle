"""Юнит-тесты вложений VK-бота (Шаг 27.4).

Проверяем разбор `message_new` (фото/документ), лимит размера и загрузку
файлов обратно в VK. Сети нет: `FakeApi` хранит байты в памяти.
"""

from __future__ import annotations

import base64

import pytest

from vk_bot import media
from vk_bot.vk_api import VkApiError


class FakeApi:
    def __init__(self, payload: bytes = b"file-bytes") -> None:
        self.payload = payload
        self.downloaded: list[str] = []
        self.photo_uploads: list[bytes] = []
        self.document_uploads: list[bytes] = []
        self.fail_photo = False

    async def download_bytes(self, url: str) -> bytes:
        self.downloaded.append(url)
        return self.payload

    async def upload_photo(self, data, **kwargs):
        self.photo_uploads.append(data)
        if self.fail_photo:
            raise VkApiError(100, "photo broken", method="photos.saveMessagesPhoto")
        return "photo1_2"

    async def upload_document(self, data, **kwargs):
        self.document_uploads.append(data)
        return "doc1_2"


def raw_photo_message() -> dict:
    return {
        "attachments": [
            {
                "type": "photo",
                "photo": {
                    "id": 55,
                    "sizes": [
                        {"width": 75, "height": 75, "url": "https://vk/small"},
                        {"width": 1280, "height": 720, "url": "https://vk/big"},
                        {"width": 800, "height": 1000, "url": "https://vk/tall"},
                    ],
                },
            }
        ]
    }


def test_extract_photo_picks_largest_by_area():
    attachment = media.extract_attachment(raw_photo_message())

    assert attachment is not None
    assert attachment.file_type == "photo"
    assert attachment.url == "https://vk/big"
    assert attachment.filename == "photo_55.jpg"
    assert attachment.mime_type == "image/jpeg"


def test_extract_document_keeps_title_extension_and_mime():
    raw = {
        "attachments": [
            {
                "type": "doc",
                "doc": {
                    "id": 7,
                    "title": "domashka",
                    "ext": "pdf",
                    "url": "https://vk/doc",
                    "size": 2048,
                },
            }
        ]
    }

    attachment = media.extract_attachment(raw)

    assert attachment is not None
    assert attachment.file_type == "document"
    assert attachment.filename == "domashka.pdf"
    assert attachment.mime_type == "application/pdf"
    assert attachment.size == 2048


def test_extract_ignores_messages_without_supported_attachments():
    assert media.extract_attachment(None) is None
    assert media.extract_attachment({}) is None
    assert media.has_attachment({"attachments": [{"type": "audio"}]}) is False


def test_extract_attachments_returns_all_album_items():
    raw = {
        "attachments": [
            _photo_attachment_raw(1, "https://vk/1"),
            {"type": "audio"},
            _document_attachment_raw(2, "https://vk/2"),
        ]
    }

    attachments = media.extract_attachments(raw)

    assert [item.file_type for item in attachments] == ["photo", "document"]
    assert [item.url for item in attachments] == ["https://vk/1", "https://vk/2"]
    assert media.has_attachment(raw) is True


def _photo_attachment_raw(photo_id: int, url: str) -> dict:
    return {
        "type": "photo",
        "photo": {
            "id": photo_id,
            "sizes": [{"width": 100, "height": 100, "url": url}],
        },
    }


def _document_attachment_raw(doc_id: int, url: str) -> dict:
    return {
        "type": "doc",
        "doc": {"id": doc_id, "title": "file", "ext": "pdf", "url": url},
    }


@pytest.mark.anyio
async def test_download_attachment_returns_backend_payload():
    api = FakeApi(payload=b"hello")
    attachment = media.IncomingAttachment(
        file_type="document",
        url="https://vk/doc",
        filename="a.txt",
        mime_type="text/plain",
        size=5,
    )

    payload = await media.download_attachment(api, attachment)

    assert api.downloaded == ["https://vk/doc"]
    assert payload["file_type"] == "document"
    assert payload["filename"] == "a.txt"
    assert payload["mime_type"] == "text/plain"
    assert base64.b64decode(payload["file_base64"]) == b"hello"


@pytest.mark.anyio
async def test_download_attachment_rejects_oversized_file():
    api = FakeApi(payload=b"x" * 10)
    attachment = media.IncomingAttachment(
        file_type="photo",
        url="https://vk/photo",
        filename="photo.jpg",
        mime_type="image/jpeg",
        size=100,
    )

    with pytest.raises(media.AttachmentTooLarge):
        await media.download_attachment(api, attachment, max_bytes=50)
    assert api.downloaded == []


@pytest.mark.anyio
async def test_download_attachment_checks_size_after_download():
    api = FakeApi(payload=b"x" * 60)
    attachment = media.IncomingAttachment(
        file_type="document",
        url="https://vk/doc",
        filename="big.bin",
        mime_type="application/octet-stream",
    )

    with pytest.raises(media.AttachmentTooLarge):
        await media.download_attachment(api, attachment, max_bytes=50)


@pytest.mark.anyio
async def test_send_attachment_uploads_photo_for_images():
    api = FakeApi()

    attachment = await media.send_attachment(
        api,
        100,
        b"jpeg",
        filename="photo.jpg",
        mime_type="image/jpeg",
        file_type="photo",
    )

    assert attachment == "photo1_2"
    assert api.photo_uploads == [b"jpeg"]
    assert api.document_uploads == []


@pytest.mark.anyio
async def test_send_attachment_falls_back_to_document_when_photo_fails():
    api = FakeApi()
    api.fail_photo = True

    attachment = await media.send_attachment(
        api,
        100,
        b"jpeg",
        filename="photo.jpg",
        mime_type="image/jpeg",
        file_type="photo",
    )

    assert attachment == "doc1_2"
    assert api.document_uploads == [b"jpeg"]


@pytest.mark.anyio
async def test_send_attachment_uploads_pdf_as_document():
    api = FakeApi()

    attachment = await media.send_attachment(
        api,
        100,
        b"%PDF",
        filename="hw.pdf",
        mime_type="application/pdf",
        file_type="document",
    )

    assert attachment == "doc1_2"
    assert api.photo_uploads == []
    assert api.document_uploads == [b"%PDF"]
