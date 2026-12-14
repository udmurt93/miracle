"""Тонкий HTTP-клиент бота к FastAPI-бэкенду Miracle.

Все вызовы к бэкенду идут отсюда: хендлеры бота не должны сами собирать
URL и разбирать ответы. На любой не-2xx ответ (кроме явно ожидаемых,
см. ниже) поднимается ApiError — тихо глотать ошибки нельзя.
"""

from __future__ import annotations

from typing import Literal

import httpx

from bot.config import settings


# Платформа пользователя: с Шага 27.3 один клиент обслуживает Telegram-бота
# (legacy `telegram_user_id`) и VK-бота (`vk_user_id`). Дефолт сохраняет
# прежний контракт вызовов один-в-один.
Platform = Literal["telegram", "vk"]


def _platform_id_key(platform: Platform) -> str:
    """Имя поля идентификатора для платформы."""
    return "vk_user_id" if platform == "vk" else "telegram_user_id"


def _identity_param(user_id: int, platform: Platform) -> dict:
    """Query-параметр идентификатора: `telegram_user_id` или `vk_user_id`."""
    return {_platform_id_key(platform): user_id}


def _identity_body(
    prefix: str, user_id: int, platform: Platform
) -> dict:
    """Поле идентификатора в JSON-теле (`requester_`/`target_` + ключ)."""
    return {f"{prefix}{_platform_id_key(platform)}": user_id}


_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    """Общий httpx-клиент на всё время работы бота (ленивый, переиспользуемый).

    Заводить клиент на каждый запрос нельзя: httpx при инициализации строит
    SSL-контекст (`load_verify_locations`), что на Windows стоит больше
    секунды. Плюс переиспользование даёт пул соединений.
    """
    global _client
    if _client is None or _client.is_closed:
        # trust_env=False: не пускать запросы к локальному бэкенду через системный
        # прокси Windows (v2ray/VPN), который не умеет резолвить localhost.
        # timeout 30s: парсинг ДЗ через Gemini занимает 5-15 секунд, дефолтные 5s
        # приводили к httpx.ReadTimeout и заглушке «Сервис временно недоступен».
        _client = httpx.AsyncClient(
            base_url=settings.backend_url,
            trust_env=False,
            timeout=httpx.Timeout(30.0, connect=5.0),
        )
    return _client


async def close_client() -> None:
    """Закрыть общий клиент — вызвать при остановке бота."""
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


class ApiError(Exception):
    """Ошибка ответа бэкенда: HTTP-статус и человекочитаемая причина.

    `status_code` нужен вызывающему коду, чтобы различать ожидаемые кейсы
    (например, 409 «уже в группе» или 403 «нет права публиковать»).
    """

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Backend API error {status_code}: {detail}")


def _extract_detail(response: httpx.Response) -> str:
    """Достать поле "detail" из тела ответа FastAPI, иначе — текст целиком."""
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict) and "detail" in body:
        return str(body["detail"])
    return response.text


async def _request(
    method: str,
    path: str,
    *,
    allowed_statuses: tuple[int, ...] = (),
    **kwargs,
) -> httpx.Response:
    """Выполнить запрос и вернуть ответ.

    ApiError поднимается для любого не-2xx ответа, кроме перечисленных в
    `allowed_statuses` — их вызывающий код обрабатывает сам (404 «не в
    группе» и подобные ожидаемые случаи).

    При заданном `INTERNAL_API_SECRET` заголовок `X-Internal-Secret` уходит
    со ВСЕМИ запросами, а не только с сервисными эндпоинтами рассылки: бот
    остаётся рабочим клиентом, даже когда legacy-авторизация по
    `telegram_user_id` закрыта на бэкенде. Явно переданные заголовки не
    перетираются.
    """
    had_headers = "headers" in kwargs
    headers = dict(kwargs.pop("headers", None) or {})
    for name, value in _internal_headers().items():
        headers.setdefault(name, value)
    if had_headers or headers:
        kwargs["headers"] = headers

    client = get_client()
    if method == "GET":
        response = await client.get(path, **kwargs)
    elif method == "POST":
        response = await client.post(path, **kwargs)
    elif method == "PATCH":
        response = await client.patch(path, **kwargs)
    elif method == "DELETE":
        response = await client.delete(path, **kwargs)
    else:  # pragma: no cover — защита от опечатки в вызове
        raise ValueError(f"Unsupported HTTP method: {method}")

    if not response.is_success and response.status_code not in allowed_statuses:
        raise ApiError(response.status_code, _extract_detail(response))
    return response


async def ping_backend() -> bool:
    """GET /health — True, если бэкенд отвечает.

    Это проверка на старте бота: и сетевая ошибка, и любой не-2xx ответ дают
    False, чтобы недоступный бэкенд не мешал боту запуститься.
    """
    try:
        response = await get_client().get("/health")
    except httpx.HTTPError:
        return False
    return response.is_success


async def register_user(
    telegram_user_id: int,
    full_name: str | None = None,
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /users/register — создать/обновить пользователя без группы."""
    response = await _request(
        "POST",
        "/users/register",
        json={
            **_identity_body("", telegram_user_id, platform),
            "full_name": full_name,
        },
    )
    return response.json()


async def update_profile(
    telegram_user_id: int,
    *,
    first_name: str | None = None,
    username: str | None = None,
    platform: Platform = "telegram",
) -> dict:
    """PATCH /users/me — синхронизировать имя и @username из платформы.

    Вызывается лёгким middleware при каждом апдейте, но реальный запрос
    уходит только при первом появлении профиля в процессе или его изменении.
    """
    response = await _request(
        "PATCH",
        "/users/me",
        params=_identity_param(telegram_user_id, platform),
        json={"first_name": first_name, "username": username},
    )
    return response.json()


async def create_group(
    telegram_user_id: int,
    full_name: str | None = None,
    *,
    name: str | None = None,
    platform: Platform = "telegram",
) -> dict:
    """POST /groups — создать группу; 409, если юзер уже состоит в группе.

    `name` (Шаг 27.3) — название группы, которое спрашивает VK-бот. None
    сохраняет прежнее поведение Telegram-бота: группа без названия.
    """
    payload = _identity_body("", telegram_user_id, platform)
    payload["full_name"] = full_name
    if name is not None:
        payload["name"] = name
    response = await _request("POST", "/groups", json=payload)
    return response.json()


async def join_group(
    telegram_user_id: int,
    full_name: str | None = None,
    invite_code: str = "",
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /groups/join — вступить по инвайт-коду; 404 при неверном коде."""
    response = await _request(
        "POST",
        "/groups/join",
        json={
            **_identity_body("", telegram_user_id, platform),
            "invite_code": invite_code,
            "full_name": full_name,
        },
    )
    return response.json()


async def get_my_group(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> dict | None:
    """GET /groups/me — группа пользователя; None, если он ещё не в группе."""
    response = await _request(
        "GET",
        "/groups/me",
        params=_identity_param(telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


async def get_group_qr(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> bytes | None:
    """GET /groups/me/qr — PNG QR-кода приглашения; None, если нет группы."""
    response = await _request(
        "GET",
        "/groups/me/qr",
        params=_identity_param(telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.content


async def leave_group(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> bool:
    """POST /groups/leave — выйти из группы. True при успехе, False при 404."""
    response = await _request(
        "POST",
        "/groups/leave",
        json=_identity_body("", telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    return response.status_code == 200


async def regenerate_invite_code(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> dict:
    """POST /groups/invite-code/regenerate — новый код (только владелец)."""
    response = await _request(
        "POST",
        "/groups/invite-code/regenerate",
        json=_identity_body("", telegram_user_id, platform),
    )
    return response.json()


async def list_members(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> list[dict] | None:
    """GET /groups/members — состав группы; None, если юзера нет в группе.

    ApiError 403 (запросивший не владелец) пробрасывается как есть: хендлер
    сам решает, что показать.
    """
    response = await _request(
        "GET",
        "/groups/members",
        params=_identity_param(telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


async def set_member_permission(
    requester_id: int,
    target_id: int,
    can_post: bool,
    *,
    platform: Platform = "telegram",
    target_platform: Platform | None = None,
) -> dict:
    """POST /groups/members/permission — владелец меняет право участника.

    `platform` — платформа запрашивающего, `target_platform` — участника.
    В VK-группе владелец может управлять и Telegram-участником, поэтому
    платформы цели и запрашивающего независимы.
    """
    target_platform = target_platform or platform
    response = await _request(
        "POST",
        "/groups/members/permission",
        json={
            **_identity_body("requester_", requester_id, platform),
            **_identity_body("target_", target_id, target_platform),
            "can_post": can_post,
        },
    )
    return response.json()


async def remove_member(
    requester_id: int,
    target_id: int,
    *,
    platform: Platform = "telegram",
    target_platform: Platform | None = None,
) -> dict:
    """POST /groups/members/remove — владелец удаляет участника из группы."""
    target_platform = target_platform or platform
    response = await _request(
        "POST",
        "/groups/members/remove",
        json={
            **_identity_body("requester_", requester_id, platform),
            **_identity_body("target_", target_id, target_platform),
        },
    )
    return response.json()


async def transfer_owner(
    requester_id: int,
    target_id: int,
    *,
    platform: Platform = "telegram",
    target_platform: Platform | None = None,
) -> dict:
    """POST /groups/owner — владелец передаёт группу выбранному участнику."""
    target_platform = target_platform or platform
    response = await _request(
        "POST",
        "/groups/owner",
        json={
            **_identity_body("requester_", requester_id, platform),
            **_identity_body("target_", target_id, target_platform),
        },
    )
    return response.json()


async def set_policy(
    requester_id: int, policy: str, *, platform: Platform = "telegram"
) -> dict:
    """POST /groups/policy — владелец меняет политику публикации."""
    response = await _request(
        "POST",
        "/groups/policy",
        json={
            **_identity_body("requester_", requester_id, platform),
            "policy": policy,
        },
    )
    return response.json()


async def draft_homework(
    telegram_user_id: int,
    raw_text: str,
    clarifications: list[str] | None = None,
    scope: str = "group",
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /homework/draft — разобрать ДЗ, НЕ записывая его в базу.

    Черновик возвращается боту для подтверждения: subject, description,
    deadline, needs_clarification, clarification_question, is_duplicate,
    duplicate_description. Уточнения — предыдущие сообщения пользователя к
    тому же заданию (повторный разбор).

    `scope` (Шаг 23.2) — область будущего задания: `group` (нужно право
    публикации, иначе 403) или `personal` (личное задание, доступно любому
    участнику). Дефолт `group` сохраняет прежний контракт вызова.
    """
    response = await _request(
        "POST",
        "/homework/draft",
        json={
            **_identity_body("", telegram_user_id, platform),
            "raw_text": raw_text,
            "clarifications": clarifications or [],
            "scope": scope,
        },
    )
    return response.json()


async def draft_homework_edit(
    telegram_user_id: int,
    homework_id: int,
    raw_text: str,
    clarifications: list[str] | None = None,
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /homework/{id}/edit-draft — разобрать правку, НЕ записывая в БД.

    Ответ содержит только изменённые поля (`fields`), признаки `has_changes`
    и `needs_clarification`, а также один уточняющий вопрос. Применение —
    существующим `update_homework`: бот сам собирает PATCH из `fields`.
    """
    response = await _request(
        "POST",
        f"/homework/{homework_id}/edit-draft",
        json={
            **_identity_body("", telegram_user_id, platform),
            "raw_text": raw_text,
            "clarifications": clarifications or [],
        },
    )
    return response.json()


async def save_homework(
    telegram_user_id: int,
    raw_text: str,
    subject: str | None,
    description: str | None,
    deadline: str | None,
    duplicate_of_id: int | None = None,
    attachments: list[dict] | None = None,
    deadline_from_schedule: bool = False,
    scope: str = "group",
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /homework — сохранить подтверждённый черновик.

    LLM на бэкенде не вызывается: сохраняется ровно то, что подтвердил
    пользователь. `duplicate_of_id` — id уже существующего задания: если он
    передан, бэкенд вернёт его же с `is_duplicate=True` и новую запись не
    создаст.

    `deadline_from_schedule` — флаг из черновика: срок посчитан по расписанию,
    а не назван пользователем. Бэкенд хранит его вместе с заданием, чтобы срок
    пересчитывался от даты создания по расписанию каждого участника, а не
    замирал на дате подтверждения.

    `attachments` — список `{"telegram_file_id": ..., "file_type": ...}`
    (`photo`/`document`), приложенный к черновику в боте. Пустое значение
    отправляется явным `[]`: бэкенд принимает поле как необязательное, но
    явный список читается однозначно.

    `scope` (Шаг 23.2) — `group` (по умолчанию, нужно право публикации) или
    `personal` (личное задание участника).
    """
    response = await _request(
        "POST",
        "/homework",
        json={
            **_identity_body("", telegram_user_id, platform),
            "raw_text": raw_text,
            "subject": subject,
            "description": description,
            "deadline": deadline,
            "duplicate_of_id": duplicate_of_id,
            "deadline_from_schedule": deadline_from_schedule,
            "attachments": attachments or [],
            "scope": scope,
        },
    )
    return response.json()


async def download_attachment(
    telegram_user_id: int,
    attachment_id: int,
    *,
    platform: Platform = "telegram",
) -> tuple[bytes, str | None] | None:
    """GET /attachments/{id} — байты файла и его MIME.

    None — вложения нет или оно недоступно этому пользователю (404: чужая
    группа, старое вложение без файла, файл удалён с диска). Остальные
    не-2xx ответы поднимаются как `ApiError`: это настоящий сбой, а не
    «файла нет».
    """
    response = await _request(
        "GET",
        f"/attachments/{attachment_id}",
        params=_identity_param(telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None

    mime_type = response.headers.get("content-type")
    if mime_type:
        # Убираем параметры вроде `; charset=utf-8`.
        mime_type = mime_type.split(";", 1)[0].strip() or None
    return response.content, mime_type


async def get_homework(
    telegram_user_id: int, homework_id: int, *, platform: Platform = "telegram"
) -> dict | None:
    """GET /homework/{id} — одно задание со вложениями; None, если его нет.

    404 приходит и на несуществующее задание, и на задание чужой группы: бэкенд
    намеренно не различает эти случаи, поэтому и бот не различает.
    """
    response = await _request(
        "GET",
        f"/homework/{homework_id}",
        params=_identity_param(telegram_user_id, platform),
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


async def update_homework(
    telegram_user_id: int,
    homework_id: int,
    fields: dict,
    *,
    platform: Platform = "telegram",
) -> dict:
    """PATCH /homework/{id} — частично изменить задание (Шаг 23.2).

    `fields` уходит в JSON КАК ЕСТЬ, вместе с ключами со значением `None`:
    бэкенд смотрит не на значение, а на факт передачи поля, поэтому именно
    `{"deadline": None}` снимает срок, а `{"subject": None}` — предмет.
    Фильтровать None здесь нельзя — это сломало бы сброс.

    404 — задания нет или оно чужое личное, 403 — групповое без права
    публикации, 422 — пустое описание. Всё это `ApiError` для хендлера.
    """
    response = await _request(
        "PATCH",
        f"/homework/{homework_id}",
        params=_identity_param(telegram_user_id, platform),
        json=fields,
    )
    return response.json()


async def delete_homework(
    telegram_user_id: int, homework_id: int, *, platform: Platform = "telegram"
) -> bool:
    """DELETE /homework/{id} — удалить задание вместе с вложениями.

    True при успехе (бэкенд отвечает 204 без тела). 404 (нет задания или оно
    чужое личное) и 403 (групповое без права публикации) — `ApiError`.
    """
    response = await _request(
        "DELETE",
        f"/homework/{homework_id}",
        params=_identity_param(telegram_user_id, platform),
    )
    return response.is_success


async def add_attachment(
    telegram_user_id: int,
    homework_id: int,
    attachment: dict,
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /homework/{id}/attachments — добавить вложение к заданию.

    `attachment` — `{telegram_file_id}` и/или `{file_base64, filename,
    mime_type}` плюс `file_type` (`photo`/`document`). Лимит 5 файлов и
    права проверяет бэкенд: 400 (лимит/формат), 403, 404 — `ApiError`.
    """
    payload = dict(attachment)
    payload.update(_identity_body("", telegram_user_id, platform))
    response = await _request(
        "POST",
        f"/homework/{homework_id}/attachments",
        json=payload,
    )
    return response.json()


async def delete_attachment(
    telegram_user_id: int,
    attachment_id: int,
    *,
    platform: Platform = "telegram",
) -> bool:
    """DELETE /attachments/{id} — удалить вложение задания (Шаг 23.2).

    True при успехе (204). 404 — вложения нет / оно чужое личное, 403 —
    групповое задание без права публикации.
    """
    response = await _request(
        "DELETE",
        f"/attachments/{attachment_id}",
        params=_identity_param(telegram_user_id, platform),
    )
    return response.is_success


async def list_homework(
    telegram_user_id: int,
    include_archived: bool = False,
    sort_by: str | None = None,
    scope: str | None = None,
    *,
    platform: Platform = "telegram",
) -> list[dict] | None:
    """GET /homework — список ДЗ группы; None, если юзер ещё не в группе.

    Без `include_archived` бэкенд сам скрывает архив (просрочка больше 7 дней),
    поэтому флаг передаётся всегда явно: так запрос читается однозначно и не
    зависит от значения по умолчанию на другой стороне.

    `sort_by` (Шаг 19) — вид порядка: `deadline` (по срочности) или `subject`.
    При None параметр не отправляется вовсе — запрос идентичен прежнему.

    `scope` (Шаг 23.2) — `all` / `group` / `personal`. При None параметр не
    отправляется: бэкенд отдаст свой дефолт `all`.
    """
    params: dict = {
        **_identity_param(telegram_user_id, platform),
        "include_archived": include_archived,
    }
    if sort_by is not None:
        params["sort_by"] = sort_by
    if scope is not None:
        params["scope"] = scope
    response = await _request(
        "GET",
        "/homework",
        params=params,
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


async def search_homework(
    telegram_user_id: int,
    query: str,
    *,
    platform: Platform = "telegram",
) -> list[dict] | None:
    """GET /homework/search — поиск по предмету и описанию всех заданий группы.

    None, если юзера нет или он ещё не в группе (404). Пустой запрос бэкенд
    отвергает 400 — это ошибка вызывающего кода, поэтому она летит как
    ApiError, а не превращается в пустой список.
    """
    response = await _request(
        "GET",
        "/homework/search",
        params={
            **_identity_param(telegram_user_id, platform),
            "q": query,
        },
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


async def toggle_completion(
    homework_id: int,
    telegram_user_id: int,
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /homework/{id}/toggle-completion — переключить отметку выполнения."""
    response = await _request(
        "POST",
        f"/homework/{homework_id}/toggle-completion",
        params=_identity_param(telegram_user_id, platform),
    )
    return response.json()


async def list_schedule(
    telegram_user_id: int,
    scope: str = "effective",
    *,
    platform: Platform = "telegram",
) -> list[dict] | None:
    """GET /schedule — расписание в выбранной области; None, если юзера нет в группе.

    Читать расписание может любой участник: слоты нужны всем, как и список ДЗ.
    `scope="effective"` (по умолчанию) — что реально действует у участника
    (личное → общее), `"group"` — только общее, `"personal"` — только личное.
    """
    response = await _request(
        "GET",
        "/schedule",
        params={
            **_identity_param(telegram_user_id, platform),
            "scope": scope,
        },
        allowed_statuses=(404,),
    )
    if response.status_code == 404:
        return None
    return response.json()


# Детали пары (Шаг 22.1): необязательные поля, которые бот не показывает в
# тексте, но обязан сохранять при подтверждении импорта — иначе Mini App
# потеряет время/аудиторию/преподавателя, распознанные моделью.
SLOT_DETAIL_FIELDS = ("lesson_number", "lesson_time", "room", "teacher")


def _slot_payload(slot: dict) -> dict:
    """Слот для JSON: день/предмет/тип недели + заданные детали пары.

    Пустые детали не отправляются вовсе: бэкенд трактует отсутствие поля как
    None, а `""` в `lesson_time` выглядел бы в Mini App пустой строкой.
    """
    payload: dict = {
        "weekday": slot.get("weekday"),
        "subject": slot.get("subject"),
        "week_type": slot.get("week_type") or "every",
    }
    for field in SLOT_DETAIL_FIELDS:
        value = slot.get(field)
        if value not in (None, ""):
            payload[field] = value
    return payload


async def add_schedule_entry(
    telegram_user_id: int,
    weekday: int,
    subject: str,
    week_type: str = "every",
    scope: str = "group",
    *,
    lesson_number: int | None = None,
    lesson_time: str | None = None,
    room: str | None = None,
    teacher: str | None = None,
    platform: Platform = "telegram",
) -> dict:
    """POST /schedule — добавить предмет в день недели.

    `week_type` — тип недели слота: `every` (каждую неделю), `odd` (только
    нечётная) или `even` (только чётная). В режиме одной недели бэкенд
    отвечает 400 на `odd`/`even`: такой слот не учитывался бы в сроках.

    Только владелец: 403 пробрасывается как есть. 400 — имя предмета из одних
    пробелов или `odd`/`even` в режиме `weekly`, 404 — юзера нет / он не в группе.

    `scope="group"` — общее расписание (только владелец, дефолт),
    `"personal"` — своё личное расписание (любой участник).

    Детали пары (`lesson_number`/`lesson_time`/`room`/`teacher`, Шаг 22.1)
    необязательны: None-поля в JSON не попадают.
    """
    payload = {
        **_identity_body("", telegram_user_id, platform),
        "weekday": weekday,
        "subject": subject,
        "week_type": week_type,
        "scope": scope,
    }
    details = {
        "lesson_number": lesson_number,
        "lesson_time": lesson_time,
        "room": room,
        "teacher": teacher,
    }
    payload.update(
        {field: value for field, value in details.items() if value is not None}
    )
    response = await _request("POST", "/schedule", json=payload)
    return response.json()


async def set_schedule_mode(
    telegram_user_id: int,
    schedule_mode: str,
    current_week_parity: str | None = None,
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /schedule/mode — переключить режим расписания (только владелец).

    `current_week_parity` обязателен при первом включении `biweekly` (иначе 400:
    бэкенду не от чего отсчитывать чётность). Ответ — `{schedule_mode,
    current_week_parity}` с уже вычисленной чётностью идущей недели.
    403/404/400 пробрасываются как `ApiError`.
    """
    response = await _request(
        "POST",
        "/schedule/mode",
        json={
            **_identity_body("", telegram_user_id, platform),
            "schedule_mode": schedule_mode,
            "current_week_parity": current_week_parity,
        },
    )
    return response.json()


async def delete_schedule_entry(
    telegram_user_id: int,
    entry_id: int,
    scope: str = "group",
    *,
    platform: Platform = "telegram",
) -> dict:
    """POST /schedule/delete — удалить слот своей области.

    `scope="group"` — общее расписание (только владелец, дефолт),
    `"personal"` — своё личное расписание (любой участник).

    403 — не владелец (для group), 404 — слота нет, он из чужой группы или
    относится к другой области (для запросившего это одно и то же).
    """
    response = await _request(
        "POST",
        "/schedule/delete",
        json={
            **_identity_body("", telegram_user_id, platform),
            "entry_id": entry_id,
            "scope": scope,
        },
    )
    return response.json()


async def copy_personal_schedule(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> list[dict]:
    """POST /schedule/personal/copy — скопировать общее расписание в своё.

    Пустое общее расписание бэкенд отклоняет 400: копировать нечего, и молча
    стирать личное было бы неожиданно. 400/404 поднимаются как `ApiError` —
    хендлер сам решает, что показать.
    """
    response = await _request(
        "POST",
        "/schedule/personal/copy",
        json=_identity_body("", telegram_user_id, platform),
    )
    return response.json()


async def draft_schedule(
    telegram_user_id: int,
    scope: str = "group",
    *,
    raw_text: str | None = None,
    file_base64: str | None = None,
    filename: str | None = None,
    mime_type: str | None = None,
    fixed_weekday: int | None = None,
    files: list[dict] | None = None,
    platform: Platform = "telegram",
) -> dict:
    """POST /schedule/draft — распознать расписание из текста и/или файлов.

    В БД ничего не пишется: бэкенд только разбирает источник и возвращает
    `{slots, new_subjects, schedule_mode}`, чтобы бот показал предпросмотр.
    Источник ровно один — либо `raw_text`, либо `file_base64` (+ `filename`,
    `mime_type`); не-None поля уходят в запросе, остальные не отправляются.

    `files` (Шаг 22.2) — несколько файлов одного расписания (альбом фото или
    пачка таблиц): список `{"file_base64", "filename", "mime_type"}`. Старые
    одиночные поля оставлены для обратной совместимости: бэкенд трактует их
    как список из одного файла.

    `fixed_weekday` (Шаг 19) — быстрое заполнение конкретного дня: бэкенд
    принудительно выставляет этот день недели всем распознанным предметам.
    При None поле не отправляется вовсе.

    Таймаут увеличен: мультимодальный разбор фото занимает до 30 секунд, и
    дефолтных 30 s клиента не хватает на границе.

    400 (не разобрался источник), 403 (не владелец), 404 (нет группы),
    413 (файл больше 10 МБ), 502/503 (LLM) — `ApiError` для хендлера.
    """
    payload: dict = {
        **_identity_body("", telegram_user_id, platform),
        "scope": scope,
    }
    if raw_text is not None:
        payload["raw_text"] = raw_text
    if file_base64 is not None:
        payload["file_base64"] = file_base64
    if filename is not None:
        payload["filename"] = filename
    if mime_type is not None:
        payload["mime_type"] = mime_type
    if fixed_weekday is not None:
        payload["fixed_weekday"] = fixed_weekday
    if files:
        payload["files"] = files

    response = await _request(
        "POST",
        "/schedule/draft",
        json=payload,
        timeout=60.0,
    )
    return response.json()


async def bulk_save_schedule(
    telegram_user_id: int,
    slots: list[dict],
    *,
    scope: str = "group",
    replace: bool = False,
    platform: Platform = "telegram",
) -> list[dict]:
    """POST /schedule/bulk — сохранить пачку распознанных слотов.

    `replace=True` заменяет содержимое ТОЛЬКО выбранной области: личный импорт
    не стирает общее расписание и наоборот. `slots` — список
    `{weekday, subject, week_type}`; детали пары (`lesson_number`,
    `lesson_time`, `room`, `teacher`, Шаг 22.1) сохраняются, если заданы —
    бот их не показывает, но Mini App они нужны. 400 (пустой список/предмет,
    odd/even в режиме одной недели), 403 (не владелец общего), 404 (нет
    группы) — `ApiError`.
    """
    response = await _request(
        "POST",
        "/schedule/bulk",
        json={
            **_identity_body("", telegram_user_id, platform),
            "scope": scope,
            "replace": replace,
            "slots": [_slot_payload(slot) for slot in slots],
        },
    )
    return response.json()


async def clear_personal_schedule(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> dict:
    """POST /schedule/personal/clear — сбросить личное расписание.

    Удаляются только личные слоты, общее расписание группы не трогается.
    404 поднимается как `ApiError`.
    """
    response = await _request(
        "POST",
        "/schedule/personal/clear",
        json=_identity_body("", telegram_user_id, platform),
    )
    return response.json()


# --- Уведомления о дедлайнах (Шаг 24.2a) ---


def _internal_headers() -> dict[str, str]:
    """Заголовок X-Internal-Secret для сервисных эндпоинтов рассылки.

    Пустой секрет означает «проверка на бэкенде выключена»: заголовок не
    отправляется вовсе, чтобы локальный запуск не зависел от значения.
    """
    secret = (settings.internal_api_secret or "").strip()
    if not secret:
        return {}
    return {"X-Internal-Secret": secret}


async def get_notification_settings(
    telegram_user_id: int, *, platform: Platform = "telegram"
) -> dict:
    """GET /notifications/settings — действующие настройки напоминаний.

    Отсутствие строки настроек на бэкенде — не ошибка: возвращаются дефолты,
    поэтому бот может сразу рисовать экран.
    """
    response = await _request(
        "GET",
        "/notifications/settings",
        params=_identity_param(telegram_user_id, platform),
    )
    return response.json()


async def update_notification_settings(
    telegram_user_id: int,
    fields: dict,
    *,
    platform: Platform = "telegram",
) -> dict:
    """PATCH /notifications/settings — частично изменить настройки.

    `fields` уходит в JSON КАК ЕСТЬ: бэкенд различает поля по факту передачи
    (`model_fields_set`), поэтому фильтровать `None` здесь нельзя.
    """
    response = await _request(
        "PATCH",
        "/notifications/settings",
        params=_identity_param(telegram_user_id, platform),
        json=fields,
    )
    return response.json()


async def get_due_notifications(
    platform: Platform | None = None,
) -> list[dict]:
    """GET /notifications/due — готовые сводки для планировщика.

    Сервисный эндпоинт: при заданном `INTERNAL_API_SECRET` уходит заголовок
    `X-Internal-Secret`.

    `platform` (Шаг 27.4): `"vk"` — только VK-пользователи, `"telegram"` —
    только Telegram. None сохраняет прежний контракт «все платформы».
    """
    params = {"platform": platform} if platform is not None else None
    response = await _request(
        "GET",
        "/notifications/due",
        params=params,
        headers=_internal_headers(),
    )
    return response.json()


async def mark_notification_sent(user_id: int, local_date: str) -> bool:
    """POST /notifications/mark-sent — отметка «сводка доставлена».

    Защищает от повторной отправки за ту же локальную дату. 204 — успех.
    """
    response = await _request(
        "POST",
        "/notifications/mark-sent",
        headers=_internal_headers(),
        json={"user_id": user_id, "local_date": local_date},
    )
    return response.is_success
