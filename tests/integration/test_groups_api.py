from fastapi.testclient import TestClient

from backend.app.routers import homework as homework_router


def _create_group(client: TestClient, telegram_user_id: int, full_name: str | None = None):
    response = client.post(
        "/groups",
        json={"telegram_user_id": telegram_user_id, "full_name": full_name},
    )
    assert response.status_code == 200, response.text
    return response.json()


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
    response = client.post(
        "/homework",
        json={"telegram_user_id": 1002, "raw_text": "математика стр 1"},
    )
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
            "full_name": "Иван",
            "is_owner": True,
            "can_post": True,
        },
        {
            "telegram_user_id": 1002,
            "full_name": "Пётр",
            "is_owner": False,
            "can_post": False,
        },
        {
            "telegram_user_id": 1003,
            "full_name": "Аня",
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


def test_member_cannot_list_group_members(client) -> None:
    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    response = client.get("/groups/members", params={"telegram_user_id": 1002})

    assert response.status_code == 403


def test_members_list_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 5002})

    response = client.get("/groups/members", params={"telegram_user_id": 5002})

    assert response.status_code == 404


def test_members_list_unknown_user_returns_404(client) -> None:
    response = client.get("/groups/members", params={"telegram_user_id": 999999})

    assert response.status_code == 404


def test_owner_can_grant_permission_and_member_can_then_post(
    client, monkeypatch
) -> None:
    """Ключевой сценарий: owner выдаёт право → участник может публиковать."""
    from backend.app.llm.schemas import ParsedHomework

    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")

    monkeypatch.setattr(
        homework_router,
        "parse_homework_text",
        lambda *args, **kwargs: ParsedHomework(
            subject="Математика",
            description="№1",
            deadline=None,
            needs_clarification=False,
            clarification_question=None,
        ),
    )
    monkeypatch.setattr(homework_router, "check_duplicate", lambda *a, **k: None)

    denied = client.post(
        "/homework", json={"telegram_user_id": 1002, "raw_text": "математика стр 1"}
    )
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

    allowed = client.post(
        "/homework", json={"telegram_user_id": 1002, "raw_text": "математика стр 1"}
    )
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


def test_set_policy_everyone_grants_post_to_all_members(client, monkeypatch) -> None:
    from backend.app.llm.schemas import ParsedHomework

    group = _create_group(client, 1001)
    _join(client, group["invite_code"], 1002, "Пётр")
    _join(client, group["invite_code"], 1003, "Аня")

    monkeypatch.setattr(
        homework_router,
        "parse_homework_text",
        lambda *args, **kwargs: ParsedHomework(
            subject="Физика",
            description="§1",
            deadline=None,
            needs_clarification=False,
            clarification_question=None,
        ),
    )
    monkeypatch.setattr(homework_router, "check_duplicate", lambda *a, **k: None)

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
        posted = client.post(
            "/homework",
            json={"telegram_user_id": member_tg_id, "raw_text": "физика параграф 1"},
        )
        assert posted.status_code == 200, posted.text


def test_set_policy_invalid_value_returns_400(client) -> None:
    _create_group(client, 1001)

    response = client.post(
        "/groups/policy",
        json={"requester_telegram_user_id": 1001, "policy": "nonsense"},
    )
    assert response.status_code == 400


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
