/**
 * Под-экран «Уведомления» (Шаг 24.2).
 *
 * Живёт внутри вкладки «Группа» и доступен любому участнику — владельцу и
 * обычному участнику. Все значения сохраняются сразу через
 * `PATCH /notifications/settings`; ответ бэкенда становится новым состоянием
 * экрана, поэтому нормализованные `lead_days`/`notify_time` не расходятся
 * с сервером. Время и число дней редактируются на отдельных под-экранах.
 *
 * Дизайн монохромный (Notion/Apple): только `textContent`, без внешних иконок.
 */

import * as icons from '../icons.js';
import { getLocalTimezoneOffsetMinutes, haptic } from '../platform.js';
import { el, icon } from '../ui.js';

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

/**
 * Полный список целых поясов UTC−12…UTC+14 плюс текущий пояс, если он
 * не попадает в сетку (например, UTC+5:30).
 */
function timezoneOptions(current) {
  const options = [];
  for (let hours = -12; hours <= 14; hours += 1) {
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

/** «в день сдачи», «за 1 день», «за 7 дней». */
function leadDaysText(days) {
  if (days === 0) {
    return 'в день сдачи';
  }
  const mod10 = days % 10;
  const mod100 = days % 100;
  const word = mod10 === 1 && mod100 !== 11
    ? 'день'
    : mod10 >= 2 && mod10 <= 4 && !(mod100 >= 12 && mod100 <= 14)
      ? 'дня'
      : 'дней';
  return `за ${days} ${word} до сдачи`;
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
  let activeMenu = null; // null | 'time' | 'days'

  const back = () => {
    if (activeMenu) {
      activeMenu = null;
      paint();
      return;
    }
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
      return true;
    } catch (e) {
      haptic('error');
      ctx.toast(e.detail || 'Не удалось сохранить настройки');
      // Возвращаем экран к подтверждённому сервером состоянию.
      await load({ silent: true });
      return false;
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

  const openMenu = (menu) => {
    activeMenu = menu;
    paint();
  };

  const saveTime = async (input) => {
    const normalized = normalizeTime(input.value);
    if (!normalized) {
      ctx.toast('Введите время в формате ЧЧ:ММ');
      return;
    }
    if (await save({ notify_time: normalized }, { message: 'Время сохранено' })) {
      activeMenu = null;
      paint();
    }
  };

  const saveLeadDays = async (input) => {
    const days = Number(String(input.value || '').trim());
    if (!Number.isInteger(days) || days < 0 || days > 30) {
      ctx.toast('Введите целое число от 0 до 30');
      return;
    }
    if (await save({ lead_days: days }, { message: 'Напоминания настроены' })) {
      activeMenu = null;
      paint();
    }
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
        'button',
        {
          class: 'notif-nav-row',
          type: 'button',
          onClick: () => openMenu('time'),
        },
        el('span', { class: 'notif-nav-title', text: 'Время отправки' }),
        el('span', {
          class: 'notif-nav-value',
          text: normalizeTime(settings.notify_time) || '19:00',
        }),
        el('span', { class: 'notif-nav-chevron', html: icons.chevron(16) }),
      ),
    ];

    const daysChildren = [
      el(
        'button',
        {
          class: 'notif-nav-row',
          type: 'button',
          onClick: () => openMenu('days'),
        },
        el('span', { class: 'notif-nav-title', text: 'За сколько начинать' }),
        el('span', {
          class: 'notif-nav-value',
          text: leadDaysText(settings.lead_days ?? 1),
        }),
        el('span', { class: 'notif-nav-chevron', html: icons.chevron(16) }),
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

    const timezoneField = el(
      'div',
      { class: 'notif-select-wrap' },
      timezoneSelect,
      el('span', { class: 'notif-select-chevron', html: icons.chevron(16) }),
    );

    const timezoneChildren = [
      timezoneField,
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
      settingsBlock('Напоминания', ...timeChildren, ...daysChildren),
      toggleRow({
        label: 'Напоминать о просроченных',
        hint: 'Добавлять просроченные задания в сводку',
        checked: settings.include_overdue,
        onChange: toggleOverdue,
      }),
      settingsBlock('Часовой пояс', ...timezoneChildren),
    );
  }

  function renderMenu() {
    const isTime = activeMenu === 'time';
    const input = el('input', {
      type: isTime ? 'time' : 'number',
      class: 'notif-time-input',
      min: isTime ? undefined : '0',
      max: isTime ? undefined : '30',
      step: isTime ? undefined : '1',
      inputmode: isTime ? undefined : 'numeric',
      value: isTime
        ? normalizeTime(settings.notify_time) || '19:00'
        : String(settings.lead_days ?? 1),
      'aria-label': isTime ? 'Время отправки' : 'Дней до сдачи',
    });

    const hint = isTime
      ? 'Сводка будет приходить в это местное время.'
      : '0 — только в день сдачи. Например, 7: каждый день в выбранное время, пока до сдачи не останется неделя.';

    return el(
      'div',
      { class: 'notif-body' },
      settingsBlock(
        isTime ? 'Время отправки' : 'За сколько дней начинать',
        el(
          'label',
          { class: 'notif-time-custom' },
          el('span', {
            class: 'notif-time-label',
            text: isTime ? 'Местное время' : 'Дней до сдачи (0–30)',
          }),
          input,
        ),
        el('p', { class: 'notif-menu-hint', text: hint }),
      ),
      el('button', {
        class: 'btn btn-primary notif-menu-save',
        type: 'button',
        text: 'Сохранить',
        onClick: () => (isTime ? saveTime(input) : saveLeadDays(input)),
      }),
    );
  }

  function paint() {
    const head = el(
      'header',
      { class: 'subpage-head' },
      el('button', {
        class: 'icon-btn',
        type: 'button',
        'aria-label': activeMenu ? 'Назад к уведомлениям' : 'Назад к группе',
        html: icons.back(21),
        onClick: back,
      }),
      el('h1', {
        class: 'subpage-title',
        text: activeMenu === 'time'
          ? 'Время'
          : activeMenu === 'days'
            ? 'Дни'
            : 'Уведомления',
      }),
    );

    if (loading) {
      container.replaceChildren(
        el(
          'div',
          { class: 'group-view notifications-view' },
          head,
          el(
            'div',
            { class: 'skeletons' },
            el('div', { class: 'skeleton-card' }),
            el('div', { class: 'skeleton-card' }),
          ),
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

    if (activeMenu) {
      container.replaceChildren(
        el(
          'div',
          { class: 'group-view notifications-view' },
          head,
          renderMenu(),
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
              'Сводка приходит каждый день в выбранное время, пока до сдачи остаётся не больше выбранного числа дней. Если невыполненных заданий нет, бот молчит.',
          }),
        ),
      ),
    );
  }

  paint();
  await load();
}
