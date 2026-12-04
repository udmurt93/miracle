/**
 * Адаптер платформы: Telegram Mini App + автономный браузерный fallback.
 *
 * Все обращения к window.Telegram идут через этот модуль. Страница должна
 * работать в обычном браузере без VPN и без загруженного telegram-web-app.js,
 * поэтому ни одна функция здесь не является обязательной.
 */

const TELEGRAM_WAIT_MS = 1500;
const POLL_MS = 50;

export function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function telegram() {
  return window.Telegram?.WebApp || null;
}

function hashParams() {
  const raw = (window.location.hash || '').replace(/^#/, '');
  return new URLSearchParams(raw);
}

function searchParams() {
  return new URLSearchParams(window.location.search || '');
}

/**
 * Если открыты по dev-ссылке — ждать Telegram бессмысленно.
 * Если Telegram уже передал tgWebAppData в hash, ждём SDK мягко: скрипт грузится
 * с `async` и при живом VPN появится в пределах пары сотен миллисекунд.
 */
export async function waitForPlatform() {
  if (getDevUserId() !== null) {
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
  const scheme = telegram()?.colorScheme;
  if (scheme === 'dark' || scheme === 'light') {
    return scheme;
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light';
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

/** Копирование текста: Clipboard API с fallback на textarea. */
export async function copyText(text) {
  const value = String(text ?? '');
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
