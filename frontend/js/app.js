/**
 * Точка входа Mini App: тема, авторизация, таб-бар и маршрутизация экранов.
 *
 * Никаких сборщиков и внешних зависимостей — только нативные ES-модули.
 */

import * as api from './api.js';
import * as icons from './icons.js';
import * as platform from './platform.js';
import { el, icon } from './ui.js';
import * as addSheet from './views/add_sheet.js';
import * as groupView from './views/group.js';
import * as homeView from './views/home.js';
import * as onboarding from './views/onboarding.js';
import * as scheduleView from './views/schedule.js';
import * as searchView from './views/search.js';
import * as taskModal from './views/task_modal.js';

const TABS = [
  { id: 'home', label: 'Главная', icon: icons.home },
  { id: 'schedule', label: 'Расписание', icon: icons.calendar },
  { id: 'search', label: 'Поиск', icon: icons.search },
  { id: 'group', label: 'Группа', icon: icons.users },
];

const state = {
  auth: null,
  myId: null,
  group: null,
  members: [],
  tab: 'home',
  homeMode: 'home',
  homeFilter: 'active',
  // Как в ботах: список можно смотреть по срочности или по предмету.
  homeSort: 'deadline',
  searchQuery: '',
  searchFilter: 'all',
  // Под-экран «Настройки группы» живёт внутри вкладки «Группа».
  groupScreen: 'main',
  // Выбранная область и период расписания переживают переключение вкладок.
  scheduleScope: 'group',
  schedulePeriod: 'today',
  authError: null,
  inviteError: null,
};

const screen = document.getElementById('screen');
const tabbar = document.getElementById('tabbar');
const toastRoot = document.getElementById('toast-root');

let authStatus = 'loading';
let renderSeq = 0;
// Автосинхронизация часового пояса выполняется один раз за сессию Mini App.
let timezoneSynced = false;

/**
 * Тихая автосинхронизация местного пояса (Шаг 24.2).
 *
 * Запускается в фоне и никогда не блокирует рендер: бэкенд применяет
 * `auto_timezone_offset_minutes` только к пользователям без ручного пояса
 * (`timezone_is_manual === false`), поэтому ручной выбор не затирается.
 */
async function syncTimezoneOnce() {
  if (timezoneSynced) {
    return;
  }
  timezoneSynced = true;
  try {
    await api.updateNotificationSettings({
      auto_timezone_offset_minutes: platform.getLocalTimezoneOffsetMinutes(),
    });
  } catch {
    // Сеть/бэкенд могут не ответить — запуск приложения это не ломает.
  }
}

function toast(message) {
  const node = el('div', { class: 'toast', role: 'status', text: message });
  toastRoot.append(node);
  requestAnimationFrame(() => node.classList.add('is-visible'));
  setTimeout(() => {
    node.classList.remove('is-visible');
    setTimeout(() => node.remove(), 200);
  }, 2400);
}

function buildTabbar() {
  tabbar.replaceChildren(
    ...TABS.map((tab) =>
      el(
        'button',
        {
          class: `tab-btn${state.tab === tab.id ? ' is-active' : ''}`,
          type: 'button',
          'data-tab': tab.id,
          'aria-current': state.tab === tab.id ? 'page' : 'false',
          onClick: () => goTab(tab.id),
        },
        icon(tab.icon(21), 'tab-icon'),
        el('span', { class: 'tab-label', text: tab.label }),
      ),
    ),
  );
}

function updateTabbar() {
  for (const button of tabbar.querySelectorAll('.tab-btn')) {
    const active = button.dataset.tab === state.tab;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-current', active ? 'page' : 'false');
  }
}

function showTabbar(visible) {
  tabbar.hidden = !visible;
  // На под-экранах (архив, настройки группы, уведомления) нижняя навигация
  // не показывается, поэтому нижний отступ страницы тоже уменьшается.
  screen.classList.toggle('screen--no-tabbar', !visible);
}

function applyTheme() {
  const scheme = platform.getColorScheme();
  document.documentElement.dataset.theme = scheme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute('content', scheme === 'dark' ? '#121214' : '#F7F7F8');
  }
}

function loadingScreen() {
  screen.replaceChildren(
    el(
      'div',
      { class: 'boot-screen' },
      el('div', { class: 'logo-badge', html: icons.logoMark(56) }),
      el('div', { class: 'skeleton-line skeleton-line--short' }),
      el('div', { class: 'skeleton-line' }),
    ),
  );
}

async function goTab(tabId) {
  if (!TABS.some((tab) => tab.id === tabId)) {
    return;
  }
  state.tab = tabId;
  if (tabId === 'home') {
    state.homeMode = 'home';
  }
  if (tabId === 'group') {
    state.groupScreen = 'main';
  }
  updateTabbar();
  platform.haptic('selection');

  if (tabId === 'group') {
    try {
      state.members = await api.getGroupMembers();
    } catch {
      // Оставляем прежний список — экран всё равно отрисуется.
    }
  }
  await renderCurrent();
}

/** Шестерёнка «Главной»: владельцу — настройки группы, остальным — группа. */
async function openGroupSettings() {
  state.tab = 'group';
  state.groupScreen = state.group?.is_owner ? 'settings' : 'main';
  updateTabbar();
  platform.haptic('selection');
  try {
    state.members = await api.getGroupMembers();
  } catch {
    // Экран нарисуется и с прежним списком.
  }
  await renderCurrent();
}

/** Свежие флаги группы и состав участников после мутаций. */
async function refreshGroup() {
  try {
    state.group = await api.getMyGroup();
  } catch {
    // Сеть могла отвалиться — оставляем прежний статус.
  }
  try {
    state.members = await api.getGroupMembers();
  } catch {
    // Состав не критичен для отрисовки.
  }
}

/** Выход из группы: API → чистый онбординг. */
async function leaveGroup() {
  await api.leaveGroup();
  state.group = null;
  state.members = [];
  state.groupScreen = 'main';
  authStatus = 'onboarding';
  showTabbar(false);
  onboarding.renderWelcome(screen, ctx);
}

function openArchive() {
  state.homeMode = 'archive';
  renderCurrent();
}

function openHome() {
  state.homeMode = 'home';
  renderCurrent();
}

async function renderCurrent() {
  if (authStatus !== 'ready') {
    return;
  }
  const seq = ++renderSeq;
  const isSubScreen =
    state.homeMode === 'archive' ||
    (state.tab === 'group' && state.groupScreen !== 'main');
  showTabbar(!isSubScreen);
  buildTabbar();

  // Каждая отрисовка получает свой host: если пользователь переключил вкладку,
  // пока грузилась старая вьюха, её результат попадёт в уже отцепленный host,
  // а не поверх нового экрана.
  const host = el('div', { class: 'view-host' });
  screen.replaceChildren(host);

  if (state.tab === 'home') {
    if (state.homeMode === 'archive') {
      await homeView.renderArchive(host, ctx);
    } else {
      await homeView.renderHome(host, ctx);
    }
  } else if (state.tab === 'schedule') {
    await scheduleView.renderSchedule(host, ctx);
  } else if (state.tab === 'search') {
    searchView.renderSearch(host, ctx);
  } else if (state.tab === 'group') {
    await groupView.renderGroup(host, ctx);
  }

  if (seq !== renderSeq && host.isConnected) {
    host.remove();
  }
}

async function finishOnboarding() {
  state.group = await api.getMyGroup();
  try {
    state.members = await api.getGroupMembers();
  } catch {
    state.members = [];
  }
  authStatus = 'ready';
  state.authError = null;
  state.inviteError = null;
  void syncTimezoneOnce();
  await renderCurrent();
}

async function bootstrap() {
  authStatus = 'loading';
  state.authError = null;
  loadingScreen();
  showTabbar(false);

  const result = await onboarding.authenticate(ctx);
  if (result.status === 'ready') {
    try {
      state.members = await api.getGroupMembers();
    } catch {
      state.members = [];
    }
    authStatus = 'ready';
    void syncTimezoneOnce();
    await renderCurrent();
    return;
  }

  authStatus = 'onboarding';
  showTabbar(false);
  if (result.status === 'needs-group') {
    onboarding.renderWelcome(screen, ctx);
  } else if (result.status === 'no-telegram') {
    onboarding.renderNoTelegram(screen, ctx);
  } else {
    state.authError = result.error;
    onboarding.renderAuthError(screen, ctx);
  }
}

const ctx = {
  state,
  api,
  haptic: platform.haptic,
  toast,
  goTab,
  openArchive,
  openHome,
  openGroupSettings,
  refreshGroup,
  leaveGroup,
  renderCurrent,
  refreshCurrent: renderCurrent,
  showTabbar,
  retryAuth: bootstrap,
  finishOnboarding,
  openTask: (item) => taskModal.openTask(item, ctx),
  openAddSheet: () => addSheet.openAddSheet(ctx),
};

function registerPlatformEvents() {
  const tg = window.Telegram?.WebApp;
  if (!tg?.onEvent) {
    return;
  }
  try {
    tg.onEvent('themeChanged', applyTheme);
  } catch {
    // Старые клиенты могут не поддерживать событие.
  }
}

async function main() {
  applyTheme();
  await platform.waitForPlatform();
  platform.ready();
  platform.expand();
  // VK Bridge необязателен: инициализация мягкая и не блокирует вход.
  await platform.initVk();
  registerPlatformEvents();
  applyTheme();
  await bootstrap();
}

main();
