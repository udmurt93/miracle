"""Скачивание вложений, сохранённых на сервере.

Ссылка `GET /attachments/{id}` отдаёт файл из локального хранилища. Доступ
только участникам группы задания: чужое вложение неотличимо от
несуществующего (404), иначе по id можно было бы прочитать файл любой группы
(IDOR).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.app import crud, storage
from backend.app.auth import BearerUserId, resolve_telegram_user_id
from backend.app.config import get_settings
from backend.app.db import get_db
from backend.app.models import Attachment, Group, User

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
    group = session.get(Group, user.group_id)
    if group is None:
        raise _not_found()
    # Чужая группа и чужое ЛИЧНОЕ задание — тот же 404, что и несуществующее.
    if not crud.can_view_homework(user, group, attachment.homework_item):
        raise _not_found()

    if attachment.storage_path is None:
        # Старое вложение живёт только в Telegram: скачивать с сервера нечего.
        raise _not_found()

    try:
        data = storage.read_attachment_bytes(
            _attachments_dir(), attachment.storage_path
        )
    except (ValueError, FileNotFoundError):
        raise _not_found() from None

    media_type = attachment.mime_type or "application/octet-stream"
    inline = storage.is_inline_mime(media_type)
    extension = storage.guess_extension_for_mime_type(media_type)
    filename = f"attachment-{attachment.id}{extension}"
    disposition = (
        "inline" if inline else f'attachment; filename="{filename}"'
    )

    # Один путь и для локального диска, и для S3: `FileResponse` требует
    # локальный файл, которого в режиме `s3` нет.
    return Response(
        content=data,
        media_type=media_type,
        headers={**NOSNIFF_HEADER, "Content-Disposition": disposition},
    )


@router.delete("/{attachment_id}", status_code=204)
def delete_attachment_endpoint(
    attachment_id: int,
    telegram_user_id: int | None = None,
    session: Session = Depends(get_db),
    bearer_id: BearerUserId = None,
) -> Response:
    """Удалить вложение (Шаг 23.1).

    Матрица прав та же, что у правки задания: групповое задание — только
    участник с правом публикации (403 иначе), личное — только его владелец
    (404 для остальных). Сначала удаляется строка и commit(), затем файл: при
    откате транзакции запись в БД должна остаться рабочей.
    """
    resolved_telegram_user_id = resolve_telegram_user_id(
        telegram_user_id, bearer_id
    )
    user = session.scalar(
        select(User).where(User.telegram_user_id == resolved_telegram_user_id)
    )
    if user is None or user.group_id is None:
        raise _not_found()
    group = session.get(Group, user.group_id)
    if group is None:
        raise _not_found()

    attachment = session.scalar(
        select(Attachment)
        .options(joinedload(Attachment.homework_item))
        .where(Attachment.id == attachment_id)
    )
    if attachment is None or attachment.homework_item is None:
        raise _not_found()
    item = attachment.homework_item
    if item.group_id != group.id:
        raise _not_found()
    if item.personal_user_id is not None:
        if item.personal_user_id != user.id:
            raise _not_found()
    elif not crud.user_can_post(session, user):
        raise HTTPException(
            status_code=403,
            detail="Only members allowed to post can modify homework",
        )

    storage_path = crud.delete_attachment(session, attachment)
    session.commit()
    storage.delete_attachment_file(_attachments_dir(), storage_path)
    return Response(status_code=204)
