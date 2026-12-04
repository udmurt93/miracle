"""Тесты тонкого HTTP-клиента бота (bot/api_client.py).

Реальные запросы не уходят: методы `httpx.AsyncClient.get/post` подменяются
фикстурой `fake_http`, которая отдаёт заранее подготовленные `httpx.Response`
и записывает, что именно бот попытался отправить.
"""

from __future__ import annotations

import httpx
import pytest

from bot import api_client
from bot.api_client import ApiError


@pytest.fixture
def anyio_backend() -> str:
    """Гоняем только asyncio-backend: trio в проекте не используется."""
    return "asyncio"


@pytest.fixture(scope="module", autouse=True)
def _shared_client():
    """Один AsyncClient на весь модуль.

    Транспорт в этих тестах подменён (`fake_http`), поэтому клиент не делает
    реальных запросов и не привязывается к конкретному event loop — держать
    его общим безопасно, а создавать заново на каждый тест дорого: httpx
    строит SSL-контекст (~1 с на Windows).
    """
    api_client.get_client()
    yield
    api_client._client = None


class _Recorder:
    """Заглушка транспорта: очередь ответов + журнал вызовов."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self._responses: list[httpx.Response | Exception] = []

    def queue(self, response: httpx.Response) -> None:
        self._responses.append(response)

    def queue_error(self, error: Exception) -> None:
        """Следующий запрос упадёт этой ошибкой (имитация сетевого сбоя)."""
        self._responses.append(error)

    def handle(self, method: str, url: str, kwargs: dict) -> httpx.Response:
        self.calls.append({"method": method, "url": url, "kwargs": kwargs})
        if not self._responses:
            raise AssertionError(f"Не подготовлен ответ для {method} {url}")
        result = self._responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def fake_http(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    """Подменить сетевые методы httpx.AsyncClient на заглушку."""
    recorder = _Recorder()

    async def fake_get(self, url, **kwargs):
        return recorder.handle("GET", url, kwargs)

    async def fake_post(self, url, **kwargs):
        return recorder.handle("POST", url, kwargs)

    async def fake_patch(self, url, **kwargs):
        return recorder.handle("PATCH", url, kwargs)

    async def fake_delete(self, url, **kwargs):
        return recorder.handle("DELETE", url, kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "patch", fake_patch)
    monkeypatch.setattr(httpx.AsyncClient, "delete", fake_delete)
    return recorder


def _json_response(status_code: int, payload=None, text: str | None = None) -> httpx.Response:
    """Собрать httpx.Response: с JSON-телом либо с сырым текстом."""
    if payload is not None:
        return httpx.Response(status_code, json=payload)
    return httpx.Response(status_code, text=text or "")


@pytest.mark.anyio
async def test_get_my_group_returns_none_on_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))

    result = await api_client.get_my_group(telegram_user_id=555)

    assert result is None
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/groups/me"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_get_my_group_returns_dict_on_200(fake_http: _Recorder) -> None:
    group = {"id": 1, "invite_code": "ABCDEFG", "posting_policy": "owner_only"}
    fake_http.queue(_json_response(200, group))

    result = await api_client.get_my_group(telegram_user_id=555)

    assert result == group


@pytest.mark.anyio
async def test_get_group_qr_returns_png_bytes(fake_http: _Recorder) -> None:
    png = b"\x89PNG\r\n\x1a\nfake"
    fake_http.queue(httpx.Response(200, content=png))

    result = await api_client.get_group_qr(telegram_user_id=555)

    assert result == png
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/groups/me/qr"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_get_group_qr_returns_none_on_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))

    result = await api_client.get_group_qr(telegram_user_id=555)

    assert result is None


@pytest.mark.anyio
async def test_create_group_raises_409_with_detail(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(409, {"detail": "Вы уже состоите в группе ABCDEFG"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.create_group(telegram_user_id=555, full_name="Иван")

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Вы уже состоите в группе ABCDEFG"


@pytest.mark.anyio
async def test_draft_homework_sends_text_and_clarifications(
    fake_http: _Recorder,
) -> None:
    draft = {"subject": "Математика", "description": "№5", "is_duplicate": False}
    fake_http.queue(_json_response(200, draft))

    result = await api_client.draft_homework(555, "матан №5", ["это математика"])

    assert result == draft
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/homework/draft"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "raw_text": "матан №5",
        "clarifications": ["это математика"],
        "scope": "group",
    }


@pytest.mark.anyio
async def test_draft_homework_sends_empty_clarifications_by_default(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(200, {"subject": None}))

    await api_client.draft_homework(555, "матан №5")

    assert fake_http.calls[0]["kwargs"]["json"]["clarifications"] == []


@pytest.mark.anyio
async def test_draft_homework_propagates_403(fake_http: _Recorder) -> None:
    fake_http.queue(
        _json_response(
            403, {"detail": "Only members allowed to post can submit homework"}
        )
    )

    with pytest.raises(ApiError) as exc_info:
        await api_client.draft_homework(555, "ДЗ по матану")

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Only members allowed to post can submit homework"


@pytest.mark.anyio
async def test_save_homework_sends_confirmed_fields(fake_http: _Recorder) -> None:
    item = {"id": 42, "subject": "Математика", "is_duplicate": False}
    fake_http.queue(_json_response(200, item))

    result = await api_client.save_homework(
        555,
        "матан №5",
        subject="Математика",
        description="№5",
        deadline="2026-10-05",
        duplicate_of_id=7,
    )

    assert result == item
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/homework"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "raw_text": "матан №5",
        "subject": "Математика",
        "description": "№5",
        "deadline": "2026-10-05",
        "duplicate_of_id": 7,
        "deadline_from_schedule": False,
        "attachments": [],
        "scope": "group",
    }


@pytest.mark.anyio
async def test_save_homework_sends_deadline_from_schedule_flag(
    fake_http: _Recorder,
) -> None:
    """Флаг срока по расписанию передаётся на бэкенд явно."""
    fake_http.queue(_json_response(200, {"id": 42}))

    await api_client.save_homework(
        555, "матан №5", "Математика", "№5", "2026-10-05",
        deadline_from_schedule=True,
    )

    assert fake_http.calls[0]["kwargs"]["json"]["deadline_from_schedule"] is True


@pytest.mark.anyio
async def test_save_homework_sends_attachments(fake_http: _Recorder) -> None:
    """Приложенные файлы уходят в confirm — иначе бэкенд о них не знает."""
    fake_http.queue(_json_response(200, {"id": 42}))
    attachments = [
        {"telegram_file_id": "AgAC-photo", "file_type": "photo"},
        {"telegram_file_id": "BQAC-doc", "file_type": "document"},
    ]

    await api_client.save_homework(
        555, "матан №5", "Математика", "№5", None, attachments=attachments
    )

    assert fake_http.calls[0]["kwargs"]["json"]["attachments"] == attachments


@pytest.mark.anyio
async def test_save_homework_sends_empty_attachments_by_default(
    fake_http: _Recorder,
) -> None:
    """Без вложений поле приходит пустым списком, а не отсутствует."""
    fake_http.queue(_json_response(200, {"id": 42}))

    await api_client.save_homework(555, "матан №5", "Математика", "№5", None)

    assert fake_http.calls[0]["kwargs"]["json"]["attachments"] == []


@pytest.mark.anyio
async def test_save_homework_sends_null_duplicate_by_default(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(200, {"id": 42}))

    await api_client.save_homework(555, "матан №5", "Математика", "№5", None)

    assert fake_http.calls[0]["kwargs"]["json"]["duplicate_of_id"] is None


@pytest.mark.anyio
async def test_save_homework_propagates_403(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(403, {"detail": "no posting rights"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.save_homework(555, "ДЗ", "Математика", "№5", None)

    assert exc_info.value.status_code == 403


@pytest.mark.anyio
async def test_download_attachment_returns_bytes_and_mime(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(
        httpx.Response(
            200,
            content=b"%PDF-1.4",
            headers={"content-type": "application/pdf; charset=binary"},
        )
    )

    result = await api_client.download_attachment(telegram_user_id=555, attachment_id=9)

    assert result == (b"%PDF-1.4", "application/pdf")
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/attachments/9"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_download_attachment_returns_none_on_404(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(404, {"detail": "Attachment not found"}))

    result = await api_client.download_attachment(555, 9)

    assert result is None


@pytest.mark.anyio
async def test_download_attachment_propagates_500(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(500, {"detail": "boom"}))

    with pytest.raises(ApiError) as error:
        await api_client.download_attachment(555, 9)

    assert error.value.status_code == 500


@pytest.mark.anyio
async def test_get_homework_returns_item_with_attachments(
    fake_http: _Recorder,
) -> None:
    item = {
        "id": 7,
        "subject": "Математика",
        "attachments": [
            {"id": 1, "telegram_file_id": "AgAC-photo", "file_type": "photo"}
        ],
    }
    fake_http.queue(_json_response(200, item))

    assert await api_client.get_homework(555, 7) == item

    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/homework/7"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_get_homework_returns_none_on_404(fake_http: _Recorder) -> None:
    """404 — и несуществующее задание, и задание чужой группы."""
    fake_http.queue(_json_response(404, {"detail": "Homework item not found"}))

    assert await api_client.get_homework(555, 999) is None


@pytest.mark.anyio
async def test_get_homework_propagates_403(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(403, {"detail": "forbidden"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.get_homework(555, 7)

    assert exc_info.value.status_code == 403


@pytest.mark.anyio
async def test_error_detail_falls_back_to_raw_text(fake_http: _Recorder) -> None:
    """Если тело не JSON — detail = сырой текст ответа."""
    fake_http.queue(_json_response(500, text="Internal Server Error"))

    with pytest.raises(ApiError) as exc_info:
        await api_client.register_user(telegram_user_id=555)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Internal Server Error"


@pytest.mark.anyio
async def test_join_group_propagates_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "Invite code 'ZZZ' not found"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.join_group(555, full_name="Иван", invite_code="ZZZ")

    assert exc_info.value.status_code == 404
    assert "ZZZ" in exc_info.value.detail


@pytest.mark.anyio
async def test_join_group_positional_order_and_payload(fake_http: _Recorder) -> None:
    """Порядок аргументов: (telegram_user_id, full_name, invite_code)."""
    fake_http.queue(
        _json_response(200, {"id": 1, "invite_code": "ZZZ", "posting_policy": "owner_only"})
    )

    await api_client.join_group(555, "Иван", "ZZZ")

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "invite_code": "ZZZ",
        "full_name": "Иван",
    }


@pytest.mark.anyio
async def test_leave_group_true_on_200_and_false_on_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"left": True}))
    fake_http.queue(_json_response(404, {"detail": "User not found or not in a group"}))

    assert await api_client.leave_group(555) is True
    assert await api_client.leave_group(555) is False


@pytest.mark.anyio
async def test_list_homework_none_on_404_and_list_on_200(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))
    fake_http.queue(_json_response(200, [{"id": 1}, {"id": 2}]))

    assert await api_client.list_homework(555) is None
    assert await api_client.list_homework(555) == [{"id": 1}, {"id": 2}]


@pytest.mark.anyio
async def test_list_homework_passes_include_archived(fake_http: _Recorder) -> None:
    """Флаг архива уходит в query всегда явно — и False, и True."""
    fake_http.queue(_json_response(200, []))
    fake_http.queue(_json_response(200, [{"id": 1}]))

    await api_client.list_homework(555)
    await api_client.list_homework(555, include_archived=True)

    assert fake_http.calls[0]["url"] == "/homework"
    assert fake_http.calls[0]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "include_archived": False,
    }
    assert fake_http.calls[1]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "include_archived": True,
    }


@pytest.mark.anyio
async def test_list_homework_passes_sort_by_only_when_given(
    fake_http: _Recorder,
) -> None:
    """Шаг 19: sort_by добавляется в query только когда задан."""
    fake_http.queue(_json_response(200, []))
    fake_http.queue(_json_response(200, []))

    await api_client.list_homework(555)
    await api_client.list_homework(555, sort_by="deadline")

    assert fake_http.calls[0]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "include_archived": False,
    }
    assert fake_http.calls[1]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "include_archived": False,
        "sort_by": "deadline",
    }


@pytest.mark.anyio
async def test_search_homework_none_on_404_and_list_on_200(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))
    fake_http.queue(_json_response(200, [{"id": 3, "description": "параграф 12"}]))

    assert await api_client.search_homework(555, "параграф") is None
    assert await api_client.search_homework(555, "параграф") == [
        {"id": 3, "description": "параграф 12"}
    ]

    call = fake_http.calls[1]
    assert call["method"] == "GET"
    assert call["url"] == "/homework/search"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555, "q": "параграф"}


@pytest.mark.anyio
async def test_search_homework_propagates_400(fake_http: _Recorder) -> None:
    """Пустой запрос — ошибка вызывающего кода, а не пустой результат."""
    fake_http.queue(_json_response(400, {"detail": "Search query is empty"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.search_homework(555, "   ")

    assert exc_info.value.status_code == 400


@pytest.mark.anyio
async def test_list_members_none_on_404_and_403_propagates(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))
    fake_http.queue(_json_response(200, [{"telegram_user_id": 1, "is_owner": True}]))
    fake_http.queue(_json_response(403, {"detail": "Only the group owner can do this"}))

    assert await api_client.list_members(555) is None
    assert await api_client.list_members(555) == [
        {"telegram_user_id": 1, "is_owner": True}
    ]
    # 403 (не владелец) — это ошибка для хендлера, а не «пустой список».
    with pytest.raises(ApiError) as exc_info:
        await api_client.list_members(555)
    assert exc_info.value.status_code == 403

    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/groups/members"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_toggle_completion_posts_to_item_path(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"completed": True}))

    result = await api_client.toggle_completion(homework_id=7, telegram_user_id=555)

    assert result == {"completed": True}
    call = fake_http.calls[0]
    assert call["url"] == "/homework/7/toggle-completion"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_set_policy_and_permission_send_expected_payloads(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(200, {"posting_policy": "everyone"}))
    fake_http.queue(_json_response(200, {"can_post": True}))

    assert await api_client.set_policy(requester_id=1, policy="everyone") == {
        "posting_policy": "everyone"
    }
    assert await api_client.set_member_permission(
        requester_id=1, target_id=2, can_post=True
    ) == {"can_post": True}

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "requester_telegram_user_id": 1,
        "policy": "everyone",
    }
    assert fake_http.calls[1]["kwargs"]["json"] == {
        "requester_telegram_user_id": 1,
        "target_telegram_user_id": 2,
        "can_post": True,
    }


def test_client_disables_trust_env() -> None:
    """Клиент должен игнорировать системный прокси (trust_env=False) и иметь таймаут >= 30s."""
    client = api_client.get_client()
    assert client.trust_env is False
    assert client.timeout.read == 30.0


@pytest.mark.anyio
async def test_ping_backend_true_on_200(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"status": "ok"}))

    assert await api_client.ping_backend() is True

    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/health"


@pytest.mark.anyio
async def test_ping_backend_false_on_network_error(fake_http: _Recorder) -> None:
    """Недоступный бэкенд — это False, а не исключение: бот должен стартовать."""
    fake_http.queue_error(httpx.ConnectError("connection refused"))

    assert await api_client.ping_backend() is False


@pytest.mark.anyio
async def test_ping_backend_false_on_server_error(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(500, text="Internal Server Error"))

    assert await api_client.ping_backend() is False


@pytest.mark.anyio
async def test_list_schedule_none_on_404_and_list_on_200(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))
    fake_http.queue(
        _json_response(200, [{"id": 1, "weekday": 0, "subject": "Математика"}])
    )

    assert await api_client.list_schedule(555) is None
    assert await api_client.list_schedule(555) == [
        {"id": 1, "weekday": 0, "subject": "Математика"}
    ]

    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/schedule"
    # По умолчанию читаем действующее расписание (личное → общее).
    assert call["kwargs"]["params"] == {"telegram_user_id": 555, "scope": "effective"}


@pytest.mark.anyio
async def test_list_schedule_passes_scope(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, []))
    fake_http.queue(_json_response(200, []))

    await api_client.list_schedule(555, scope="group")
    await api_client.list_schedule(555, scope="personal")

    assert fake_http.calls[0]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "scope": "group",
    }
    assert fake_http.calls[1]["kwargs"]["params"] == {
        "telegram_user_id": 555,
        "scope": "personal",
    }


@pytest.mark.anyio
async def test_add_schedule_entry_payload_and_403(fake_http: _Recorder) -> None:
    entry = {"id": 7, "weekday": 2, "subject": "Математика", "week_type": "every"}
    fake_http.queue(_json_response(200, entry))
    fake_http.queue(
        _json_response(403, {"detail": "Only the group owner can change the schedule"})
    )

    assert await api_client.add_schedule_entry(555, 2, "Математика") == entry

    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule"
    # По умолчанию слот еженедельный и общий: поля уходят всегда, чтобы
    # поведение не зависело от дефолта на другой стороне.
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "weekday": 2,
        "subject": "Математика",
        "week_type": "every",
        "scope": "group",
    }

    # 403 (не владелец) — ошибка для хендлера, а не «ничего не произошло».
    with pytest.raises(ApiError) as exc_info:
        await api_client.add_schedule_entry(555, 2, "Математика")
    assert exc_info.value.status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize("week_type", ["odd", "even"])
async def test_add_schedule_entry_passes_week_type(
    fake_http: _Recorder, week_type: str
) -> None:
    fake_http.queue(_json_response(200, {"id": 7, "weekday": 2, "week_type": week_type}))

    await api_client.add_schedule_entry(555, 2, "Физкультура", week_type=week_type)

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "weekday": 2,
        "subject": "Физкультура",
        "week_type": week_type,
        "scope": "group",
    }


@pytest.mark.anyio
async def test_add_schedule_entry_passes_scope(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"id": 8, "weekday": 1}))

    await api_client.add_schedule_entry(
        555, 1, "Химия", scope="personal"
    )

    assert fake_http.calls[0]["kwargs"]["json"]["scope"] == "personal"


@pytest.mark.anyio
async def test_set_schedule_mode_payload_and_errors(fake_http: _Recorder) -> None:
    mode = {"schedule_mode": "biweekly", "current_week_parity": "odd"}
    fake_http.queue(_json_response(200, mode))
    fake_http.queue(_json_response(400, {"detail": "Current week parity is required"}))
    fake_http.queue(_json_response(403, {"detail": "Only the group owner can change"}))

    assert await api_client.set_schedule_mode(555, "biweekly", "odd") == mode

    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/mode"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "schedule_mode": "biweekly",
        "current_week_parity": "odd",
    }

    # 400 (biweekly без чётности) и 403 (не владелец) — ошибки для хендлера.
    with pytest.raises(ApiError) as exc_info:
        await api_client.set_schedule_mode(555, "biweekly")
    assert exc_info.value.status_code == 400

    with pytest.raises(ApiError) as exc_info:
        await api_client.set_schedule_mode(555, "weekly")
    assert exc_info.value.status_code == 403


@pytest.mark.anyio
async def test_set_schedule_mode_sends_null_parity_explicitly(
    fake_http: _Recorder,
) -> None:
    """Без чётности поле всё равно уходит — со значением null."""
    fake_http.queue(
        _json_response(200, {"schedule_mode": "weekly", "current_week_parity": None})
    )

    await api_client.set_schedule_mode(555, "weekly")

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "schedule_mode": "weekly",
        "current_week_parity": None,
    }



@pytest.mark.anyio
async def test_delete_schedule_entry_payload_and_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"deleted": True}))
    fake_http.queue(_json_response(404, {"detail": "Schedule entry not found"}))

    assert await api_client.delete_schedule_entry(555, entry_id=7) == {"deleted": True}

    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/delete"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "entry_id": 7,
        "scope": "group",
    }

    with pytest.raises(ApiError) as exc_info:
        await api_client.delete_schedule_entry(555, entry_id=7)
    assert exc_info.value.status_code == 404


@pytest.mark.anyio
async def test_delete_schedule_entry_passes_scope(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"deleted": True}))

    await api_client.delete_schedule_entry(555, entry_id=9, scope="personal")

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "entry_id": 9,
        "scope": "personal",
    }


@pytest.mark.anyio
async def test_copy_personal_schedule_payload_and_200(fake_http: _Recorder) -> None:
    entries = [{"id": 1, "weekday": 0, "subject": "Математика", "week_type": "every"}]
    fake_http.queue(_json_response(200, entries))

    assert await api_client.copy_personal_schedule(555) == entries

    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/personal/copy"
    assert call["kwargs"]["json"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_copy_personal_schedule_propagates_400(fake_http: _Recorder) -> None:
    """Пустое общее расписание — ожидаемая ошибка, хендлер покажет алерт."""
    fake_http.queue(_json_response(400, {"detail": "Group schedule is empty"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.copy_personal_schedule(555)

    assert exc_info.value.status_code == 400


@pytest.mark.anyio
async def test_copy_personal_schedule_propagates_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.copy_personal_schedule(555)

    assert exc_info.value.status_code == 404


@pytest.mark.anyio
async def test_clear_personal_schedule_payload_and_200(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"deleted_count": 3}))

    assert await api_client.clear_personal_schedule(555) == {"deleted_count": 3}

    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/personal/clear"
    assert call["kwargs"]["json"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_clear_personal_schedule_propagates_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "User is not in a group"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.clear_personal_schedule(555)

    assert exc_info.value.status_code == 404


@pytest.mark.anyio
async def test_draft_schedule_sends_text_and_uses_long_timeout(
    fake_http: _Recorder,
) -> None:
    draft = {
        "slots": [{"weekday": 0, "subject": "Математика", "week_type": "every"}],
        "new_subjects": [],
        "schedule_mode": "weekly",
    }
    fake_http.queue(_json_response(200, draft))

    result = await api_client.draft_schedule(555, "personal", raw_text="Пн: матан")

    assert result == draft
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/draft"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "scope": "personal",
        "raw_text": "Пн: матан",
    }
    # Разбор фото занимает до 30 секунд: дефолтного таймаута клиента мало.
    assert call["kwargs"]["timeout"] == 60.0


@pytest.mark.anyio
async def test_draft_schedule_sends_base64_file_payload(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"slots": []}))

    await api_client.draft_schedule(
        555,
        file_base64="ZmFrZQ==",
        filename="schedule.jpg",
        mime_type="image/jpeg",
    )

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "scope": "group",
        "file_base64": "ZmFrZQ==",
        "filename": "schedule.jpg",
        "mime_type": "image/jpeg",
    }


@pytest.mark.anyio
async def test_draft_schedule_sends_fixed_weekday_only_when_given(
    fake_http: _Recorder,
) -> None:
    """Шаг 19: день быстрого заполнения уходит в JSON только если задан."""
    fake_http.queue(_json_response(200, {"slots": []}))
    fake_http.queue(_json_response(200, {"slots": []}))

    await api_client.draft_schedule(555, raw_text="Химия")
    await api_client.draft_schedule(
        555, raw_text="Математика, физика", fixed_weekday=0
    )

    assert "fixed_weekday" not in fake_http.calls[0]["kwargs"]["json"]
    assert fake_http.calls[1]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "scope": "group",
        "raw_text": "Математика, физика",
        "fixed_weekday": 0,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("status_code", [400, 413, 503])
async def test_draft_schedule_propagates_errors(
    fake_http: _Recorder, status_code: int
) -> None:
    fake_http.queue(_json_response(status_code, {"detail": "failed"}))

    with pytest.raises(ApiError) as exc_info:
        await api_client.draft_schedule(555, raw_text="Пн: матан")

    assert exc_info.value.status_code == status_code


@pytest.mark.anyio
async def test_bulk_save_schedule_sends_slots_scope_and_replace(
    fake_http: _Recorder,
) -> None:
    entries = [
        {"id": 1, "weekday": 0, "subject": "Математика", "week_type": "every"}
    ]
    fake_http.queue(_json_response(200, entries))
    slots = [{"weekday": 0, "subject": "Математика", "week_type": "every"}]

    result = await api_client.bulk_save_schedule(
        555, slots, scope="personal", replace=True
    )

    assert result == entries
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/schedule/bulk"
    assert call["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "scope": "personal",
        "replace": True,
        "slots": slots,
    }


@pytest.mark.anyio
async def test_bulk_save_schedule_propagates_403(fake_http: _Recorder) -> None:
    fake_http.queue(
        _json_response(403, {"detail": "Only the group owner can change the schedule"})
    )

    with pytest.raises(ApiError) as exc_info:
        await api_client.bulk_save_schedule(
            555, [{"weekday": 0, "subject": "Математика", "week_type": "every"}]
        )

    assert exc_info.value.status_code == 403



@pytest.mark.anyio
async def test_add_schedule_entry_sends_lesson_details_when_given(
    fake_http: _Recorder,
) -> None:
    """Детали пары (Шаг 22.1) уходят в JSON, None-поля — не отправляются."""
    fake_http.queue(_json_response(200, {"id": 9, "weekday": 2}))
    fake_http.queue(_json_response(200, {"id": 10, "weekday": 2}))

    await api_client.add_schedule_entry(
        555,
        2,
        "Математика",
        lesson_number=2,
        lesson_time="10:10–11:40",
        room="А-312",
        teacher="Иванов И.И.",
    )
    await api_client.add_schedule_entry(555, 2, "Физика")

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "weekday": 2,
        "subject": "Математика",
        "week_type": "every",
        "scope": "group",
        "lesson_number": 2,
        "lesson_time": "10:10–11:40",
        "room": "А-312",
        "teacher": "Иванов И.И.",
    }
    assert "lesson_number" not in fake_http.calls[1]["kwargs"]["json"]


@pytest.mark.anyio
async def test_draft_schedule_sends_multiple_files(fake_http: _Recorder) -> None:
    """Альбом уходит в draft одним запросом с files=[...] и подписью."""
    fake_http.queue(_json_response(200, {"slots": []}))
    files = [
        {"file_base64": "ZmFrZQ==", "filename": "schedule_1.jpg", "mime_type": "image/jpeg"},
        {"file_base64": "YmFy", "filename": "schedule_2.jpg", "mime_type": "image/jpeg"},
    ]

    await api_client.draft_schedule(555, files=files, raw_text="Расписание")

    assert fake_http.calls[0]["kwargs"]["json"] == {
        "telegram_user_id": 555,
        "scope": "group",
        "raw_text": "Расписание",
        "files": files,
    }


@pytest.mark.anyio
async def test_bulk_save_schedule_keeps_lesson_details(fake_http: _Recorder) -> None:
    """Детали пары не теряются при сохранении: бот их не показывает, но шлёт."""
    fake_http.queue(_json_response(200, []))
    slots = [
        {
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 1,
            "lesson_time": "08:00–09:30",
            "room": "А-101",
            "teacher": "Иванов И.И.",
        },
        {"weekday": 1, "subject": "Физика", "week_type": "every", "room": ""},
    ]

    await api_client.bulk_save_schedule(555, slots, scope="personal")

    assert fake_http.calls[0]["kwargs"]["json"]["slots"] == [
        {
            "weekday": 0,
            "subject": "Математика",
            "week_type": "every",
            "lesson_number": 1,
            "lesson_time": "08:00–09:30",
            "room": "А-101",
            "teacher": "Иванов И.И.",
        },
        # Пустые детали не отправляются: бэкенд сам трактует их как None.
        {"weekday": 1, "subject": "Физика", "week_type": "every"},
    ]


# --- Шаг 23.2: область ДЗ, правка, удаление, вложения ---


@pytest.mark.anyio
async def test_draft_homework_sends_personal_scope(fake_http: _Recorder) -> None:
    """Участник без права публикации разбирает черновик как личный."""
    fake_http.queue(_json_response(200, {"subject": None}))

    await api_client.draft_homework(555, "матан №5", scope="personal")

    assert fake_http.calls[0]["kwargs"]["json"]["scope"] == "personal"


@pytest.mark.anyio
async def test_save_homework_sends_personal_scope(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(200, {"id": 42}))

    await api_client.save_homework(
        555, "матан №5", "Математика", "№5", None, scope="personal"
    )

    assert fake_http.calls[0]["kwargs"]["json"]["scope"] == "personal"


@pytest.mark.anyio
async def test_list_homework_passes_scope_only_when_given(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(200, []))
    await api_client.list_homework(555)
    assert "scope" not in fake_http.calls[0]["kwargs"]["params"]

    fake_http.queue(_json_response(200, []))
    await api_client.list_homework(555, scope="personal")
    assert fake_http.calls[1]["kwargs"]["params"]["scope"] == "personal"


@pytest.mark.anyio
async def test_update_homework_sends_fields_as_is_including_none(
    fake_http: _Recorder,
) -> None:
    """`None` в fields — это «сбросить поле», а не «не передавать»."""
    item = {"id": 7, "subject": None, "deadline": None}
    fake_http.queue(_json_response(200, item))

    result = await api_client.update_homework(
        555, 7, {"subject": None, "deadline": None, "deadline_from_schedule": False}
    )

    assert result == item
    call = fake_http.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"] == "/homework/7"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}
    assert call["kwargs"]["json"] == {
        "subject": None,
        "deadline": None,
        "deadline_from_schedule": False,
    }


@pytest.mark.anyio
async def test_update_homework_propagates_403_and_422(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(_json_response(403, {"detail": "forbidden"}))
    with pytest.raises(ApiError) as forbidden:
        await api_client.update_homework(555, 7, {"description": "x"})
    assert forbidden.value.status_code == 403

    fake_http.queue(_json_response(422, {"detail": "bad"}))
    with pytest.raises(ApiError) as invalid:
        await api_client.update_homework(555, 7, {"description": ""})
    assert invalid.value.status_code == 422


@pytest.mark.anyio
async def test_delete_homework_uses_delete_and_returns_true(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(httpx.Response(204))

    assert await api_client.delete_homework(555, 7) is True

    call = fake_http.calls[0]
    assert call["method"] == "DELETE"
    assert call["url"] == "/homework/7"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_delete_homework_propagates_404(fake_http: _Recorder) -> None:
    fake_http.queue(_json_response(404, {"detail": "Homework item not found"}))

    with pytest.raises(ApiError) as error:
        await api_client.delete_homework(555, 7)

    assert error.value.status_code == 404


@pytest.mark.anyio
async def test_delete_attachment_uses_delete_and_returns_true(
    fake_http: _Recorder,
) -> None:
    fake_http.queue(httpx.Response(204))

    assert await api_client.delete_attachment(555, 9) is True

    call = fake_http.calls[0]
    assert call["method"] == "DELETE"
    assert call["url"] == "/attachments/9"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_add_attachment_posts_payload_with_user_id(
    fake_http: _Recorder,
) -> None:
    stored = {"id": 3, "file_type": "photo"}
    fake_http.queue(_json_response(200, stored))

    result = await api_client.add_attachment(
        555,
        7,
        {"telegram_file_id": "AgAC-photo", "file_type": "photo"},
    )

    assert result == stored
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/homework/7/attachments"
    assert call["kwargs"]["json"] == {
        "telegram_file_id": "AgAC-photo",
        "file_type": "photo",
        "telegram_user_id": 555,
    }


# --- Уведомления о дедлайнах (Шаг 24.2a) ---


@pytest.mark.anyio
async def test_get_notification_settings_sends_telegram_user_id(
    fake_http: _Recorder,
) -> None:
    settings = {
        "enabled": True,
        "notify_time": "19:00",
        "days_before": [1],
        "include_overdue": True,
        "timezone_offset_minutes": 180,
        "timezone_is_manual": False,
    }
    fake_http.queue(_json_response(200, settings))

    result = await api_client.get_notification_settings(telegram_user_id=555)

    assert result == settings
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/notifications/settings"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}


@pytest.mark.anyio
async def test_update_notification_settings_sends_fields_as_is(
    fake_http: _Recorder,
) -> None:
    updated = {"enabled": False}
    fake_http.queue(_json_response(200, updated))

    result = await api_client.update_notification_settings(
        telegram_user_id=555, fields={"enabled": False, "days_before": []}
    )

    assert result == updated
    call = fake_http.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"] == "/notifications/settings"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}
    # Поля уходят КАК ЕСТЬ, включая пустой список (это «снять все горизонты»).
    assert call["kwargs"]["json"] == {"enabled": False, "days_before": []}


@pytest.mark.anyio
async def test_get_due_notifications_sends_secret_header_when_set(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "s3cret")
    due = [
        {
            "user_id": 1,
            "telegram_user_id": 555,
            "local_date": "2026-12-04",
            "timezone_offset_minutes": 180,
            "overdue": [],
            "upcoming": [],
        }
    ]
    fake_http.queue(_json_response(200, due))

    result = await api_client.get_due_notifications()

    assert result == due
    call = fake_http.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "/notifications/due"
    assert call["kwargs"]["headers"] == {"X-Internal-Secret": "s3cret"}


@pytest.mark.anyio
async def test_get_due_notifications_omits_secret_header_when_empty(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "")
    fake_http.queue(_json_response(200, []))

    await api_client.get_due_notifications()

    assert fake_http.calls[0]["kwargs"]["headers"] == {}


@pytest.mark.anyio
async def test_mark_notification_sent_posts_payload_and_secret(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "s3cret")
    fake_http.queue(httpx.Response(204))

    result = await api_client.mark_notification_sent(1, "2026-12-04")

    assert result is True
    call = fake_http.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "/notifications/mark-sent"
    assert call["kwargs"]["headers"] == {"X-Internal-Secret": "s3cret"}
    assert call["kwargs"]["json"] == {"user_id": 1, "local_date": "2026-12-04"}


# --- Шаг 25.2: сервисный секрет на всех запросах и синхронизация профиля ---


@pytest.mark.anyio
async def test_internal_secret_is_sent_on_regular_requests(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """При заданном секрете заголовок уходит и на обычные (не сервисные) запросы."""
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "s3cret")
    fake_http.queue(_json_response(200, {"invite_code": "ABCDEFG"}))
    fake_http.queue(_json_response(200, []))
    fake_http.queue(_json_response(200, {"telegram_user_id": 555}))

    await api_client.get_my_group(telegram_user_id=555)
    await api_client.list_homework(telegram_user_id=555)
    await api_client.update_profile(
        telegram_user_id=555, first_name="Иван", username="ivan"
    )

    assert [call["kwargs"]["headers"] for call in fake_http.calls] == [
        {"X-Internal-Secret": "s3cret"},
        {"X-Internal-Secret": "s3cret"},
        {"X-Internal-Secret": "s3cret"},
    ]


@pytest.mark.anyio
async def test_internal_secret_is_not_sent_when_empty(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Пустой секрет — заголовка нет вовсе, локальный запуск не зависит от env."""
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "")
    fake_http.queue(_json_response(200, {"invite_code": "ABCDEFG"}))
    fake_http.queue(_json_response(200, []))

    await api_client.get_my_group(telegram_user_id=555)
    await api_client.list_homework(telegram_user_id=555)

    assert all("headers" not in call["kwargs"] for call in fake_http.calls)


@pytest.mark.anyio
async def test_update_profile_patches_users_me(
    fake_http: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api_client.settings, "internal_api_secret", "")
    fake_http.queue(
        _json_response(200, {"telegram_user_id": 555, "first_name": "Иван"})
    )

    result = await api_client.update_profile(
        telegram_user_id=555, first_name="Иван", username="@ivan"
    )

    assert result["first_name"] == "Иван"
    call = fake_http.calls[0]
    assert call["method"] == "PATCH"
    assert call["url"] == "/users/me"
    assert call["kwargs"]["params"] == {"telegram_user_id": 555}
    assert call["kwargs"]["json"] == {
        "first_name": "Иван",
        "username": "@ivan",
    }
