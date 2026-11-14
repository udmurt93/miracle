from fastapi.testclient import TestClient


def _create_group(
    client: TestClient, telegram_user_id: int, full_name: str | None = None
) -> dict:
    response = client.post(
        "/groups",
        json={"telegram_user_id": telegram_user_id, "full_name": full_name},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _join(
    client: TestClient, invite_code: str, telegram_user_id: int, full_name: str | None = None
):
    return client.post(
        "/groups/join",
        json={
            "telegram_user_id": telegram_user_id,
            "full_name": full_name,
            "invite_code": invite_code,
        },
    )


def _add_entry(
    client: TestClient, telegram_user_id: int, weekday: int, subject: str
):
    return client.post(
        "/schedule",
        json={
            "telegram_user_id": telegram_user_id,
            "weekday": weekday,
            "subject": subject,
        },
    )


def _delete_entry(client: TestClient, telegram_user_id: int, entry_id: int):
    return client.post(
        "/schedule/delete",
        json={"telegram_user_id": telegram_user_id, "entry_id": entry_id},
    )


def _list_entries(client: TestClient, telegram_user_id: int):
    return client.get("/schedule", params={"telegram_user_id": telegram_user_id})


def test_owner_adds_schedule_entries_and_lists_them_by_weekday(client) -> None:
    group = _create_group(client, 1001, "Иван")

    added = _add_entry(client, 1001, weekday=2, subject="Физика")
    assert added.status_code == 200, added.text
    assert added.json()["weekday"] == 2
    assert added.json()["subject"] == "Физика"
    assert added.json()["id"] > 0

    assert _add_entry(client, 1001, weekday=0, subject="Математика").status_code == 200

    listed = _list_entries(client, 1001)
    assert listed.status_code == 200, listed.text
    assert [entry["weekday"] for entry in listed.json()] == [0, 2]
    assert [entry["subject"] for entry in listed.json()] == ["Математика", "Физика"]
    # В ответе нет лишних полей: subject_id наружу не отдаётся.
    assert set(listed.json()[0]) == {"id", "weekday", "subject"}

    # Владелец состоит в созданной группе — расписание привязано именно к ней.
    me = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert me.json()["id"] == group["id"]


def test_repeated_weekday_and_subject_is_idempotent(client) -> None:
    _create_group(client, 1001)

    first = _add_entry(client, 1001, weekday=1, subject="Математика")
    second = _add_entry(client, 1001, weekday=1, subject="Математика")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    # Тот же слот, а не второй: (group_id, weekday, subject_id) уникальны.
    assert first.json()["id"] == second.json()["id"]
    assert len(_list_entries(client, 1001).json()) == 1


def test_subject_name_is_matched_case_insensitively(client) -> None:
    _create_group(client, 1001)

    created = _add_entry(client, 1001, weekday=0, subject="Математика")
    assert created.status_code == 200, created.text

    # Нормализация 9.1: регистр и лишние пробелы не важны, написание остаётся
    # прежним, дубль слота не создаётся.
    spaces = _add_entry(client, 1001, weekday=0, subject="  математика  ")
    assert spaces.status_code == 200, spaces.text
    assert spaces.json()["subject"] == "Математика"
    assert spaces.json()["id"] == created.json()["id"]

    upper = _add_entry(client, 1001, weekday=1, subject="МАТЕМАТИКА")
    assert upper.status_code == 200, upper.text
    assert upper.json()["subject"] == "Математика"

    listed = _list_entries(client, 1001).json()
    assert [entry["subject"] for entry in listed] == ["Математика", "Математика"]
    assert [entry["weekday"] for entry in listed] == [0, 1]


def test_blank_subject_name_returns_400_and_creates_nothing(client) -> None:
    _create_group(client, 1001)

    response = _add_entry(client, 1001, weekday=0, subject="   ")

    assert response.status_code == 400, response.text
    assert _list_entries(client, 1001).json() == []


def test_weekday_out_of_range_returns_422(client) -> None:
    _create_group(client, 1001)

    assert _add_entry(client, 1001, weekday=-1, subject="Математика").status_code == 422
    assert _add_entry(client, 1001, weekday=7, subject="Математика").status_code == 422
    assert _list_entries(client, 1001).json() == []


def test_member_reads_schedule_but_cannot_change_it(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], 2001, "Пётр").status_code == 200
    entry_id = _add_entry(client, 1001, weekday=0, subject="Математика").json()["id"]

    # Читать расписание может любой участник, а не только владелец.
    listed = _list_entries(client, 2001)
    assert listed.status_code == 200, listed.text
    assert [entry["id"] for entry in listed.json()] == [entry_id]

    added = _add_entry(client, 2001, weekday=1, subject="Физика")
    assert added.status_code == 403, added.text

    deleted = _delete_entry(client, 2001, entry_id)
    assert deleted.status_code == 403, deleted.text

    # Слот на месте: запрет не должен ничего менять.
    assert [entry["id"] for entry in _list_entries(client, 1001).json()] == [entry_id]


def test_owner_deletes_entry_then_second_delete_returns_404(client) -> None:
    _create_group(client, 1001)
    entry_id = _add_entry(client, 1001, weekday=3, subject="Химия").json()["id"]

    deleted = _delete_entry(client, 1001, entry_id)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}
    assert _list_entries(client, 1001).json() == []

    again = _delete_entry(client, 1001, entry_id)
    assert again.status_code == 404, again.text


def test_owner_cannot_delete_entry_of_another_group(client) -> None:
    _create_group(client, 1001)
    _create_group(client, 3001)
    foreign_entry_id = _add_entry(
        client, 3001, weekday=0, subject="Математика"
    ).json()["id"]

    response = _delete_entry(client, 1001, foreign_entry_id)

    assert response.status_code == 404, response.text
    # Слот чужой группы остался на месте.
    assert [entry["id"] for entry in _list_entries(client, 3001).json()] == [
        foreign_entry_id
    ]


def test_user_without_group_gets_404_on_all_schedule_endpoints(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 4001})

    assert _list_entries(client, 4001).status_code == 404
    assert _add_entry(client, 4001, weekday=0, subject="Математика").status_code == 404
    assert _delete_entry(client, 4001, entry_id=1).status_code == 404


def test_unknown_user_gets_404_on_all_schedule_endpoints(client) -> None:
    assert _list_entries(client, 999_999).status_code == 404
    assert (
        _add_entry(client, 999_999, weekday=0, subject="Математика").status_code == 404
    )
    assert _delete_entry(client, 999_999, entry_id=1).status_code == 404
