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
    client: TestClient,
    telegram_user_id: int,
    weekday: int,
    subject: str,
    week_type: str | None = None,
):
    body = {
        "telegram_user_id": telegram_user_id,
        "weekday": weekday,
        "subject": subject,
    }
    # None — поля в запросе нет: проверяем обратную совместимость (default "every").
    if week_type is not None:
        body["week_type"] = week_type
    return client.post("/schedule", json=body)


def _set_mode(
    client: TestClient,
    telegram_user_id: int,
    schedule_mode: str,
    current_week_parity: str | None = None,
):
    body = {
        "telegram_user_id": telegram_user_id,
        "schedule_mode": schedule_mode,
    }
    if current_week_parity is not None:
        body["current_week_parity"] = current_week_parity
    return client.post("/schedule/mode", json=body)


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
    # Поле не передавали — слот всё равно «каждую неделю».
    assert added.json()["week_type"] == "every"

    assert _add_entry(client, 1001, weekday=0, subject="Математика").status_code == 200

    listed = _list_entries(client, 1001)
    assert listed.status_code == 200, listed.text
    assert [entry["weekday"] for entry in listed.json()] == [0, 2]
    assert [entry["subject"] for entry in listed.json()] == ["Математика", "Физика"]
    # В ответе есть все поля слота, но нет subject_id/group_id.
    assert set(listed.json()[0]) == {
        "id",
        "weekday",
        "subject",
        "week_type",
        "lesson_number",
        "lesson_time",
        "room",
        "teacher",
    }

    # Владелец состоит в созданной группе — расписание привязано именно к ней.
    me = client.get("/groups/me", params={"telegram_user_id": 1001})
    assert me.json()["id"] == group["id"]


def test_repeated_weekday_and_subject_creates_second_slot(client) -> None:
    """Шаг 22.1: повтор пары — это ВТОРАЯ пара, а не тот же слот.

    В вузе один предмет в день бывает дважды (лекция и практика), поэтому
    идемпотентность по (weekday, subject, week_type) снята и на уровне API.
    """
    _create_group(client, 1001)

    first = _add_entry(client, 1001, weekday=1, subject="Математика")
    second = _add_entry(client, 1001, weekday=1, subject="Математика")

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["id"] != second.json()["id"]
    assert len(_list_entries(client, 1001).json()) == 2


def test_subject_name_is_matched_case_insensitively(client) -> None:
    _create_group(client, 1001)

    created = _add_entry(client, 1001, weekday=0, subject="Математика")
    assert created.status_code == 200, created.text

    # Нормализация 9.1: регистр и лишние пробелы не важны, написание остаётся
    # прежним, новый предмет не создаётся.
    spaces = _add_entry(client, 1001, weekday=0, subject="  математика  ")
    assert spaces.status_code == 200, spaces.text
    assert spaces.json()["subject"] == "Математика"

    upper = _add_entry(client, 1001, weekday=1, subject="МАТЕМАТИКА")
    assert upper.status_code == 200, upper.text
    assert upper.json()["subject"] == "Математика"

    listed = _list_entries(client, 1001).json()
    assert [entry["subject"] for entry in listed] == [
        "Математика",
        "Математика",
        "Математика",
    ]
    assert [entry["weekday"] for entry in listed] == [0, 0, 1]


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


def test_get_schedule_is_scoped_to_requesting_users_group(client) -> None:
    """GET /schedule не перетекает между группами."""
    _create_group(client, 1001)
    _create_group(client, 3001)
    own_id = _add_entry(client, 1001, weekday=0, subject="Математика").json()["id"]
    _add_entry(client, 3001, weekday=1, subject="Физика")

    own = _list_entries(client, 1001)
    foreign = _list_entries(client, 3001)

    assert own.status_code == 200, own.text
    assert [entry["id"] for entry in own.json()] == [own_id]
    assert [entry["subject"] for entry in own.json()] == ["Математика"]
    assert [entry["subject"] for entry in foreign.json()] == ["Физика"]


def test_user_without_group_gets_404_on_all_schedule_endpoints(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 4001})

    assert _list_entries(client, 4001).status_code == 404
    assert _add_entry(client, 4001, weekday=0, subject="Математика").status_code == 404
    assert _delete_entry(client, 4001, entry_id=1).status_code == 404
    assert _set_mode(client, 4001, "biweekly", "odd").status_code == 404


def test_unknown_user_gets_404_on_all_schedule_endpoints(client) -> None:
    assert _list_entries(client, 999_999).status_code == 404
    assert (
        _add_entry(client, 999_999, weekday=0, subject="Математика").status_code == 404
    )
    assert _delete_entry(client, 999_999, entry_id=1).status_code == 404
    assert _set_mode(client, 999_999, "biweekly", "odd").status_code == 404


# --- режимы расписания и типы недель (Шаг 13.2) ---


def _me(client: TestClient, telegram_user_id: int):
    return client.get("/groups/me", params={"telegram_user_id": telegram_user_id})


def test_owner_switches_to_biweekly_with_current_parity(client) -> None:
    _create_group(client, 1001)

    # Новая группа еженедельная: чётности в модели нет.
    me = _me(client, 1001)
    assert me.status_code == 200, me.text
    assert me.json()["schedule_mode"] == "weekly"
    assert me.json()["current_week_parity"] is None

    odd = _set_mode(client, 1001, "biweekly", "odd")
    assert odd.status_code == 200, odd.text
    assert odd.json() == {"schedule_mode": "biweekly", "current_week_parity": "odd"}
    # Статус группы отдаёт то же самое: боту не нужен отдельный запрос.
    assert _me(client, 1001).json()["schedule_mode"] == "biweekly"
    assert _me(client, 1001).json()["current_week_parity"] == "odd"

    even = _set_mode(client, 1001, "biweekly", "even")
    assert even.status_code == 200, even.text
    # Сегодняшнюю неделю объявили чётной — её чётность и возвращается.
    assert even.json()["current_week_parity"] == "even"
    assert _me(client, 1001).json()["current_week_parity"] == "even"


def test_biweekly_requires_parity_only_until_anchor_is_saved(client) -> None:
    _create_group(client, 1001)

    first = _set_mode(client, 1001, "biweekly")
    assert first.status_code == 400, first.text
    # Отказ ничего не переключил и не оставил группу в «полурежиме».
    assert _me(client, 1001).json()["schedule_mode"] == "weekly"
    assert _me(client, 1001).json()["current_week_parity"] is None

    assert _set_mode(client, 1001, "biweekly", "odd").status_code == 200

    # Якорь уже сохранён: повторное включение чётности не требует.
    again = _set_mode(client, 1001, "biweekly")
    assert again.status_code == 200, again.text
    assert again.json() == {"schedule_mode": "biweekly", "current_week_parity": "odd"}


def test_switching_back_to_weekly_keeps_slots_and_drops_parity(client) -> None:
    _create_group(client, 1001)
    assert _set_mode(client, 1001, "biweekly", "odd").status_code == 200
    every_id = _add_entry(client, 1001, weekday=0, subject="Математика").json()["id"]
    odd_id = _add_entry(
        client, 1001, weekday=0, subject="Математика", week_type="odd"
    ).json()["id"]

    back = _set_mode(client, 1001, "weekly")
    assert back.status_code == 200, back.text
    assert back.json() == {"schedule_mode": "weekly", "current_week_parity": None}
    assert _me(client, 1001).json()["schedule_mode"] == "weekly"
    assert _me(client, 1001).json()["current_week_parity"] is None

    # Режим не стирает расписание: оба слота на месте со своими типами недель.
    listed = _list_entries(client, 1001).json()
    assert {entry["id"] for entry in listed} == {every_id, odd_id}
    assert {entry["week_type"] for entry in listed} == {"every", "odd"}


def test_mode_change_is_owner_only(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], 2001, "Пётр").status_code == 200

    forbidden = _set_mode(client, 2001, "biweekly", "odd")

    assert forbidden.status_code == 403, forbidden.text
    # Режим группы не изменился.
    assert _me(client, 1001).json()["schedule_mode"] == "weekly"


def test_mode_change_rejects_unknown_mode_and_parity(client) -> None:
    _create_group(client, 1001)

    assert _set_mode(client, 1001, "monthly").status_code == 422
    assert _set_mode(client, 1001, "biweekly", "sometimes").status_code == 422
    # Схема отклонила запрос до эндпоинта: режим прежний.
    assert _me(client, 1001).json()["schedule_mode"] == "weekly"


def test_biweekly_allows_odd_and_even_slots_for_same_day_and_subject(client) -> None:
    _create_group(client, 1001)
    assert _set_mode(client, 1001, "biweekly", "odd").status_code == 200

    odd = _add_entry(client, 1001, weekday=0, subject="Физкультура", week_type="odd")
    even = _add_entry(client, 1001, weekday=0, subject="Физкультура", week_type="even")
    assert odd.status_code == 200, odd.text
    assert even.status_code == 200, even.text
    # Чётные и нечётные занятия — разные записи, а не дубль.
    assert odd.json()["id"] != even.json()["id"]
    assert odd.json()["week_type"] == "odd"
    assert even.json()["week_type"] == "even"

    # Идемпотентность больше не гарантируется: повтор пары того же типа
    # недели создаёт второй слот (Шаг 22.1).
    repeated = _add_entry(
        client, 1001, weekday=0, subject="Физкультура", week_type="odd"
    )
    assert repeated.json()["id"] != odd.json()["id"]

    listed = _list_entries(client, 1001).json()
    assert [(entry["weekday"], entry["week_type"]) for entry in listed] == [
        (0, "odd"),
        (0, "even"),
        (0, "odd"),
    ]


def test_weekly_schedule_rejects_odd_and_even_slots(client) -> None:
    _create_group(client, 1001)

    for week_type in ("odd", "even"):
        response = _add_entry(
            client, 1001, weekday=0, subject="Физкультура", week_type=week_type
        )
        # В еженедельном режиме такой слот молча не учитывался бы автодедлайном.
        assert response.status_code == 400, response.text

    assert _list_entries(client, 1001).json() == []
    # «Каждую неделю» по-прежнему можно.
    assert (
        _add_entry(client, 1001, weekday=0, subject="Физкультура").status_code == 200
    )
    assert len(_list_entries(client, 1001).json()) == 1


def test_unknown_week_type_returns_422(client) -> None:
    _create_group(client, 1001)

    response = _add_entry(
        client, 1001, weekday=0, subject="Физкультура", week_type="sometimes"
    )

    assert response.status_code == 422, response.text
    assert _list_entries(client, 1001).json() == []


# --- личные расписания, копия/сброс и импорт (Шаг 14.2б) ---

import base64
import io

from sqlalchemy import func, select

from backend.app.llm.parser import LLMParsingError, LLMUnavailableError
from backend.app.llm.schemas import ParsedSchedule, ParsedScheduleSlot
from backend.app.models import ScheduleEntry, Subject
from backend.app.routers import schedule as schedule_router

MEMBER_TG_ID = 2001


def _png_bytes(size: tuple[int, int] = (40, 30)) -> bytes:
    """Настоящий PNG через Pillow: роутер готовит фото перед отправкой в LLM."""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, (255, 255, 255)).save(buffer, format="PNG")
    return buffer.getvalue()


def _scoped_entry(
    client: TestClient,
    telegram_user_id: int,
    weekday: int,
    subject: str,
    scope: str = "personal",
    week_type: str | None = None,
):
    body = {
        "telegram_user_id": telegram_user_id,
        "weekday": weekday,
        "subject": subject,
        "scope": scope,
    }
    if week_type is not None:
        body["week_type"] = week_type
    return client.post("/schedule", json=body)


def _scoped_list(client: TestClient, telegram_user_id: int, scope: str | None = None):
    params = {"telegram_user_id": telegram_user_id}
    if scope is not None:
        params["scope"] = scope
    return client.get("/schedule", params=params)


def _bulk(
    client: TestClient,
    telegram_user_id: int,
    slots: list[dict],
    scope: str = "group",
    replace: bool = False,
):
    return client.post(
        "/schedule/bulk",
        json={
            "telegram_user_id": telegram_user_id,
            "scope": scope,
            "replace": replace,
            "slots": slots,
        },
    )


def _draft(
    client: TestClient,
    telegram_user_id: int,
    *,
    scope: str = "group",
    **source,
):
    return client.post(
        "/schedule/draft",
        json={"telegram_user_id": telegram_user_id, "scope": scope, **source},
    )


def _schedule_counts(session_factory) -> tuple[int, int]:
    with session_factory() as session:
        entries = session.scalar(select(func.count()).select_from(ScheduleEntry))
        subjects = session.scalar(select(func.count()).select_from(Subject))
    return entries, subjects


def _parsed(*slots: tuple[int, str, str]) -> ParsedSchedule:
    return ParsedSchedule(
        slots=[
            ParsedScheduleSlot(weekday=weekday, subject=subject, week_type=week_type)
            for weekday, subject, week_type in slots
        ]
    )


def _patch_llm(monkeypatch, handler) -> None:
    """Подменить LLM-вызов черновика.

    С Шага 22.1 роутер собирает все источники и зовёт ОДНУ функцию
    `parse_schedule_sources` (текст, таблицы и фото в одном запросе),
    поэтому подменяется именно она.
    """
    monkeypatch.setattr(schedule_router, "parse_schedule_sources", handler)


def _make_xlsx(
    rows: list[list], merges: list[str] | None = None
) -> bytes:
    """Настоящий XLSX через openpyxl: с объединёнными ячейками и пустыми строками."""
    import openpyxl

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Расписание"
    for row in rows:
        worksheet.append(row)
    for cell_range in merges or []:
        worksheet.merge_cells(cell_range)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_member_gets_403_on_group_scope_but_edits_personal(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    group_entry_id = _add_entry(client, 1001, weekday=0, subject="Математика").json()["id"]

    # Общая область — только владелец.
    forbidden = _scoped_entry(client, MEMBER_TG_ID, 0, "Физика", scope="group")
    assert forbidden.status_code == 403, forbidden.text
    assert (
        client.post(
            "/schedule/delete",
            json={
                "telegram_user_id": MEMBER_TG_ID,
                "entry_id": group_entry_id,
                "scope": "group",
            },
        ).status_code
        == 403
    )
    assert (
        _bulk(
            client,
            MEMBER_TG_ID,
            [{"weekday": 0, "subject": "Физика"}],
            scope="group",
        ).status_code
        == 403
    )

    # Личная область — любой участник.
    personal = _scoped_entry(client, MEMBER_TG_ID, 1, "Физика", scope="personal")
    assert personal.status_code == 200, personal.text
    personal_id = personal.json()["id"]
    assert (
        client.post(
            "/schedule/delete",
            json={
                "telegram_user_id": MEMBER_TG_ID,
                "entry_id": personal_id,
                "scope": "personal",
            },
        ).status_code
        == 200
    )
    assert (
        _bulk(
            client,
            MEMBER_TG_ID,
            [{"weekday": 2, "subject": "Химия"}],
            scope="personal",
        ).status_code
        == 200
    )

    # Общий слот на месте: участник его не тронул.
    assert [entry["id"] for entry in _scoped_list(client, 1001, "group").json()] == [
        group_entry_id
    ]


def test_member_cannot_delete_foreign_personal_or_group_slot(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    owner_personal = _scoped_entry(client, 1001, 0, "Математика", scope="personal")
    assert owner_personal.status_code == 200, owner_personal.text

    response = client.post(
        "/schedule/delete",
        json={
            "telegram_user_id": MEMBER_TG_ID,
            "entry_id": owner_personal.json()["id"],
            "scope": "personal",
        },
    )

    assert response.status_code == 404, response.text
    assert len(_scoped_list(client, 1001, "personal").json()) == 1


def test_get_schedule_effective_group_and_personal_scopes(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    _add_entry(client, 1001, weekday=0, subject="Математика")

    # Пока личного нет, effective = общее.
    effective = _scoped_list(client, MEMBER_TG_ID, "effective")
    assert effective.status_code == 200, effective.text
    assert [entry["subject"] for entry in effective.json()] == ["Математика"]
    # Явный personal пуст.
    assert _scoped_list(client, MEMBER_TG_ID, "personal").json() == []

    assert _scoped_entry(client, MEMBER_TG_ID, 3, "Физика").status_code == 200

    # Личное перекрывает общее целиком, а не подмешивается.
    effective = _scoped_list(client, MEMBER_TG_ID).json()
    assert [entry["subject"] for entry in effective] == ["Физика"]
    assert [entry["subject"] for entry in _scoped_list(client, MEMBER_TG_ID, "group").json()] == [
        "Математика"
    ]
    assert [entry["subject"] for entry in _scoped_list(client, MEMBER_TG_ID, "personal").json()] == [
        "Физика"
    ]

    assert client.post("/schedule/personal/clear", json={"telegram_user_id": MEMBER_TG_ID}).status_code == 200

    # После сброса участник снова живёт по общему расписанию.
    assert [entry["subject"] for entry in _scoped_list(client, MEMBER_TG_ID, "effective").json()] == [
        "Математика"
    ]


def test_invalid_scope_returns_422(client) -> None:
    _create_group(client, 1001)

    assert _scoped_list(client, 1001, "everything").status_code == 422
    assert _scoped_entry(client, 1001, 0, "Математика", scope="all").status_code == 422


def test_personal_copy_requires_group_schedule_and_does_not_touch_it(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200

    empty = client.post("/schedule/personal/copy", json={"telegram_user_id": MEMBER_TG_ID})
    assert empty.status_code == 400, empty.text
    assert _scoped_list(client, MEMBER_TG_ID, "personal").json() == []

    entry_id = _add_entry(client, 1001, weekday=1, subject="Математика").json()["id"]

    copied = client.post("/schedule/personal/copy", json={"telegram_user_id": MEMBER_TG_ID})
    assert copied.status_code == 200, copied.text
    assert [(entry["weekday"], entry["subject"]) for entry in copied.json()] == [
        (1, "Математика")
    ]
    # Копия, а не перенос: общий слот на месте, личный — своя строка.
    assert [entry["id"] for entry in _scoped_list(client, 1001, "group").json()] == [entry_id]
    personal = _scoped_list(client, MEMBER_TG_ID, "personal").json()
    assert len(personal) == 1
    assert personal[0]["id"] != entry_id

    # Повторная копия не плодит дубли.
    again = client.post("/schedule/personal/copy", json={"telegram_user_id": MEMBER_TG_ID})
    assert again.status_code == 200, again.text
    assert len(_scoped_list(client, MEMBER_TG_ID, "personal").json()) == 1


def test_personal_clear_reports_count_and_keeps_group_schedule(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    _add_entry(client, 1001, weekday=0, subject="Математика")
    _scoped_entry(client, MEMBER_TG_ID, 1, "Физика")
    _scoped_entry(client, MEMBER_TG_ID, 2, "Химия")

    cleared = client.post("/schedule/personal/clear", json={"telegram_user_id": MEMBER_TG_ID})

    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"deleted_count": 2}
    assert _scoped_list(client, MEMBER_TG_ID, "personal").json() == []
    assert [entry["subject"] for entry in _scoped_list(client, 1001, "group").json()] == [
        "Математика"
    ]
    # Повторный сброс — ноль, а не ошибка.
    assert client.post(
        "/schedule/personal/clear", json={"telegram_user_id": MEMBER_TG_ID}
    ).json() == {"deleted_count": 0}


def test_draft_from_text_marks_new_subjects_and_writes_nothing(
    client, monkeypatch, session_factory
) -> None:
    _create_group(client, 1001)
    _add_entry(client, 1001, weekday=0, subject="Математика")
    before = _schedule_counts(session_factory)

    def fake(
        *,
        raw_text=None,
        extracted_tables=None,
        images=None,
        known_subjects=None,
        schedule_mode="weekly",
        client=None,
        fixed_weekday=None,
    ):
        assert raw_text == "пн математика, ср информатика"
        assert extracted_tables is None
        assert images is None
        assert known_subjects == ["Математика"]
        assert schedule_mode == "weekly"
        return _parsed((0, "Математика", "every"), (2, "Информатика", "every"))

    _patch_llm(monkeypatch, fake)

    response = _draft(client, 1001, raw_text="пн математика, ср информатика")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schedule_mode"] == "weekly"
    assert body["new_subjects"] == ["Информатика"]
    assert [(slot["weekday"], slot["subject"], slot["is_new_subject"]) for slot in body["slots"]] == [
        (0, "Математика", False),
        (2, "Информатика", True),
    ]
    # Черновик read-only: ни слотов, ни новых предметов.
    assert _schedule_counts(session_factory) == before == (1, 1)


def test_draft_fixed_weekday_is_passed_to_parser(client, monkeypatch) -> None:
    """Шаг 19: день из быстрого заполнения уходит в парсер и остаётся в слотах."""
    _create_group(client, 1001)
    seen: list[int | None] = []

    def fake(
        *,
        raw_text=None,
        extracted_tables=None,
        images=None,
        known_subjects=None,
        schedule_mode="weekly",
        client=None,
        fixed_weekday=None,
    ):
        seen.append(fixed_weekday)
        assert raw_text == "Математика, физика"
        return _parsed((2, "Математика", "every"), (2, "Физика", "every"))

    _patch_llm(monkeypatch, fake)

    response = _draft(
        client, 1001, raw_text="Математика, физика", fixed_weekday=2
    )

    assert response.status_code == 200, response.text
    assert seen == [2]
    assert [(slot["weekday"], slot["subject"]) for slot in response.json()["slots"]] == [
        (2, "Математика"),
        (2, "Физика"),
    ]


def test_draft_from_csv_and_xlsx_extracts_table_text_then_parses(
    client, monkeypatch
) -> None:
    _create_group(client, 1001)
    seen: list[list[tuple[str, str]]] = []

    def fake(
        *,
        raw_text=None,
        extracted_tables=None,
        images=None,
        known_subjects=None,
        schedule_mode="weekly",
        client=None,
        fixed_weekday=None,
    ):
        seen.append(extracted_tables or [])
        return _parsed((0, "Математика", "every"))

    _patch_llm(monkeypatch, fake)

    csv_bytes = "День,Предмет\nПонедельник,Математика\n".encode("utf-8-sig")
    csv_response = _draft(
        client,
        1001,
        file_base64=base64.b64encode(csv_bytes).decode(),
        filename="schedule.csv",
        mime_type="text/csv",
    )
    assert csv_response.status_code == 200, csv_response.text
    # Legacy-одиночный файл приходит как таблица из одного элемента.
    assert seen[-1][0][0] == "schedule.csv"
    assert "Понедельник | Математика" in seen[-1][0][1]

    xlsx_response = _draft(
        client,
        1001,
        file_base64=base64.b64encode(
            _make_xlsx([["Понедельник", "Математика"]])
        ).decode(),
        filename="schedule.xlsx",
    )
    assert xlsx_response.status_code == 200, xlsx_response.text
    assert "Понедельник | Математика" in seen[-1][0][1]
    assert xlsx_response.json()["slots"][0]["subject"] == "Математика"


def test_draft_from_image_passes_bytes_and_detects_mime_by_extension(
    client, monkeypatch
) -> None:
    _create_group(client, 1001)
    calls: list[dict] = []

    def fake(
        *,
        raw_text=None,
        extracted_tables=None,
        images=None,
        known_subjects=None,
        schedule_mode="weekly",
        client=None,
        fixed_weekday=None,
    ):
        calls.append({"raw_text": raw_text, "images": list(images or [])})
        return _parsed((4, "Физика", "every"))

    _patch_llm(monkeypatch, fake)
    image = _png_bytes()

    response = _draft(
        client,
        1001,
        file_base64=base64.b64encode(image).decode(),
        filename="photo.PNG",
    )

    assert response.status_code == 200, response.text
    assert calls[0]["raw_text"] is None
    # Роутер отдаёт в LLM уже подготовленное фото: PNG пережат в JPEG.
    prepared, prepared_mime = calls[0]["images"][0]
    assert prepared_mime == "image/jpeg"
    assert prepared.startswith(b"\xff\xd8")
    assert response.json()["slots"][0]["subject"] == "Физика"


def test_draft_requires_at_least_one_source(client, monkeypatch) -> None:
    """Ни текста, ни файлов — 400; текст ВМЕСТЕ с файлом допустим (Шаг 22.1)."""
    _create_group(client, 1001)

    assert _draft(client, 1001).status_code == 400

    seen: list[dict] = []

    def fake(*, raw_text=None, extracted_tables=None, images=None, **kwargs):
        seen.append({"raw_text": raw_text, "tables": list(extracted_tables or [])})
        return _parsed((0, "Математика", "every"))

    _patch_llm(monkeypatch, fake)
    both = _draft(
        client,
        1001,
        raw_text="понедельник математика",
        file_base64=base64.b64encode("a,b\n1,2\n".encode("utf-8")).decode(),
        filename="a.csv",
        mime_type="text/csv",
    )

    assert both.status_code == 200, both.text
    assert seen[0]["raw_text"] == "понедельник математика"
    assert len(seen[0]["tables"]) == 1


def test_draft_rejects_broken_base64_oversized_and_unsupported_files(client) -> None:
    _create_group(client, 1001)

    broken = _draft(client, 1001, file_base64="not base64!!", filename="a.csv")
    assert broken.status_code == 400, broken.text

    oversized = _draft(
        client,
        1001,
        file_base64=base64.b64encode(
            b"a" * (schedule_router.MAX_SCHEDULE_FILE_BYTES + 1)
        ).decode(),
        filename="a.csv",
    )
    assert oversized.status_code == 413, oversized.text

    unsupported = _draft(
        client,
        1001,
        file_base64=base64.b64encode(b"hello").decode(),
        filename="schedule.txt",
        mime_type="text/plain",
    )
    assert unsupported.status_code == 400, unsupported.text

    broken_xlsx = _draft(
        client,
        1001,
        file_base64=base64.b64encode(b"not a zip").decode(),
        filename="schedule.xlsx",
    )
    assert broken_xlsx.status_code == 400, broken_xlsx.text


def test_draft_accepts_cp1251_csv_with_semicolons_and_uneven_rows(
    client, monkeypatch
) -> None:
    """РЕГРЕССИЯ из `текст ошибок.txt`: реальный русский Excel-CSV давал 500.

    cp1251, разделитель ';', неравномерные строки и одна колонка без заголовка:
    `csv.Sniffer` и `csv.Error` больше не должны превращаться в HTTP 500.
    """
    _create_group(client, 1001)
    seen: list[str] = []

    def fake(*, extracted_tables=None, **kwargs):
        seen.append(extracted_tables[0][1])
        return _parsed((0, "Математика", "every"))

    _patch_llm(monkeypatch, fake)

    csv_text = (
        "День;Время;Предмет;Аудитория\n"
        "Понедельник;09:00;Математика\n"
        ";10:40;Физика;201\n"
        "Вторник;12:20;История;ауд. 5\n202"
    )
    response = _draft(
        client,
        1001,
        file_base64=base64.b64encode(csv_text.encode("cp1251")).decode(),
        filename="расписание.csv",
        # Telegram присылает CSV и так тоже.
        mime_type="application/vnd.ms-excel",
    )

    assert response.status_code == 200, response.text
    assert "Понедельник | 09:00 | Математика" in seen[-1]


def test_draft_detects_csv_by_mime_when_filename_has_no_extension(
    client, monkeypatch
) -> None:
    _create_group(client, 1001)
    seen: list[str] = []

    def fake(*, extracted_tables=None, **kwargs):
        seen.append(extracted_tables[0][1])
        return _parsed((1, "Физика", "every"))

    _patch_llm(monkeypatch, fake)

    response = _draft(
        client,
        1001,
        file_base64=base64.b64encode("a;b\n1;2\n".encode("utf-8")).decode(),
        filename="schedule",
        mime_type="text/csv",
    )

    assert response.status_code == 200, response.text
    assert "a | b" in seen[-1]


def test_draft_from_xlsx_with_merged_cells(client, monkeypatch) -> None:
    """День недели, объединённый по вертикали, доходит до LLM в каждой строке."""
    _create_group(client, 1001)
    seen: list[str] = []

    def fake(*, extracted_tables=None, **kwargs):
        seen.append(extracted_tables[0][1])
        return _parsed((0, "Математика", "every"))

    _patch_llm(monkeypatch, fake)

    data = _make_xlsx(
        [
            ["Понедельник", "09:00", "Математика"],
            [None, "10:40", "Физика"],
            ["Вторник", "09:00", "История"],
        ],
        merges=["A1:A2"],
    )
    response = _draft(
        client,
        1001,
        file_base64=base64.b64encode(data).decode(),
        filename="schedule.xlsx",
        mime_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )

    assert response.status_code == 200, response.text
    lines = seen[-1].splitlines()
    assert lines[0] == "Понедельник | 09:00 | Математика"
    assert lines[1] == "Понедельник | 10:40 | Физика"
    assert lines[2] == "Вторник | 09:00 | История"


def test_draft_rejects_xls_and_broken_photo_with_400(client) -> None:
    """Старый .xls и битое фото — ошибки ввода (400), а не 500."""
    _create_group(client, 1001)

    xls = _draft(
        client,
        1001,
        file_base64=base64.b64encode(b"a,b\n1,2").decode(),
        filename="schedule.xls",
        mime_type="application/vnd.ms-excel",
    )
    assert xls.status_code == 400, xls.text
    assert ".xls" in xls.json()["detail"]

    broken_photo = _draft(
        client,
        1001,
        file_base64=base64.b64encode(b"definitely not a jpeg").decode(),
        filename="photo.jpg",
        mime_type="image/jpeg",
    )
    assert broken_photo.status_code == 400, broken_photo.text

    broken_png = _draft(
        client,
        1001,
        file_base64=base64.b64encode(b"\x89PNG\r\n\x1a\n broken").decode(),
        filename="photo.png",
    )
    assert broken_png.status_code == 400, broken_png.text


def test_draft_group_scope_is_owner_only_and_llm_errors_map_to_5xx(
    client, monkeypatch
) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200

    assert _draft(client, MEMBER_TG_ID, raw_text="пн математика").status_code == 403
    # В свою личную область готовить импорт можно.
    _patch_llm(
        monkeypatch,
        lambda **kwargs: _parsed((0, "Математика", "every")),
    )
    assert (
        _draft(client, MEMBER_TG_ID, raw_text="пн математика", scope="personal").status_code
        == 200
    )

    def unavailable(*args, **kwargs):
        raise LLMUnavailableError("boom")

    _patch_llm(monkeypatch, unavailable)
    assert _draft(client, 1001, raw_text="пн математика").status_code == 503

    def broken(*args, **kwargs):
        raise LLMParsingError("raw", "bad")

    _patch_llm(monkeypatch, broken)
    assert _draft(client, 1001, raw_text="пн математика").status_code == 502


def test_draft_with_multiple_files_merges_slots_and_lesson_details(
    client, monkeypatch
) -> None:
    """Шаг 22.1: 2 файла (CSV + фото) — один запрос, один общий список слотов."""
    _create_group(client, 1001)
    seen: dict = {}

    def fake(*, raw_text=None, extracted_tables=None, images=None, **kwargs):
        seen["raw_text"] = raw_text
        seen["tables"] = list(extracted_tables or [])
        seen["images"] = list(images or [])
        return ParsedSchedule(
            slots=[
                ParsedScheduleSlot(
                    weekday=0,
                    subject="Математика",
                    week_type="every",
                    lesson_number=1,
                    lesson_time="08:00–09:30",
                    room="305",
                    teacher="Иванов И. И.",
                ),
                ParsedScheduleSlot(
                    weekday=5,
                    subject="Физика",
                    week_type="every",
                    lesson_number=2,
                    lesson_time="09:45",
                ),
            ]
        )

    _patch_llm(monkeypatch, fake)

    csv_bytes = "День,Предмет\nПонедельник,Математика\n".encode("utf-8-sig")
    response = _draft(
        client,
        1001,
        files=[
            {
                "file_base64": base64.b64encode(csv_bytes).decode(),
                "filename": "budni.csv",
                "mime_type": "text/csv",
            },
            {
                "file_base64": base64.b64encode(_png_bytes()).decode(),
                "filename": "subbota.png",
            },
        ],
    )

    assert response.status_code == 200, response.text
    # Оба файла дошли до LLM вместе: таблица текстом, фото готовым JPEG.
    assert len(seen["tables"]) == 1
    assert seen["tables"][0][0] == "budni.csv"
    assert "Понедельник | Математика" in seen["tables"][0][1]
    assert len(seen["images"]) == 1
    assert seen["images"][0][1] == "image/jpeg"

    body = response.json()
    assert [
        (
            slot["weekday"],
            slot["subject"],
            slot["lesson_number"],
            slot["lesson_time"],
            slot["room"],
            slot["teacher"],
        )
        for slot in body["slots"]
    ] == [
        (0, "Математика", 1, "08:00–09:30", "305", "Иванов И. И."),
        (5, "Физика", 2, "09:45", None, None),
    ]
    assert body["new_subjects"] == ["Математика", "Физика"]


def test_draft_rejects_too_many_files_and_oversized_file(client) -> None:
    """Лимиты мультифайлового черновика: >10 файлов — 400, >10 МБ — 413."""
    _create_group(client, 1001)

    csv_base64 = base64.b64encode("a,b\n1,2\n".encode("utf-8")).decode()
    too_many = _draft(
        client,
        1001,
        files=[
            {"file_base64": csv_base64, "filename": f"part{i}.csv"}
            for i in range(schedule_router.MAX_SCHEDULE_DRAFT_FILES + 1)
        ],
    )
    assert too_many.status_code == 400, too_many.text

    oversized = _draft(
        client,
        1001,
        files=[
            {
                "file_base64": base64.b64encode(
                    b"a" * (schedule_router.MAX_SCHEDULE_FILE_BYTES + 1)
                ).decode(),
                "filename": "big.csv",
                "mime_type": "text/csv",
            }
        ],
    )
    assert oversized.status_code == 413, oversized.text


def test_bulk_and_list_keep_duplicate_subjects_with_lesson_details(client) -> None:
    """Шаг 22.1: bulk сохраняет две пары одного предмета в день и их детали."""
    _create_group(client, 1001)

    saved = _bulk(
        client,
        1001,
        [
            {
                "weekday": 0,
                "subject": "Математика",
                "lesson_number": 2,
                "lesson_time": "09:45–11:15",
                "room": "305",
                "teacher": "Иванов И. И.",
            },
            {
                "weekday": 0,
                "subject": "Математика",
                "lesson_number": 1,
                "lesson_time": "08:00–09:30",
                "room": "101",
            },
            {"weekday": 0, "subject": "Физика"},
        ],
        replace=True,
    )

    assert saved.status_code == 200, saved.text
    expected = [
        ("Математика", 1, "08:00–09:30", "101", None),
        ("Математика", 2, "09:45–11:15", "305", "Иванов И. И."),
        ("Физика", None, None, None, None),
    ]
    assert [
        (
            slot["subject"],
            slot["lesson_number"],
            slot["lesson_time"],
            slot["room"],
            slot["teacher"],
        )
        for slot in saved.json()
    ] == expected

    listed = _scoped_list(client, 1001, "group")
    assert listed.status_code == 200, listed.text
    assert [
        (
            slot["subject"],
            slot["lesson_number"],
            slot["lesson_time"],
            slot["room"],
            slot["teacher"],
        )
        for slot in listed.json()
    ] == expected


def test_bulk_appends_or_replaces_only_its_own_scope(client) -> None:
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    _add_entry(client, 1001, weekday=0, subject="Математика")

    appended = _bulk(
        client,
        1001,
        [
            {"weekday": 1, "subject": "Физика"},
            {"weekday": 2, "subject": "Химия"},
        ],
    )
    assert appended.status_code == 200, appended.text
    assert [entry["subject"] for entry in appended.json()] == [
        "Математика",
        "Физика",
        "Химия",
    ]

    # Личный replace не стирает общее расписание.
    personal = _bulk(
        client,
        MEMBER_TG_ID,
        [{"weekday": 3, "subject": "Биология"}],
        scope="personal",
        replace=True,
    )
    assert personal.status_code == 200, personal.text
    assert [entry["subject"] for entry in _scoped_list(client, MEMBER_TG_ID, "group").json()] == [
        "Математика",
        "Физика",
        "Химия",
    ]

    # Общий replace не стирает личное.
    replaced = _bulk(
        client,
        1001,
        [{"weekday": 4, "subject": "История"}],
        replace=True,
    )
    assert replaced.status_code == 200, replaced.text
    assert [entry["subject"] for entry in replaced.json()] == ["История"]
    assert [
        entry["subject"]
        for entry in _scoped_list(client, MEMBER_TG_ID, "personal").json()
    ] == ["Биология"]


def test_bulk_validation_rejects_empty_blank_and_odd_in_weekly(client) -> None:
    _create_group(client, 1001)

    assert _bulk(client, 1001, []).status_code == 400
    assert _bulk(client, 1001, [{"weekday": 0, "subject": "   "}]).status_code == 400
    assert (
        _bulk(
            client,
            1001,
            [{"weekday": 0, "subject": "Физика", "week_type": "odd"}],
        ).status_code
        == 400
    )
    # Ни одна отклонённая пачка ничего не записала.
    assert _scoped_list(client, 1001, "group").json() == []


# --- Шаг 18: перепривязка старых ДЗ при изменении общего расписания ----

import logging
from datetime import date, timedelta


def _create_homework(
    client: TestClient,
    telegram_user_id: int,
    subject: str,
    deadline: date | None = None,
    description: str = "задание",
) -> dict:
    """Сохранить ДЗ без LLM: confirm принимает готовые поля.

    deadline=None → плавающее задание (срок считается по расписанию).
    """
    response = client.post(
        "/homework",
        json={
            "telegram_user_id": telegram_user_id,
            "raw_text": f"{subject} {description}",
            "subject": subject,
            "description": description,
            "deadline": deadline.isoformat() if deadline is not None else None,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _homework_list(client: TestClient, telegram_user_id: int) -> list[dict]:
    response = client.get(
        "/homework", params={"telegram_user_id": telegram_user_id}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_group_bulk_rebinds_old_homework_and_keeps_explicit_deadline(
    client, monkeypatch
) -> None:
    """Новый предмет в общем расписании подтягивает старые ДЗ.

    Плавающее ДЗ «матан» получает предмет пары и срок по расписанию, а ДЗ с
    явной датой меняет только предмет — дата пользователя сохраняется.
    """
    _create_group(client, 1001)
    floating = _create_homework(client, 1001, subject="Матан")
    explicit_date = date.today() + timedelta(days=10)
    explicit = _create_homework(
        client, 1001, subject="Матан", deadline=explicit_date
    )

    captured: dict = {}

    def fake_match(items, schedule_subjects):
        captured["items"] = items
        captured["schedule_subjects"] = schedule_subjects
        return {item["id"]: "Математический анализ" for item in items}

    monkeypatch.setattr(schedule_router, "match_homework_subjects", fake_match)

    tomorrow = date.today() + timedelta(days=1)
    response = _bulk(
        client,
        1001,
        [{"weekday": tomorrow.weekday(), "subject": "Математический анализ"}],
    )

    assert response.status_code == 200, response.text
    assert response.headers["X-Rebound-Homework-Count"] == "2"

    # В LLM ушёл текущий предмет задания и список предметов общего расписания.
    assert captured["schedule_subjects"] == ["Математический анализ"]
    assert {item["id"]: item["subject"] for item in captured["items"]} == {
        floating["id"]: "Матан",
        explicit["id"]: "Матан",
    }

    by_id = {item["id"]: item for item in _homework_list(client, 1001)}
    rebound_floating = by_id[floating["id"]]
    assert rebound_floating["subject"] == "Математический анализ"
    assert rebound_floating["deadline"] == tomorrow.isoformat()
    assert rebound_floating["deadline_from_schedule"] is True

    rebound_explicit = by_id[explicit["id"]]
    assert rebound_explicit["subject"] == "Математический анализ"
    assert rebound_explicit["deadline"] == explicit_date.isoformat()
    assert rebound_explicit["deadline_from_schedule"] is False


def test_group_schedule_endpoint_rebinds_old_homework(client, monkeypatch) -> None:
    """POST /schedule (один слот, scope=group) тоже перепривязывает старые ДЗ."""
    _create_group(client, 1001)
    homework = _create_homework(client, 1001, subject="Матан")
    monkeypatch.setattr(
        schedule_router,
        "match_homework_subjects",
        lambda items, subjects: {homework["id"]: "Математический анализ"},
    )

    tomorrow = date.today() + timedelta(days=1)
    response = _add_entry(client, 1001, weekday=tomorrow.weekday(), subject="Математический анализ")

    assert response.status_code == 200, response.text
    assert response.headers["X-Rebound-Homework-Count"] == "1"
    saved = _homework_list(client, 1001)[0]
    assert saved["subject"] == "Математический анализ"
    assert saved["deadline"] == tomorrow.isoformat()
    assert saved["deadline_from_schedule"] is True


def test_personal_schedule_never_rebinds_group_homework(client, monkeypatch) -> None:
    """Личное расписание не имеет права менять задания группы."""
    group = _create_group(client, 1001)
    assert _join(client, group["invite_code"], MEMBER_TG_ID, "Пётр").status_code == 200
    homework = _create_homework(client, 1001, subject="Матан")
    calls: list[tuple] = []
    monkeypatch.setattr(
        schedule_router,
        "match_homework_subjects",
        lambda *args, **kwargs: calls.append(args) or {},
    )

    personal_slot = _scoped_entry(
        client, MEMBER_TG_ID, weekday=1, subject="Математический анализ"
    )
    assert personal_slot.status_code == 200, personal_slot.text
    personal_bulk = _bulk(
        client,
        MEMBER_TG_ID,
        [{"weekday": 2, "subject": "Математический анализ"}],
        scope="personal",
    )
    assert personal_bulk.status_code == 200, personal_bulk.text

    assert calls == []
    saved = _homework_list(client, 1001)[0]
    assert saved["id"] == homework["id"]
    assert saved["subject"] == "Матан"


def test_group_schedule_rebind_llm_failure_keeps_schedule_saved(
    client, monkeypatch, caplog
) -> None:
    """Отказ LLM при перепривязке не роняет сохранение расписания."""
    _create_group(client, 1001)
    homework = _create_homework(client, 1001, subject="Матан")

    def boom(*args, **kwargs):
        raise LLMUnavailableError("gemini is down")

    monkeypatch.setattr(schedule_router, "match_homework_subjects", boom)

    with caplog.at_level(logging.WARNING, logger="miracle.schedule"):
        response = _bulk(
            client,
            1001,
            [{"weekday": 2, "subject": "Математический анализ"}],
        )
        single = _add_entry(client, 1001, weekday=3, subject="Физика")

    assert response.status_code == 200, response.text
    assert [entry["subject"] for entry in response.json()] == ["Математический анализ"]
    assert response.headers["X-Rebound-Homework-Count"] == "0"
    assert single.status_code == 200, single.text

    # Расписание сохранено, задание осталось с прежним предметом.
    assert _scoped_list(client, 1001, "group").status_code == 200
    assert [entry["subject"] for entry in _scoped_list(client, 1001, "group").json()] == [
        "Математический анализ",
        "Физика",
    ]
    assert _homework_list(client, 1001)[0]["subject"] == "Матан"
    assert "Homework rebind skipped" in caplog.text
    assert "gemini is down" in caplog.text
