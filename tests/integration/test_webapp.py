"""Интеграционные тесты раздачи Mini App и dev-входа.

Сеть не используется: TestClient ходит только во внутренние роуты, статика
читается с диска. dev-вход проверяется в обоих состояниях флага — выключен и
включён.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.app.config import get_settings

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

# Локальный ES-импорт: только относительные пути с расширением .js. Глобальная
# регулярка нужна, чтобы проверка автоматически подхватывала новые вьюхи
# (например, Шага 20.2), а не список, поддерживаемый руками.
LOCAL_ES_IMPORT_RE = re.compile(r"from\s+['\"](\.[^'\"]+)['\"]")

# Версия ассетов в index.html: /app/v/<hash>/js/app.js.
APP_VERSION_RE = re.compile(r"/app/v/([0-9a-f]+)/js/app\.js")


def _asset_version(html: str) -> str:
    match = APP_VERSION_RE.search(html)
    assert match, "index.html не содержит версионированных ассетов"
    return match.group(1)


@pytest.fixture
def webapp_env(monkeypatch: pytest.MonkeyPatch):
    """Детерминированные настройки: секрет есть, dev-режим выключен."""
    monkeypatch.setenv("AUTH_SECRET", "test-webapp-secret")
    monkeypatch.setenv("WEBAPP_DEV_MODE", "false")
    monkeypatch.setenv("WEBAPP_URL", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# --- Статика Mini App ---


def test_app_index_is_served_with_async_telegram_sdk(client, webapp_env) -> None:
    response = client.get("/app")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")

    html = response.text
    assert 'src="https://telegram.org/js/telegram-web-app.js" async' in html
    version = _asset_version(html)
    assert f'type="module" src="/app/v/{version}/js/app.js"' in html
    assert f'/app/v/{version}/css/styles.css' in html
    assert 'viewport-fit=cover' in html

    assert client.get("/app/").status_code == 200


def test_app_static_assets_are_served(client, webapp_env) -> None:
    # Токены — отдельный файл в docs/design; styles.css только ссылается на них.
    tokens = client.get("/app/css/tokens.css")
    assert tokens.status_code == 200
    assert "--color-bg" in tokens.text
    assert "prefers-color-scheme" in tokens.text

    css = client.get("/app/css/styles.css")
    assert css.status_code == 200
    assert "--bg: var(--color-bg)" in css.text

    html = client.get("/app").text
    version = _asset_version(html)
    assert html.index(f"/app/v/{version}/css/tokens.css") < html.index(
        f"/app/v/{version}/css/styles.css"
    )

    js = client.get("/app/js/app.js")
    assert js.status_code == 200
    assert "bootstrap" in js.text

    platform = client.get("/app/js/platform.js")
    assert platform.status_code == 200
    assert "waitForPlatform" in platform.text


def test_miniapp_homework_clarification_and_text_edit_are_wired(
    client, webapp_env
) -> None:
    """Mini App отправляет уточнения и умеет свободную LLM-правку задания.

    JS-раннера в проекте нет, поэтому проверяем статическую проводку: клиент
    отправляет `clarifications` в draft и edit-draft, а вьюхи содержат нужные
    обработчики и лимиты раундов.
    """
    api = client.get("/app/js/api.js")
    assert api.status_code == 200
    assert "export function draftHomeworkEdit(" in api.text
    assert "clarifications" in api.text
    assert "/edit-draft" in api.text

    add_sheet = client.get("/app/js/views/add_sheet.js")
    assert add_sheet.status_code == 200
    assert "clarification_question" in add_sheet.text
    assert "MAX_CLARIFICATION_ROUNDS" in add_sheet.text
    assert "draftHomework(" in add_sheet.text

    task_modal = client.get("/app/js/views/task_modal.js")
    assert task_modal.status_code == 200
    assert "draftHomeworkEdit" in task_modal.text
    assert "patchFromEditFields" in task_modal.text
    assert "MAX_EDIT_CLARIFICATION_ROUNDS" in task_modal.text


def test_all_local_es_imports_exist_and_are_served(client, webapp_env) -> None:
    """Все относительные import в frontend/js должны резолвиться и отдаваться.

    Белый экран из-за `./icons.js` внутри `views/` ловится здесь до браузера:
    проверяется реальный файл на диске и URL, по которому его запросит браузер
    (`/app/js/...`).
    """
    js_files = sorted((FRONTEND_DIR / "js").rglob("*.js"))
    assert js_files, "frontend/js не содержит ES-модулей"

    checked: list[str] = []
    for source in js_files:
        text = source.read_text(encoding="utf-8")
        for specifier in LOCAL_ES_IMPORT_RE.findall(text):
            target = (source.parent / specifier).resolve()
            where = source.relative_to(FRONTEND_DIR).as_posix()
            assert target.is_file(), f"{where}: import '{specifier}' ведёт в несуществующий файл"

            relative = target.relative_to(FRONTEND_DIR.resolve()).as_posix()
            response = client.get(f"/app/{relative}")
            assert response.status_code == 200, (
                f"{where}: import '{specifier}' отдаёт {response.status_code} "
                f"по /app/{relative}"
            )
            checked.append(f"{where} -> {specifier}")

    # Санити-чек: регулярка действительно что-то нашла, а не прошла вхолостую.
    assert checked, "не найдено ни одного локального ES-импорта"


# --- dev-вход ---


def test_dev_auth_is_404_when_disabled(client, webapp_env) -> None:
    response = client.post(
        "/auth/dev", json={"telegram_user_id": 1001, "username": "dev"}
    )
    assert response.status_code == 404


def test_dev_auth_issues_working_bearer_token(client, webapp_env, monkeypatch) -> None:
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    get_settings.cache_clear()

    response = client.post(
        "/auth/dev", json={"telegram_user_id": 1001, "username": "dev"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["telegram_user_id"] == 1001
    assert payload["username"] == "dev"
    assert payload["group_id"] is None
    assert payload["token_type"] == "bearer"
    assert payload["access_token"]

    headers = {"Authorization": f"Bearer {payload['access_token']}"}

    created = client.post(
        "/groups", headers=headers, json={"full_name": "Dev User"}
    )
    assert created.status_code == 200, created.text
    assert created.json()["is_owner"] is True

    me = client.get("/groups/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["invite_code"] == created.json()["invite_code"]


def test_schedule_and_group_views_are_served(client, webapp_env) -> None:
    """Экраны Шага 20.2 отдаются как ES-модули, а не 404."""
    schedule = client.get("/app/js/views/schedule.js")
    assert schedule.status_code == 200
    assert "renderSchedule" in schedule.text
    assert "openSettingsSheet" in schedule.text

    group = client.get("/app/js/views/group.js")
    assert group.status_code == 200
    assert "renderGroup" in group.text
    assert "renderGroupSettings" in group.text


def test_dev_bearer_reads_members_and_qr(client, webapp_env, monkeypatch) -> None:
    """Сквозной dev-сценарий: Bearer без telegram_user_id читает состав и QR.

    Mini App не передаёт `telegram_user_id`: личность определяется только
    токеном. QR приходит PNG-байтами, а не JSON.
    """
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    get_settings.cache_clear()

    auth = client.post(
        "/auth/dev", json={"telegram_user_id": 2002, "username": "qr-dev"}
    )
    assert auth.status_code == 200, auth.text
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}

    created = client.post(
        "/groups", headers=headers, json={"full_name": "Dev Owner"}
    )
    assert created.status_code == 200, created.text

    members = client.get("/groups/members", headers=headers)
    assert members.status_code == 200, members.text
    payload = members.json()
    assert len(payload) == 1
    assert payload[0]["telegram_user_id"] == 2002
    assert payload[0]["is_owner"] is True
    assert payload[0]["can_post"] is True

    qr = client.get("/groups/me/qr", headers=headers)
    assert qr.status_code == 200, qr.text
    assert qr.headers["content-type"] == "image/png"
    assert qr.content[:8] == b"\x89PNG\r\n\x1a\n"


# --- расписание Шага 22.2: 4 вкладки, детали пары, мультифайловый импорт ---


def test_schedule_view_has_four_periods_and_pair_details(client, webapp_env) -> None:
    response = client.get("/app/js/views/schedule.js")
    assert response.status_code == 200
    text = response.text

    # Четыре вкладки периода: Сегодня / Завтра / Эта / Следующая неделя.
    assert "const PERIODS = ['today', 'tomorrow', 'this_week', 'next_week'];" in text
    assert "pill-switch--periods" in text
    assert "normalizePeriod" in text

    # Полные данные пары и привязка ДЗ к последней повторяющейся паре.
    assert "function pairNumberBadge(" in text
    assert "function pairMeta(" in text
    assert "lastIndex" in text

    # Импорт: несколько файлов и раздельный двухнедельный предпросмотр.
    assert "multiple: true" in text
    assert "MAX_IMPORT_FILES" in text
    assert "Нечётная неделя" in text
    assert "Чётная неделя" in text


def test_api_client_passes_files_and_lesson_details(client, webapp_env) -> None:
    response = client.get("/app/js/api.js")
    assert response.status_code == 200
    text = response.text

    assert "files = null" in text
    assert "body.files = files" in text
    assert "SLOT_DETAIL_FIELDS" in text
    for field in ("lesson_number", "lesson_time", "room", "teacher"):
        assert field in text


def test_styles_css_braces_are_balanced(client, webapp_env) -> None:
    css = (FRONTEND_DIR / "css" / "styles.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}"), "несбалансированные скобки в styles.css"
    assert ".pill-switch--periods" in css
    assert ".pair-number" in css
    assert ".file-chip" in css


# --- Шаг 23.2: личные ДЗ, правка, удаление и вложения в Mini App ---


def test_api_client_has_personal_homework_methods(client, webapp_env) -> None:
    """API-клиент Mini App знает область, правку, удаление и вложения."""
    response = client.get("/app/js/api.js")
    assert response.status_code == 200
    text = response.text

    assert "export function getHomework(" in text
    assert "export function updateHomework(" in text
    assert "export function deleteHomework(" in text
    assert "export function deleteAttachment(" in text
    assert (
        "export function draftHomework(rawText, scope = 'group', clarifications = [])"
        in text
    )
    assert "scope," in text


def test_add_sheet_has_scope_switch(client, webapp_env) -> None:
    """Шторка добавления: выбор «Для группы | Для себя» и подсказка без прав."""
    response = client.get("/app/js/views/add_sheet.js")
    assert response.status_code == 200
    text = response.text

    assert "canPostHomework" in text
    assert "SCOPE_GROUP" in text
    assert "SCOPE_PERSONAL" in text
    assert "Для группы" in text
    assert "Для себя" in text
    assert "задание сохранится как личное" in text
    # Область уходит и в черновик, и в сохранение.
    assert "ctx.api.draftHomework(" in text
    assert "state.scope," in text
    assert "scope: state.scope" in text


def test_home_view_has_personal_filter_and_badge(client, webapp_env) -> None:
    response = client.get("/app/js/views/home.js")
    assert response.status_code == 200
    text = response.text

    assert "FILTER_PERSONAL" in text
    assert "personalBadge" in text
    assert "Личные" in text


def test_task_modal_has_edit_delete_and_attachment_management(
    client, webapp_env
) -> None:
    """Карточка задания: правка, удаление с подтверждением, вложения."""
    response = client.get("/app/js/views/task_modal.js")
    assert response.status_code == 200
    text = response.text

    # Режим правки и PATCH.
    assert "editPayload" in text
    assert "updateHomework" in text
    assert "Редактирование" in text
    assert "Задание обновлено" in text

    # Удаление с подтверждением и очисткой blobUrl.
    assert "deleteHomework" in text
    assert "Удалить задание?" in text
    assert "Все прикреплённые файлы также будут удалены" in text
    assert "revokeObjectURL" in text
    assert "Задание удалено" in text

    # Управление вложениями: удаление по одному и добавление с лимитом.
    assert "deleteAttachment" in text
    assert "addAttachment" in text
    assert "MAX_FILES" in text
    assert "personalBadge" in text


def test_styles_have_personal_badge_and_actions(client, webapp_env) -> None:
    css = (FRONTEND_DIR / "css" / "styles.css").read_text(encoding="utf-8")

    assert ".personal-badge" in css
    assert ".personal-badge--compact" in css
    assert ".scope-hint" in css
    assert ".task-actions" in css
    assert ".modal-footer--split" in css


def test_dev_bearer_creates_edits_and_deletes_personal_homework(
    client, webapp_env, monkeypatch
) -> None:
    """Сквозной Bearer-сценарий: личное ДЗ → PATCH → DELETE.

    LLM не вызывается: подтверждение (`POST /homework`) сохраняет готовые
    поля. `telegram_user_id` не передаётся — личность определяется токеном.
    """
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    get_settings.cache_clear()

    auth = client.post(
        "/auth/dev", json={"telegram_user_id": 2302, "username": "hw-dev"}
    )
    assert auth.status_code == 200, auth.text
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}

    created_group = client.post(
        "/groups", headers=headers, json={"full_name": "HW Dev"}
    )
    assert created_group.status_code == 200, created_group.text

    created = client.post(
        "/homework",
        headers=headers,
        json={
            "raw_text": "матан №5",
            "subject": "Математика",
            "description": "№5, стр. 12",
            "deadline": "2026-12-15",
            "scope": "personal",
        },
    )
    assert created.status_code == 200, created.text
    item = created.json()
    assert item["is_personal"] is True
    assert item["can_edit"] is True

    personal = client.get("/homework", headers=headers, params={"scope": "personal"})
    assert personal.status_code == 200, personal.text
    assert [entry["id"] for entry in personal.json()] == [item["id"]]

    updated = client.patch(
        f"/homework/{item['id']}",
        headers=headers,
        json={"description": "№5, стр. 12–14", "deadline": None},
    )
    assert updated.status_code == 200, updated.text
    updated_item = updated.json()
    assert updated_item["description"] == "№5, стр. 12–14"
    assert updated_item["deadline"] is None

    deleted = client.delete(f"/homework/{item['id']}", headers=headers)
    assert deleted.status_code == 204

    missing = client.get(f"/homework/{item['id']}", headers=headers)
    assert missing.status_code == 404


# --- Шаг 24.2: часовой пояс и экран уведомлений в Mini App ---


def test_notifications_view_and_api_are_wired(client, webapp_env) -> None:
    """Новый экран отдаётся, а клиент/точка входа знают про настройки."""
    view = client.get("/app/js/views/notifications.js")
    assert view.status_code == 200
    assert "renderNotifications" in view.text
    assert "lead_days" in view.text
    assert "timezone_is_manual" in view.text
    assert "Определить по устройству" in view.text
    assert "Введите целое число от 0 до 30" in view.text
    assert "notif-menu" in view.text

    api = client.get("/app/js/api.js")
    assert api.status_code == 200
    assert "export function getNotificationSettings(" in api.text
    assert "export function updateNotificationSettings(" in api.text
    assert "/notifications/settings" in api.text

    app = client.get("/app/js/app.js")
    assert app.status_code == 200
    assert "auto_timezone_offset_minutes" in app.text
    assert "syncTimezoneOnce" in app.text

    platform = client.get("/app/js/platform.js")
    assert platform.status_code == 200
    assert "getLocalTimezoneOffsetMinutes" in platform.text

    group = client.get("/app/js/views/group.js")
    assert group.status_code == 200
    assert "notificationsView" in group.text
    assert "Уведомления" in group.text

    css = (FRONTEND_DIR / "css" / "styles.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}")
    for selector in (".group-nav-item", ".notif-select", ".notif-body.is-dimmed"):
        assert selector in css


def test_dev_bearer_syncs_timezone_and_updates_notifications(
    client, webapp_env, monkeypatch
) -> None:
    """Сквозной сценарий: авто-пояс → ручной режим → снова авто."""
    monkeypatch.setenv("WEBAPP_DEV_MODE", "true")
    get_settings.cache_clear()

    auth = client.post(
        "/auth/dev", json={"telegram_user_id": 2402, "username": "notif-dev"}
    )
    assert auth.status_code == 200, auth.text
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}

    created = client.post("/groups", headers=headers, json={"full_name": "Notif Dev"})
    assert created.status_code == 200, created.text

    initial = client.get("/notifications/settings", headers=headers)
    assert initial.status_code == 200, initial.text
    defaults = initial.json()
    assert defaults["timezone_is_manual"] is False
    assert defaults["timezone_offset_minutes"] == 180

    # 1. Тихая автосинхронизация из Mini App: пояс применяется.
    synced = client.patch(
        "/notifications/settings",
        headers=headers,
        json={"auto_timezone_offset_minutes": 240},
    )
    assert synced.status_code == 200, synced.text
    assert synced.json()["timezone_offset_minutes"] == 240
    assert synced.json()["timezone_is_manual"] is False

    # 2. Ручной выбор: пояс, время и ежедневное окно (7 дней).
    manual = client.patch(
        "/notifications/settings",
        headers=headers,
        json={
            "timezone_offset_minutes": 330,
            "notify_time": "08:15",
            "lead_days": 7,
        },
    )
    assert manual.status_code == 200, manual.text
    manual_payload = manual.json()
    assert manual_payload["timezone_offset_minutes"] == 330
    assert manual_payload["timezone_is_manual"] is True
    assert manual_payload["notify_time"] == "08:15"
    assert manual_payload["lead_days"] == 7

    # Автосинхронизация не перетирает ручной пояс.
    ignored = client.patch(
        "/notifications/settings",
        headers=headers,
        json={"auto_timezone_offset_minutes": 240},
    )
    assert ignored.status_code == 200, ignored.text
    assert ignored.json()["timezone_offset_minutes"] == 330
    assert ignored.json()["timezone_is_manual"] is True

    # 3. «Определить по устройству»: сброс обратно на авто.
    reset = client.patch(
        "/notifications/settings",
        headers=headers,
        json={"timezone_offset_minutes": 180, "timezone_is_manual": False},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json()["timezone_offset_minutes"] == 180
    assert reset.json()["timezone_is_manual"] is False


def test_group_view_renders_first_name_and_username(client, webapp_env) -> None:
    """Шаг 25.2: имена и @username участников в Mini App, только textContent."""
    group = client.get("/app/js/views/group.js")
    assert group.status_code == 200

    text = group.text
    assert "memberPrimary" in text
    assert "memberSecondary" in text
    assert "memberInitial" in text
    assert "member.first_name" in text
    assert "member.username" in text
    # Данные из Telegram выводятся текстом, а не как HTML.
    assert "text: memberPrimary(member)" in text
    assert "text: secondary" in text


# --- Шаг 27.2: VK Mini App на общем фронтенде ---


VK_BRIDGE_URL = "https://unpkg.com/@vkontakte/vk-bridge/dist/browser.min.js"


def test_app_index_includes_vk_bridge_next_to_telegram(client, webapp_env) -> None:
    """Оба SDK подключаются необязательными async-скриптами."""
    html = client.get("/app").text

    assert VK_BRIDGE_URL in html
    assert f'src="{VK_BRIDGE_URL}" async' in html
    assert 'src="https://telegram.org/js/telegram-web-app.js" async' in html

    # Telegram-скрипт остаётся первым: VK Bridge не должен его вытеснять.
    assert html.index("telegram-web-app.js") < html.index(VK_BRIDGE_URL)
    # Локальный ES-модуль грузится после обоих SDK.
    versioned_app = f"/app/v/{_asset_version(html)}/js/app.js"
    assert html.index(VK_BRIDGE_URL) < html.index(versioned_app)


def test_app_and_static_do_not_block_vk_iframe(client, webapp_env) -> None:
    """Десктопный ВК открывает /app в iframe: блокирующих заголовков нет."""
    for path in (
        "/app",
        "/app/",
        "/app/css/styles.css",
        "/app/js/app.js",
        "/app/js/platform.js",
    ):
        response = client.get(path)
        assert response.status_code == 200, path

        x_frame_options = response.headers.get("x-frame-options", "").lower()
        assert x_frame_options not in {"deny", "sameorigin"}, path

        csp = response.headers.get("content-security-policy", "").lower()
        assert "frame-ancestors 'none'" not in csp, path
        assert "frame-ancestors 'self'" not in csp, path


def test_platform_js_has_vk_detection_bridge_and_copy(client, webapp_env) -> None:
    platform = client.get("/app/js/platform.js")
    assert platform.status_code == 200
    text = platform.text

    # Определение VK по исходным launch params (search сохраняется до URL-правок).
    for marker in (
        "ORIGINAL_SEARCH",
        "export function getPlatform(",
        "PLATFORM_VK",
        "params.has('vk_user_id') && params.has('sign')",
        "export function getLaunchParams(",
    ):
        assert marker in text

    # Инициализация, профиль, буфер обмена и insets.
    for marker in (
        "VKWebAppInit",
        "VKWebAppSetViewSettings",
        "status_bar_style: 'dark'",
        "action_bar_color: '#ffffff'",
        "VKWebAppGetUserInfo",
        "VKWebAppCopyText",
        "VKWebAppUpdateConfig",
        "--vk-inset-top",
    ):
        assert marker in text

    # Приглашение ведёт в VK-бота, а не в диплинк Mini App.
    assert "export function inviteLinkFor(" in text
    assert "https://vk.com/app" not in text

    # Диплинк #join_CODE и #CODE.
    assert "export function getVkInviteCode(" in text
    assert "replace(/^join_/i, '')" in text


def test_vk_auth_is_wired_into_api_and_onboarding(client, webapp_env) -> None:
    api = client.get("/app/js/api.js")
    assert api.status_code == 200
    assert "export function loginVk(" in api.text
    assert "/auth/vk" in api.text
    assert "launch_params: launchParams" in api.text
    assert "first_name: firstName" in api.text

    onboarding = client.get("/app/js/views/onboarding.js")
    assert onboarding.status_code == 200
    text = onboarding.text
    assert "loginVk" in text
    assert "getVkInviteCode" in text
    assert "PLATFORM_VK" in text
    assert "auth.telegram_user_id ?? auth.vk_user_id" in text

    # Нейтральный экран авторизации вместо «только Telegram».
    assert "Откройте приложение из Telegram или ВКонтакте" in text
    assert "Откройте приложение через Telegram" not in text


def test_group_and_attachment_ui_are_cross_platform(client, webapp_env) -> None:
    group = client.get("/app/js/views/group.js")
    assert group.status_code == 200
    text = group.text

    # VK-участник без telegram_user_id не превращается в «null».
    assert "member.vk_user_id" in text
    assert "VK #" in text
    assert "Участник #${member.telegram_user_id}" not in text
    assert "inviteLinkFor" in text
    assert "targetVkUserId" in client.get("/app/js/api.js").text
    # Владелец управляет правами и удалением прямо в списке участников,
    # передаёт владение и выходит из группы через настройки.
    assert "setMemberPermission" in text
    assert text.count("api.removeMember") == 1
    assert "transferOwner" in text
    assert "'Выход из группы'" in text
    assert "'Опасная зона" not in text

    add_sheet = client.get("/app/js/views/add_sheet.js")
    assert add_sheet.status_code == 200
    assert "member.vk_user_id != null" in add_sheet.text

    task_modal = client.get("/app/js/views/task_modal.js")
    assert task_modal.status_code == 200
    assert "fetchAttachmentBlob" in task_modal.text
    assert "Файл доступен только в Telegram" not in task_modal.text


def test_app_entry_initializes_vk_bridge_and_safe_insets(client, webapp_env) -> None:
    app = client.get("/app/js/app.js")
    assert app.status_code == 200
    assert "platform.initVk()" in app.text
    assert "platform.waitForPlatform()" in app.text

    css = (FRONTEND_DIR / "css" / "styles.css").read_text(encoding="utf-8")
    assert "--vk-inset-top" in css
    assert "--vk-inset-bottom" in css
    assert "--app-safe-top" in css
    assert "--app-safe-bottom" in css


def test_vk_auth_endpoint_handles_request(client, webapp_env) -> None:
    """POST /auth/vk существует; без секрета/с плохой подписью — не 404/405."""
    response = client.post(
        "/auth/vk",
        json={"launch_params": "vk_user_id=1&sign=bad"},
    )
    assert response.status_code in {401, 503}


def test_views_use_authoritative_completed_flag(client, webapp_env) -> None:
    """Отметка выполнения берётся из `HomeworkOut.completed`, а не только
    из `completed_by`.

    `completed_by` содержит только Telegram id, поэтому VK-пользователь по
    нему не видел свою отметку ни на главной, ни в расписании, ни в карточке.
    """
    for path in ("/app/js/views/home.js", "/app/js/views/schedule.js"):
        response = client.get(path)
        assert response.status_code == 200
        text = response.text
        assert "typeof item.completed === 'boolean'" in text
        # Оптимистичное обновление обязано синхронизировать и флаг.
        assert "item.completed = result.completed;" in text

    modal = client.get("/app/js/views/task_modal.js")
    assert modal.status_code == 200
    assert "typeof current.completed === 'boolean'" in modal.text
    assert "completed: result.completed," in modal.text


# --- Шаг 32: тема Mini App и поиск с заданиями по умолчанию ---


def test_theme_setting_is_wired(client, webapp_env) -> None:
    """Личная тема: Системная / Светлая / Тёмная с сохранением выбора."""
    theme = client.get("/app/js/theme.js")
    assert theme.status_code == 200
    text = theme.text
    for marker in (
        "miracle.theme",
        "THEME_SYSTEM",
        "THEME_LIGHT",
        "THEME_DARK",
        "getThemePreference",
        "setThemePreference",
        "resolveTheme",
        "initTheme",
        "data-theme",
    ):
        assert marker in text

    settings = client.get("/app/js/views/settings.js")
    assert settings.status_code == 200
    assert "renderSettings" in settings.text
    assert "getThemePreference" in settings.text
    assert "setThemePreference" in settings.text
    assert "Тема" in settings.text

    group = client.get("/app/js/views/group.js")
    assert group.status_code == 200
    assert "settingsView" in group.text
    assert "Настройки" in group.text
    assert "groupScreen = 'preferences'" in group.text

    app = client.get("/app/js/app.js")
    assert app.status_code == 200
    assert "initTheme" in app.text
    assert "theme.js" in app.text


def test_theme_follows_telegram_vk_and_browser(client, webapp_env) -> None:
    """«Системная» тема учитывает Telegram, VK и prefers-color-scheme."""
    platform = client.get("/app/js/platform.js")
    assert platform.status_code == 200
    text = platform.text

    assert "export function getColorScheme(" in text
    assert "export function onColorSchemeChange(" in text
    assert "VKWebAppGetConfig" in text
    assert "VKWebAppUpdateConfig" in text
    assert "appearance" in text
    assert "normalizeVkScheme" in text
    assert "space_gray" in text
    assert "prefers-color-scheme: dark" in text

    tokens = client.get("/app/css/tokens.css")
    assert tokens.status_code == 200
    assert ':root[data-theme="dark"]' in tokens.text

    # Ранняя тема до загрузки модулей — без мигания светлой темой.
    html = client.get("/app").text
    assert "localStorage.getItem('miracle.theme')" in html


def test_search_shows_homework_before_typing(client, webapp_env) -> None:
    """Пустой запрос показывает задания, ввод — фильтрует результаты."""
    view = client.get("/app/js/views/search.js")
    assert view.status_code == 200
    text = view.text

    # Задания по умолчанию и поиск по вводу.
    assert "listHomework({ sortBy: 'deadline' })" in text
    assert "searchHomework(needle)" in text
    assert "loadDefault" in text
    assert "runSearch" in text

    # Заглушка «начните вводить» больше не перекрывает список.
    assert "search-hint" not in text
    assert "Найдите задание по предмету или описанию" not in text

    # Пустые состояния различают «нет данных» и «нет совпадений».
    assert "Заданий пока нет" in text
    assert "Ничего не найдено" in text
    assert "Расписание пока пустое" in text


# --- Шаг 32.1: свежесть статики Mini App после редеплоя ---


def test_miniapp_static_revalidates_in_webview(client, webapp_env) -> None:
    """Mini App не кэшируется «намертво»: после редеплоя клиент видит новую версию.

    Без Cache-Control WebView имеет право не перезапрашивать HTML/JS/CSS, и
    изменения остаются невидимыми. `no-cache` разрешает хранить копию, но
    требует сверки по ETag/Last-Modified.
    """
    for path in (
        "/app",
        "/app/",
        "/app/css/styles.css",
        "/app/css/tokens.css",
        "/app/js/app.js",
        "/app/js/views/search.js",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers.get("cache-control") == "no-cache", path


def test_versioned_assets_are_served(client, webapp_env) -> None:
    """Версия в пути меняет URL модулей и обходит старый кэш WebView."""
    html = client.get("/app").text
    version = _asset_version(html)

    for path in (
        f"/app/v/{version}/css/tokens.css",
        f"/app/v/{version}/css/styles.css",
        f"/app/v/{version}/js/app.js",
        f"/app/v/{version}/js/views/search.js",
    ):
        response = client.get(path)
        assert response.status_code == 200, path

    # Относительные import внутри версии ведут в тот же версионный префикс,
    # поэтому обновляется вся граф-модулей, а не только app.js.
    app_js = client.get(f"/app/v/{version}/js/app.js").text
    specifiers = LOCAL_ES_IMPORT_RE.findall(app_js)
    assert specifiers, "app.js не содержит локальных ES-импортов"
    for specifier in specifiers:
        relative = specifier.removeprefix("./")
        versioned = client.get(f"/app/v/{version}/js/{relative}")
        assert versioned.status_code == 200, f"{specifier} -> {versioned.status_code}"


def test_dockerfile_copies_design_tokens() -> None:
    """Контейнер обязан содержать файл, который отдаёт /app/css/tokens.css.

    Без `docs/design` в образе маршрут токенов падает, и Mini App теряет все
    переменные оформления на Railway.
    """
    dockerfile = (FRONTEND_DIR.parent / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY docs/design" in dockerfile
