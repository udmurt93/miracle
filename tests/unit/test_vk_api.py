"""Юнит-тесты клиента VK API (Шаг 27.3).

Сеть не используется: `httpx.MockTransport` подменяет VK и отвечает заранее
подготовленным JSON. Проверяются контракты методов — токен, версия API,
`random_id`, сериализация клавиатур/вложений и три шага загрузки файлов.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs

import httpx
import pytest

from vk_bot.vk_api import VkApi, VkApiError, random_id


def _form(request: httpx.Request) -> dict[str, str]:
    """Разобрать application/x-www-form-urlencoded тело запроса."""
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


def _api(handler) -> VkApi:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return VkApi("secret-token", api_version="5.199", client=client)


@pytest.mark.anyio
async def test_call_sends_token_and_version():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        seen["path"] = request.url.path
        return httpx.Response(200, json={"response": [{"id": 7}]})

    api = _api(handler)
    result = await api.call("users.get", user_ids=7)

    assert result == [{"id": 7}]
    assert seen["path"] == "/method/users.get"
    assert seen["access_token"] == "secret-token"
    assert seen["v"] == "5.199"
    assert seen["user_ids"] == "7"


@pytest.mark.anyio
async def test_call_raises_vk_api_error_with_code():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": {
                    "error_code": 5,
                    "error_msg": "User authorization failed",
                }
            },
        )

    api = _api(handler)
    with pytest.raises(VkApiError) as exc_info:
        await api.call("messages.send")

    assert exc_info.value.code == 5
    assert "User authorization failed" in str(exc_info.value)
    assert exc_info.value.method == "messages.send"


@pytest.mark.anyio
async def test_call_rejects_missing_response():
    api = _api(lambda request: httpx.Response(200, json={"ok": True}))
    with pytest.raises(VkApiError):
        await api.call("users.get")


@pytest.mark.anyio
async def test_send_message_generates_random_id_and_serializes_keyboard():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        return httpx.Response(200, json={"response": 1})

    api = _api(handler)
    keyboard = {"inline": True, "buttons": [[{"action": {"type": "text"}}]]}
    await api.send_message(42, "Привет", keyboard=keyboard)

    assert seen["peer_id"] == "42"
    assert seen["message"] == "Привет"
    assert 1 <= int(seen["random_id"]) <= 2**31 - 1
    assert json.loads(seen["keyboard"]) == keyboard


@pytest.mark.anyio
async def test_send_message_joins_attachments_and_omits_empty_fields():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        return httpx.Response(200, json={"response": 1})

    api = _api(handler)
    await api.send_message(42, "Файлы", attachment=["photo1_2", "", "doc3_4"])

    assert seen["attachment"] == "photo1_2,doc3_4"
    assert "keyboard" not in seen


@pytest.mark.anyio
async def test_send_message_has_unique_random_ids():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_form(request)["random_id"])
        return httpx.Response(200, json={"response": 1})

    api = _api(handler)
    await api.send_message(1, "a")
    await api.send_message(1, "b")

    assert seen[0] != seen[1]
    assert random_id() != random_id()


@pytest.mark.anyio
async def test_edit_message_uses_cmid_and_serializes_keyboard():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        return httpx.Response(200, json={"response": 1})

    api = _api(handler)
    await api.edit_message(
        42,
        conversation_message_id=33,
        text="Новый текст",
        keyboard={"buttons": []},
    )

    assert seen["peer_id"] == "42"
    assert seen["cmid"] == "33"
    assert "message_id" not in seen
    assert seen["message"] == "Новый текст"
    assert json.loads(seen["keyboard"]) == {"buttons": []}


@pytest.mark.anyio
async def test_edit_message_requires_message_identifier():
    api = _api(lambda request: httpx.Response(200, json={"response": 1}))
    with pytest.raises(ValueError):
        await api.edit_message(42, text="без id")


@pytest.mark.anyio
async def test_send_event_answer_serializes_event_data():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        return httpx.Response(200, json={"response": 1})

    api = _api(handler)
    await api.send_event_answer(
        "ev-1",
        7,
        42,
        {"type": "show_snackbar", "text": "Готово"},
    )

    assert seen["event_id"] == "ev-1"
    assert seen["user_id"] == "7"
    assert seen["peer_id"] == "42"
    assert json.loads(seen["event_data"]) == {
        "type": "show_snackbar",
        "text": "Готово",
    }


@pytest.mark.anyio
async def test_upload_photo_three_steps():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/photos.getMessagesUploadServer"):
            return httpx.Response(
                200,
                json={"response": {"upload_url": "https://upload.vk.test/photo"}},
            )
        if request.url.path == "/photo":
            assert request.headers["content-type"].startswith("multipart/form-data")
            return httpx.Response(
                200,
                json={"server": 100, "photo": "[]", "hash": "abc"},
            )
        if request.url.path.endswith("/photos.saveMessagesPhoto"):
            return httpx.Response(
                200,
                json={"response": [{"owner_id": -1, "id": 10}]},
            )
        raise AssertionError(f"Unexpected path: {request.url.path}")

    api = _api(handler)
    attachment = await api.upload_photo(
        b"png-bytes",
        peer_id=42,
        filename="qr.png",
        content_type="image/png",
    )

    assert attachment == "photo-1_10"
    assert calls[0].endswith("/photos.getMessagesUploadServer")
    assert calls[1] == "/photo"
    assert calls[2].endswith("/photos.saveMessagesPhoto")


@pytest.mark.anyio
async def test_upload_document_three_steps():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/docs.getMessagesUploadServer"):
            return httpx.Response(
                200,
                json={"response": {"upload_url": "https://upload.vk.test/doc"}},
            )
        if request.url.path == "/doc":
            return httpx.Response(200, json={"file": "file-token"})
        if request.url.path.endswith("/docs.save"):
            return httpx.Response(
                200,
                json={"response": {"doc": {"owner_id": 123, "id": 7}}},
            )
        raise AssertionError(f"Unexpected path: {request.url.path}")

    api = _api(handler)
    attachment = await api.upload_document(
        b"file-bytes", filename="hw.pdf", peer_id=42
    )

    assert attachment == "doc123_7"


@pytest.mark.anyio
async def test_download_bytes_returns_content():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://cdn.vk.test/file.bin"
        return httpx.Response(200, content=b"\x00\x01")

    api = _api(handler)
    assert await api.download_bytes("https://cdn.vk.test/file.bin") == b"\x00\x01"


@pytest.mark.anyio
async def test_download_bytes_follows_vk_document_redirect():
    """Документы VK отдают 302 на psv4; без follow_redirects это ошибка."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == "https://vk.com/doc1_2":
            return httpx.Response(
                302, headers={"location": "https://cdn.vk.test/file.txt"}
            )
        assert request.url == "https://cdn.vk.test/file.txt"
        return httpx.Response(200, content=b"hello")

    api = _api(handler)
    assert await api.download_bytes("https://vk.com/doc1_2") == b"hello"


@pytest.mark.anyio
async def test_http_get_raises_on_error_payload():
    api = _api(
        lambda request: httpx.Response(
            200,
            json={"error": {"error_code": 3, "error_msg": "Unknown method"}},
        )
    )
    with pytest.raises(VkApiError) as exc_info:
        await api.http_get("https://lp.vk.test/im")

    assert exc_info.value.code == 3


@pytest.mark.anyio
async def test_get_user_returns_profile_with_screen_name():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(_form(request))
        return httpx.Response(
            200,
            json={
                "response": [
                    {"id": 7, "first_name": "Иван", "screen_name": "ivan"}
                ]
            },
        )

    api = _api(handler)
    profile = await api.get_user(7)

    assert profile["first_name"] == "Иван"
    assert seen["fields"] == "screen_name"
