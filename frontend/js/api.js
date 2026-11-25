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

/* --- Группа --- */

export function getMyGroup() {
  return request('/groups/me');
}

export function getGroupMembers() {
  return request('/groups/members');
}

export function createGroup(fullName = null) {
  return request('/groups', { method: 'POST', body: { full_name: fullName } });
}

export function joinGroup(inviteCode, fullName = null) {
  return request('/groups/join', {
    method: 'POST',
    body: { invite_code: inviteCode, full_name: fullName },
  });
}

/* --- Задания --- */

export function listHomework({ includeArchived = false, sortBy = 'deadline' } = {}) {
  return request(
    `/homework${query({
      include_archived: includeArchived ? 'true' : undefined,
      sort_by: sortBy,
    })}`,
  );
}

export function searchHomework(q) {
  return request(`/homework/search${query({ q })}`);
}

export function draftHomework(rawText) {
  return request('/homework/draft', {
    method: 'POST',
    body: { raw_text: rawText },
  });
}

export function saveHomework(payload) {
  return request('/homework', { method: 'POST', body: payload });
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
