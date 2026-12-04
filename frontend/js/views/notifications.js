/**
 * Под-экран «Уведомления» (Шаг 24.2).
 *
 * Живёт внутри вкладки «Группа» и доступен любому участнику — владельцу и
 * обычному участнику. Все значения сохраняются сразу через
 * `PATCH /notifications/settings`; ответ бэкенда становится новым состоянием
 * экрана, поэтому нормализованные `days_before`/`notify_time` не расходятся
 * с сервером.
 *
 * Дизайн монохромный (Notion/Apple): только `textContent`, без внешних иконок.
 */

import * as icons from '../icons.js';
import { getLocalTimezoneOffsetMinutes, haptic } from '../platform.js';
import { el, icon } from '../ui.js';

// Горизонты напоминания совпадают с ALLOWED_NOTIFY_DAYS_BEFORE бэкенда.
const DAYS_BEFORE_OPTIONS = [
  { value: 0, label: 'В день сдачи' },
  { value: 1, label: 'За 1 день' },
  { value: 2, label: 'За 2 дня' },
  { value: 3, label: 'За 3 дня' },
  { value: 7, label: 'За неделю' },
];

// Быстрые пресеты времени отправки; точное значение — через input[type=time].
const TIME_PRESETS = ['08:00', '09:00', '19:00', '20:00', '21:00'];

const MSK_OFFSET_MINUTES = 180;

/** «UTC+3», «UTC+5:30», «UTC-5». */
function formatOffset(minutes) {
  const sign = minutes < 0 ? '-' : '+';
  const abs = Math.abs(minutes);
  const hours = Math.floor(abs / 60);
  const rest = abs % 60;
  return `UTC${sign}${hours}${rest ? `:${String(rest).padStart(2, '0')}` : ''}`;
}

function offsetLabel(minutes) {
  const base = formatOffset(minutes);
  return minutes === MSK_OFFSET_MINUTES ? `${base} (МСК)` : base;
}

/** Опции пояса UTC+0…UTC+12 плюс текущий нестандартный пояс, если он вне списка. */
function timezoneOptions(current) {
  const options = [];
  for (let hours = 0; hours <= 12; hours += 1) {
    const value = hours * 60;
    options.push({ value, label: offsetLabel(value) });
  }
  if (!options.some((option) => option.value === current)) {
    options.push({ value: current, label: offsetLabel(current) });
    options.sort((a, b) => a.value - b.value);
  }
  return options;
}

function normalizeTime(value) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(value || '').trim());
  if (!match) {
    return null;
  }
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) {
    return null;
  }
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`;
}

function settingsBlock(title, ...children) {
  return el(
    'section',
    { class: 'notif-block' },
    el('h3', { class: 'notif-block-title', text: title }),
    ...children,
  );
}

function toggleRow({ label, hint, checked, onChange }) {
  const input = el('input', {
    type: 'checkbox',
    class: 'switch-input',
    'aria-label': label,
  });
  input.checked = Boolean(checked);
  input.addEventListener('change', () => onChange(input));

  return el(
    'label',
    { class: 'notif-toggle' },
    el(
      'span',
      { class: 'notif-toggle-label' },
      el('strong', { text: label }),
      hint ? el('span', { class: 'notif-toggle-hint', text: hint }) : null,
    ),
    input,
  );
}

export async function renderNotifications(container, ctx) {
  let settings = null;
  let loading = true;
  let failed = false;

  const back = () => {
    ctx.state.groupScreen = 'main';
    ctx.renderCurrent();
  };

  const save = async (payload, { message = '', type = 'selection' } = {}) => {
    try {
      settings = await ctx.api.updateNotificationSettings(payload);
      haptic('success');
      if (message) {
        ctx.toast(message);
      } else {
        haptic(type);
      }
      paint();
    } catch (e) {
      haptic('error');
      ctx.toast(e.detail || 'Не удалось сохранить настройки');
      // Возвращаем экран к подтверждённому сервером состоянию.
      await load({ silent: true });
    }
  };

  const load = async ({ silent = false } = {}) => {
    if (!silent) {
      loading = true;
      failed = false;
      paint();
    }
    try {
      settings = await ctx.api.getNotificationSettings();
      loading = false;
      failed = false;
    } catch {
      loading = false;
      failed = true;
    }
    paint();
  };

  const toggleEnabled = (input) => {
    const enabled = Boolean(input.checked);
    input.disabled = true;
    save({ enabled }, {
      message: enabled ? 'Уведомления включены' : 'Уведомления выключены',
    });
  };

  const toggleOverdue = (input) => {
    const includeOverdue = Boolean(input.checked);
    input.disabled = true;
    save({ include_overdue: includeOverdue });
  };

  const changeTime = (value) => {
    const normalized = normalizeTime(value);
    if (!normalized || normalized === settings.notify_time) {
      return;
    }
    save({ notify_time: normalized });
  };

  const toggleDay = (value) => {
    const current = Array.isArray(settings.days_before) ? settings.days_before : [];
    const next = current.includes(value)
      ? current.filter((item) => item !== value)
      : [...current, value];
    save({ days_before: next.sort((a, b) => a - b) });
  };

  const changeTimezone = (value) => {
    const offset = Number(value);
    if (!Number.isFinite(offset) || offset === settings.timezone_offset_minutes) {
      return;
    }
    save({ timezone_offset_minutes: Math.trunc(offset) });
  };

  const useDeviceTimezone = () => {
    save({
      timezone_offset_minutes: getLocalTimezoneOffsetMinutes(),
      timezone_is_manual: false,
    }, { message: 'Часовой пояс определён автоматически' });
  };

  function renderBody() {
    const enabled = Boolean(settings.enabled);

    const timeChildren = [
      el(
        'div',
        { class: 'notif-chip-row' },
        ...TIME_PRESETS.map((preset) =>
          el('button', {
            class: `chip${settings.notify_time === preset ? ' is-active' : ''}`,
            type: 'button',
            'aria-pressed': settings.notify_time === preset ? 'true' : 'false',
            text: preset,
            onClick: () => changeTime(preset),
          }),
        ),
      ),
      el(
        'label',
        { class: 'notif-time-custom' },
        el('span', { class: 'notif-time-label', text: 'Точное время' }),
        el('input', {
          type: 'time',
          class: 'notif-time-input',
          value: normalizeTime(settings.notify_time) || '09:00',
          'aria-label': 'Точное время отправки',
          onChange: (event) => changeTime(event.target.value),
        }),
      ),
    ];

    const daysChildren = [
      el(
        'div',
        { class: 'notif-chip-row notif-chip-row--wrap' },
        ...DAYS_BEFORE_OPTIONS.map((option) => {
          const active = (settings.days_before || []).includes(option.value);
          return el('button', {
            class: `chip${active ? ' is-active' : ''}`,
            type: 'button',
            'aria-pressed': active ? 'true' : 'false',
            text: option.label,
            onClick: () => toggleDay(option.value),
          });
        }),
      ),
    ];

    const timezoneSelect = el('select', {
      class: 'notif-select',
      'aria-label': 'Часовой пояс',
      onChange: (event) => changeTimezone(event.target.value),
    });
    for (const option of timezoneOptions(settings.timezone_offset_minutes)) {
      const node = el('option', { value: String(option.value), text: option.label });
      if (option.value === settings.timezone_offset_minutes) {
        node.selected = true;
      }
      timezoneSelect.append(node);
    }

    const timezoneChildren = [
      timezoneSelect,
      el(
        'div',
        { class: 'notif-timezone-status' },
        el('span', {
          class: 'notif-timezone-mode',
          text: settings.timezone_is_manual ? 'Выбран вручную' : 'Определён автоматически',
        }),
        settings.timezone_is_manual
          ? el('button', {
              class: 'link-btn',
              type: 'button',
              text: 'Определить по устройству',
              onClick: useDeviceTimezone,
            })
          : null,
      ),
    ];

    return el(
      'div',
      { class: `notif-body${enabled ? '' : ' is-dimmed'}` },
      toggleRow({
        label: 'Уведомления о дедлайнах',
        hint: 'Короткая сводка от бота в выбранное время',
        checked: enabled,
        onChange: toggleEnabled,
      }),
      settingsBlock('Время отправки', ...timeChildren),
      settingsBlock('За сколько напоминать', ...daysChildren),
      toggleRow({
        label: 'Напоминать о просроченных',
        hint: 'Добавлять просроченные задания в сводку',
        checked: settings.include_overdue,
        onChange: toggleOverdue,
      }),
      settingsBlock('Часовой пояс', ...timezoneChildren),
    );
  }

  function paint() {
    const head = el(
      'header',
      { class: 'subpage-head' },
      el('button', {
        class: 'icon-btn',
        type: 'button',
        'aria-label': 'Назад к группе',
        html: icons.back(21),
        onClick: back,
      }),
      el('h1', { class: 'subpage-title', text: 'Уведомления' }),
    );

    if (loading) {
      container.replaceChildren(
        el(
          'div',
          { class: 'group-view notifications-view' },
          head,
          el('div', { class: 'skeleton-card' }),
          el('div', { class: 'skeleton-card' }),
        ),
      );
      return;
    }

    if (failed || !settings) {
      container.replaceChildren(
        el(
          'div',
          { class: 'group-view notifications-view' },
          head,
          el(
            'div',
            { class: 'error-state' },
            el('p', { text: 'Не удалось загрузить настройки' }),
            el('button', {
              class: 'btn btn-secondary',
              type: 'button',
              text: 'Повторить',
              onClick: () => load(),
            }),
          ),
        ),
      );
      return;
    }

    container.replaceChildren(
      el(
        'div',
        { class: 'group-view notifications-view' },
        head,
        renderBody(),
        el(
          'div',
          { class: 'info-card notif-info' },
          el('div', { class: 'info-icon', html: icons.info(17) }),
          el('span', {
            class: 'info-text',
            text:
              'Если невыполненных заданий на выбранные дни нет, бот не будет присылать уведомления.',
          }),
        ),
      ),
    );
  }

  paint();
  await load();
}
