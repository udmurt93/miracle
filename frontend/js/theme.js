/**
 * Тема Mini App: «Системная» (Telegram / VK / браузер) или ручной выбор.
 *
 * Ручной выбор хранится в localStorage и переживает перезапуск. В режиме
 * «Системная» тема следует за платформой: Telegram отдаёт `colorScheme`,
 * VK — `appearance` в конфиге/событии `VKWebAppUpdateConfig`, обычный
 * браузер — `prefers-color-scheme`.
 *
 * Сами значения цвета живут только в `docs/design/tokens.css`; здесь
 * переключается `data-theme` на `<html>` и `meta[theme-color]`.
 */

import { getColorScheme, onColorSchemeChange } from './platform.js';

const STORAGE_KEY = 'miracle.theme';

export const THEME_SYSTEM = 'system';
export const THEME_LIGHT = 'light';
export const THEME_DARK = 'dark';

export const THEME_OPTIONS = [
  { id: THEME_SYSTEM, label: 'Системная' },
  { id: THEME_LIGHT, label: 'Светлая' },
  { id: THEME_DARK, label: 'Тёмная' },
];

let listenersBound = false;

function normalizePreference(value) {
  return value === THEME_LIGHT || value === THEME_DARK ? value : THEME_SYSTEM;
}

/** Сохранённый выбор; всё неизвестное трактуется как «Системная». */
export function getThemePreference() {
  try {
    return normalizePreference(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    return THEME_SYSTEM;
  }
}

/** Итоговая схема: ручной выбор или текущая схема платформы. */
export function resolveTheme(preference = getThemePreference()) {
  return preference === THEME_SYSTEM ? getColorScheme() : preference;
}

/** Применяет тему к документу и возвращает итоговую схему. */
export function applyTheme() {
  const scheme = resolveTheme();
  document.documentElement.dataset.theme = scheme;

  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    // Цвет берём из токена, чтобы не дублировать hex в JS.
    const background = getComputedStyle(document.documentElement)
      .getPropertyValue('--color-bg')
      .trim();
    if (background) {
      meta.setAttribute('content', background);
    }
  }
  return scheme;
}

/**
 * Сохраняет выбор и сразу применяет его. `system` удаляет ключ, чтобы
 * приложение оставалось «чистым» для будущих версий.
 */
export function setThemePreference(value) {
  const preference = normalizePreference(value);
  try {
    if (preference === THEME_SYSTEM) {
      window.localStorage.removeItem(STORAGE_KEY);
    } else {
      window.localStorage.setItem(STORAGE_KEY, preference);
    }
  } catch {
    // Приватный режим/запрет localStorage не должен ломать переключение.
  }
  return applyTheme();
}

function handlePlatformSchemeChange() {
  if (getThemePreference() === THEME_SYSTEM) {
    applyTheme();
  }
}

/**
 * Подписки на смену схемы. Вызывается один раз после инициализации SDK,
 * чтобы Telegram/VK уже успели отдать актуальную тему.
 */
export function initTheme() {
  if (listenersBound) {
    return;
  }
  listenersBound = true;

  onColorSchemeChange(handlePlatformSchemeChange);

  const media = window.matchMedia?.('(prefers-color-scheme: dark)');
  media?.addEventListener?.('change', handlePlatformSchemeChange);

  try {
    window.Telegram?.WebApp?.onEvent?.('themeChanged', handlePlatformSchemeChange);
  } catch {
    // Старые клиенты Telegram могут не поддерживать событие.
  }
}
