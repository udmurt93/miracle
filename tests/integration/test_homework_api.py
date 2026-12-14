from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app import crud
from backend.app.llm.parser import LLMParsingError, LLMUnavailableError
from backend.app.llm.schemas import HomeworkEditPatch, ParsedHomework
from backend.app.models import Attachment, HomeworkItem, Subject, User
from backend.app.routers import homework as homework_router
from backend.app.schemas import HomeworkDraftRequest

# telegram_user_id владельца группы, создаваемой фикстурой owner_client.
OWNER_TG_ID = 777

RAW_TEXT = "математика стр 10 номер 5 до 1 октября"

# Срок по умолчанию держим относительным: захардкоженная дата со временем
# оказалась бы в архиве (фильтр ARCHIVED_GRACE_DAYS в GET /homework), и
# «обычные» тесты списка начали бы падать от календаря, а не от кода.
PARSED_DEADLINE = date.today() + timedelta(days=30)

PARSED = ParsedHomework(
    subject="Математика",
    description="Стр. 10, №5",
    deadline=PARSED_DEADLINE,
    needs_clarification=False,
    clarification_question=None,
)


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch):
    """По умолчанию замокать вызовы LLM: без этого запрос уходит в сеть.

    Дубликаты — «не дубликат», переранжирование поиска (Шаг 29.7) — исходный
    keyword-порядок (как при недоступной LLM). Тесты, которым нужен конкретный
    результат, переопределяют моки сами.
    """
    monkeypatch.setattr(homework_router, "check_duplicate", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        homework_router,
        "rerank_homework_search",
        lambda query, candidates, **kwargs: [c["id"] for c in candidates],
    )


@pytest.fixture
def owner_client(client: TestClient) -> TestClient:
    """Клиент, у которого уже есть группа и права владельца (can_post=True)."""
    response = client.post(
        "/groups",
        json={"telegram_user_id": OWNER_TG_ID, "full_name": "Иван"},
    )
    assert response.status_code == 200, response.text
    return client


@pytest.fixture(autouse=True)
def parser_calls(monkeypatch) -> list[dict]:
    """Мок парсера по умолчанию: возвращает PARSED и пишет вызовы.

    Autouse — чтобы ни один тест случайно не ушёл в реальный LLM. Тесты, которым
    нужен другой результат, переопределяют мок сами (тело теста выполняется
    после фикстур, поэтому их monkeypatch побеждает).
    """
    calls: list[dict] = []

    def fake(
        raw_text,
        known_subjects,
        today,
        clarifications=None,
        client=None,
        schedule_subjects=None,
    ):
        calls.append(
            {
                "raw_text": raw_text,
                "known_subjects": known_subjects,
                "today": today,
                "clarifications": clarifications,
                "schedule_subjects": schedule_subjects,
            }
        )
        return PARSED

    monkeypatch.setattr(homework_router, "parse_homework_text", fake)
    return calls


def _draft(client: TestClient, raw_text: str = RAW_TEXT, clarifications=None) -> dict:
    body: dict = {"telegram_user_id": OWNER_TG_ID, "raw_text": raw_text}
    if clarifications is not None:
        body["clarifications"] = clarifications
    response = client.post("/homework/draft", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _confirm_body(**overrides) -> dict:
    body = {
        "telegram_user_id": OWNER_TG_ID,
        "raw_text": RAW_TEXT,
        "subject": PARSED.subject,
        "description": PARSED.description,
        "deadline": PARSED.deadline.isoformat() if PARSED.deadline else None,
    }
    body.update(overrides)
    return body


def _confirm(client: TestClient, **overrides) -> dict:
    response = client.post("/homework", json=_confirm_body(**overrides))
    assert response.status_code == 200, response.text
    return response.json()


def _create(client: TestClient) -> dict:
    """Обычный путь создания задания: черновик → подтверждение."""
    draft = _draft(client)
    return _confirm(
        client,
        subject=draft["subject"],
        description=draft["description"],
        deadline=draft["deadline"],
    )


def _counts(session_factory) -> tuple[int, int]:
    with session_factory() as session:
        items = session.scalar(select(func.count()).select_from(HomeworkItem))
        subjects = session.scalar(select(func.count()).select_from(Subject))
    return items, subjects


# --- черновик: ничего не пишет ---


def test_draft_returns_parsed_fields_and_saves_nothing(
    owner_client, parser_calls, session_factory
) -> None:
    before = _counts(session_factory)

    draft = _draft(owner_client)

    assert draft["subject"] == "Математика"
    assert draft["description"] == "Стр. 10, №5"
    assert draft["deadline"] == PARSED_DEADLINE.isoformat()
    assert draft["needs_clarification"] is False
    assert draft["clarification_question"] is None
    assert draft["is_duplicate"] is False
    assert draft["duplicate_description"] is None

    # Главное свойство шага: черновик не создаёт ни заданий, ни предметов.
    assert _counts(session_factory) == before == (0, 0)
    assert parser_calls[0]["raw_text"] == RAW_TEXT

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.status_code == 200, listed.text
    assert listed.json() == []


def test_draft_does_not_flush_anything(session_factory, parser_calls) -> None:
    """Прямой вызов эндпоинта: черновик не должен даже flush'ить сессию.

    Через TestClient flush без commit не виден — сессия закрывается с откатом,
    поэтому проверяем на живой сессии: новая строка была бы видна в ней сразу.
    """
    with session_factory() as session:
        crud.create_group(session, owner_telegram_user_id=OWNER_TG_ID)
        session.commit()

        homework_router.draft_homework_endpoint(
            HomeworkDraftRequest(telegram_user_id=OWNER_TG_ID, raw_text=RAW_TEXT),
            session,
        )

        assert session.scalar(select(func.count()).select_from(HomeworkItem)) == 0
        assert session.scalar(select(func.count()).select_from(Subject)) == 0
        assert list(session.new) == []
        assert list(session.dirty) == []


def test_draft_passes_known_subjects_and_clarifications(
    owner_client, parser_calls
) -> None:
    _draft(owner_client, clarifications=["предмет математика", "до пятницы"])

    assert parser_calls[0]["clarifications"] == ["предмет математика", "до пятницы"]
    assert parser_calls[0]["known_subjects"] == []

    # Предмет появляется в подсказке только после подтверждённого задания.
    _create(owner_client)
    _draft(owner_client, clarifications=[])

    assert parser_calls[-1]["known_subjects"] == ["Математика"]
    assert parser_calls[-1]["clarifications"] == []


def test_draft_returns_clarification_fields(owner_client, monkeypatch) -> None:
    unclear = ParsedHomework(
        subject=None,
        description="Решить 45-48",
        deadline=None,
        needs_clarification=True,
        clarification_question="По какому предмету?",
    )
    monkeypatch.setattr(
        homework_router, "parse_homework_text", lambda *args, **kwargs: unclear
    )

    draft = _draft(owner_client, raw_text="решить 45-48")

    assert draft["subject"] is None
    assert draft["needs_clarification"] is True
    assert draft["clarification_question"] == "По какому предмету?"


def test_draft_reports_duplicate_with_existing_description(
    owner_client, parser_calls, monkeypatch
) -> None:
    first = _create(owner_client)

    monkeypatch.setattr(
        homework_router, "check_duplicate", lambda *args, **kwargs: first["id"]
    )

    draft = _draft(owner_client)

    assert draft["is_duplicate"] is True
    # id нужен боту: он вернёт его в confirm, чтобы не создать вторую запись.
    assert draft["duplicate_of_id"] == first["id"]
    assert draft["duplicate_description"] == "Стр. 10, №5"


def test_confirm_with_draft_duplicate_id_does_not_create_second_row(
    owner_client, parser_calls, session_factory, monkeypatch
) -> None:
    """Сквозной путь бота: черновик-дубликат → confirm с его же id.

    Нажатие «✅ Всё верно» на дубликате должно вернуть существующее задание,
    а не создать второе.
    """
    first = _create(owner_client)
    monkeypatch.setattr(
        homework_router, "check_duplicate", lambda *args, **kwargs: first["id"]
    )

    draft = _draft(owner_client)
    saved = _confirm(
        owner_client,
        subject=draft["subject"],
        description=draft["description"],
        deadline=draft["deadline"],
        duplicate_of_id=draft["duplicate_of_id"],
    )

    assert saved["id"] == first["id"]
    assert saved["is_duplicate"] is True
    assert _counts(session_factory) == (1, 1)


def _add_schedule_slot(
    client: TestClient, weekday: int, subject: str = "Математика"
) -> dict:
    response = client.post(
        "/schedule",
        json={
            "telegram_user_id": OWNER_TG_ID,
            "weekday": weekday,
            "subject": subject,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _parser_returns_deadline(monkeypatch, deadline: date | None) -> None:
    """Мок парсера с конкретным сроком (None — «пользователь срок не указал»)."""

    def fake(
        raw_text,
        known_subjects,
        today,
        clarifications=None,
        client=None,
        schedule_subjects=None,
    ):
        return ParsedHomework(
            subject="Математика",
            description="Стр. 10, №5",
            deadline=deadline,
            needs_clarification=False,
            clarification_question=None,
        )

    monkeypatch.setattr(homework_router, "parse_homework_text", fake)


# --- черновик: срок по расписанию (Шаг 10.2) ---


def test_draft_fills_deadline_from_schedule_when_parser_has_none(
    owner_client, parser_calls, monkeypatch
) -> None:
    expected = date.today() + timedelta(days=2)
    _add_schedule_slot(owner_client, weekday=expected.weekday())
    _parser_returns_deadline(monkeypatch, None)

    draft = _draft(owner_client)

    assert draft["deadline"] == expected.isoformat()
    assert draft["deadline_from_schedule"] is True


def test_draft_keeps_explicit_deadline_over_schedule(
    owner_client, parser_calls, monkeypatch
) -> None:
    _add_schedule_slot(owner_client, weekday=(date.today() + timedelta(days=2)).weekday())
    _parser_returns_deadline(monkeypatch, date(2026, 10, 1))

    draft = _draft(owner_client)

    # Явный срок пользователя всегда приоритетнее расписания.
    assert draft["deadline"] == "2026-10-01"
    assert draft["deadline_from_schedule"] is False


def test_draft_without_schedule_slots_leaves_deadline_empty(
    owner_client, parser_calls, monkeypatch
) -> None:
    """Предмет есть, но в расписании его нет: срок не выдумываем."""
    _add_schedule_slot(owner_client, weekday=0, subject="Физика")
    _parser_returns_deadline(monkeypatch, None)

    draft = _draft(owner_client)

    assert draft["deadline"] is None
    assert draft["deadline_from_schedule"] is False


def test_draft_with_scheduled_deadline_still_writes_nothing(
    owner_client, parser_calls, session_factory, monkeypatch
) -> None:
    expected = date.today() + timedelta(days=2)
    _add_schedule_slot(owner_client, weekday=expected.weekday())
    _parser_returns_deadline(monkeypatch, None)
    before = _counts(session_factory)

    draft = _draft(owner_client)

    assert draft["deadline"] == expected.isoformat()
    # Вычисление срока — только чтение: ни заданий, ни новых предметов.
    assert _counts(session_factory) == before == (0, 1)


def test_draft_fills_deadline_from_even_slot_in_biweekly(
    owner_client, parser_calls, monkeypatch
) -> None:
    """Сквозной путь 13.2: biweekly через HTTP → слот «только чётная» → автодедлайн.

    Текущая неделя объявлена нечётной, слот предмета стоит в тот же день
    недели, но только на чётной. Значит ближайшее занятие — через полный цикл,
    на следующей неделе, а не в пределах текущей (где занятия нет).
    """
    today = date.today()
    mode = owner_client.post(
        "/schedule/mode",
        json={
            "telegram_user_id": OWNER_TG_ID,
            "schedule_mode": "biweekly",
            "current_week_parity": "odd",
        },
    )
    assert mode.status_code == 200, mode.text
    assert mode.json()["current_week_parity"] == "odd"

    slot = owner_client.post(
        "/schedule",
        json={
            "telegram_user_id": OWNER_TG_ID,
            "weekday": today.weekday(),
            "subject": "Математика",
            "week_type": "even",
        },
    )
    assert slot.status_code == 200, slot.text
    assert slot.json()["week_type"] == "even"
    _parser_returns_deadline(monkeypatch, None)

    draft = _draft(owner_client)

    assert draft["deadline"] == (today + timedelta(days=7)).isoformat()
    assert draft["deadline_from_schedule"] is True


def test_draft_uses_personal_schedule_of_requesting_user(
    owner_client, parser_calls, monkeypatch, session_factory
) -> None:
    """Личное расписание перекрывает общее и попадает в черновик.

    Регрессия 14.2a: draft звал get_next_lesson_date без user_id, поэтому
    личные слоты игнорировались и срок считался по общему расписанию.
    """
    personal_day = date.today() + timedelta(days=2)
    group_day = date.today() + timedelta(days=4)
    _add_schedule_slot(owner_client, weekday=group_day.weekday())

    with session_factory() as session:
        user = session.scalar(
            select(User).where(User.telegram_user_id == OWNER_TG_ID)
        )
        assert user is not None and user.group_id is not None
        subject = crud.find_subject_by_name(session, user.group_id, "Математика")
        assert subject is not None
        crud.upsert_schedule_entry(
            session,
            user.group_id,
            personal_day.weekday(),
            subject.id,
            user_id=user.id,
        )
        session.commit()

    _parser_returns_deadline(monkeypatch, None)

    draft = _draft(owner_client)

    assert draft["deadline"] == personal_day.isoformat()
    assert draft["deadline_from_schedule"] is True


# --- подтверждение: запись без LLM ---


def test_confirm_creates_homework_and_get_shows_it(owner_client, parser_calls) -> None:
    created = _create(owner_client)

    assert created["subject"] == "Математика"
    assert created["description"] == "Стр. 10, №5"
    assert created["deadline"] == PARSED_DEADLINE.isoformat()
    assert created["completed_by"] == []
    assert created["is_duplicate"] is False
    # Подтверждённое задание уточнений не требует.
    assert created["needs_clarification"] is False
    assert created["clarification_question"] is None

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    items = listed.json()
    assert len(items) == 1
    assert items[0]["id"] == created["id"]
    assert items[0]["subject"] == "Математика"


def test_confirm_does_not_call_parser_at_all(owner_client, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("POST /homework не должен вызывать LLM")

    monkeypatch.setattr(homework_router, "parse_homework_text", boom)

    created = _confirm(owner_client)

    assert created["id"] is not None
    assert created["subject"] == "Математика"


def test_confirm_stores_deadline_from_schedule_and_list_resolves_it(
    owner_client, parser_calls, session_factory
) -> None:
    """Флаг из черновика сохраняется, а срок пересчитывается в ответах API."""
    expected = date.today() + timedelta(days=2)
    _add_schedule_slot(owner_client, weekday=expected.weekday())

    created = _confirm(owner_client, deadline=None, deadline_from_schedule=True)

    assert created["deadline"] == expected.isoformat()
    with session_factory() as session:
        item = session.get(HomeworkItem, created["id"])
        assert item is not None
        assert item.deadline is None
        assert item.deadline_from_schedule is True

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["deadline"] == expected.isoformat()

    single = owner_client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert single.status_code == 200, single.text
    assert single.json()["deadline"] == expected.isoformat()


def test_schedule_based_homework_is_archived_by_resolved_deadline(
    owner_client, parser_calls, session_factory
) -> None:
    """Schedule-based задание уходит в архив по вычисленному сроку, а не висит вечно."""
    _add_schedule_slot(owner_client, weekday=0)
    created = _confirm(owner_client, deadline=None, deadline_from_schedule=True)

    # Задание создано больше месяца назад: ближайшее занятие тоже в прошлом.
    with session_factory() as session:
        item = session.get(HomeworkItem, created["id"])
        assert item is not None
        item.created_at = datetime.now() - timedelta(days=30)
        session.commit()

    default = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert default.status_code == 200, default.text
    assert default.json() == []

    archived = owner_client.get(
        "/homework",
        params={"telegram_user_id": OWNER_TG_ID, "include_archived": "true"},
    )
    assert archived.status_code == 200, archived.text
    assert [item["id"] for item in archived.json()] == [created["id"]]


def test_confirm_with_duplicate_of_id_returns_existing_row(
    owner_client, parser_calls, session_factory
) -> None:
    first = _create(owner_client)

    second = _confirm(
        owner_client,
        subject="Математика",
        description="То же самое другими словами",
        duplicate_of_id=first["id"],
    )

    assert second["id"] == first["id"]
    assert second["is_duplicate"] is True
    assert _counts(session_factory) == (1, 1)


def test_confirm_with_duplicate_of_id_from_other_group_creates_new(
    owner_client, client, parser_calls, session_factory
) -> None:
    """Чужое задание из другой группы дубликатом не считается."""
    other = client.post("/groups", json={"telegram_user_id": 999}).json()
    assert other["id"] is not None
    foreign = _confirm(
        client,
        telegram_user_id=999,
        subject="Математика",
        description="Задание другой группы",
    )

    created = _confirm(owner_client, duplicate_of_id=foreign["id"])

    assert created["id"] != foreign["id"]
    assert created["is_duplicate"] is False
    # Два задания в разных группах — и два предмета: предметы не общие на всех.
    assert _counts(session_factory) == (2, 2)


def test_confirm_with_unknown_duplicate_of_id_creates_new(
    owner_client, parser_calls, session_factory
) -> None:
    created = _confirm(owner_client, duplicate_of_id=999999)

    assert created["id"] is not None
    assert created["is_duplicate"] is False
    assert _counts(session_factory) == (1, 1)


# --- ошибки доступа: 404 / 400 / 403 ---


def test_draft_by_unknown_user_returns_404(client) -> None:
    response = client.post(
        "/homework/draft",
        json={"telegram_user_id": 123456789, "raw_text": RAW_TEXT},
    )
    assert response.status_code == 404


def test_draft_without_group_returns_400(client) -> None:
    """Пользователь зарегистрирован, но ещё не в группе."""
    client.post(
        "/users/register", json={"telegram_user_id": 501, "full_name": "Без группы"}
    )

    response = client.post(
        "/homework/draft", json={"telegram_user_id": 501, "raw_text": RAW_TEXT}
    )
    assert response.status_code == 400


def test_draft_without_posting_permission_returns_403(client) -> None:
    """Участник группы с owner_only не может публиковать ДЗ."""
    created_group = client.post("/groups", json={"telegram_user_id": 800}).json()
    client.post(
        "/groups/join",
        json={
            "telegram_user_id": 801,
            "full_name": "Пётр",
            "invite_code": created_group["invite_code"],
        },
    )

    response = client.post(
        "/homework/draft", json={"telegram_user_id": 801, "raw_text": RAW_TEXT}
    )
    assert response.status_code == 403


def test_confirm_by_unknown_user_returns_404(client) -> None:
    response = client.post(
        "/homework",
        json={
            "telegram_user_id": 123456789,
            "raw_text": RAW_TEXT,
            "subject": "Математика",
            "description": "№1",
            "deadline": None,
        },
    )
    assert response.status_code == 404


def test_confirm_without_group_returns_400(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 502})

    response = client.post(
        "/homework",
        json={
            "telegram_user_id": 502,
            "raw_text": RAW_TEXT,
            "subject": "Математика",
            "description": "№1",
            "deadline": None,
        },
    )
    assert response.status_code == 400


def test_confirm_without_posting_permission_returns_403(client) -> None:
    created_group = client.post("/groups", json={"telegram_user_id": 802}).json()
    client.post(
        "/groups/join",
        json={
            "telegram_user_id": 803,
            "full_name": "Пётр",
            "invite_code": created_group["invite_code"],
        },
    )

    response = client.post(
        "/homework",
        json={
            "telegram_user_id": 803,
            "raw_text": RAW_TEXT,
            "subject": "Математика",
            "description": "№1",
            "deadline": None,
        },
    )
    assert response.status_code == 403


# --- список и отметки выполнения ---


def test_toggle_completion_endpoint(owner_client, parser_calls) -> None:
    created = _create(owner_client)

    toggled_on = owner_client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert toggled_on.status_code == 200, toggled_on.text
    assert toggled_on.json() == {"completed": True}

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.json()[0]["completed_by"] == [OWNER_TG_ID]

    toggled_off = owner_client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert toggled_off.json() == {"completed": False}

    listed_again = owner_client.get(
        "/homework", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert listed_again.json()[0]["completed_by"] == []


def test_toggle_completion_of_foreign_group_is_404(client) -> None:
    """Чужое задание неотличимо от несуществующего: отметка не создаётся."""
    client.post("/groups", json={"telegram_user_id": 900})
    client.post("/groups", json={"telegram_user_id": 901})
    foreign = _confirm(
        client,
        telegram_user_id=901,
        subject="Математика",
        description="Чужое задание",
        deadline=None,
    )

    response = client.post(
        f"/homework/{foreign['id']}/toggle-completion",
        params={"telegram_user_id": 900},
    )

    assert response.status_code == 404, response.text
    # Задание по-прежнему не отмечено ни у чужой группы, ни у своей.
    foreign_list = client.get("/homework", params={"telegram_user_id": 901})
    assert foreign_list.json()[0]["completed_by"] == []
    own_list = client.get("/homework", params={"telegram_user_id": 900})
    assert own_list.json() == []


def test_toggle_unknown_homework_returns_404(owner_client) -> None:
    response = owner_client.post(
        "/homework/9999/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert response.status_code == 404


def test_get_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 503})

    response = client.get("/homework", params={"telegram_user_id": 503})
    assert response.status_code == 404


def test_get_unknown_user_returns_404(owner_client) -> None:
    response = owner_client.get("/homework", params={"telegram_user_id": 123456})
    assert response.status_code == 404


# --- фильтр архива и поиск (Шаг 11.1) ---


def _confirm_item(
    client: TestClient,
    subject: str,
    description: str,
    deadline: date | None,
    telegram_user_id: int = OWNER_TG_ID,
) -> dict:
    """Создать задание напрямую через POST /homework (LLM не участвует)."""
    response = client.post(
        "/homework",
        json={
            "telegram_user_id": telegram_user_id,
            "raw_text": description,
            "subject": subject,
            "description": description,
            "deadline": deadline.isoformat() if deadline is not None else None,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_get_hides_archived_and_include_archived_shows_them(owner_client) -> None:
    today = date.today()
    actual = _confirm_item(
        owner_client, "История", "Параграф 12 упр 4", today + timedelta(days=3)
    )
    on_grace = _confirm_item(
        owner_client, "История", "Упражнение 12", today - timedelta(days=7)
    )
    archived = _confirm_item(
        owner_client, "История", "Параграф 3", today - timedelta(days=8)
    )

    default = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert default.status_code == 200, default.text
    assert {item["id"] for item in default.json()} == {
        actual["id"],
        on_grace["id"],
    }

    everything = owner_client.get(
        "/homework",
        params={"telegram_user_id": OWNER_TG_ID, "include_archived": "true"},
    )
    assert everything.status_code == 200, everything.text
    assert {item["id"] for item in everything.json()} == {
        actual["id"],
        on_grace["id"],
        archived["id"],
    }
    # Клиент не должен угадывать архивность по дате: сервер сам помечает
    # задания, срок которых прошёл больше 7 дней назад.
    flags = {item["id"]: item["is_archived"] for item in everything.json()}
    assert flags == {
        actual["id"]: False,
        on_grace["id"]: False,
        archived["id"]: True,
    }


def test_search_finds_exact_word_word_form_typo_and_archived(owner_client) -> None:
    today = date.today()
    # Архивное задание: обычный список его скрывает, поиск — нет.
    archived = _confirm_item(
        owner_client, "История", "Параграф 12 упр 4", today - timedelta(days=30)
    )
    essay = _confirm_item(
        owner_client, "Литература", "Написать сочинения по картине", None
    )

    def search(query: str) -> list[int]:
        response = owner_client.get(
            "/homework/search",
            params={"telegram_user_id": OWNER_TG_ID, "q": query},
        )
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()]

    assert search("параграф") == [archived["id"]]
    assert search("12 упр") == [archived["id"]]
    # Другая падежная форма слова из запроса.
    assert search("сочинение") == [essay["id"]]
    # Опечатка: находится по триграммам.
    assert search("праграф 12") == [archived["id"]]


def test_search_returns_completed_by(owner_client) -> None:
    created = _confirm_item(owner_client, "История", "Параграф 12 упр 4", None)

    toggled = owner_client.post(
        f"/homework/{created['id']}/toggle-completion",
        params={"telegram_user_id": OWNER_TG_ID},
    )
    assert toggled.status_code == 200, toggled.text

    response = owner_client.get(
        "/homework/search",
        params={"telegram_user_id": OWNER_TG_ID, "q": "параграф"},
    )
    assert response.status_code == 200, response.text
    assert [item["completed_by"] for item in response.json()] == [[OWNER_TG_ID]]


def test_search_with_empty_query_returns_400(owner_client) -> None:
    for query in ("", "   "):
        response = owner_client.get(
            "/homework/search",
            params={"telegram_user_id": OWNER_TG_ID, "q": query},
        )
        assert response.status_code == 400, response.text


def test_search_without_group_returns_404(client) -> None:
    client.post("/users/register", json={"telegram_user_id": 504})

    response = client.get(
        "/homework/search", params={"telegram_user_id": 504, "q": "параграф"}
    )
    assert response.status_code == 404


def test_search_unknown_user_returns_404(client) -> None:
    response = client.get(
        "/homework/search", params={"telegram_user_id": 123456, "q": "параграф"}
    )
    assert response.status_code == 404


# --- семантический поиск: LLM rerank (Шаг 29.7) ---


def _search_ids(
    client: TestClient, query: str, telegram_user_id: int = OWNER_TG_ID
) -> list[int]:
    response = client.get(
        "/homework/search",
        params={"telegram_user_id": telegram_user_id, "q": query},
    )
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()]


def test_search_llm_rerank_changes_order(owner_client, monkeypatch) -> None:
    first = _confirm_item(owner_client, "История", "Параграф 12", None)
    second = _confirm_item(owner_client, "История", "Параграф 13", None)
    keyword_order = _search_ids(owner_client, "параграф")
    assert set(keyword_order) == {first["id"], second["id"]}

    monkeypatch.setattr(
        homework_router,
        "rerank_homework_search",
        lambda query, candidates, **kwargs: [second["id"], first["id"]],
    )

    assert _search_ids(owner_client, "параграф") == [second["id"], first["id"]]


def test_search_llm_rerank_drops_irrelevant_candidates(
    owner_client, monkeypatch
) -> None:
    relevant = _confirm_item(owner_client, "История", "Параграф 12", None)
    _confirm_item(owner_client, "История", "Параграф про восстание", None)

    monkeypatch.setattr(
        homework_router,
        "rerank_homework_search",
        lambda query, candidates, **kwargs: [relevant["id"]],
    )

    assert _search_ids(owner_client, "параграф") == [relevant["id"]]


def test_search_llm_empty_result_returns_nothing(owner_client, monkeypatch) -> None:
    _confirm_item(owner_client, "История", "Параграф 12", None)
    monkeypatch.setattr(
        homework_router,
        "rerank_homework_search",
        lambda query, candidates, **kwargs: [],
    )

    assert _search_ids(owner_client, "параграф") == []


def test_search_llm_invalid_ids_fall_back_to_keyword_order(
    owner_client, monkeypatch
) -> None:
    first = _confirm_item(owner_client, "История", "Параграф 12", None)
    second = _confirm_item(owner_client, "История", "Параграф 13", None)
    keyword_order = _search_ids(owner_client, "параграф")
    assert set(keyword_order) == {first["id"], second["id"]}

    monkeypatch.setattr(
        homework_router,
        "rerank_homework_search",
        lambda query, candidates, **kwargs: [999999],
    )

    assert _search_ids(owner_client, "параграф") == keyword_order


@pytest.mark.parametrize(
    "error",
    [
        LLMUnavailableError("Gemini API error 503 UNAVAILABLE"),
        LLMParsingError("[]", "LLM returned only unknown homework ids"),
        RuntimeError("GOOGLE_API_KEY is not set"),
    ],
)
def test_search_llm_failure_falls_back_to_keyword(
    owner_client, monkeypatch, error
) -> None:
    first = _confirm_item(owner_client, "История", "Параграф 12", None)
    second = _confirm_item(owner_client, "История", "Параграф 13", None)
    keyword_order = _search_ids(owner_client, "параграф")
    assert set(keyword_order) == {first["id"], second["id"]}

    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr(homework_router, "rerank_homework_search", boom)

    # Не 5xx: поиск отдаёт keyword-результаты в исходном порядке.
    assert _search_ids(owner_client, "параграф") == keyword_order


def test_search_empty_query_skips_llm(owner_client, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("LLM must not be called for an empty query")

    monkeypatch.setattr(homework_router, "rerank_homework_search", boom)

    for query in ("", "   "):
        response = owner_client.get(
            "/homework/search",
            params={"telegram_user_id": OWNER_TG_ID, "q": query},
        )
        assert response.status_code == 400


def test_search_without_candidates_skips_llm(owner_client, monkeypatch) -> None:
    _confirm_item(owner_client, "История", "Параграф 12", None)

    def boom(*args, **kwargs):
        raise AssertionError("LLM must not be called without candidates")

    monkeypatch.setattr(homework_router, "rerank_homework_search", boom)

    assert _search_ids(owner_client, "квантовая хромодинамика") == []


def test_search_rerank_candidates_exclude_foreign_personal(owner_client, monkeypatch) -> None:
    _join_member(owner_client)
    group_item = _confirm_item(owner_client, "История", "Параграф 12", None)
    personal = _confirm_as(
        owner_client,
        MEMBER_TG_ID,
        scope="personal",
        subject="История",
        description="Параграф 12 личное",
        deadline=None,
    )

    seen: list[int] = []

    def fake(query, candidates, **kwargs):
        seen.extend(candidate["id"] for candidate in candidates)
        return [candidate["id"] for candidate in candidates]

    monkeypatch.setattr(homework_router, "rerank_homework_search", fake)

    # Владелец группы не видит чужое личное ни в кандидатах, ни в результате.
    owner_ids = _search_ids(owner_client, "параграф", OWNER_TG_ID)
    assert personal["id"] not in seen
    assert personal["id"] not in owner_ids
    assert group_item["id"] in owner_ids

    # Своё личное задание владелец видит и в кандидатах, и в результате.
    seen.clear()
    member_ids = _search_ids(owner_client, "параграф", MEMBER_TG_ID)
    assert personal["id"] in seen
    assert personal["id"] in member_ids


def test_search_rerank_respects_candidate_and_result_limits(
    owner_client, monkeypatch
) -> None:
    for index in range(35):
        _confirm_item(owner_client, "История", f"Параграф {index}", None)

    captured: dict[str, int] = {}

    def fake(query, candidates, **kwargs):
        captured["count"] = len(candidates)
        return [candidate["id"] for candidate in candidates]

    monkeypatch.setattr(homework_router, "rerank_homework_search", fake)

    ids = _search_ids(owner_client, "параграф")

    assert captured["count"] == crud.SEARCH_CANDIDATE_LIMIT == 30
    assert len(ids) == crud.SEARCH_LIMIT == 20


# --- вложения (Шаг 12.1) ---

ATTACHMENTS = [
    {"telegram_file_id": "photo-file-id", "file_type": "photo"},
    {"telegram_file_id": "document-file-id", "file_type": "document"},
]

ATTACHMENTS_AS_PAIRS = [
    ("photo-file-id", "photo"),
    ("document-file-id", "document"),
]


def _attachment_pairs(items: list[dict]) -> list[tuple[str, str]]:
    return [(item["telegram_file_id"], item["file_type"]) for item in items]


def _attachment_count(session_factory) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(Attachment))


def test_confirm_saves_attachments_and_returns_them_everywhere(
    owner_client, parser_calls, session_factory
) -> None:
    created = _confirm(owner_client, attachments=ATTACHMENTS)

    # Порядок — по id, то есть порядок передачи ботом.
    assert _attachment_pairs(created["attachments"]) == ATTACHMENTS_AS_PAIRS
    assert [attachment["id"] for attachment in created["attachments"]] == sorted(
        attachment["id"] for attachment in created["attachments"]
    )
    assert _attachment_count(session_factory) == 2

    listed = owner_client.get("/homework", params={"telegram_user_id": OWNER_TG_ID})
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["attachments"] == created["attachments"]

    found = owner_client.get(
        "/homework/search",
        params={"telegram_user_id": OWNER_TG_ID, "q": "стр"},
    )
    assert found.status_code == 200, found.text
    assert found.json()[0]["attachments"] == created["attachments"]

    single = owner_client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert single.status_code == 200, single.text
    assert single.json()["attachments"] == created["attachments"]


def test_confirm_without_attachments_returns_empty_list(
    owner_client, parser_calls, session_factory
) -> None:
    """Старый payload без поля attachments продолжает работать."""
    created = _confirm(owner_client)

    assert created["attachments"] == []
    assert _attachment_count(session_factory) == 0

    single = owner_client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert single.status_code == 200, single.text
    assert single.json()["attachments"] == []


def test_confirm_accepts_exactly_max_attachments(
    owner_client, parser_calls, session_factory
) -> None:
    exactly_five = [
        {"telegram_file_id": f"file-{index}", "file_type": "photo"}
        for index in range(5)
    ]

    created = _confirm(owner_client, attachments=exactly_five)

    assert len(created["attachments"]) == 5
    assert _attachment_count(session_factory) == 5


def test_confirm_rejects_invalid_attachments(owner_client, session_factory) -> None:
    too_many = [
        {"telegram_file_id": f"file-{index}", "file_type": "photo"}
        for index in range(6)
    ]
    invalid_cases = [
        # больше лимита
        too_many,
        # пустой file_id (в том числе из одних пробелов)
        [{"telegram_file_id": "   ", "file_type": "photo"}],
        # неизвестный тип
        [{"telegram_file_id": "file-id", "file_type": "audio"}],
    ]

    for attachments in invalid_cases:
        response = owner_client.post(
            "/homework", json=_confirm_body(attachments=attachments)
        )
        assert response.status_code in (400, 422), response.text

    # Схема отклонила запрос до эндпоинта: ни задания, ни вложений.
    assert _counts(session_factory) == (0, 0)
    assert _attachment_count(session_factory) == 0


def test_confirm_duplicate_keeps_existing_attachments_and_adds_nothing(
    owner_client, parser_calls, session_factory
) -> None:
    first = _confirm(owner_client, attachments=ATTACHMENTS)

    second = _confirm(
        owner_client,
        description="То же самое другими словами",
        duplicate_of_id=first["id"],
        attachments=[{"telegram_file_id": "extra-file-id", "file_type": "photo"}],
    )

    assert second["id"] == first["id"]
    assert second["is_duplicate"] is True
    # Вложения существующего задания не перезаписываются и не дублируются.
    assert _attachment_pairs(second["attachments"]) == ATTACHMENTS_AS_PAIRS
    assert _attachment_count(session_factory) == 2
    assert _counts(session_factory) == (1, 1)


def test_get_homework_by_id_returns_item_for_own_group_member(
    owner_client, client, parser_calls
) -> None:
    created = _confirm(owner_client, attachments=ATTACHMENTS)
    group = owner_client.get(
        "/groups/me", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    joined = client.post(
        "/groups/join",
        json={
            "telegram_user_id": 701,
            "full_name": "Пётр",
            "invite_code": group["invite_code"],
        },
    )
    assert joined.status_code == 200, joined.text

    # Читать задания может любой участник, даже без права публикации.
    response = client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": 701}
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == created["id"]
    assert _attachment_pairs(response.json()["attachments"]) == ATTACHMENTS_AS_PAIRS


def test_get_homework_by_id_returns_404_for_foreign_group_item(
    owner_client, client, parser_calls
) -> None:
    client.post("/groups", json={"telegram_user_id": 999})
    foreign = _confirm_item(
        client, "История", "Параграф 12", None, telegram_user_id=999
    )

    response = owner_client.get(
        f"/homework/{foreign['id']}", params={"telegram_user_id": OWNER_TG_ID}
    )

    assert response.status_code == 404


def test_get_homework_by_id_returns_404_for_unknown_item_and_users(
    owner_client, client, parser_calls
) -> None:
    created = _confirm(owner_client)

    unknown_item = owner_client.get(
        "/homework/999999", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert unknown_item.status_code == 404

    client.post("/users/register", json={"telegram_user_id": 505})
    without_group = client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": 505}
    )
    assert without_group.status_code == 404

    unknown_user = client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": 123456}
    )
    assert unknown_user.status_code == 404


# --- Шаг 14.1: ошибки LLM в HTTP-кодах ---


def test_draft_maps_llm_unavailable_to_503(owner_client, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise LLMUnavailableError("Gemini transport error RemoteProtocolError")

    monkeypatch.setattr(homework_router, "parse_homework_text", boom)

    response = owner_client.post(
        "/homework/draft",
        json={"telegram_user_id": OWNER_TG_ID, "raw_text": RAW_TEXT},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "LLM service is temporarily unavailable"


def test_draft_maps_llm_parsing_error_to_502(owner_client, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise LLMParsingError("{bad json", "LLM response failed validation")

    monkeypatch.setattr(homework_router, "parse_homework_text", boom)

    response = owner_client.post(
        "/homework/draft",
        json={"telegram_user_id": OWNER_TG_ID, "raw_text": RAW_TEXT},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Failed to parse LLM response"


def test_draft_maps_duplicate_check_failure_to_503(
    owner_client, parser_calls, monkeypatch
) -> None:
    """Проверка дубликатов идёт тем же путём: её 503 не должен стать 500."""
    _create(owner_client)

    def boom(*args, **kwargs):
        raise LLMUnavailableError("Gemini API error 503 UNAVAILABLE: overloaded")

    monkeypatch.setattr(homework_router, "check_duplicate", boom)

    response = owner_client.post(
        "/homework/draft",
        json={"telegram_user_id": OWNER_TG_ID, "raw_text": RAW_TEXT},
    )

    assert response.status_code == 503


def test_draft_llm_errors_do_not_write_to_db(
    owner_client, monkeypatch, session_factory
) -> None:
    def boom(*args, **kwargs):
        raise LLMUnavailableError("Gemini API error 503 UNAVAILABLE: overloaded")

    monkeypatch.setattr(homework_router, "parse_homework_text", boom)
    before = _counts(session_factory)

    response = owner_client.post(
        "/homework/draft",
        json={"telegram_user_id": OWNER_TG_ID, "raw_text": RAW_TEXT},
    )

    assert response.status_code == 503
    assert _counts(session_factory) == before


# --- динамические сроки по личному расписанию (Шаг 14.2б) ---

MEMBER_TG_ID = 2001


def _join_member(client: TestClient, telegram_user_id: int = MEMBER_TG_ID) -> None:
    me = client.get("/groups/me", params={"telegram_user_id": OWNER_TG_ID})
    assert me.status_code == 200, me.text
    response = client.post(
        "/groups/join",
        json={
            "telegram_user_id": telegram_user_id,
            "full_name": "Пётр",
            "invite_code": me.json()["invite_code"],
        },
    )
    assert response.status_code == 200, response.text


def _add_personal_slot(
    client: TestClient, telegram_user_id: int, weekday: int, subject: str = "Математика"
):
    return client.post(
        "/schedule",
        json={
            "telegram_user_id": telegram_user_id,
            "weekday": weekday,
            "subject": subject,
            "scope": "personal",
        },
    )


def _list_as(client: TestClient, telegram_user_id: int) -> list[dict]:
    response = client.get("/homework", params={"telegram_user_id": telegram_user_id})
    assert response.status_code == 200, response.text
    return response.json()


def test_personal_schedule_gives_each_student_own_deadline(
    owner_client, parser_calls
) -> None:
    today = date.today()
    group_day = today + timedelta(days=1)
    personal_day = today + timedelta(days=2)
    _add_schedule_slot(owner_client, weekday=group_day.weekday())
    _join_member(owner_client)
    personal = _add_personal_slot(owner_client, MEMBER_TG_ID, personal_day.weekday())
    assert personal.status_code == 200, personal.text

    created = _confirm(owner_client, deadline=None, deadline_from_schedule=True)

    owner_items = _list_as(owner_client, OWNER_TG_ID)
    member_items = _list_as(owner_client, MEMBER_TG_ID)
    assert [(item["deadline"], item["deadline_from_schedule"]) for item in owner_items] == [
        (group_day.isoformat(), True)
    ]
    assert [(item["deadline"], item["deadline_from_schedule"]) for item in member_items] == [
        (personal_day.isoformat(), True)
    ]

    # Поиск и одиночное чтение считают так же, как список.
    search = owner_client.get(
        "/homework/search",
        params={"telegram_user_id": MEMBER_TG_ID, "q": "математика"},
    )
    assert search.status_code == 200, search.text
    assert search.json()[0]["deadline"] == personal_day.isoformat()
    assert search.json()[0]["deadline_from_schedule"] is True

    single = owner_client.get(
        f"/homework/{created['id']}", params={"telegram_user_id": MEMBER_TG_ID}
    )
    assert single.json()["deadline"] == personal_day.isoformat()


def test_homework_without_deadline_and_empty_group_schedule_is_floating(
    owner_client, parser_calls
) -> None:
    """Задание без даты не замирает на None: у студента с личным расписанием есть срок."""
    personal_day = date.today() + timedelta(days=2)
    _join_member(owner_client)
    assert _add_personal_slot(
        owner_client, MEMBER_TG_ID, personal_day.weekday()
    ).status_code == 200

    # Явной даты нет, и черновик не подставил её: у группы расписания нет.
    created = _confirm(owner_client, deadline=None, deadline_from_schedule=False)

    owner_items = _list_as(owner_client, OWNER_TG_ID)
    assert owner_items[0]["deadline"] is None
    assert owner_items[0]["deadline_from_schedule"] is False

    member_items = _list_as(owner_client, MEMBER_TG_ID)
    assert member_items[0]["deadline"] == personal_day.isoformat()
    assert member_items[0]["deadline_from_schedule"] is True
    # В ответе на confirm тоже действует правило «нет даты → плавающий срок».
    assert created["deadline"] is None
    assert created["deadline_from_schedule"] is False


def test_explicit_deadline_is_the_same_for_everyone(owner_client, parser_calls) -> None:
    _join_member(owner_client)
    _add_personal_slot(owner_client, MEMBER_TG_ID, weekday=(date.today() + timedelta(days=2)).weekday())
    explicit = date.today() + timedelta(days=30)

    _confirm(owner_client, deadline=explicit.isoformat(), deadline_from_schedule=False)

    for telegram_user_id in (OWNER_TG_ID, MEMBER_TG_ID):
        items = _list_as(owner_client, telegram_user_id)
        assert items[0]["deadline"] == explicit.isoformat()
        assert items[0]["deadline_from_schedule"] is False


def test_seven_day_filter_uses_personal_resolved_deadline(
    owner_client, parser_calls, session_factory
) -> None:
    """Архив считается по эффективному сроку: свежий личный слот прячет просрочку группы."""
    today = date.today()
    created_day = today - timedelta(days=14)
    # Групповой слот: ближайшее занятие после создания — 13 дней назад (архив).
    _add_schedule_slot(owner_client, weekday=(created_day + timedelta(days=1)).weekday())
    _join_member(owner_client)
    # Личный слот: ближайшее занятие после создания — ровно 7 дней назад (ещё не архив).
    assert _add_personal_slot(
        owner_client, MEMBER_TG_ID, created_day.weekday()
    ).status_code == 200

    created = _confirm(owner_client, deadline=None, deadline_from_schedule=True)
    with session_factory() as session:
        item = session.get(HomeworkItem, created["id"])
        assert item is not None
        item.created_at = datetime.combine(created_day, datetime.min.time())
        session.commit()

    assert _list_as(owner_client, OWNER_TG_ID) == []
    assert [item["id"] for item in _list_as(owner_client, MEMBER_TG_ID)] == [
        created["id"]
    ]
    archived = owner_client.get(
        "/homework",
        params={"telegram_user_id": OWNER_TG_ID, "include_archived": "true"},
    )
    assert [item["id"] for item in archived.json()] == [created["id"]]

# --- Шаг 18: приоритет расписания, автодедлайн и сортировка по срочности ---


def _confirm_homework(client: TestClient, **overrides) -> dict:
    """Создать задание через confirm (LLM не участвует)."""
    return _confirm(client, **overrides)


def test_draft_passes_schedule_subjects_and_fills_deadline(owner_client, monkeypatch, parser_calls) -> None:
    """В черновик уходят предметы активного расписания, автодедлайн считается сразу."""
    tomorrow = date.today() + timedelta(days=1)
    slot = owner_client.post(
        "/schedule",
        json={
            "telegram_user_id": OWNER_TG_ID,
            "weekday": tomorrow.weekday(),
            "subject": "Математический анализ",
        },
    )
    assert slot.status_code == 200, slot.text
    # Старый предмет группы остаётся вторичной подсказкой.
    _confirm_homework(owner_client, subject="История", description="конспект", deadline=None)

    def fake(raw_text, known_subjects, today, clarifications=None, client=None, schedule_subjects=None):
        parser_calls.append(
            {
                "raw_text": raw_text,
                "known_subjects": known_subjects,
                "clarifications": clarifications,
                "schedule_subjects": schedule_subjects,
            }
        )
        return ParsedHomework(
            subject="Математический анализ",
            description="Лаба 3",
            deadline=None,
            needs_clarification=False,
            clarification_question=None,
        )

    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    draft = _draft(owner_client, raw_text="матан лаба 3")

    call = parser_calls[-1]
    assert call["schedule_subjects"] == ["Математический анализ"]
    # Предмет расписания не дублируется во вторичном списке.
    assert "Математический анализ" not in call["known_subjects"]
    assert "История" in call["known_subjects"]

    assert draft["subject"] == "Математический анализ"
    assert draft["deadline"] == tomorrow.isoformat()
    assert draft["deadline_from_schedule"] is True


def test_draft_prefers_personal_schedule_for_subject_priority(
    owner_client, monkeypatch, parser_calls
) -> None:
    """Личное расписание участника перекрывает общее и для списка предметов."""
    tomorrow = date.today() + timedelta(days=1)
    _add_schedule_slot(owner_client, weekday=tomorrow.weekday(), subject="Математика")
    day_after = date.today() + timedelta(days=2)
    personal = _add_personal_slot(owner_client, OWNER_TG_ID, weekday=day_after.weekday(), subject="История")
    assert personal.status_code == 200, personal.text

    def fake(raw_text, known_subjects, today, clarifications=None, client=None, schedule_subjects=None):
        parser_calls.append(
            {
                "raw_text": raw_text,
                "known_subjects": known_subjects,
                "schedule_subjects": schedule_subjects,
            }
        )
        return ParsedHomework(
            subject="История",
            description="Доклад",
            deadline=None,
            needs_clarification=False,
            clarification_question=None,
        )

    monkeypatch.setattr(homework_router, "parse_homework_text", fake)

    draft = _draft(owner_client, raw_text="история доклад")

    assert parser_calls[-1]["schedule_subjects"] == ["История"]
    assert "Математика" in parser_calls[-1]["known_subjects"]
    assert draft["deadline"] == day_after.isoformat()
    assert draft["deadline_from_schedule"] is True


def test_list_homework_sorts_by_deadline_with_personal_schedule(owner_client) -> None:
    """sort_by=deadline: ближайший срок сверху, без срока — в конце.

    Срок берётся действующий для запрашивающего: задание без явной даты
    обгоняет явный срок, если у участника пара раньше.
    """
    near = _confirm_homework(owner_client, subject="Физика", description="near", deadline=(date.today() + timedelta(days=3)).isoformat())
    far = _confirm_homework(owner_client, subject="История", description="far", deadline=(date.today() + timedelta(days=9)).isoformat())
    tomorrow = date.today() + timedelta(days=1)
    personal = _add_personal_slot(owner_client, OWNER_TG_ID, weekday=tomorrow.weekday(), subject="Английский язык")
    assert personal.status_code == 200, personal.text
    floating = _confirm_homework(owner_client, subject="Английский язык", description="floating", deadline=None)
    undated = _confirm_homework(owner_client, subject="Биология", description="undated", deadline=None)

    response = owner_client.get(
        "/homework",
        params={"telegram_user_id": OWNER_TG_ID, "sort_by": "deadline"},
    )
    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["id"] for item in items] == [
        floating["id"],
        near["id"],
        far["id"],
        undated["id"],
    ]
    assert items[0]["deadline"] == tomorrow.isoformat()
    assert items[0]["deadline_from_schedule"] is True
    assert items[-1]["deadline"] is None

    # Дефолт не изменился: sort_by=subject идёт по предмету.
    default = owner_client.get(
        "/homework", params={"telegram_user_id": OWNER_TG_ID}
    )
    assert default.status_code == 200
    assert [item["subject"] for item in default.json()] == [
        "Английский язык",
        "Биология",
        "История",
        "Физика",
    ]

    invalid = owner_client.get(
        "/homework",
        params={"telegram_user_id": OWNER_TG_ID, "sort_by": "unknown"},
    )
    assert invalid.status_code == 422


# --- личные задания и матрица прав (Шаг 23.1) ---

MEMBER_TG_ID = 778


def _join_member(client: TestClient, member_tg: int = MEMBER_TG_ID) -> dict:
    """Владелец уже создан фикстурой owner_client — добавляем обычного участника."""
    group = client.get(
        "/groups/me", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    response = client.post(
        "/groups/join",
        json={
            "telegram_user_id": member_tg,
            "full_name": "Пётр",
            "invite_code": group["invite_code"],
        },
    )
    assert response.status_code == 200, response.text
    return group


def _confirm_as(
    client: TestClient,
    telegram_user_id: int,
    scope: str = "group",
    **overrides,
) -> dict:
    body = {
        "telegram_user_id": telegram_user_id,
        "raw_text": RAW_TEXT,
        "subject": PARSED.subject,
        "description": PARSED.description,
        "deadline": PARSED_DEADLINE.isoformat(),
        "scope": scope,
    }
    body.update(overrides)
    response = client.post("/homework", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _list_ids(client: TestClient, telegram_user_id: int, **params) -> list[int]:
    response = client.get(
        "/homework", params={"telegram_user_id": telegram_user_id, **params}
    )
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()]


def test_member_without_posting_permission_creates_only_personal_homework(
    owner_client,
) -> None:
    _join_member(owner_client)

    personal_draft = owner_client.post(
        "/homework/draft",
        json={
            "telegram_user_id": MEMBER_TG_ID,
            "raw_text": RAW_TEXT,
            "scope": "personal",
        },
    )
    assert personal_draft.status_code == 200, personal_draft.text

    group_draft = owner_client.post(
        "/homework/draft",
        json={
            "telegram_user_id": MEMBER_TG_ID,
            "raw_text": RAW_TEXT,
            "scope": "group",
        },
    )
    assert group_draft.status_code == 403

    personal = _confirm_as(owner_client, MEMBER_TG_ID, scope="personal")
    assert personal["is_personal"] is True
    assert personal["can_edit"] is True

    group_confirm = owner_client.post(
        "/homework",
        json={
            "telegram_user_id": MEMBER_TG_ID,
            "raw_text": RAW_TEXT,
            "subject": PARSED.subject,
            "description": PARSED.description,
            "deadline": PARSED_DEADLINE.isoformat(),
            "scope": "group",
        },
    )
    assert group_confirm.status_code == 403


def test_personal_homework_is_invisible_to_other_members(owner_client) -> None:
    _join_member(owner_client)
    personal = _confirm_as(owner_client, MEMBER_TG_ID, scope="personal")

    # Список: владелец не видит чужое личное ни в одном режиме.
    assert personal["id"] not in _list_ids(owner_client, OWNER_TG_ID)
    assert personal["id"] not in _list_ids(
        owner_client, OWNER_TG_ID, scope="personal"
    )
    # Владелец видит своё личное, но не чужое.
    assert personal["id"] in _list_ids(owner_client, MEMBER_TG_ID)
    assert _list_ids(owner_client, MEMBER_TG_ID, scope="personal") == [
        personal["id"]
    ]
    assert personal["id"] not in _list_ids(
        owner_client, MEMBER_TG_ID, scope="group"
    )

    # Поиск тоже не раскрывает чужое личное задание.
    owner_search = owner_client.get(
        "/homework/search",
        params={"telegram_user_id": OWNER_TG_ID, "q": "№1"},
    )
    assert owner_search.status_code == 200
    assert personal["id"] not in {item["id"] for item in owner_search.json()}
    member_search = owner_client.get(
        "/homework/search",
        params={"telegram_user_id": MEMBER_TG_ID, "q": "№1"},
    )
    assert member_search.status_code == 200
    assert personal["id"] in {item["id"] for item in member_search.json()}

    # Карточка, правка, удаление и отметка выполнения — 404 для чужого личного.
    assert (
        owner_client.get(
            f"/homework/{personal['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )
    assert (
        owner_client.patch(
            f"/homework/{personal['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
            json={"description": "взлом"},
        ).status_code
        == 404
    )
    assert (
        owner_client.delete(
            f"/homework/{personal['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )
    assert (
        owner_client.post(
            f"/homework/{personal['id']}/toggle-completion",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )
    # Владелец личного задания всё это может.
    assert (
        owner_client.post(
            f"/homework/{personal['id']}/toggle-completion",
            params={"telegram_user_id": MEMBER_TG_ID},
        ).status_code
        == 200
    )


def test_draft_dedup_ignores_foreign_personal_homework(
    owner_client, monkeypatch
) -> None:
    _join_member(owner_client)
    personal = _confirm_as(owner_client, MEMBER_TG_ID, scope="personal")

    seen: list[int] = []

    def fake_check_duplicate(raw_text, candidates):
        seen.extend(candidate["id"] for candidate in candidates)
        return personal["id"]

    monkeypatch.setattr(homework_router, "check_duplicate", fake_check_duplicate)

    draft = owner_client.post(
        "/homework/draft",
        json={"telegram_user_id": OWNER_TG_ID, "raw_text": RAW_TEXT},
    )

    assert draft.status_code == 200, draft.text
    # Чужое личное задание не попало даже в кандидаты дедупликации.
    assert personal["id"] not in seen
    assert draft.json()["is_duplicate"] is False


def test_response_flags_for_group_and_personal_homework(owner_client) -> None:
    _join_member(owner_client)
    group_item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    personal = _confirm_as(owner_client, MEMBER_TG_ID, scope="personal")

    assert group_item["is_personal"] is False
    assert group_item["can_edit"] is True

    owner_view = owner_client.get(
        "/homework", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    by_id = {item["id"]: item for item in owner_view}
    assert by_id[group_item["id"]]["can_edit"] is True
    assert personal["id"] not in by_id

    member_view = owner_client.get(
        "/homework", params={"telegram_user_id": MEMBER_TG_ID}
    ).json()
    by_id = {item["id"]: item for item in member_view}
    # Участник без права публикации видит групповое, но не может его править.
    assert by_id[group_item["id"]]["can_edit"] is False
    assert by_id[personal["id"]]["is_personal"] is True
    assert by_id[personal["id"]]["can_edit"] is True


def test_group_homework_edit_requires_posting_permission(owner_client) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    _join_member(owner_client)

    for method, url, body in (
        ("patch", f"/homework/{item['id']}", {"description": "правка"}),
        ("delete", f"/homework/{item['id']}", None),
    ):
        kwargs = {"params": {"telegram_user_id": MEMBER_TG_ID}}
        if body is not None:
            kwargs["json"] = body
        response = getattr(owner_client, method)(url, **kwargs)
        assert response.status_code == 403, response.text

    # Владелец выдаёт право публикации — участник может править и удалять.
    granted = owner_client.post(
        "/groups/members/permission",
        json={
            "requester_telegram_user_id": OWNER_TG_ID,
            "target_telegram_user_id": MEMBER_TG_ID,
            "can_post": True,
        },
    )
    assert granted.status_code == 200, granted.text

    patched = owner_client.patch(
        f"/homework/{item['id']}",
        params={"telegram_user_id": MEMBER_TG_ID},
        json={"description": "правка участника"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["description"] == "правка участника"
    assert patched.json()["can_edit"] is True

    deleted = owner_client.delete(
        f"/homework/{item['id']}",
        params={"telegram_user_id": MEMBER_TG_ID},
    )
    assert deleted.status_code == 204
    assert (
        owner_client.get(
            f"/homework/{item['id']}",
            params={"telegram_user_id": OWNER_TG_ID},
        ).status_code
        == 404
    )


def test_patch_homework_edits_fields_and_recalculates_floating_deadline(
    owner_client,
) -> None:
    # Общее расписание: физика по средам.
    added = owner_client.post(
        "/schedule",
        json={
            "telegram_user_id": OWNER_TG_ID,
            "weekday": 2,
            "subject": "Физика",
        },
    )
    assert added.status_code == 200, added.text

    item = _confirm_as(
        owner_client,
        OWNER_TG_ID,
        scope="group",
        subject="Математика",
        deadline=None,
    )
    assert item["deadline"] is None

    # Смена описания не трогает срок.
    patched = owner_client.patch(
        f"/homework/{item['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
        json={"description": "Новое описание"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["description"] == "Новое описание"
    assert patched.json()["deadline"] is None

    # Ручная дата выключает плавающий режим.
    manual = owner_client.patch(
        f"/homework/{item['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
        json={"deadline": "2026-12-31"},
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["deadline"] == "2026-12-31"
    assert manual.json()["deadline_from_schedule"] is False

    # Явный null снимает срок.
    cleared = owner_client.patch(
        f"/homework/{item['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
        json={"deadline": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["deadline"] is None

    # Пустое описание — 422, а не «пустая строка».
    blank = owner_client.patch(
        f"/homework/{item['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
        json={"description": "   "},
    )
    assert blank.status_code == 422

    # Смена предмета у плавающего задания пересчитывает срок по новому предмету.
    floating = _confirm_as(
        owner_client,
        OWNER_TG_ID,
        scope="group",
        subject="Математика",
        deadline=None,
    )
    moved = owner_client.patch(
        f"/homework/{floating['id']}",
        params={"telegram_user_id": OWNER_TG_ID},
        json={"subject": "Физика"},
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["subject"] == "Физика"
    assert body["deadline_from_schedule"] is True

    today = date.today()
    days_ahead = (2 - today.weekday()) % 7 or 7
    assert body["deadline"] == (today + timedelta(days=days_ahead)).isoformat()


# --- правка ДЗ через LLM: текст → patch → preview (Шаг 29.6a) ---

EDIT_RAW_TEXT = "перенеси срок на 20 декабря и добавь в описание упражнение 7"


@pytest.fixture
def edit_parser(monkeypatch):
    """Мок parse_homework_edit: возвращает заданный patch и пишет вызовы."""

    def apply(patch: HomeworkEditPatch, calls: list | None = None):
        recorded = calls if calls is not None else []

        def fake(
            raw_text, current, clarifications=None, today=None, known_subjects=None
        ):
            recorded.append(
                {
                    "raw_text": raw_text,
                    "current": current,
                    "clarifications": clarifications,
                    "today": today,
                    "known_subjects": known_subjects,
                }
            )
            return patch

        monkeypatch.setattr(homework_router, "parse_homework_edit", fake)
        return recorded

    return apply


def _edit_draft(
    client: TestClient,
    homework_id: int,
    raw_text: str = EDIT_RAW_TEXT,
    clarifications: list[str] | None = None,
):
    body: dict = {"telegram_user_id": OWNER_TG_ID, "raw_text": raw_text}
    if clarifications is not None:
        body["clarifications"] = clarifications
    return client.post(
        f"/homework/{homework_id}/edit-draft",
        params={"telegram_user_id": OWNER_TG_ID},
        json=body,
    )


def _field_map(body: dict) -> dict[str, dict]:
    return {field["field"]: field for field in body["fields"]}


def test_edit_draft_returns_subject_change(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(subject="Физика"))

    response = _edit_draft(owner_client, item["id"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["homework_id"] == item["id"]
    assert body["has_changes"] is True
    assert body["needs_clarification"] is False
    assert body["clarification_question"] is None
    fields = _field_map(body)
    assert set(fields) == {"subject"}
    assert fields["subject"] == {
        "field": "subject",
        "before": "Математика",
        "after": "Физика",
    }


def test_edit_draft_returns_description_and_deadline_changes(
    owner_client, edit_parser
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    new_deadline = date.today() + timedelta(days=7)
    edit_parser(
        HomeworkEditPatch(
            description="Стр. 10, №5 и №6",
            deadline=new_deadline,
        )
    )

    body = _edit_draft(owner_client, item["id"]).json()

    fields = _field_map(body)
    assert set(fields) == {"description", "deadline"}
    assert fields["description"]["before"] == PARSED.description
    assert fields["description"]["after"] == "Стр. 10, №5 и №6"
    assert fields["deadline"]["before"] == PARSED_DEADLINE.isoformat()
    assert fields["deadline"]["after"] == new_deadline.isoformat()
    assert body["has_changes"] is True


def test_edit_draft_returns_several_changes_at_once(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    new_deadline = date.today() + timedelta(days=10)
    edit_parser(
        HomeworkEditPatch(
            subject="Физика",
            description="Новое описание",
            deadline=new_deadline,
        )
    )

    fields = _field_map(_edit_draft(owner_client, item["id"]).json())

    assert set(fields) == {"subject", "description", "deadline"}
    assert fields["subject"]["after"] == "Физика"
    assert fields["description"]["after"] == "Новое описание"
    assert fields["deadline"]["after"] == new_deadline.isoformat()


def test_edit_draft_empty_patch_has_no_changes(
    owner_client, edit_parser, session_factory
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    before = _counts(session_factory)
    edit_parser(HomeworkEditPatch())

    body = _edit_draft(owner_client, item["id"]).json()

    assert body["fields"] == []
    assert body["has_changes"] is False
    assert body["needs_clarification"] is False
    assert _counts(session_factory) == before


def test_edit_draft_drops_fields_equal_to_current(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    # Модель вернула все поля, но значения совпадают с текущими.
    edit_parser(
        HomeworkEditPatch(
            subject="Математика",
            description=PARSED.description,
            deadline=PARSED_DEADLINE,
        )
    )

    body = _edit_draft(owner_client, item["id"]).json()

    assert body["fields"] == []
    assert body["has_changes"] is False


def test_edit_draft_clarification_has_no_partial_patch(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(
        HomeworkEditPatch(
            subject="Физика",
            needs_clarification=True,
            clarification_question="Срок перенести на какую дату?",
        )
    )

    body = _edit_draft(owner_client, item["id"]).json()

    assert body["fields"] == []
    assert body["has_changes"] is False
    assert body["needs_clarification"] is True
    assert body["clarification_question"] == "Срок перенести на какую дату?"
    # Задание не изменилось.
    refreshed = owner_client.get(
        f"/homework/{item['id']}", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    assert refreshed["subject"] == "Математика"


def test_edit_draft_blank_description_is_not_applied(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(description="   "))

    body = _edit_draft(owner_client, item["id"]).json()

    assert body["fields"] == []
    assert body["has_changes"] is False


def test_edit_draft_blank_subject_is_not_applied(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(subject="  "))

    body = _edit_draft(owner_client, item["id"]).json()

    assert body["fields"] == []
    assert body["has_changes"] is False


def test_edit_draft_null_deadline_removes_it(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(deadline=None))

    fields = _field_map(_edit_draft(owner_client, item["id"]).json())

    assert set(fields) == {"deadline"}
    assert fields["deadline"]["before"] == PARSED_DEADLINE.isoformat()
    assert fields["deadline"]["after"] is None


def test_edit_draft_deadline_from_schedule_has_no_invented_date(
    owner_client, edit_parser
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(deadline_from_schedule=True))

    body = _edit_draft(owner_client, item["id"]).json()
    fields = _field_map(body)

    assert fields["deadline_from_schedule"] == {
        "field": "deadline_from_schedule",
        "before": False,
        "after": True,
    }
    # Явный срок снимается, но выдуманной даты «по расписанию» нет.
    assert fields["deadline"] == {
        "field": "deadline",
        "before": PARSED_DEADLINE.isoformat(),
        "after": None,
    }


def test_edit_draft_of_schedule_based_item_shows_no_date(
    owner_client, edit_parser
) -> None:
    # Задание без явного срока: срок плавающий (по расписанию).
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group", deadline=None)
    assert item["deadline"] is None
    edit_parser(HomeworkEditPatch(deadline_from_schedule=False))

    fields = _field_map(_edit_draft(owner_client, item["id"]).json())

    assert set(fields) == {"deadline_from_schedule"}
    assert fields["deadline_from_schedule"]["before"] is True
    assert fields["deadline_from_schedule"]["after"] is False


def test_edit_draft_does_not_write_anything(
    owner_client, edit_parser, session_factory
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    before = _counts(session_factory)

    # Новый предмет и новый срок: черновик не должен создать предмет.
    edit_parser(
        HomeworkEditPatch(subject="Астрономия", description="Новое", deadline=None)
    )
    response = _edit_draft(owner_client, item["id"])

    assert response.status_code == 200, response.text
    assert _counts(session_factory) == before

    refreshed = owner_client.get(
        f"/homework/{item['id']}", params={"telegram_user_id": OWNER_TG_ID}
    ).json()
    assert refreshed["subject"] == "Математика"
    assert refreshed["description"] == PARSED.description
    assert refreshed["deadline"] == PARSED_DEADLINE.isoformat()


def test_edit_draft_group_homework_requires_posting_permission(
    owner_client, edit_parser
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    _join_member(owner_client)
    edit_parser(HomeworkEditPatch(description="правка участника"))

    response = owner_client.post(
        f"/homework/{item['id']}/edit-draft",
        params={"telegram_user_id": MEMBER_TG_ID},
        json={"telegram_user_id": MEMBER_TG_ID, "raw_text": "смени описание"},
    )

    assert response.status_code == 403, response.text


def test_edit_draft_unknown_homework_returns_404(owner_client, edit_parser) -> None:
    edit_parser(HomeworkEditPatch(description="что-то"))

    response = _edit_draft(owner_client, 99_999)

    assert response.status_code == 404, response.text


def test_edit_draft_foreign_personal_homework_returns_404(
    owner_client, edit_parser
) -> None:
    _join_member(owner_client)
    personal = _confirm_as(owner_client, MEMBER_TG_ID, scope="personal")
    edit_parser(HomeworkEditPatch(description="чужое личное"))

    response = _edit_draft(owner_client, personal["id"])

    assert response.status_code == 404, response.text


def test_edit_draft_blank_text_returns_400(owner_client, edit_parser) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    edit_parser(HomeworkEditPatch(description="что-то"))

    response = _edit_draft(owner_client, item["id"], raw_text="   ")

    assert response.status_code == 400, response.text


def test_edit_draft_maps_llm_unavailable_to_503(owner_client, monkeypatch) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")

    def boom(*args, **kwargs):
        raise LLMUnavailableError("Gemini is down")

    monkeypatch.setattr(homework_router, "parse_homework_edit", boom)

    response = _edit_draft(owner_client, item["id"])

    assert response.status_code == 503, response.text


def test_edit_draft_maps_llm_parsing_error_to_502(owner_client, monkeypatch) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")

    def boom(*args, **kwargs):
        raise LLMParsingError("{bad json", "LLM response failed validation")

    monkeypatch.setattr(homework_router, "parse_homework_edit", boom)

    response = _edit_draft(owner_client, item["id"])

    assert response.status_code == 502, response.text


def test_edit_draft_llm_errors_write_nothing(
    owner_client, monkeypatch, session_factory
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    before = _counts(session_factory)

    def boom(*args, **kwargs):
        raise LLMUnavailableError("Gemini is down")

    monkeypatch.setattr(homework_router, "parse_homework_edit", boom)

    assert _edit_draft(owner_client, item["id"]).status_code == 503
    assert _counts(session_factory) == before


def test_edit_draft_passes_current_state_and_clarifications(
    owner_client, edit_parser
) -> None:
    item = _confirm_as(owner_client, OWNER_TG_ID, scope="group")
    calls = edit_parser(HomeworkEditPatch(description="Новое"))

    _edit_draft(
        owner_client,
        item["id"],
        raw_text="поправь описание",
        clarifications=["второй абзац"],
    )

    assert calls[0]["raw_text"] == "поправь описание"
    assert calls[0]["clarifications"] == ["второй абзац"]
    assert calls[0]["current"] == {
        "subject": "Математика",
        "description": PARSED.description,
        "deadline": PARSED_DEADLINE,
        "deadline_from_schedule": False,
    }
    assert calls[0]["today"] == date.today()
    assert "Математика" in calls[0]["known_subjects"]
