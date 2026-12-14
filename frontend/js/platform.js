/**
 * Адаптер платформы: Telegram Mini App + VK Mini App + автономный браузерный
 * fallback.
 *
 * Все обращения к window.Telegram и window.vkBridge идут через этот модуль.
 * Страница должна работать в обычном браузере без VPN и без загруженных SDK,
 * поэтому ни одна функция здесь не является обязательной.
 */

const TELEGRAM_WAIT_MS = 1500;
const VK_WAIT_MS = 1500;
const VK_PROFILE_TIMEOUT_MS = 1500;
const POLL_MS = 50;

// Текущая схема VK: приходит из VKWebAppGetConfig и VKWebAppUpdateConfig.
// null означает «ещё не знаем» — тогда работает системная prefers-color-scheme.
let vkColorScheme = null;
const colorSchemeListeners = new Set();

export const PLATFORM_TELEGRAM = 'telegram';
export const PLATFORM_VK = 'vk';
export const PLATFORM_DEV = 'dev';
export const PLATFORM_WEB = 'web';

/**
 * Исходный query string фиксируем при импорте, до любых изменений URL.
 * VK требует передать launch params в POST /auth/vk ровно в том виде,
 * в котором их выдал клиент.
 */
const ORIGINAL_SEARCH = window.location.search || '';

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function telegram() {
  return window.Telegram?.WebApp || null;
}

function vkBridge() {
  return window.vkBridge || null;
}

function hashParams() {
  const raw = (window.location.hash || '').replace(/^#/, '');
  return new URLSearchParams(raw);
}

function searchParams() {
  return new URLSearchParams(window.location.search || '');
}

function originalSearchParams() {
  return new URLSearchParams(ORIGINAL_SEARCH);
}

/** ВК передал подписанные launch params в query string. */
export function isVk() {
  const params = originalSearchParams();
  return params.has('vk_user_id') && params.has('sign');
}

/**
 * Автоопределение платформы.
 *
 * Порядок важен: Telegram SDK с непустым initData — самый надёжный признак;
 * затем подписанный VK-запуск (`vk_user_id` + `sign`); затем dev-ссылка.
 */
export function getPlatform() {
  if (telegram()?.initData) {
    return PLATFORM_TELEGRAM;
  }
  if (isVk()) {
    return PLATFORM_VK;
  }
  if (getDevUserId() !== null) {
    return PLATFORM_DEV;
  }
  return PLATFORM_WEB;
}

/** Исходный query string без ведущего `?` — payload для POST /auth/vk. */
export function getLaunchParams() {
  return ORIGINAL_SEARCH.replace(/^\?/, '');
}

export function getVkUserId() {
  const raw = originalSearchParams().get('vk_user_id');
  if (!raw) {
    return null;
  }
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? Math.trunc(value) : null;
}

/**
 * Стартовый код приглашения из VK-диплинка.
 *
 * Поддерживаются оба вида: `#join_CODE` и просто `#CODE`. Telegram-хэш
 * (`tgWebAppData=...`) сюда не попадает: `=` в хэше означает query, а не код.
 */
export function getVkInviteCode() {
  if (!isVk()) {
    return '';
  }
  const raw = (window.location.hash || '').replace(/^#/, '').split('&')[0];
  if (!raw || raw.includes('=')) {
    return '';
  }
  let value = raw;
  try {
    value = decodeURIComponent(raw);
  } catch {
    // Битый процентный escape не должен ломать запуск — используем как есть.
  }
  return value.replace(/^\/+/, '').replace(/^join_/i, '').trim();
}

/**
 * Ссылка приглашения под текущую платформу.
 *
 * В VK используется готовая ссылка бэкенда в бота
 * (`vk.com/write-<id>?ref=join_<CODE>`), а не диплинк Mini App; без неё
 * остаётся только код. В Telegram — `invite_link` бэкенда.
 */
export function inviteLinkFor(code, telegramLink = '', vkLink = '') {
  const value = String(code || '').trim();
  if (!value) {
    return telegramLink || vkLink || '';
  }
  if (isVk()) {
    return String(vkLink || '').trim() || value;
  }
  return telegramLink || value;
}

/**
 * Если открыты по dev-ссылке — ждать SDK бессмысленно.
 * В VK bridge грузится с `async`; ждём его мягко, но авторизация всё равно
 * возможна по launch params без bridge.
 * Если Telegram уже передал tgWebAppData в hash, ждём SDK мягко: скрипт
 * грузится с `async` и при живом VPN появится в пределах пары сотен
 * миллисекунд.
 */
export async function waitForPlatform() {
  if (getPlatform() === PLATFORM_DEV) {
    return;
  }
  if (isVk()) {
    const startedAt = Date.now();
    while (!vkBridge() && Date.now() - startedAt < VK_WAIT_MS) {
      await sleep(POLL_MS);
    }
    return;
  }
  if (!hashParams().has('tgWebAppData')) {
    return;
  }

  const startedAt = Date.now();
  while (!telegram() && Date.now() - startedAt < TELEGRAM_WAIT_MS) {
    await sleep(POLL_MS);
  }
}

/** initData из SDK, иначе — из hash (если SDK не успел/не загрузился). */
export function getInitData() {
  const fromSdk = telegram()?.initData;
  if (fromSdk) {
    return fromSdk;
  }
  return hashParams().get('tgWebAppData') || '';
}

export function getStartParam() {
  const tg = telegram();
  if (tg?.initDataUnsafe?.start_param) {
    return tg.initDataUnsafe.start_param;
  }
  const fromSdk = tg?.initDataUnsafe?.startParam;
  if (fromSdk) {
    return fromSdk;
  }
  return (
    hashParams().get('tgWebAppStartParam') ||
    searchParams().get('tgWebAppStartParam') ||
    ''
  );
}

/** Целое число из `?dev_user_id=` или null. */
export function getDevUserId() {
  const raw = searchParams().get('dev_user_id');
  if (!raw) {
    return null;
  }
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? Math.trunc(value) : null;
}

/**
 * Отправка метода в VK Bridge с коротким таймаутом.
 *
 * Возвращает `null`, если bridge недоступен, метод не ответил вовремя или
 * упал. Никакие ошибки наружу не пробрасываются: в офлайне/чужом клиенте
 * приложение должно продолжить работу.
 */
export function vkSend(method, params = {}, timeoutMs = 4000) {
  const bridge = vkBridge();
  if (!bridge?.send) {
    return Promise.resolve(null);
  }

  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      resolve(value);
    };
    const timer = setTimeout(() => finish(null), timeoutMs);

    try {
      Promise.resolve(bridge.send(method, params)).then(
        (value) => finish(value ?? true),
        () => finish(null),
      );
    } catch {
      finish(null);
    }
  });
}

/** Профиль из VK Bridge; при таймауте — данные из launch params. */
export async function getVkProfile() {
  const params = originalSearchParams();
  let firstName = String(params.get('vk_first_name') || '').trim();
  let lastName = String(params.get('vk_last_name') || '').trim();
  let username = null;

  const info = await vkSend('VKWebAppGetUserInfo', {}, VK_PROFILE_TIMEOUT_MS);
  if (info && typeof info === 'object') {
    firstName = String(info.first_name || firstName || '').trim();
    lastName = String(info.last_name || lastName || '').trim();
    if (info.username) {
      username = String(info.username).trim() || null;
    }
  }

  // Бэкенд нормализует username сам, но ведущий "@" здесь не нужен.
  if (username) {
    username = username.replace(/^@+/, '') || null;
  }

  const fullName = [firstName, lastName].filter(Boolean).join(' ').trim();
  return { first_name: fullName || null, username };
}

function insetValue(insets, key) {
  if (!insets) {
    return 0;
  }
  const source = Array.isArray(insets) ? insets[0] : insets;
  const value = Number(source?.[key]);
  return Number.isFinite(value) && value > 0 ? value : 0;
}

function applyVkInsets(insets) {
  const root = document.documentElement;
  const top = insetValue(insets, 'top');
  const bottom = insetValue(insets, 'bottom');
  if (top > 0) {
    root.style.setProperty('--vk-inset-top', `${top}px`);
  }
  if (bottom > 0) {
    root.style.setProperty('--vk-inset-bottom', `${bottom}px`);
  }
}

/**
 * VK Bridge присылает VKWebAppUpdateConfig с insets. CSS использует
 * переменные `--vk-inset-*`, поэтому верхняя панель не перекрывается.
 */
export function setupVkViewport() {
  if (!isVk()) {
    return;
  }
  const bridge = vkBridge();
  if (!bridge?.subscribe) {
    return;
  }
  try {
    bridge.subscribe((event) => {
      const detail = event?.detail;
      if (detail?.type !== 'VKWebAppUpdateConfig') {
        return;
      }
      applyVkInsets(detail.data?.insets);
      updateVkColorScheme(detail.data);
    });
  } catch {
    // Старые версии bridge могут не поддерживать subscribe.
  }
}

/**
 * Инициализация VK Mini App. Все вызовы мягкие: если bridge недоступен,
 * приложение продолжает работать через launch params и обычный браузерный UI.
 */
export async function initVk() {
  if (!isVk()) {
    return;
  }
  setupVkViewport();
  await vkSend('VKWebAppInit', {}, VK_PROFILE_TIMEOUT_MS);
  // Конфиг содержит appearance текущей темы VK. Метод необязателен:
  // без него тему подхватит событие VKWebAppUpdateConfig.
  updateVkColorScheme(await vkSend('VKWebAppGetConfig', {}, VK_PROFILE_TIMEOUT_MS));
  await vkSend(
    'VKWebAppSetViewSettings',
    { status_bar_style: 'dark', action_bar_color: '#ffffff' },
    VK_PROFILE_TIMEOUT_MS,
  );
}

/**
 * Смещение местного часового пояса от UTC в минутах.
 *
 * `Date.getTimezoneOffset()` возвращает минуты со знаком наоборот (UTC+3 → -180),
 * поэтому знак инвертируется: UTC+3 → 180, UTC+4 → 240, UTC-5 → -300.
 * Диапазон зажимается в границы бэкенда (-720…840), чтобы PATCH не падал 422
 * на экзотических поясах вроде UTC+14:30.
 */
export function getLocalTimezoneOffsetMinutes() {
  const raw = -new Date().getTimezoneOffset();
  const minutes = Number.isFinite(raw) ? Math.trunc(raw) : 0;
  return Math.min(840, Math.max(-720, minutes));
}

export function getColorScheme() {
  // В VK Telegram-схема не должна перебивать тему ВКонтакте: SDK Telegram
  // может присутствовать на странице и отдавать значение по умолчанию.
  if (isVk()) {
    if (vkColorScheme === 'dark' || vkColorScheme === 'light') {
      return vkColorScheme;
    }
  } else {
    const scheme = telegram()?.colorScheme;
    if (scheme === 'dark' || scheme === 'light') {
      return scheme;
    }
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light';
}

/** Подписка на смену схемы Telegram/VK/браузера. Возвращает отписку. */
export function onColorSchemeChange(callback) {
  if (typeof callback !== 'function') {
    return () => {};
  }
  colorSchemeListeners.add(callback);
  return () => colorSchemeListeners.delete(callback);
}

function notifyColorSchemeChange() {
  for (const callback of colorSchemeListeners) {
    try {
      callback();
    } catch {
      // Ошибка одного подписчика не должна ломать остальные.
    }
  }
}

/**
 * Схема из VK-конфига. Актуальное поле — `appearance`; устаревшие клиенты
 * присылают `scheme` строкой (`bright_light`, `space_gray`, `vkcom_dark`).
 */
function normalizeVkScheme(config) {
  if (!config || typeof config !== 'object') {
    return null;
  }
  const appearance = String(config.appearance || '').toLowerCase();
  if (appearance === 'dark' || appearance === 'light') {
    return appearance;
  }
  const scheme = String(config.scheme || '').toLowerCase();
  if (!scheme) {
    return null;
  }
  return scheme.includes('dark') || scheme === 'space_gray' ? 'dark' : 'light';
}

function updateVkColorScheme(config) {
  const scheme = normalizeVkScheme(config);
  if (!scheme || scheme === vkColorScheme) {
    return;
  }
  vkColorScheme = scheme;
  notifyColorSchemeChange();
}

/** Тактильный отклик: типы selection | impact | success | error | warning. */
export function haptic(type = 'selection') {
  const feedback = telegram()?.HapticFeedback;
  if (!feedback) {
    return;
  }
  try {
    if (type === 'selection') {
      feedback.selectionChanged?.();
    } else if (type === 'success' || type === 'error' || type === 'warning') {
      feedback.notificationOccurred?.(type);
    } else {
      feedback.impactOccurred?.(type === 'impact' ? 'medium' : type);
    }
  } catch {
    // HapticFeedback в старых клиентах может отсутствовать частично.
  }
}

export function ready() {
  try {
    telegram()?.ready?.();
  } catch {
    // Браузерный fallback.
  }
}

export function expand() {
  try {
    telegram()?.expand?.();
  } catch {
    // Браузерный fallback.
  }
}

/** Копирование текста: VK Bridge → Clipboard API → textarea. */
export async function copyText(text) {
  const value = String(text ?? '');

  if (isVk()) {
    const result = await vkSend('VKWebAppCopyText', { text: value }, 1500);
    if (result !== null) {
      return true;
    }
  }

  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch {
    // Нет разрешения/не https — пробуем legacy-способ ниже.
  }

  const area = document.createElement('textarea');
  area.value = value;
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}
