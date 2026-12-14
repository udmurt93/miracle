/**
 * HTTP-клиент Mini App. Все пути совпадают с роутерами backend/app/routers.
 *
 * Токен хранится в памяти модуля: Mini App живёт одну сессию, а localStorage
 * в Telegram WebView не нужен и только добавляет риск утечки.
 */

const API_BASE = '';

let accessToken = '';

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail || `HTTP ${status}`;
  }
}

export function setToken(token) {
  accessToken = token || '';
}

export function getToken() {
  return accessToken;
}

async function errorDetail(response) {
  try {
    const payload = await response.json();
    if (typeof payload?.detail === 'string') {
      return payload.detail;
    }
    if (Array.isArray(payload?.detail)) {
      return payload.detail.map((item) => item.msg).join('; ');
    }
    return JSON.stringify(payload);
  } catch {
    return `HTTP ${response.status}`;
  }
}

async function request(path, { method = 'GET', body, raw = false } = {}) {
  const headers = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    throw new ApiError(0, 'Нет связи с сервером');
  }

  if (!response.ok) {
    throw new ApiError(response.status, await errorDetail(response));
  }
  if (response.status === 204) {
    return null;
  }
  if (raw) {
    return response;
  }
  const contentType = response.headers.get('content-type') || '';
  return contentType.includes('application/json')
    ? response.json()
    : response.text();
}

function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  }
  const suffix = search.toString();
  return suffix ? `?${suffix}` : '';
}

/* --- Авторизация --- */

export function loginTelegram(initData) {
  return request('/auth/telegram', {
    method: 'POST',
    body: { init_data: initData },
  });
}

export function loginDev(telegramUserId, username = null) {
  return request('/auth/dev', {
    method: 'POST',
    body: { telegram_user_id: telegramUserId, username },
  });
}

/** Обмен подписанных launch params VK Mini App на Bearer-токен. */
export function loginVk(launchParams, firstName = null, username = null) {
  return request('/auth/vk', {
    method: 'POST',
    body: {
      launch_params: launchParams,
      first_name: firstName,
      username,
    },
  });
}

/* --- Группа --- */

export function getMyGroup() {
  return request('/groups/me');
}

export function getGroupMembers() {
  return request('/groups/members');
}

export function createGroup(fullName = null, name = null) {
  return request('/groups', {
    method: 'POST',
    body: { full_name: fullName, name },
  });
}

export function joinGroup(inviteCode, fullName = null) {
  return request('/groups/join', {
    method: 'POST',
    body: { invite_code: inviteCode, full_name: fullName },
  });
}

/** Политика публикации: "owner_only" | "everyone" (только владелец). */
export function updatePublishPolicy(policy) {
  return request('/groups/policy', { method: 'POST', body: { policy } });
}

/**
 * Выдать/отозвать право публикации у участника (только владелец).
 *
 * Ровно один из id заполнен: Telegram-участник идёт по telegram id, VK —
 * по vk_user_id.
 */
export function setMemberPermission(
  targetTelegramUserId,
  canPost,
  targetVkUserId = null,
) {
  return request('/groups/members/permission', {
    method: 'POST',
    body: {
      target_telegram_user_id: targetTelegramUserId ?? null,
      target_vk_user_id: targetVkUserId ?? null,
      can_post: Boolean(canPost),
    },
  });
}

export function leaveGroup() {
  return request('/groups/leave', { method: 'POST', body: {} });
}

/** Удалить участника из группы (только владелец). */
export function removeMember(targetTelegramUserId, targetVkUserId = null) {
  return request('/groups/members/remove', {
    method: 'POST',
    body: {
      target_telegram_user_id: targetTelegramUserId ?? null,
      target_vk_user_id: targetVkUserId ?? null,
    },
  });
}

/** Передать владение выбранному участнику (только владелец). */
export function transferOwner(targetTelegramUserId, targetVkUserId = null) {
  return request('/groups/owner', {
    method: 'POST',
    body: {
      target_telegram_user_id: targetTelegramUserId ?? null,
      target_vk_user_id: targetVkUserId ?? null,
    },
  });
}

/**
 * PNG QR-кода приглашения. `GET /groups/me/qr` отдаёт картинку, а не JSON,
 * поэтому скачиваем с Bearer-заголовком и возвращаем локальный blob URL.
 */
export async function fetchGroupQrBlob() {
  const headers = accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
  const response = await fetch('/groups/me/qr', { headers });
  if (!response.ok) {
    throw new ApiError(response.status, await errorDetail(response));
  }
  const blob = await response.blob();
  return {
    blobUrl: URL.createObjectURL(blob),
    mimeType: response.headers.get('content-type') || blob.type || '',
  };
}

/* --- Задания --- */

/** Список заданий; scope: "all" | "group" | "personal" (Шаг 23.2). */
export function listHomework({
  includeArchived = false,
  sortBy = 'deadline',
  scope = null,
} = {}) {
  return request(
    `/homework${query({
      include_archived: includeArchived ? 'true' : undefined,
      sort_by: sortBy,
      scope,
    })}`,
  );
}

export function searchHomework(q) {
  return request(`/homework/search${query({ q })}`);
}

/**
 * Черновой разбор текста. scope: "group" (нужно право публикации) | "personal".
 * clarifications — ответы пользователя на уточняющие вопросы ИИ.
 */
export function draftHomework(rawText, scope = 'group', clarifications = []) {
  return request('/homework/draft', {
    method: 'POST',
    body: { raw_text: rawText, scope, clarifications },
  });
}

/** Черновой разбор свободной правки задания; в БД ничего не пишется. */
export function draftHomeworkEdit(homeworkId, rawText, clarifications = []) {
  return request(`/homework/${homeworkId}/edit-draft`, {
    method: 'POST',
    body: { raw_text: rawText, clarifications },
  });
}

/** Сохранение подтверждённого черновика; scope едет в payload от шторки. */
export function saveHomework(payload) {
  return request('/homework', { method: 'POST', body: payload });
}

export function getHomework(homeworkId) {
  return request(`/homework/${homeworkId}`);
}

/**
 * Частичное обновление задания. Ключи со значением null отправляются КАК ЕСТЬ:
 * бэкенд смотрит на факт передачи поля, поэтому `deadline: null` снимает срок.
 */
export function updateHomework(homeworkId, payload) {
  return request(`/homework/${homeworkId}`, {
    method: 'PATCH',
    body: payload,
  });
}

export function deleteHomework(homeworkId) {
  return request(`/homework/${homeworkId}`, { method: 'DELETE' });
}

export function toggleHomework(homeworkId) {
  return request(`/homework/${homeworkId}/toggle-completion`, {
    method: 'POST',
  });
}

export function addAttachment(homeworkId, attachment) {
  return request(`/homework/${homeworkId}/attachments`, {
    method: 'POST',
    body: attachment,
  });
}

export function deleteAttachment(attachmentId) {
  return request(`/attachments/${attachmentId}`, { method: 'DELETE' });
}

/* --- Вложения --- */

/**
 * Скачать вложение с Bearer-заголовком и вернуть локальный blob URL.
 * `download_url` из API относительный (`/attachments/{id}`), поэтому fetch
 * идёт с токеном — обычный <img src> без заголовка получил бы 401.
 */
export async function fetchAttachmentBlob(downloadUrl) {
  const path = downloadUrl || '';
  const headers = accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
  const response = await fetch(path, { headers });
  if (!response.ok) {
    throw new ApiError(response.status, await errorDetail(response));
  }
  const blob = await response.blob();
  return {
    blobUrl: URL.createObjectURL(blob),
    mimeType: response.headers.get('content-type') || blob.type || '',
  };
}

/* --- Расписание --- */

export function listSchedule(scope = 'effective') {
  return request(`/schedule${query({ scope })}`);
}

/** Добавить/обновить одну пару. scope: "group" | "personal".
 *
 * Детали пары (Шаг 22.1) необязательны: номер, время, аудитория,
 * преподаватель уходят в запрос, только если заданы (null/пустая строка — нет).
 */
export function addScheduleEntry({
  weekday,
  subject,
  weekType = 'every',
  scope = 'group',
  lessonNumber = null,
  lessonTime = null,
  room = null,
  teacher = null,
}) {
  return request('/schedule', {
    method: 'POST',
    body: {
      scope,
      ...slotPayload({
        weekday,
        subject,
        week_type: weekType,
        lesson_number: lessonNumber,
        lesson_time: lessonTime,
        room,
        teacher,
      }),
    },
  });
}

const SLOT_DETAIL_FIELDS = ['lesson_number', 'lesson_time', 'room', 'teacher'];

/**
 * Слот для API: день/предмет/тип недели + заданные детали пары.
 *
 * Пустые детали не отправляются вовсе: бэкенд трактует отсутствие поля как
 * null, а пустая строка нарисовала бы в карточке пустой разделитель.
 */
function slotPayload(slot) {
  const payload = {
    weekday: slot.weekday,
    subject: slot.subject,
    week_type: slot.week_type || 'every',
  };
  for (const field of SLOT_DETAIL_FIELDS) {
    const value = slot[field];
    if (value !== undefined && value !== null && value !== '') {
      payload[field] = value;
    }
  }
  return payload;
}

export function deleteScheduleEntry({ entryId, scope = 'group' }) {
  return request('/schedule/delete', {
    method: 'POST',
    body: { entry_id: entryId, scope },
  });
}

/** Режим расписания группы: "weekly" | "biweekly" (+ чётность текущей недели). */
export function updateScheduleMode({ scheduleMode, currentWeekParity = null }) {
  return request('/schedule/mode', {
    method: 'POST',
    body: {
      schedule_mode: scheduleMode,
      current_week_parity: currentWeekParity,
    },
  });
}

/** Скопировать общее расписание группы в своё личное. */
export function copyPersonalSchedule() {
  return request('/schedule/personal/copy', { method: 'POST', body: {} });
}

/** Сбросить личное расписание и снова жить по общему. */
export function clearPersonalSchedule() {
  return request('/schedule/personal/clear', { method: 'POST', body: {} });
}

/**
 * Черновой разбор расписания из текста и/или файлов. В БД ничего не пишет.
 *
 * `files` (Шаг 22.2) — несколько файлов одного расписания: список
 * `[{ file_base64, filename, mime_type }]`. Одиночные `fileBase64`/
 * `filename`/`mimeType` оставлены для обратной совместимости. Файлы едут
 * JSON+base64 (multipart в проекте не подключён).
 */
export function draftSchedule({
  scope = 'group',
  rawText = null,
  fileBase64 = null,
  filename = null,
  mimeType = null,
  fixedWeekday = null,
  files = null,
}) {
  const body = {
    scope,
    raw_text: rawText,
    file_base64: fileBase64,
    filename,
    mime_type: mimeType,
    fixed_weekday: fixedWeekday,
  };
  if (Array.isArray(files) && files.length) {
    body.files = files;
  }
  return request('/schedule/draft', { method: 'POST', body });
}

/* --- Уведомления о дедлайнах (Шаг 24.2) --- */

/** Действующие настройки напоминаний текущего пользователя. */
export function getNotificationSettings() {
  return request('/notifications/settings');
}

/** Частичное обновление настроек (PATCH): уходят только переданные поля. */
export function updateNotificationSettings(payload) {
  return request('/notifications/settings', { method: 'PATCH', body: payload });
}

/** Массовое сохранение пачек слотов; replace=true заменяет выбранную область.
 *
 * Слоты нормализуются, но все заданные детали пары (номер, время, аудитория,
 * преподаватель) сохраняются: они нужны карточкам Mini App.
 */
export function bulkSaveSchedule({ scope = 'group', replace = false, slots = [] }) {
  return request('/schedule/bulk', {
    method: 'POST',
    body: {
      scope,
      replace: Boolean(replace),
      slots: (Array.isArray(slots) ? slots : []).map(slotPayload),
    },
  });
}
