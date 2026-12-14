"""Асинхронный клиент VK API поверх `httpx`.

Никаких VK-фреймворков: только методы API, JSON-ошибки и три шага загрузки
файлов. Клиент можно создать с готовым `httpx.AsyncClient` — так тесты
подменяют транспорт через `httpx.MockTransport` и не ходят в сеть.
"""

from __future__ import annotations

import json
import random
from typing import Any

import httpx

DEFAULT_API_BASE = "https://api.vk.com/method"
# VK Long Poll держит соединение до `wait` секунд; клиентский таймаут должен
# быть заведомо больше, иначе штатное ожидание выглядит как сетевой сбой.
DEFAULT_TIMEOUT = httpx.Timeout(40.0, connect=10.0)


class VkApiError(Exception):
    """Ошибка VK API: код и сообщение из поля `error`."""

    def __init__(
        self,
        code: int | None,
        message: str,
        *,
        method: str | None = None,
        payload: dict | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.method = method
        self.payload = payload or {}
        prefix = f"VK API error {code}" if code is not None else "VK API error"
        if method:
            prefix = f"{prefix} in {method}"
        super().__init__(f"{prefix}: {message}")


def _serialize_keyboard(keyboard: dict | str | None) -> str | None:
    """Клавиатура уходит в API строкой JSON."""
    if keyboard is None:
        return None
    if isinstance(keyboard, str):
        return keyboard
    return json.dumps(keyboard, ensure_ascii=False, separators=(",", ":"))


def _serialize_attachment(attachment: str | list[str] | None) -> str | None:
    """Вложения VK принимает строкой через запятую."""
    if attachment is None:
        return None
    if isinstance(attachment, str):
        return attachment
    return ",".join(str(item) for item in attachment if item)


def random_id() -> int:
    """Уникальный `random_id` для `messages.send` (положительный int32)."""
    return random.randint(1, 2**31 - 1)


class VkApi:
    """Тонкая обёртка над методами VK API."""

    def __init__(
        self,
        token: str,
        *,
        api_version: str = "5.199",
        base_url: str = DEFAULT_API_BASE,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._token = token
        self.api_version = api_version
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            trust_env=False,
        )
        self._owns_client = client is None

    async def close(self) -> None:
        """Закрыть собственный HTTP-клиент (внешний клиент не трогаем)."""
        if self._owns_client and not self._client.is_closed:
            await self._client.aclose()

    @property
    def client(self) -> httpx.AsyncClient:
        """HTTP-клиент (нужен Long Poll для прямых GET-запросов)."""
        return self._client

    async def call(self, method: str, **params: Any) -> Any:
        """Вызвать метод VK API и вернуть поле `response`.

        Сетевые ошибки летят как `httpx.HTTPError`, ошибки API — как
        `VkApiError`: вызывающий код различает эти случаи.
        """
        data = dict(params)
        data["access_token"] = self._token
        data["v"] = self.api_version
        response = await self._client.post(f"{self._base_url}/{method}", data=data)
        response.raise_for_status()
        try:
            body = response.json()
        except ValueError as error:  # pragma: no cover — VK всегда отвечает JSON
            raise VkApiError(None, "invalid JSON response", method=method) from error

        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            raise VkApiError(
                error.get("error_code"),
                str(error.get("error_msg") or error.get("error_text") or "unknown"),
                method=method,
                payload=error,
            )
        if not isinstance(body, dict) or "response" not in body:
            raise VkApiError(None, "response is missing", method=method)
        return body["response"]

    async def http_get(self, url: str, *, params: dict | None = None) -> dict:
        """GET вне `/method` — нужен Long Poll (свой `server` и `ts`)."""
        response = await self._client.get(url, params=params)
        response.raise_for_status()
        try:
            body = response.json()
        except ValueError as error:  # pragma: no cover
            raise VkApiError(None, "invalid JSON response") from error
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            error = body["error"]
            raise VkApiError(
                error.get("error_code"),
                str(error.get("error_msg") or "unknown"),
            )
        return body

    async def _upload_file(
        self,
        upload_url: str,
        field: str,
        filename: str,
        file_bytes: bytes,
        content_type: str,
    ) -> dict:
        """Multipart-загрузка на выданный VK `upload_url`."""
        response = await self._client.post(
            upload_url,
            files={field: (filename, file_bytes, content_type)},
        )
        response.raise_for_status()
        try:
            body = response.json()
        except ValueError as error:  # pragma: no cover
            raise VkApiError(None, "invalid upload response") from error
        if not isinstance(body, dict):
            raise VkApiError(None, "invalid upload response")
        if isinstance(body.get("error"), dict):
            error = body["error"]
            raise VkApiError(
                error.get("error_code"),
                str(error.get("error_msg") or "upload failed"),
            )
        return body

    async def send_message(
        self,
        peer_id: int,
        text: str,
        keyboard: dict | str | None = None,
        attachment: str | list[str] | None = None,
    ) -> Any:
        """`messages.send` с автогенерацией `random_id`."""
        params: dict[str, Any] = {
            "peer_id": peer_id,
            "message": text,
            "random_id": random_id(),
        }
        serialized_keyboard = _serialize_keyboard(keyboard)
        if serialized_keyboard is not None:
            params["keyboard"] = serialized_keyboard
        serialized_attachment = _serialize_attachment(attachment)
        if serialized_attachment is not None:
            params["attachment"] = serialized_attachment
        return await self.call("messages.send", **params)

    async def edit_message(
        self,
        peer_id: int,
        *,
        message_id: int | None = None,
        conversation_message_id: int | None = None,
        text: str | None = None,
        keyboard: dict | str | None = None,
        attachment: str | list[str] | None = None,
    ) -> Any:
        """`messages.edit` для сообщения с inline-кнопками."""
        if message_id is None and conversation_message_id is None:
            raise ValueError("message_id or conversation_message_id is required")
        params: dict[str, Any] = {"peer_id": peer_id}
        if message_id is not None:
            params["message_id"] = message_id
        else:
            # VK называет conversation_message_id сокращённо `cmid`.
            params["cmid"] = conversation_message_id
        if text is not None:
            params["message"] = text
        serialized_keyboard = _serialize_keyboard(keyboard)
        if serialized_keyboard is not None:
            params["keyboard"] = serialized_keyboard
        serialized_attachment = _serialize_attachment(attachment)
        if serialized_attachment is not None:
            params["attachment"] = serialized_attachment
        return await self.call("messages.edit", **params)

    async def send_event_answer(
        self,
        event_id: str,
        user_id: int,
        peer_id: int,
        event_data: dict | str | None = None,
    ) -> Any:
        """Ответ на нажатие callback-кнопки (`message_event`)."""
        params: dict[str, Any] = {
            "event_id": event_id,
            "user_id": user_id,
            "peer_id": peer_id,
        }
        if event_data is not None:
            params["event_data"] = (
                event_data
                if isinstance(event_data, str)
                else json.dumps(event_data, ensure_ascii=False)
            )
        return await self.call("messages.sendMessageEventAnswer", **params)

    async def get_user(self, user_id: int) -> dict | None:
        """`users.get` с `fields=screen_name` для синка имени/username."""
        response = await self.call(
            "users.get",
            user_ids=user_id,
            fields="screen_name",
        )
        if not response:
            return None
        return response[0]

    async def upload_photo(
        self,
        file_bytes: bytes,
        *,
        peer_id: int | None = None,
        filename: str = "photo.jpg",
        content_type: str = "image/jpeg",
    ) -> str:
        """3-шаговая загрузка фото: сервер → multipart → сохранение."""
        params: dict[str, Any] = {}
        if peer_id is not None:
            params["peer_id"] = peer_id
        server = await self.call("photos.getMessagesUploadServer", **params)
        upload = await self._upload_file(
            server["upload_url"],
            "photo",
            filename,
            file_bytes,
            content_type,
        )
        saved = await self.call(
            "photos.saveMessagesPhoto",
            server=upload["server"],
            photo=upload["photo"],
            hash=upload["hash"],
        )
        photo = saved[0] if isinstance(saved, list) else saved
        return f"photo{photo['owner_id']}_{photo['id']}"

    async def upload_document(
        self,
        file_bytes: bytes,
        *,
        filename: str = "file.bin",
        peer_id: int | None = None,
        content_type: str = "application/octet-stream",
    ) -> str:
        """3-шаговая загрузка документа: сервер → multipart → сохранение."""
        params: dict[str, Any] = {"type": "doc"}
        if peer_id is not None:
            params["peer_id"] = peer_id
        server = await self.call("docs.getMessagesUploadServer", **params)
        upload = await self._upload_file(
            server["upload_url"],
            "file",
            filename,
            file_bytes,
            content_type,
        )
        saved = await self.call(
            "docs.save",
            file=upload["file"],
            title=filename,
        )
        if isinstance(saved, dict) and "doc" in saved:
            document = saved["doc"]
        elif isinstance(saved, list):
            document = saved[0]
        else:  # pragma: no cover — неожиданный формат ответа
            document = saved
        return f"doc{document['owner_id']}_{document['id']}"

    async def download_bytes(self, url: str) -> bytes:
        """Скачать файл по URL (вложения сообщений, Шаг 27.4).

        VK отдаёт документы ссылкой `vk.com/doc...`, которая отвечает 302 на
        `psv4.userapi.com`, поэтому редиректы обязательно разворачиваем: без
        этого `raise_for_status()` считает 3xx ошибкой, и бот показывает
        «сервис недоступен» вместо файла. Фото лежат на CDN без редиректа.
        """
        response = await self._client.get(url, follow_redirects=True)
        response.raise_for_status()
        return response.content


__all__ = [
    "DEFAULT_API_BASE",
    "VkApi",
    "VkApiError",
    "random_id",
]
