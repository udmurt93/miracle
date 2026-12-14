import base64
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.models import Attachment, HomeworkItem


def _create_group(client: TestClient, telegram_user_id: int, full_name: str | None = None):
    response = client.post(
        "/groups",
        json={"telegram_user_id": telegram_user_id, "full_name": full_name},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _confirm_homework(
    client: TestClient,
    telegram_user_id: int,
    raw_text: str = "математика стр 1",
    subject: str = "Математика",
):
    """Подтверждённое задание (новый контракт: draft → confirm, без LLM).

    Тело должно быть полным: FastAPI валидирует его до проверки прав, поэтому
    неполный payload дал бы 422 вместо ожидаемых 403/200.
    """
    return client.post(
        "/homework",
        json={
            "telegram_user_id": telegram_user_id,
            "raw_text": raw_text,
            "subject": subject,
            "description": "№1",
            "deadline": None,
        },
    )


def _join(client: TestClient, invite_code: str, telegram_user_id: int, full_name=None):
    return client.post(
        "/groups/join",
        json={
            "telegram_user_id": telegram_user_id,
            "full_name": full_name,
            "invite_code": invite_code,
        },
    )


def test_create_group_returns_invite_code(client) -> None:
    group = _create_group(client, 1001, "Иван")

    assert group["id"] > 0
    assert isinstance(group["invite_code"], str) and group["invite_code"]
    assert group["posting_policy"] == "owner_only"
    # Создатель — владелец и по умолчанию имеет право публикации.
    assert group["is_owner"] is True
    assert group["can_post"] is True


def test_create_group_twice_returns_409(client) -> None:
    """Повторный POST /groups от юзера, уже состоящего в группе, — 409."""
    first = _create_group(client, 1001)

    second = client.post("/groups", json={"telegram_user_id": 1001})

    assert second.status_code == 409
    detail = second.json()["detail"]
    assert first["invite_code"] in detail
    assert "уже состоите в группе" in detail

    # Группа осталась одна, членство не переехало.
    me = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert me.status_code == 200, me.text
    assert me.json()["id"] == first["id"]
    assert me.json()["invite_code"] == first["invite_code"]
    assert me.json()["is_owner"] is True


def test_create_group_after_leaving_is_allowed(client) -> None:
    """Юзер без группы (group_id is None) может создать новую."""
    client.post("/users/register", json={"telegram_user_id": 4001})

    group = _create_group(client, 4001)

    assert group["invite_code"]


def test_leave_group_returns_200_then_me_404_and_can_create_again(client) -> None:
    """Полный цикл: группа → 409 на повторное создание → выход → можно создать снова."""
    group = _create_group(client, 1001, "Иван")

    blocked = client.post("/groups", json={"telegram_user_id": 1001})
    assert blocked.status_code == 409
    assert group["invite_code"] in blocked.json()["detail"]

    left = client.post("/groups/leave", json={"telegram_user_id": 1001})
    assert left.status_code == 200, left.text
    assert left.json() == {"left": True}

    me = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert me.status_code == 404

    recreated = _create_group(client, 1001, "Иван")
    assert recreated["invite_code"] != group["invite_code"]


def test_leave_group_unknown_user_returns_404(client) -> None:
    response = client.post("/groups/leave", json={"telegram_user_id": 999999})
    assert response.status_code == 404


def test_leave_group_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 4002})

    response = client.post("/groups/leave", json={"telegram_user_id": 4002})
    assert response.status_code == 404


def test_member_leave_does_not_delete_group_for_owner(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    left = client.post("/groups/leave", json={"telegram_user_id": 1002})
    assert left.status_code == 200, left.text

    # Группа жива для владельца.
    me = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert me.status_code == 200
    assert me.json()["id"] == group["id"]
    assert me.json()["invite_code"] == group["invite_code"]


def test_join_with_valid_code_sets_policy_based_permission(client) -> None:
    group = _create_group(client, 1001)

    joined = _join(client, group["invite_code"], 1002, "Пётр")
    assert joined.status_code == 200, joined.text
    assert joined.json()["id"] == group["id"]
    assert joined.json()["invite_code"] == group["invite_code"]
    # Участник по чужому коду — не владелец; при owner_only публиковать нельзя.
    assert joined.json()["is_owner"] is False
    assert joined.json()["can_post"] is False

    me = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert me.status_code == 200
    assert me.json()["is_owner"] is False
    assert me.json()["can_post"] is False

    # owner_only → участник без права публикации.
    response = _confirm_homework(client, 1002)
    assert response.status_code == 403


def test_join_with_unknown_code_returns_404(client) -> None:
    response = _join(client, "ZZZZZZZ", 1002, "Пётр")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


def test_get_me_returns_404_for_unknown_user(client) -> None:
    response = client.get("/groups/me", params={"telegram_user_id": 999999})
    assert response.status_code == 404


def test_get_me_returns_404_without_group(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 5001, "full_name": "Без группы"})

    response = client.get("/groups/me", params={"telegram_user_id": 5001})
    assert response.status_code == 404


def test_owner_lists_group_members_with_roles(client) -> None:
    group = _create_group(client, 1001, "Иван")
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    response = client.get("/groups/members", params={"telegram_user_id": 1001})

    assert response.status_code == 200, response.text
    assert response.json() == [
        {
            "telegram_user_id": 1001,
            "vk_user_id": None,
            "full_name": "Иван",
            "first_name": None,
            "username": None,
            "is_owner": True,
            "can_post": True,
        },
        {
            "telegram_user_id": 1002,
            "vk_user_id": None,
            "full_name": "Пётр",
            "first_name": None,
            "username": None,
            "is_owner": False,
            "can_post": False,
        },
        {
            "telegram_user_id": 1003,
            "vk_user_id": None,
            "full_name": "Аня",
            "first_name": None,
            "username": None,
            "is_owner": False,
            "can_post": False,
        },
    ]


def test_members_list_reflects_granted_permission(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    granted = client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 1002,
            "can_post": True,
        },
    )
    assert granted.status_code == 200, granted.text

    response = client.get("/groups/members", params={"telegram_user_id": 1001})

    assert response.status_code == 200, response.text
    member = next(
        item for item in response.json() if item["telegram_user_id"] == 1002
    )
    assert member["is_owner"] is False
    assert member["can_post"] is True


def test_member_can_list_group_members_but_cannot_change_them(client) -> None:
    """Читать состав может любой участник, менять права — только владелец."""
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.get("/groups/members", params={"telegram_user_id": 1002})

    assert response.status_code == 200, response.text
    assert {item["telegram_user_id"] for item in response.json()} == {1001, 1002}

    denied = client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": 1002,
            "target_telegram_user_id": 1001,
            "can_post": True,
        },
    )
    assert denied.status_code == 403


def test_members_list_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 5002})

    response = client.get("/groups/members", params={"telegram_user_id": 5002})

    assert response.status_code == 404


def test_members_list_unknown_user_returns_404(client) -> None:
    response = client.get("/groups/members", params={"telegram_user_id": 999999})

    assert response.status_code == 404


def test_owner_can_grant_permission_and_member_can_then_post(client) -> None:
    """Ключевой сценарий: owner выдаёт право → участник может публиковать."""
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    denied = _confirm_homework(client, 1002)
    assert denied.status_code == 403

    granted = client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 1002,
            "can_post": True,
        },
    )
    assert granted.status_code == 200, granted.text
    assert granted.json() == {"can_post": True}

    # Выданное право видно и в статусе группы участника.
    me = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert me.status_code == 200, me.text
    assert me.json()["is_owner"] is False
    assert me.json()["can_post"] is True

    allowed = _confirm_homework(client, 1002)
    assert allowed.status_code == 200, allowed.text


def test_non_owner_cannot_change_member_permission(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": 1002,
            "target_telegram_user_id": 1001,
            "can_post": True,
        },
    )
    assert response.status_code == 403


def test_set_member_permission_unknown_target_returns_404(client) -> None:
    _create_group(client, 1001)

    response = client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 123456789,
            "can_post": True,
        },
    )
    assert response.status_code == 404


def test_non_owner_cannot_set_policy(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1002, "policy": "everyone"},
    )
    assert response.status_code == 403


def test_set_policy_everyone_grants_post_to_all_members(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    response = client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1001, "policy": "everyone"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"posting_policy": "everyone"}

    # Политика everyone сразу выдаёт право публикации участникам.
    member = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert member.status_code == 200, member.text
    assert member.json()["posting_policy"] == "everyone"
    assert member.json()["can_post"] is True
    assert member.json()["is_owner"] is False

    for member_tg_id in (1002, 1003):
        posted = _confirm_homework(
            client, member_tg_id, raw_text="физика параграф 1", subject="Физика"
        )
        assert posted.status_code == 200, posted.text


def test_set_policy_invalid_value_returns_400(client) -> None:
    _create_group(client, 1001)

    response = client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1001, "policy": "nonsense"},
    )
    assert response.status_code == 400


def test_set_policy_owner_only_revokes_rights_from_all_members(client) -> None:
    """«Забрать у всех» — массовое действие, а не только правило для новых."""
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    for member_tg_id in (1002, 1003):
        granted = client.post(
            "/groups/members/permission",
            json={
                "requester_telegram_user_id": 1001,
                "target_telegram_user_id": member_tg_id,
                "can_post": True,
            },
        )
        assert granted.status_code == 200, granted.text

    response = client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1001, "policy": "owner_only"},
    )
    assert response.status_code == 200, response.text

    for member_tg_id in (1002, 1003):
        member = client.get("/groups/me", params={"telegram_user_id": member_tg_id})
        assert member.json()["posting_policy"] == "owner_only"
        assert member.json()["can_post"] is False

    owner = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert owner.json()["can_post"] is True


def test_new_member_after_mass_grant_gets_permission(client) -> None:
    """Массовая выдача задаёт правило и для будущих участников."""
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1001, "policy": "everyone"},
    )
    joined = _join(client, group["invite_code"], 1003, "Аня")
    assert joined.status_code == 200, joined.text

    late = client.get("/groups/me", params={"telegram_user_id": 1003})
    assert late.json()["can_post"] is True


def test_owner_removes_member(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.post(
        "/groups/members/remove",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 1002,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"removed": True}

    kicked = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert kicked.status_code == 404
    members = client.get("/groups/members", params={"telegram_user_id": 1001})
    assert [item["telegram_user_id"] for item in members.json()] == [1001]


def test_non_owner_cannot_remove_member(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    response = client.post(
        "/groups/members/remove",
        json={
            "requester_telegram_user_id": 1002,
            "target_telegram_user_id": 1003,
        },
    )
    assert response.status_code == 403


def test_remove_unknown_member_returns_404(client) -> None:
    _create_group(client, 1001)
    response = client.post(
        "/groups/members/remove",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 999999,
        },
    )
    assert response.status_code == 404


def test_owner_cannot_remove_themselves(client) -> None:
    _create_group(client, 1001)
    response = client.post(
        "/groups/members/remove",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 1001,
        },
    )
    assert response.status_code == 400


def test_owner_transfers_group_to_member(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.post(
        "/groups/owner",
        json={
            "requester_telegram_user_id": 1001,
            "target_telegram_user_id": 1002,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"transferred": True}

    new_owner = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert new_owner.json()["is_owner"] is True
    assert new_owner.json()["can_post"] is True

    previous = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert previous.json()["is_owner"] is False
    assert previous.json()["can_post"] is False


def test_non_owner_cannot_transfer_group(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    response = client.post(
        "/groups/owner",
        json={
            "requester_telegram_user_id": 1002,
            "target_telegram_user_id": 1003,
        },
    )
    assert response.status_code == 403


def test_owner_leave_transfers_group_to_remaining_member(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    left = client.post("/groups/leave", json={"telegram_user_id": 1001})
    assert left.status_code == 200, left.text

    # Группа жива, владелец — оставшийся участник.
    new_owner = client.get("/groups/me", params={"telegram_user_id": 1002})
    assert new_owner.status_code == 200, new_owner.text
    assert new_owner.json()["id"] == group["id"]
    assert new_owner.json()["is_owner"] is True
    assert new_owner.json()["can_post"] is True


def test_last_owner_leave_deletes_group(client) -> None:
    group = _create_group(client, 1001)

    left = client.post("/groups/leave", json={"telegram_user_id": 1001})
    assert left.status_code == 200, left.text

    assert (
        client.get("/groups/me", params={"telegram_user_id": 1001}).status_code
        == 404
    )
    # Инвайт-код удалённой группы больше не работает.
    assert _join(client, group["invite_code"], 1002).status_code == 404


def test_register_user_returns_basics_without_group(client) -> None:
    response = client.post(
        "/users/register", json={"telegram_user_id": 2001, "full_name": "Аня"}
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["telegram_user_id"] == 2001
    assert body["full_name"] == "Аня"
    assert body["group_id"] is None
    assert body["can_post"] is False


# --- флаги расписания в статусе группы (Шаг 14.2б) ---


def _me(client: TestClient, telegram_user_id: int):
    return client.get("/groups/me", params={"telegram_user_id": telegram_user_id})


def test_group_status_reports_group_and_personal_schedule_flags(client) -> None:
    """Бот узнаёт про расписания одним GET /groups/me, а не серией запросов."""
    group = _create_group(client, 1001)

    me = _me(client, 1001)
    assert me.status_code == 200, me.text
    assert me.json()["has_group_schedule"] is False
    assert me.json()["has_personal_schedule"] is False

    added = client.post(
        "/schedule",
        json={"telegram_user_id": 1001, "weekday": 0, "subject": "Математика"},
    )
    assert added.status_code == 200, added.text
    me = _me(client, 1001).json()
    assert me["has_group_schedule"] is True
    # Общий слот ещё не делает личное расписание непустым.
    assert me["has_personal_schedule"] is False

    personal = client.post(
        "/schedule",
        json={
            "telegram_user_id": 1001,
            "weekday": 1,
            "subject": "Физика",
            "scope": "personal",
        },
    )
    assert personal.status_code == 200, personal.text
    assert _me(client, 1001).json()["has_personal_schedule"] is True

    # Флаги — свойство конкретного участника: у вошедшего участника своего
    # расписания нет, хотя общее у группы есть.
    assert _join(client, group["invite_code"], 2001, "Пётр").status_code == 200
    member_me = _me(client, 2001).json()
    assert member_me["has_group_schedule"] is True
    assert member_me["has_personal_schedule"] is False

    cleared = client.post("/schedule/personal/clear", json={"telegram_user_id": 1001})
    assert cleared.status_code == 200, cleared.text
    assert _me(client, 1001).json()["has_personal_schedule"] is False
    # Личный сброс не тронул общее расписание.
    assert _me(client, 1001).json()["has_group_schedule"] is True


def test_leave_group_deletes_personal_homework_files_and_keeps_group_homework(
    client, session_factory, tmp_path, monkeypatch
) -> None:
    """Выход удаляет личные ДЗ участника вместе с файлами, групповые — нет."""
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path / "attachments"))
    get_settings.cache_clear()
    try:
        group = _create_group(client, 1001, "Иван")
        _join(client, group["invite_code"], 1002, "Пётр")

        png = base64.b64encode(b"\x89PNG\r\n\x1a\n fake").decode()
        personal = client.post(
            "/homework",
            json={
                "telegram_user_id": 1002,
                "raw_text": "личное задание",
                "subject": "Математика",
                "description": "Личное",
                "deadline": None,
                "scope": "personal",
                "attachments": [
                    {
                        "file_base64": png,
                        "filename": "photo.png",
                        "mime_type": "image/png",
                    }
                ],
            },
        )
        assert personal.status_code == 200, personal.text
        personal_body = personal.json()
        assert personal_body["is_personal"] is True

        group_homework = _confirm_homework(client, 1001)
        assert group_homework.status_code == 200, group_homework.text
        group_item_id = group_homework.json()["id"]

        with session_factory() as session:
            attachment = session.get(
                Attachment, personal_body["attachments"][0]["id"]
            )
            assert attachment is not None and attachment.storage_path is not None
            file_path = (
                Path(get_settings().attachments_dir) / attachment.storage_path
            )
        assert file_path.is_file()

        left = client.post("/groups/leave", json={"telegram_user_id": 1002})
        assert left.status_code == 200, left.text

        # Файл удалён с диска, личное задание — из БД.
        assert not file_path.exists()
        with session_factory() as session:
            assert session.get(HomeworkItem, personal_body["id"]) is None
            # Групповое задание, созданное владельцем, осталось в группе.
            assert session.get(HomeworkItem, group_item_id) is not None
            assert (
                session.get(Attachment, personal_body["attachments"][0]["id"])
                is None
            )

        me = client.get("/groups/me", params={"telegram_user_id": 1002})
        assert me.status_code == 404
        owner_view = client.get(
            f"/homework/{group_item_id}", params={"telegram_user_id": 1001}
        )
        assert owner_view.status_code == 200
    finally:
        get_settings.cache_clear()
