"""Интеграционные тесты серверных вложений (Шаг 16)."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app import crud
from backend.app.auth import create_access_token
from backend.app.config import get_settings
from backend.app.models import Attachment, HomeworkItem

OWNER_TG_ID = 9001
OUTSIDER_TG_ID = 9002
AUTH_SECRET = "test-attachments-secret"

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-png-body"
PDF_BYTES = b"%PDF-1.4 fake pdf body"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture(autouse=True)
def attachments_env(tmp_path, monkeypatch):
    """Каждому тесту — свой каталог вложений, ничего не пишем в рабочее дерево."""
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path / "attachments"))
    monkeypatch.setenv("AUTH_SECRET", AUTH_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def owner_client(client: TestClient) -> TestClient:
    response = client.post(
        "/groups",
        json={"telegram_user_id": OWNER_TG_ID, "full_name": "Владелец"},
    )
    assert response.status_code == 200, response.text
    return client


def _auth_headers(telegram_user_id: int) -> dict[str, str]:
    token = create_access_token(telegram_user_id, AUTH_SECRET)
    return {"Authorization": f"Bearer {token}"}


def _confirm_body(attachments: list[dict]) -> dict:
    return {
        "telegram_user_id": OWNER_TG_ID,
        "raw_text": "математика параграф 5",
        "subject": "Математика",
        "description": "Параграф 5",
        "deadline": None,
        "attachments": attachments,
    }


def _create_homework(client: TestClient, attachments: list[dict]) -> dict:
    response = client.post("/homework", json=_confirm_body(attachments))
    assert response.status_code == 200, response.text
    return response.json()


def _png_attachment() -> dict:
    return {
        "file_base64": _b64(PNG_BYTES),
        "filename": "photo.png",
        "mime_type": "image/png",
    }


def _pdf_attachment() -> dict:
    return {
        "file_base64": _b64(PDF_BYTES),
        "filename": "task.pdf",
        "mime_type": "application/pdf",
    }


def _attachment_by_type(item: dict, file_type: str) -> dict:
    return next(
        attachment
        for attachment in item["attachments"]
        if attachment["file_type"] == file_type
    )


def test_create_homework_with_base64_and_hybrid_attachments(
    owner_client, session_factory
) -> None:
    item = _create_homework(
        owner_client,
        [
            _png_attachment(),
            _pdf_attachment(),
            {
                "telegram_file_id": "AgAC-hybrid",
                "file_type": "photo",
                "file_base64": _b64(PNG_BYTES),
                "mime_type": "image/png",
            },
        ],
    )

    assert len(item["attachments"]) == 3
    assert all(
        attachment["download_url"] == f"/attachments/{attachment['id']}"
        for attachment in item["attachments"]
    )

    photo = _attachment_by_type(item, "photo")
    pdf = _attachment_by_type(item, "document")
    assert photo["telegram_file_id"] is None
    assert photo["mime_type"] == "image/png"
    assert photo["file_size"] == len(PNG_BYTES)
    assert pdf["mime_type"] == "application/pdf"

    hybrid = next(
        attachment
        for attachment in item["attachments"]
        if attachment["telegram_file_id"] == "AgAC-hybrid"
    )
    assert hybrid["download_url"] is not None

    with session_factory() as session:
        stored = session.scalars(select(Attachment)).all()
    assert len(stored) == 3
    assert all(attachment.storage_path for attachment in stored)


def test_add_attachment_endpoint_returns_download_url(owner_client) -> None:
    item = _create_homework(owner_client, [])

    response = owner_client.post(
        f"/homework/{item['id']}/attachments",
        json={**_pdf_attachment(), "telegram_user_id": OWNER_TG_ID},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["file_type"] == "document"
    assert body["mime_type"] == "application/pdf"
    assert body["download_url"] == f"/attachments/{body['id']}"


def test_download_attachment_with_bearer_and_legacy(owner_client) -> None:
    item = _create_homework(
        owner_client, [_png_attachment(), _pdf_attachment()]
    )
    photo = _attachment_by_type(item, "photo")
    pdf = _attachment_by_type(item, "document")

    for headers, params in (
        (_auth_headers(OWNER_TG_ID), None),
        ({}, {"telegram_user_id": OWNER_TG_ID}),
    ):
        photo_response = owner_client.get(
            f"/attachments/{photo['id']}", headers=headers, params=params
        )
        assert photo_response.status_code == 200, photo_response.text
        assert photo_response.content == PNG_BYTES
        assert photo_response.headers["content-type"] == "image/png"
        assert photo_response.headers["x-content-type-options"] == "nosniff"
        assert photo_response.headers["content-disposition"] == "inline"

        pdf_response = owner_client.get(
            f"/attachments/{pdf['id']}", headers=headers, params=params
        )
        assert pdf_response.status_code == 200, pdf_response.text
        assert pdf_response.content == PDF_BYTES
        assert pdf_response.headers["content-type"] == "application/pdf"
        assert pdf_response.headers["x-content-type-options"] == "nosniff"
        assert pdf_response.headers["content-disposition"].startswith("attachment;")
        assert 'filename="attachment-' in pdf_response.headers["content-disposition"]


def test_download_attachment_from_foreign_group_is_404(
    owner_client, session_factory
) -> None:
    item = _create_homework(owner_client, [_png_attachment()])
    attachment_id = item["attachments"][0]["id"]

    # Второй пользователь создаёт СВОЮ группу: вложение первой ему не видно.
    response = owner_client.post(
        "/groups",
        json={"telegram_user_id": OUTSIDER_TG_ID, "full_name": "Чужой"},
    )
    assert response.status_code == 200, response.text

    foreign = owner_client.get(
        f"/attachments/{attachment_id}",
        params={"telegram_user_id": OUTSIDER_TG_ID},
    )
    assert foreign.status_code == 404

    unknown = owner_client.get(
        "/attachments/999999", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert unknown.status_code == 404


def test_download_attachment_without_auth_is_401(owner_client) -> None:
    item = _create_homework(owner_client, [_png_attachment()])
    attachment_id = item["attachments"][0]["id"]

    response = owner_client.get(f"/attachments/{attachment_id}")

    assert response.status_code == 401


def test_attachment_larger_than_limit_is_413(owner_client, monkeypatch) -> None:
    monkeypatch.setenv("MAX_ATTACHMENT_BYTES", "10")
    get_settings.cache_clear()

    response = owner_client.post(
        "/homework",
        json=_confirm_body(
            [
                {
                    "file_base64": _b64(b"x" * 11),
                    "filename": "big.txt",
                    "mime_type": "text/plain",
                }
            ]
        ),
    )

    assert response.status_code == 413


@pytest.mark.parametrize(
    ("filename", "mime_type"),
    [
        ("image.svg", "image/svg+xml"),
        ("page.html", "text/html"),
    ],
)
def test_forbidden_attachment_types_are_400(
    owner_client, filename, mime_type
) -> None:
    response = owner_client.post(
        "/homework",
        json=_confirm_body(
            [
                {
                    "file_base64": _b64(b"<script>alert(1)</script>"),
                    "filename": filename,
                    "mime_type": mime_type,
                }
            ]
        ),
    )

    assert response.status_code == 400


def test_invalid_base64_is_400(owner_client) -> None:
    response = owner_client.post(
        "/homework",
        json=_confirm_body(
            [
                {
                    "file_base64": "not-base64!!!",
                    "filename": "photo.png",
                    "mime_type": "image/png",
                }
            ]
        ),
    )

    assert response.status_code == 400


def test_telegram_only_attachment_has_no_download_url(
    owner_client, session_factory
) -> None:
    item = _create_homework(
        owner_client,
        [{"telegram_file_id": "AgAC-legacy", "file_type": "photo"}],
    )
    attachment = item["attachments"][0]

    assert attachment["telegram_file_id"] == "AgAC-legacy"
    assert attachment["download_url"] is None

    response = owner_client.get(
        f"/attachments/{attachment['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert response.status_code == 404


def test_attachment_record_without_storage_path_is_404(
    owner_client, session_factory
) -> None:
    """Строка, созданная в обход API (без файла), не отдаётся как файл."""
    item = _create_homework(owner_client, [])

    with session_factory() as session:
        homework = session.get(HomeworkItem, item["id"])
        stored = crud.add_attachment(
            session,
            homework.id,
            {"telegram_file_id": "AgAC-old", "file_type": "photo"},
        )
        session.commit()
        attachment_id = stored.id

    response = owner_client.get(
        f"/attachments/{attachment_id}",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert response.status_code == 404


def test_add_attachment_over_limit_is_400(owner_client) -> None:
    item = _create_homework(
        owner_client,
        [
            {
                "telegram_file_id": f"AgAC-{index}",
                "file_type": "photo",
            }
            for index in range(5)
        ],
    )

    response = owner_client.post(
        f"/homework/{item['id']}/attachments",
        json={**_pdf_attachment(), "telegram_user_id": OWNER_TG_ID},
    )

    assert response.status_code == 400


# --- личные задания и управление вложениями при правке (Шаг 23.1) ---

MEMBER_TG_ID = 9003


def _join_member(client: TestClient, member_tg: int = MEMBER_TG_ID) -> dict:
    group = client.get(
        "/groups/me", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    response = client.post(
        "/groups/join",
        json={
            "telegram_user_id": member_tg,
            "full_name": "Участник",
            "invite_code": group["invite_code"],
        },
    )
    assert response.status_code == 200, response.text
    return group


def _create_homework_as(
    client: TestClient,
    telegram_user_id: int,
    attachments: list[dict],
    scope: str = "group",
) -> dict:
    response = client.post(
        "/homework",
        json={
            "telegram_user_id": telegram_user_id,
            "raw_text": "математика параграф 5",
            "subject": "Математика",
            "description": "Параграф 5",
            "deadline": None,
            "scope": scope,
            "attachments": attachments,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _stored_path(session_factory, attachment_id: int) -> Path:
    with session_factory() as session:
        attachment = session.get(Attachment, attachment_id)
        assert attachment is not None and attachment.storage_path is not None
        return Path(get_settings().attachments_dir) / attachment.storage_path


def test_personal_homework_attachment_is_private_to_its_owner(
    owner_client, session_factory
) -> None:
    _join_member(owner_client)
    item = _create_homework_as(
        owner_client, MEMBER_TG_ID, [_png_attachment()], scope="personal"
    )
    attachment = item["attachments"][0]
    file_path = _stored_path(session_factory, attachment["id"])
    assert file_path.is_file()

    # Чужое личное вложение неотличимо от несуществующего — 404.
    assert (
        owner_client.get(
            f"/attachments/{attachment['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )
    assert (
        owner_client.delete(
            f"/attachments/{attachment['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )
    # Чужое личное задание нельзя даже дополнить файлом.
    assert (
        owner_client.post(
            f"/homework/{item['id']}/attachments",
            json={**_pdf_attachment(), "telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )

    # Владелец личного задания скачивает и удаляет своё вложение.
    assert (
        owner_client.get(
            f"/attachments/{attachment['id']}",
            params={"telegram_user_id": MEMBER_TG_ID},
        ).status_code
        == 200
    )
    added = owner_client.post(
        f"/homework/{item['id']}/attachments",
        json={**_pdf_attachment(), "telegram_user_id": MEMBER_TG_ID},
    )
    assert added.status_code == 200, added.text

    deleted = owner_client.delete(
        f"/attachments/{attachment['id']}",
        params={"telegram_user_id": MEMBER_TG_ID},
    )
    assert deleted.status_code == 204
    # Файл физически удалён с диска.
    assert not file_path.exists()


def test_group_attachment_edit_requires_posting_permission(
    owner_client, session_factory
) -> None:
    item = _create_homework_as(owner_client, OWNER_TG_ID, [_png_attachment()])
    attachment = item["attachments"][0]
    file_path = _stored_path(session_factory, attachment["id"])
    _join_member(owner_client)

    assert (
        owner_client.post(
            f"/homework/{item['id']}/attachments",
            json={**_pdf_attachment(), "telegram_user_id": MEMBER_TG_ID},
        ).status_code
        == 403
    )
    assert (
        owner_client.delete(
            f"/attachments/{attachment['id']}",
            params={"telegram_user_id": MEMBER_TG_ID},
        ).status_code
        == 403
    )
    assert file_path.is_file()

    # Владелец выдал право публикации — участник может удалить вложение.
    granted = owner_client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": OWNER_TG_ID,
            "target_telegram_user_id": MEMBER_TG_ID,
            "can_post": True,
        },
    )
    assert granted.status_code == 200, granted.text

    deleted = owner_client.delete(
        f"/attachments/{attachment['id']}",
        params={"telegram_user_id": MEMBER_TG_ID},
    )
    assert deleted.status_code == 204
    assert not file_path.exists()


def test_delete_homework_removes_all_attachment_files(
    owner_client, session_factory
) -> None:
    item = _create_homework_as(
        owner_client, OWNER_TG_ID, [_png_attachment(), _pdf_attachment()]
    )
    paths = [
        _stored_path(session_factory, attachment["id"])
        for attachment in item["attachments"]
    ]
    assert all(path.is_file() for path in paths)

    response = owner_client.delete(
        f"/homework/{item['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
    )

    assert response.status_code == 204
    assert all(not path.exists() for path in paths)
    with session_factory() as session:
        assert session.get(HomeworkItem, item["id"]) is None
        assert session.scalars(select(Attachment)).all() == []


def test_fake_pdf_content_is_400(owner_client) -> None:
    response = owner_client.post(
        "/homework",
        json=_confirm_body(
            [
                {
                    "file_base64": _b64(b"not a pdf"),
                    "filename": "task.pdf",
                    "mime_type": "application/pdf",
                }
            ]
        ),
    )

    assert response.status_code == 400
    assert "не соответствует" in response.json()["detail"]


def test_html_disguised_as_png_is_400(owner_client) -> None:
    response = owner_client.post(
        "/homework",
        json=_confirm_body(
            [
                {
                    "file_base64": _b64(b"<html></html>"),
                    "filename": "photo.png",
                    "mime_type": "image/png",
                }
            ]
        ),
    )

    assert response.status_code == 400


def test_add_attachment_validates_magic_bytes(owner_client) -> None:
    item = _create_homework(owner_client, [])

    response = owner_client.post(
        f"/homework/{item['id']}/attachments",
        json={
            "file_base64": _b64(b"<html></html>"),
            "filename": "photo.png",
            "mime_type": "image/png",
            "telegram_user_id": OWNER_TG_ID,
        },
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    ("data", "filename", "mime_type"),
    [
        (bytes([0xFF, 0xD8, 0xFF]) + b"jpeg", "photo.jpg", "image/jpeg"),
        (PNG_BYTES, "photo.png", "image/png"),
        (
            b"RIFF" + bytes([0, 0, 0, 0]) + b"WEBP" + b"body",
            "photo.webp",
            "image/webp",
        ),
        (PDF_BYTES, "task.pdf", "application/pdf"),
        (
            b"PK" + bytes([3, 4]) + b"docx",
            "report.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ],
)
def test_valid_magic_bytes_are_accepted(
    owner_client, data, filename, mime_type
) -> None:
    item = _create_homework(
        owner_client,
        [
            {
                "file_base64": _b64(data),
                "filename": filename,
                "mime_type": mime_type,
            }
        ],
    )

    assert len(item["attachments"]) == 1
    assert item["attachments"][0]["mime_type"] == mime_type


# --- S3-режим (Шаг 26.1) ------------------------------------------------


@pytest.fixture
def s3_storage(monkeypatch):
    """STORAGE_BACKEND=s3 с настоящим S3Client и in-memory транспортом."""
    import httpx

    from backend.app import storage
    from backend.app.s3_client import S3Client

    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ENDPOINT_URL", "https://storage.example")
    monkeypatch.setenv("S3_BUCKET", "miracle")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "key")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "secret")
    get_settings.cache_clear()

    store: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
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


def test_s3_attachment_upload_download_delete(
    owner_client, session_factory, s3_storage
) -> None:
    item = _create_homework(owner_client, [_png_attachment()])
    attachment = item["attachments"][0]
    assert attachment["download_url"] == f"/attachments/{attachment['id']}"

    stored = session_factory().get(Attachment, attachment["id"])
    assert stored.storage_path.startswith("attachments/")
    assert s3_storage[stored.storage_path] == PNG_BYTES

    headers = _auth_headers(OWNER_TG_ID)
    response = owner_client.get(
        f"/attachments/{attachment['id']}", headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["x-content-type-options"] == "nosniff"

    delete_response = owner_client.delete(
        f"/attachments/{attachment['id']}", headers=headers
    )
    assert delete_response.status_code == 204
    assert stored.storage_path not in s3_storage


def test_s3_attachment_download_missing_object_returns_404(
    owner_client, s3_storage
) -> None:
    item = _create_homework(owner_client, [_pdf_attachment()])
    attachment = item["attachments"][0]
    # Объект пропал из бакета — это тот же 404, что и «нет вложения».
    s3_storage.clear()

    response = owner_client.get(
        f"/attachments/{attachment['id']}", headers=_auth_headers(OWNER_TG_ID)
    )
    assert response.status_code == 404


def test_s3_delete_homework_removes_objects(
    owner_client, session_factory, s3_storage
) -> None:
    item = _create_homework(owner_client, [_png_attachment(), _pdf_attachment()])
    stored_paths = [
        session_factory().get(Attachment, attachment["id"]).storage_path
        for attachment in item["attachments"]
    ]
    assert all(path in s3_storage for path in stored_paths)

    response = owner_client.delete(
        f"/homework/{item['id']}", headers=_auth_headers(OWNER_TG_ID)
    )
    assert response.status_code == 204
    assert all(path not in s3_storage for path in stored_paths)
