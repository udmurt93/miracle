"""Скачивание вложений, сохранённых на сервере.

Ссылка `GET /attachments/{id}` отдаёт файл из локального хранилища. Доступ
только участникам группы задания: чужое вложение неотличимо от
несуществующего (404), иначе по id можно было бы прочитать файл любой группы
(IDOR).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.app import storage
from backend.app.auth import BearerUserId, resolve_telegram_user_id
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import Attachment, User

router = APIRouter(prefix="/attachments", tags=["attachments"])

# Атрибут, который запрещает браузеру «угадывать» тип содержимого: иначе
# загруженный файл мог бы открыться как HTML/JS вопреки белому списку.
NOSNIFF_HEADER = {"X-Content-Type-Options": "nosniff"}


def _attachments_dir() -> Path:
    return Path(get_settings().attachments_dir)


def _not_found() -> HTTPException:
    """Один и тот же 404 на «нет вложения», «чужая группа» и «нет файла»."""
    return HTTPException(status_code=404, detail="Attachment not found")


@router.get("/{attachment_id}")
def download_attachment_endpoint(
    attachment_id: int,
    telegram_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
):
    """Отдать файл вложения. Inline — только для безопасных изображений.

    Документы всегда уходят как `attachment`: браузер не должен открывать
    PDF/архив в контексте домена. Имя файла собирается из id и расширения
    из белого списка, поэтому клиентское имя не попадает в заголовок.
    """
    resolved_telegram_user_id = resolve_telegram_user_id(
        telegram_user_id, bearer_id
    )
    user = session.scalar(
        select(User).where(User.telegram_user_id == resolved_telegram_user_id)
    )
    if user is None or user.group_id is None:
        raise _not_found()

    attachment = session.scalar(
        select(Attachment)
        .options(joinedload(Attachment.homework_item))
        .where(Attachment.id == attachment_id)
    )
    if attachment is None or attachment.homework_item is None:
        raise _not_found()
    if attachment.homework_item.group_id != user.group_id:
        # Вложение чужой группы — тот же 404, что и несуществующее.
        raise _not_found()

    if attachment.storage_path is None:
        # Старое вложение живёт только в Telegram: скачивать с сервера нечего.
        raise _not_found()

    try:
        path = storage.resolve_attachment_path(
            _attachments_dir(), attachment.storage_path
        )
    except (ValueError, FileNotFoundError):
        raise _not_found() from None

    media_type = attachment.mime_type or "application/octet-stream"
    inline = storage.is_inline_mime(media_type)
    extension = storage.guess_extension_for_mime_type(media_type) or path.suffix
    filename = f"attachment-{attachment.id}{extension}"
    disposition = (
        "inline" if inline else f'attachment; filename="{filename}"'
    )

    return FileResponse(
        path,
        media_type=media_type,
        headers={**NOSNIFF_HEADER, "Content-Disposition": disposition},
    )
