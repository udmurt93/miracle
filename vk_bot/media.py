"""Вложения VK-бота: разбор `message_new`, скачивание и отправка (Шаг 27.4).

В VK нет `file_id` в том смысле, в котором он есть у Telegram: у фото и
документа сообщения приходит готовый URL. Бот скачивает байты и отправляет их
на бэкенд в base64 — так файл из VK виден и в Mini App, и в Telegram-боте.

Отправка в обратную сторону: фото грузим через `photos.getMessagesUploadServer`,
остальные файлы — через `docs.getMessagesUploadServer`. Если фото почему-то
не приняли как фото, пробуем документ: лучше файл-документ, чем ошибка.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from dataclasses import dataclass

from bot.config import settings
from vk_bot.vk_api import VkApi, VkApiError

logger = logging.getLogger("miracle.vk_bot.media")

# Потолок хранилища бэкенда (MAX_ATTACHMENT_BYTES). Файлы больше лимита не
# скачиваем: бэкенд всё равно ответит 413, а задание сохранять нужно.
MAX_ATTACHMENT_BYTES = settings.max_attachment_bytes

PHOTO_MIME_TYPE = "image/jpeg"
UNSUPPORTED_EXTENSION = "bin"


class AttachmentTooLarge(Exception):
    """Файл больше лимита серверного хранилища."""


@dataclass(frozen=True)
class IncomingAttachment:
    """Вложение из сообщения VK, готовое к скачиванию."""

    file_type: str  # "photo" | "document"
    url: str
    filename: str
    mime_type: str
    size: int | None = None


def has_attachment(raw_message: dict | None) -> bool:
    """Есть ли в сообщении фото или документ (прочее бот не принимает)."""
    return bool(extract_attachments(raw_message))


def extract_attachment(raw_message: dict | None) -> IncomingAttachment | None:
    """Взять первое подходящее вложение сообщения (совместимость)."""
    attachments = extract_attachments(raw_message)
    return attachments[0] if attachments else None


def extract_attachments(raw_message: dict | None) -> list[IncomingAttachment]:
    """Все фото и документы сообщения: альбом VK приходит одним событием.

    У фото выбираем самый большой размер: VK отдаёт `sizes` вперемешку, а
    миниатюра в задании бесполезна. У документа берём сам файл, его имя и
    расширение: по ним бэкенд проверяет белый список форматов.
    """
    if not isinstance(raw_message, dict):
        return []
    result: list[IncomingAttachment] = []
    for attachment in raw_message.get("attachments") or []:
        if not isinstance(attachment, dict):
            continue
        kind = attachment.get("type")
        parsed: IncomingAttachment | None = None
        if kind == "photo":
            parsed = _photo_attachment(attachment.get("photo") or {})
        elif kind == "doc":
            parsed = _document_attachment(attachment.get("doc") or {})
        if parsed is not None:
            result.append(parsed)
    return result


def _photo_attachment(photo: dict) -> IncomingAttachment | None:
    sizes = [
        size
        for size in (photo.get("sizes") or [])
        if isinstance(size, dict) and size.get("url")
    ]
    if not sizes:
        return None
    # max по площади, а не по одной стороне: бывают вытянутые превью.
    best = max(
        sizes,
        key=lambda size: int(size.get("width") or 0)
        * int(size.get("height") or 0),
    )
    file_size = best.get("file_size")
    return IncomingAttachment(
        file_type="photo",
        url=str(best["url"]),
        filename=f"photo_{photo.get('id') or 'vk'}.jpg",
        mime_type=PHOTO_MIME_TYPE,
        size=file_size if isinstance(file_size, int) else None,
    )


def _document_attachment(doc: dict) -> IncomingAttachment | None:
    url = doc.get("url")
    if not url:
        return None
    title = str(doc.get("title") or f"doc_{doc.get('id') or 'vk'}").strip()
    extension = str(doc.get("ext") or "").strip().lower()
    if extension and not title.lower().endswith(f".{extension}"):
        title = f"{title}.{extension}"
    mime_type = mimetypes.guess_type(title)[0] or "application/octet-stream"
    size = doc.get("size")
    return IncomingAttachment(
        file_type="document",
        url=str(url),
        filename=title,
        mime_type=mime_type,
        size=size if isinstance(size, int) else None,
    )


async def download_attachment(
    api: VkApi,
    attachment: IncomingAttachment,
    *,
    max_bytes: int | None = None,
) -> dict:
    """Скачать вложение и собрать payload для бэкенда (`AttachmentCreate`).

    Размер проверяется до и после скачивания: `file_size` из VK может
    отсутствовать, а лишние мегабайты в base64 нагружают и бота, и бэкенд.
    """
    limit = max_bytes or MAX_ATTACHMENT_BYTES
    if attachment.size is not None and attachment.size > limit:
        raise AttachmentTooLarge(attachment.filename)
    data = await api.download_bytes(attachment.url)
    if len(data) > limit:
        raise AttachmentTooLarge(attachment.filename)
    return {
        "file_type": attachment.file_type,
        "file_base64": base64.b64encode(data).decode("ascii"),
        "filename": attachment.filename,
        "mime_type": attachment.mime_type,
    }


async def send_attachment(
    api: VkApi,
    peer_id: int,
    data: bytes,
    *,
    filename: str,
    mime_type: str | None = None,
    file_type: str | None = None,
) -> str:
    """Загрузить файл в VK и вернуть строку вложения для `messages.send`."""
    mime = (mime_type or mimetypes.guess_type(filename)[0] or "").strip()
    name = filename or f"file.{UNSUPPORTED_EXTENSION}"
    if "." not in name and mime:
        extension = mimetypes.guess_extension(mime)
        if extension:
            name = f"{name}{extension}"
    is_image = file_type == "photo" or mime.startswith("image/")
    if is_image:
        try:
            return await api.upload_photo(
                data,
                peer_id=peer_id,
                filename=name or "photo.jpg",
                content_type=mime or PHOTO_MIME_TYPE,
            )
        except (VkApiError, ValueError) as error:
            logger.warning(
                "Cannot upload %s as photo (%s); falling back to document",
                name,
                error,
            )
    return await api.upload_document(
        data,
        peer_id=peer_id,
        filename=name,
        content_type=mime or "application/octet-stream",
    )


__all__ = [
    "AttachmentTooLarge",
    "IncomingAttachment",
    "MAX_ATTACHMENT_BYTES",
    "download_attachment",
    "extract_attachment",
    "extract_attachments",
    "has_attachment",
    "send_attachment",
]
