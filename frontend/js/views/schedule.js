/**
 * Вкладка «Расписание»: просмотр по дням и на неделе + шторка настройки.
 *
 * Действующее расписание = личное, иначе общее (как в боте), но переключатель
 * «Общее | Личное» показывает именно выбранную область: пустое личное не
 * подменяется общим молча. Чётность недели считается по понедельникам — то же
 * правило, что в `bot/formatting.py` (`_parity_for_date`), поэтому «Завтра»
 * после воскресенья корректно инвертирует чёт/нечёт.
 *
 * Все пользовательские строки (предметы, описания) выводятся через
 * textContent — LLM/группа не могут внедрить HTML.
 */

import * as icons from '../icons.js';
import { el, fileToBase64, formatBytes, icon, personalBadge, skeletonList } from '../ui.js';

const WEEKDAYS_FULL = [
  'Понедельник',
  'Вторник',
  'Среда',
  'Четверг',
  'Пятница',
  'Суббота',
  'Воскресенье',
];
const WEEKDAYS_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
const MONTHS_SHORT = [
  'янв',
  'фев',
  'мар',
  'апр',
  'мая',
  'июн',
  'июл',
  'авг',
  'сен',
  'окт',
  'ноя',
  'дек',
];
const PARITY_LABELS = { odd: 'Нечётная неделя', even: 'Чётная неделя' };
const MAX_IMPORT_BYTES = 10 * 1024 * 1024;
const MAX_IMPORT_FILES = 10;
const IMPORT_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.csv', '.xlsx'];
// Четыре вкладки периода: старый id `week` трактуется как «Эта неделя».
const PERIODS = ['today', 'tomorrow', 'this_week', 'next_week'];
const PERIOD_LABELS = {
  today: 'Сегодня',
  tomorrow: 'Завтра',
  this_week: 'Эта неделя',
  next_week: 'Следующая неделя',
};

function normalizePeriod(period) {
  if (period === 'week') {
    return 'this_week';
  }
  return PERIODS.includes(period) ? period : 'today';
}

/* --- Даты и чётность --- */

function startOfDay(value) {
  const date = new Date(value);
  date.setHours(0, 0, 0, 0);
  return date;
}

function todayDate() {
  return startOfDay(new Date());
}

function addDays(value, days) {
  const date = startOfDay(value);
  date.setDate(date.getDate() + days);
  return date;
}

function weekdayIndex(date) {
  return (date.getDay() + 6) % 7;
}

function mondayOf(date) {
  return addDays(date, -weekdayIndex(date));
}

function daysBetween(from, to) {
  // UTC-полночь убирает влияние перехода на летнее время на деление на 7.
  const a = Date.UTC(from.getFullYear(), from.getMonth(), from.getDate());
  const b = Date.UTC(to.getFullYear(), to.getMonth(), to.getDate());
  return Math.round((b - a) / 86400000);
}

function isoDate(date) {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
}

function shortDate(date) {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${day}.${month}`;
}

function longDate(date) {
  return `${WEEKDAYS_FULL[weekdayIndex(date)]}, ${shortDate(date)}.${date.getFullYear()}`;
}

/** «7 дек» — реальная дата дня недели в недельной вкладке. */
function dayDateLabel(date) {
  return `${date.getDate()} ${MONTHS_SHORT[date.getMonth()]}`;
}

/** Понедельник выбранной недели: текущей или следующей. */
function weekMonday(reference, period) {
  const monday = mondayOf(reference);
  return period === 'next_week' ? addDays(monday, 7) : monday;
}

/** Чётность недели целевой даты относительно идущей (по понедельникам). */
function parityForDate(target, reference, currentParity) {
  if (currentParity !== 'odd' && currentParity !== 'even') {
    return null;
  }
  const weeks = daysBetween(mondayOf(reference), mondayOf(target)) / 7;
  if (Math.abs(weeks % 2) === 0) {
    return currentParity;
  }
  return currentParity === 'odd' ? 'even' : 'odd';
}

/* --- Данные --- */

function currentView(ctx) {
  const scope = ctx.state.scheduleScope === 'personal' ? 'personal' : 'group';
  const period = normalizePeriod(ctx.state.schedulePeriod);
  return { scope, period };
}

async function loadSchedule(ctx) {
  const [groupEntries, personalEntries, items, group] = await Promise.all([
    ctx.api.listSchedule('group').catch(() => []),
    ctx.api.listSchedule('personal').catch(() => []),
    ctx.api
      .listHomework({ includeArchived: false, sortBy: 'deadline' })
      .catch(() => []),
    ctx.api.getMyGroup().catch(() => ctx.state.group || {}),
  ]);
  ctx.state.group = group;
  return {
    group,
    groupEntries: Array.isArray(groupEntries) ? groupEntries : [],
    personalEntries: Array.isArray(personalEntries) ? personalEntries : [],
    items: Array.isArray(items) ? items : [],
  };
}

function entriesForScope(data, scope) {
  return scope === 'personal' ? data.personalEntries : data.groupEntries;
}

function isBiweekly(data) {
  return data.group?.schedule_mode === 'biweekly';
}

function weekdayName(entry) {
  return WEEKDAYS_FULL[Number(entry.weekday)] || 'Пара';
}

function entryApplies(entry, date, parity, biweekly) {
  if (Number(entry.weekday) !== weekdayIndex(date)) {
    return false;
  }
  const weekType = entry.week_type || 'every';
  if (!biweekly) {
    return weekType === 'every';
  }
  return weekType === 'every' || weekType === parity;
}

function entriesForDay(entries, date, parity, biweekly) {
  return entries.filter((entry) => entryApplies(entry, date, parity, biweekly));
}

function subjectKey(value) {
  return String(value || '').trim().toLowerCase();
}

/**
 * Разложить задания дня по парам: задание крепится к ПОСЛЕДНЕЙ паре с тем же
 * предметом (как в боте). Если предмет стоит в дне дважды, ДЗ под первой парой
 * было бы путаницей, а под каждой — дублем.
 */
function attachHomework(dayEntries, dayItems) {
  const lastIndex = new Map();
  dayEntries.forEach((entry, index) => {
    const key = subjectKey(entry.subject);
    if (key) {
      lastIndex.set(key, index);
    }
  });

  const used = new Set();
  const attached = new Map();
  dayEntries.forEach((entry, index) => {
    const key = subjectKey(entry.subject);
    if (!key || lastIndex.get(key) !== index) {
      return;
    }
    const bucket = dayItems.filter(
      (item) => !used.has(item.id) && subjectKey(item.subject) === key,
    );
    if (!bucket.length) {
      return;
    }
    for (const item of bucket) {
      used.add(item.id);
    }
    attached.set(entry.id, bucket);
  });
  return {
    attached,
    outside: dayItems.filter((item) => !used.has(item.id)),
  };
}

function isCompleted(item, myId) {
  // Приоритет у флага `completed`: `completed_by` хранит только Telegram id,
  // поэтому VK-пользователь по нему свою отметку не увидит.
  if (typeof item.completed === 'boolean') {
    return item.completed;
  }
  return Array.isArray(item.completed_by) && item.completed_by.includes(myId);
}

async function toggleHomework(item, ctx, rerender) {
  try {
    const result = await ctx.api.toggleHomework(item.id);
    const set = new Set(item.completed_by || []);
    if (result.completed) {
      set.add(ctx.state.myId);
    } else {
      set.delete(ctx.state.myId);
    }
    item.completed_by = [...set];
    item.completed = result.completed;
    ctx.haptic(result.completed ? 'success' : 'selection');
    rerender();
  } catch (error) {
    ctx.haptic('error');
    ctx.toast(error.detail || 'Не удалось изменить статус');
  }
}

/* --- Мелкие элементы --- */

function weekTypeTag(entry, biweekly) {
  const weekType = entry.week_type || 'every';
  if (!biweekly || (weekType !== 'odd' && weekType !== 'even')) {
    return null;
  }
  return el('span', {
    class: 'pair-tag',
    text: weekType === 'odd' ? '(нечёт)' : '(чёт)',
  });
}

function parityBadge(parity) {
  if (!parity) {
    return null;
  }
  return el('span', { class: 'parity-badge', text: PARITY_LABELS[parity] });
}

/** Монохромный бейдж номера пары: `1`, `2`, … (null, если номера нет). */
function pairNumberBadge(entry) {
  const number = Number(entry.lesson_number);
  if (!Number.isFinite(number) || number <= 0) {
    return null;
  }
  return el('span', { class: 'pair-number', text: String(number) });
}

/** Время, аудитория, преподаватель — только заполненные поля, без «null». */
function pairMeta(entry) {
  const parts = [];
  for (const value of [entry.lesson_time, entry.room, entry.teacher]) {
    const text = String(value ?? '').trim();
    if (text) {
      parts.push(el('span', { class: 'pair-meta-item', text }));
    }
  }
  if (!parts.length) {
    return null;
  }
  return el('div', { class: 'pair-meta' }, ...parts);
}

function homeworkRow(item, ctx, rerender, { compact = false } = {}) {
  const completed = isCompleted(item, ctx.state.myId);
  const checkbox = el('button', {
    class: `task-check task-check--small${completed ? ' is-done' : ''}`,
    type: 'button',
    'aria-label': completed ? 'Вернуть в невыполненные' : 'Отметить выполненным',
    html: completed ? icons.check(14) : '',
    onClick: (event) => {
      event.stopPropagation();
      toggleHomework(item, ctx, rerender);
    },
  });

  return el(
    'div',
    {
      class: `sched-hw${completed ? ' is-completed' : ''}${compact ? ' sched-hw--compact' : ''}`,
      role: 'button',
      tabindex: '0',
      onClick: () => ctx.openTask(item),
      onKeydown: (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          ctx.openTask(item);
        }
      },
    },
    checkbox,
    el('span', { class: 'sched-hw-text', text: item.description || 'Без описания' }),
    // Личное задание в компактной строке расписания — только замок (Шаг 23.2).
    personalBadge(item, { compact: true }),
  );
}

function pairCard(entry, homeworkItems, ctx, rerender) {
  return el(
    'div',
    { class: 'pair-card' },
    el(
      'div',
      { class: 'pair-head' },
      pairNumberBadge(entry),
      el('span', { class: 'pair-title', text: entry.subject || 'Без предмета' }),
    ),
    pairMeta(entry),
    homeworkItems.length
      ? el(
          'div',
          { class: 'pair-homework' },
          ...homeworkItems.map((item) => homeworkRow(item, ctx, rerender)),
        )
      : null,
  );
}

function outsideBlock(items, ctx, rerender) {
  return el(
    'div',
    { class: 'outside-block' },
    el(
      'div',
      { class: 'outside-head' },
      el('span', { class: 'outside-title', text: 'Вне пар' }),
      el('span', { class: 'outside-hint', text: 'Задания без подходящей пары' }),
    ),
    ...items.map((item) => homeworkRow(item, ctx, rerender, { compact: true })),
  );
}

function infoPlate() {
  return el(
    'div',
    { class: 'info-card info-card--muted' },
    el('div', { class: 'info-icon', html: icons.info(18) }),
    el('div', {
      class: 'info-text',
      text: 'Расписание автоматически учитывает чётность недель',
    }),
  );
}

function actionRow(title, iconHtml, onClick, hint = null) {
  return el(
    'button',
    { class: 'sheet-action', type: 'button', onClick },
    el('span', { class: 'sheet-action-icon', html: iconHtml }),
    el(
      'span',
      { class: 'sheet-action-body' },
      el('span', { class: 'sheet-action-title', text: title }),
      hint ? el('span', { class: 'sheet-action-hint', text: hint }) : null,
    ),
    icon(icons.chevron(18), 'sheet-action-chevron'),
  );
}

function pillButton(label, active, onClick) {
  return el('button', {
    class: `pill${active ? ' is-active' : ''}`,
    type: 'button',
    role: 'tab',
    'aria-selected': active ? 'true' : 'false',
    text: label,
    onClick,
  });
}

function weekdayChips(active, onPick) {
  return el(
    'div',
    { class: 'weekday-grid' },
    ...WEEKDAYS_SHORT.map((label, index) =>
      el('button', {
        class: `weekday-chip${active === index ? ' is-active' : ''}`,
        type: 'button',
        text: label,
        onClick: () => onPick(index),
      }),
    ),
  );
}

/* --- Шторка настройки --- */

function parseSlotToken(raw) {
  const text = String(raw || '').trim();
  const match = text.match(/\s*\((нечёт|нечет|чёт|чет|odd|even)\)\s*$/i);
  if (!match) {
    return { subject: text, weekType: 'every' };
  }
  const tag = match[1].toLowerCase();
  const subject = text.slice(0, match.index).trim() || text;
  const odd = tag === 'нечёт' || tag === 'нечет' || tag === 'odd';
  return { subject, weekType: odd ? 'odd' : 'even' };
}

function splitSlotTokens(raw) {
  return String(raw || '')
    .split(/[,;\n]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function closeOverlay(overlay) {
  overlay.classList.remove('is-open');
  setTimeout(() => overlay.remove(), 240);
}

function openSettingsSheet(ctx, view, data, reload) {
  let current = data;
  let screen = 'menu';
  let weekday = weekdayIndex(todayDate());
  let askParity = false;
  let busy = false;

  const headHost = el('div');
  const body = el('div', { class: 'sheet-body' });
  const footerHost = el('div', { class: 'sheet-footer' });

  const overlay = el(
    'div',
    { class: 'overlay overlay--sheet', role: 'dialog', 'aria-modal': 'true' },
    el('div', { class: 'sheet' }, headHost, body, footerHost),
  );
  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      closeOverlay(overlay);
    }
  });

  const scopeLabel = view.scope === 'personal' ? 'Личное расписание' : 'Общее расписание';

  const setHead = (title, onBack = null) => {
    headHost.replaceChildren(
      el(
        'header',
        { class: 'sheet-head' },
        onBack
          ? el('button', {
              class: 'icon-btn',
              type: 'button',
              'aria-label': 'Назад',
              html: icons.back(21),
              onClick: onBack,
            })
          : null,
        el('h2', { class: 'sheet-title', text: title }),
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Закрыть',
          html: icons.close(21),
          onClick: () => closeOverlay(overlay),
        }),
      ),
    );
  };

  const withBusy = async (button, label, action) => {
    if (busy) {
      return;
    }
    busy = true;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = label;
    try {
      await action();
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось сохранить расписание');
    } finally {
      busy = false;
      button.disabled = false;
      button.textContent = original;
    }
  };

  const refresh = async () => {
    current = await reload();
    render();
  };

  const applyMode = async (nextMode, parity) => {
    try {
      await ctx.api.updateScheduleMode({
        scheduleMode: nextMode,
        currentWeekParity: parity || null,
      });
      ctx.haptic('success');
      ctx.toast('Режим расписания обновлён');
      askParity = false;
      await refresh();
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось изменить режим');
    }
  };

  const modeSection = () => {
    const mode = current.group?.schedule_mode || 'weekly';
    const parity = current.group?.current_week_parity;
    const biweekly = mode === 'biweekly';

    const block = el(
      'div',
      { class: 'settings-block' },
      el('div', { class: 'settings-block-title', text: 'Режим недель' }),
      el(
        'div',
        { class: 'pill-switch pill-switch--compact' },
        pillButton('1 неделя', !biweekly, () => applyMode('weekly', null)),
        pillButton('2 недели', biweekly, () => {
          if (biweekly) {
            return;
          }
          if (parity === 'odd' || parity === 'even') {
            applyMode('biweekly', parity);
            return;
          }
          askParity = true;
          render();
        }),
      ),
    );

    if (biweekly) {
      block.append(
        el(
          'div',
          { class: 'settings-inline' },
          el('span', {
            class: 'settings-inline-text',
            text: parity ? `Сейчас идёт: ${PARITY_LABELS[parity].toLowerCase()}` : 'Чётность не задана',
          }),
          parity
            ? el('button', {
                class: 'link-btn',
                type: 'button',
                text: 'Сменить чётность',
                onClick: () => applyMode('biweekly', parity === 'odd' ? 'even' : 'odd'),
              })
            : null,
        ),
      );
    }

    if (askParity && !biweekly) {
      block.append(
        el(
          'div',
          { class: 'parity-ask' },
          el('div', { class: 'parity-ask-title', text: 'Какая неделя идёт сейчас?' }),
          el(
            'div',
            { class: 'parity-ask-actions' },
            el('button', {
              class: 'btn btn-secondary btn-small',
              type: 'button',
              text: 'Нечётная',
              onClick: () => applyMode('biweekly', 'odd'),
            }),
            el('button', {
              class: 'btn btn-secondary btn-small',
              type: 'button',
              text: 'Чётная',
              onClick: () => applyMode('biweekly', 'even'),
            }),
          ),
        ),
      );
    }

    return block;
  };

  const personalSection = () => {
    const hasGroup = Boolean(current.group?.has_group_schedule) || current.groupEntries.length > 0;
    const hasPersonal = current.personalEntries.length > 0;
    const block = el(
      'div',
      { class: 'settings-block' },
      el('div', { class: 'settings-block-title', text: 'Личное расписание' }),
    );

    if (hasGroup) {
      block.append(
        actionRow(
          'Скопировать из группы',
          icons.copy(19),
          () => copyPersonal(),
          hasPersonal
            ? 'Заменит текущее личное расписание копией общего'
            : 'Создаст личную копию общего расписания',
        ),
      );
    }

    if (hasPersonal) {
      block.append(
        el('button', {
          class: 'btn btn-danger btn-block',
          type: 'button',
          text: 'Удалить своё расписание',
          onClick: () => clearPersonal(),
        }),
        el('p', { class: 'settings-hint', text: 'После удаления снова действует общее расписание группы.' }),
      );
    }

    if (!hasGroup && !hasPersonal) {
      block.append(
        el('p', {
          class: 'settings-hint',
          text: 'Своё расписание можно добавить вручную или загрузить файлом.',
        }),
      );
    }

    return block;
  };

  async function copyPersonal() {
    try {
      await ctx.api.copyPersonalSchedule();
      ctx.haptic('success');
      ctx.toast('Скопировано из группы');
      await refresh();
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось скопировать расписание');
    }
  }

  async function clearPersonal() {
    try {
      await ctx.api.clearPersonalSchedule();
      ctx.haptic('success');
      ctx.toast('Личное расписание удалено');
      await refresh();
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось удалить расписание');
    }
  }

  const renderMenu = () => {
    setHead('Настройка расписания');
    footerHost.replaceChildren();

    const children = [
      el('p', { class: 'settings-hint', text: scopeLabel }),
      actionRow(
        'Добавить / править пары по дням',
        icons.calendar(19),
        () => {
          screen = 'days';
          render();
        },
        'Ввод вручную или списком за один раз',
      ),
      actionRow(
        'Загрузить фото / CSV / XLSX / текст',
        icons.upload(19),
        () => openImportSheet(ctx, view.scope, current, async (saved) => {
          if (saved) {
            await refresh();
          }
        }),
        'До 10 МБ, распознавание через ИИ',
      ),
    ];

    if (view.scope === 'personal') {
      children.push(personalSection());
    }
    if (view.scope === 'group' && current.group?.is_owner) {
      children.push(modeSection());
    }

    body.replaceChildren(...children);
  };

  const removeEntry = async (entry, button) => {
    await withBusy(button, '…', async () => {
      await ctx.api.deleteScheduleEntry({ entryId: entry.id, scope: view.scope });
      ctx.haptic('success');
      ctx.toast('Пара удалена');
      await refresh();
    });
  };

  const renderDays = () => {
    setHead('Пары по дням', () => {
      screen = 'menu';
      render();
    });
    footerHost.replaceChildren();

    const biweekly = isBiweekly(current);
    const source = entriesForScope(current, view.scope);
    const dayEntries = source
      .filter((entry) => Number(entry.weekday) === weekday)
      .sort((a, b) => a.id - b.id);

    const error = el('p', { class: 'form-error', hidden: true });
    const showError = (message) => {
      error.textContent = message;
      error.hidden = false;
    };

    const list = el(
      'div',
      { class: 'slot-list' },
      ...(dayEntries.length
        ? dayEntries.map((entry) =>
            el(
              'div',
              { class: 'slot-row' },
              el(
                'div',
                { class: 'slot-body' },
                el('span', { class: 'slot-subject', text: entry.subject }),
                weekTypeTag(entry, biweekly),
              ),
              el('button', {
                class: 'icon-btn icon-btn--small',
                type: 'button',
                'aria-label': 'Удалить пару',
                html: icons.trash(18),
                onClick: (event) => removeEntry(entry, event.currentTarget),
              }),
            ),
          )
        : [el('p', { class: 'muted', text: 'В этот день пар пока нет' })]),
    );

    const input = el('input', {
      class: 'input',
      type: 'text',
      placeholder: 'Математика',
      autocomplete: 'off',
    });

    // Детали пары — опциональные и компактные: быстро добавить один предмет
    // должно быть так же легко, как раньше.
    const details = {
      number: el('input', {
        class: 'input input--compact',
        type: 'number',
        min: '1',
        max: '20',
        placeholder: '№ пары',
        autocomplete: 'off',
      }),
      time: el('input', {
        class: 'input input--compact',
        type: 'text',
        placeholder: 'Время',
        autocomplete: 'off',
      }),
      room: el('input', {
        class: 'input input--compact',
        type: 'text',
        placeholder: 'Аудитория',
        autocomplete: 'off',
      }),
      teacher: el('input', {
        class: 'input input--compact',
        type: 'text',
        placeholder: 'Преподаватель',
        autocomplete: 'off',
      }),
    };

    const readDetails = () => {
      const number = Number(details.number.value);
      return {
        lessonNumber: Number.isFinite(number) && number > 0 ? number : null,
        lessonTime: details.time.value.trim() || null,
        room: details.room.value.trim() || null,
        teacher: details.teacher.value.trim() || null,
      };
    };

    const clearDetails = () => {
      for (const field of Object.values(details)) {
        field.value = '';
      }
    };

    const applyDayText = async () => {
      const text = input.value.trim();
      if (!text) {
        showError('Введите предмет или список пар через запятую');
        return;
      }
      const tokens = splitSlotTokens(text);
      error.hidden = true;

      if (tokens.length === 1) {
        const slot = parseSlotToken(tokens[0]);
        if (!slot.subject) {
          showError('Название предмета не может быть пустым');
          return;
        }
        await ctx.api.addScheduleEntry({
          weekday,
          subject: slot.subject,
          weekType: biweekly ? slot.weekType : 'every',
          scope: view.scope,
          ...readDetails(),
        });
        return;
      }

      // Список пар: сначала пробуем ИИ с фиксированным днём, но при
      // недоступности Gemini (503/502/сеть) разбираем ввод сами — добавление
      // расписания не должно зависеть от внешнего провайдера.
      let slots = null;
      try {
        const draft = await ctx.api.draftSchedule({
          scope: view.scope,
          rawText: text,
          fixedWeekday: weekday,
        });
        slots = Array.isArray(draft.slots) ? draft.slots : [];
      } catch {
        slots = null;
      }

      if (!slots || !slots.length) {
        slots = tokens.map((token) => ({ ...parseSlotToken(token), weekday }));
      }

      const payload = slots
        .filter((slot) => String(slot.subject || '').trim())
        .map((slot) => ({
          weekday,
          subject: String(slot.subject).trim(),
          week_type: biweekly ? slot.week_type || 'every' : 'every',
          // Детали, которые вернула модель: терять их при сохранении нельзя.
          lesson_number: slot.lesson_number ?? null,
          lesson_time: slot.lesson_time || null,
          room: slot.room || null,
          teacher: slot.teacher || null,
        }));

      if (!payload.length) {
        showError('Не удалось разобрать пары — уточните названия предметов');
        return;
      }

      await ctx.api.bulkSaveSchedule({
        scope: view.scope,
        replace: false,
        slots: payload,
      });
    };

    const addButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Добавить',
      onClick: () =>
        withBusy(addButton, 'Добавляем…', async () => {
          try {
            await applyDayText();
          } catch (error) {
            showError(error.detail || 'Не удалось добавить пары');
            throw error;
          }
          input.value = '';
          clearDetails();
          ctx.haptic('success');
          ctx.toast('Расписание обновлено');
          await refresh();
        }),
    });

    body.replaceChildren(
      weekdayChips(weekday, (index) => {
        weekday = index;
        ctx.haptic('selection');
        render();
      }),
      el('div', { class: 'settings-block-title', text: WEEKDAYS_FULL[weekday] }),
      list,
      el(
        'div',
        { class: 'add-slot-block' },
        input,
        el(
          'div',
          { class: 'slot-details' },
          details.number,
          details.time,
          details.room,
          details.teacher,
        ),
        addButton,
      ),
      el('p', {
        class: 'settings-hint',
        text: 'Один предмет или список: «Математика, физика (чёт)». Детали пары (№, время, аудитория, преподаватель) — по желанию.',
      }),
      error,
    );
    footerHost.replaceChildren();
  };

  const render = () => {
    if (screen === 'days') {
      renderDays();
    } else {
      renderMenu();
    }
  };

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
  render();
}

/* --- Шторка импорта --- */

function openImportSheet(ctx, scope, data, onSaved) {
  let tab = 'file';
  let files = [];
  let rawText = '';
  let draft = null;
  let busy = false;

  const areaEmpty = scope === 'personal'
    ? !data.personalEntries.length
    : !data.groupEntries.length;

  const error = el('p', { class: 'form-error', hidden: true });
  const showError = (message) => {
    error.textContent = message;
    error.hidden = false;
  };

  const headHost = el('div');
  const body = el('div', { class: 'sheet-body' });
  const footer = el('div', { class: 'sheet-footer' });

  const overlay = el(
    'div',
    { class: 'overlay overlay--sheet', role: 'dialog', 'aria-modal': 'true' },
    el('div', { class: 'sheet' }, headHost, body, footer),
  );
  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      closeOverlay(overlay);
    }
  });

  const setHead = (title, onBack = null) => {
    headHost.replaceChildren(
      el(
        'header',
        { class: 'sheet-head' },
        onBack
          ? el('button', {
              class: 'icon-btn',
              type: 'button',
              'aria-label': 'Назад',
              html: icons.back(21),
              onClick: onBack,
            })
          : null,
        el('h2', { class: 'sheet-title', text: title }),
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Закрыть',
          html: icons.close(21),
          onClick: () => closeOverlay(overlay),
        }),
      ),
    );
  };

  const fileInput = el('input', {
    type: 'file',
    multiple: true,
    accept: '.jpg,.jpeg,.png,.webp,.csv,.xlsx,image/jpeg,image/png,image/webp,text/csv',
    class: 'visually-hidden',
  });
  fileInput.addEventListener('change', () => {
    error.hidden = true;
    for (const picked of Array.from(fileInput.files || [])) {
      const name = String(picked.name || '').toLowerCase();
      const allowed = IMPORT_EXTENSIONS.some((extension) => name.endsWith(extension));
      if (!allowed) {
        showError('Поддерживаются фото (jpg, png, webp), CSV и XLSX');
        continue;
      }
      if (picked.size > MAX_IMPORT_BYTES) {
        showError('Файл больше 10 МБ');
        continue;
      }
      if (files.length >= MAX_IMPORT_FILES) {
        showError('Можно загрузить не больше 10 файлов');
        break;
      }
      files.push(picked);
    }
    fileInput.value = '';
    renderComposer();
  });

  const recognize = async (button) => {
    if (busy) {
      return;
    }
    const payload = { scope };
    if (tab === 'file') {
      if (!files.length) {
        showError('Выберите файл с расписанием');
        return;
      }
      // Все файлы одного расписания — ОДНИМ запросом: бэкенд разбирает их
      // как единый источник, а не как несколько независимых расписаний.
      payload.files = await Promise.all(
        files.map(async (picked) => ({
          file_base64: await fileToBase64(picked),
          filename: picked.name,
          mime_type: picked.type || 'application/octet-stream',
        })),
      );
      const caption = rawText.trim();
      if (caption) {
        payload.rawText = caption;
      }
    } else {
      const text = rawText.trim();
      if (!text) {
        showError('Введите расписание текстом');
        return;
      }
      payload.rawText = text;
    }

    busy = true;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = 'Распознаём…';
    error.hidden = true;
    try {
      const result = await ctx.api.draftSchedule(payload);
      draft = result;
      ctx.haptic('success');
      renderPreview();
    } catch (e) {
      ctx.haptic('error');
      showError(
        e.status === 503
          ? 'ИИ временно недоступен. Добавьте пары вручную в настройках.'
          : e.detail || 'Не удалось распознать расписание',
      );
    } finally {
      busy = false;
      button.disabled = false;
      button.textContent = original;
    }
  };

  const save = async (replace, button) => {
    if (busy) {
      return;
    }
    const slots = (draft?.slots || [])
      .filter((slot) => String(slot.subject || '').trim())
      .map((slot) => ({
        weekday: Number(slot.weekday),
        subject: String(slot.subject).trim(),
        week_type: slot.week_type || 'every',
        // Все распознанные поля едут целиком: карточки Mini App их показывают.
        lesson_number: slot.lesson_number ?? null,
        lesson_time: slot.lesson_time || null,
        room: slot.room || null,
        teacher: slot.teacher || null,
      }));
    if (!slots.length) {
      showError('В расписании не нашлось ни одной пары');
      return;
    }

    busy = true;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = 'Сохраняем…';
    try {
      await ctx.api.bulkSaveSchedule({ scope, replace, slots });
      ctx.haptic('success');
      ctx.toast('Расписание сохранено');
      closeOverlay(overlay);
      await onSaved(true);
    } catch (e) {
      ctx.haptic('error');
      showError(e.detail || 'Не удалось сохранить расписание');
    } finally {
      busy = false;
      button.disabled = false;
      button.textContent = original;
    }
  };

  const renderComposer = () => {
    setHead('Импорт расписания');
    const chooseButton = el(
      'button',
      { class: 'attach-row', type: 'button', onClick: () => fileInput.click() },
      el('span', { class: 'attach-row-icon', html: icons.upload(19) }),
      el('span', {
        class: 'attach-row-text',
        text: files.length ? 'Добавить ещё файлы' : 'Выбрать файлы или фото',
      }),
      el('span', { class: 'attach-row-hint', text: 'до 10 файлов, 10 МБ' }),
    );

    // Список выбранных файлов: можно добавить ещё или убрать любой до отправки.
    const fileList = files.length
      ? el(
          'div',
          { class: 'file-list' },
          ...files.map((picked, index) =>
            el(
              'div',
              { class: 'file-chip' },
              el('span', { class: 'file-chip-name', text: picked.name }),
              el('span', { class: 'file-chip-size', text: formatBytes(picked.size) }),
              el('button', {
                class: 'icon-btn icon-btn--small',
                type: 'button',
                'aria-label': 'Убрать файл',
                html: icons.close(16),
                onClick: () => {
                  files = files.filter((_, position) => position !== index);
                  renderComposer();
                },
              }),
            ),
          ),
        )
      : null;

    const textarea = el('textarea', {
      class: 'textarea composer-textarea',
      rows: tab === 'file' ? '2' : '5',
      placeholder:
        tab === 'file'
          ? 'Подпись к файлам: группа, семестр (необязательно)'
          : 'Понедельник: Математика, Физика (нечёт)\nВторник: История',
    });
    textarea.value = rawText;
    textarea.addEventListener('input', () => {
      rawText = textarea.value;
    });

    const submit = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Распознать',
      onClick: () => recognize(submit),
    });

    body.replaceChildren(
      el(
        'div',
        { class: 'pill-switch' },
        pillButton('Файлы / фото', tab === 'file', () => {
          tab = 'file';
          ctx.haptic('selection');
          renderComposer();
        }),
        pillButton('Текст', tab === 'text', () => {
          tab = 'text';
          ctx.haptic('selection');
          renderComposer();
        }),
      ),
      fileInput,
      tab === 'file'
        ? el(
            'div',
            { class: 'files-block' },
            chooseButton,
            fileList,
            el('p', {
              class: 'settings-hint',
              text: 'Фото доски, CSV или XLSX. Можно выбрать несколько файлов одного расписания. Формат .xls не поддерживается.',
            }),
            textarea,
          )
        : textarea,
      error,
    );
    footer.replaceChildren(submit);
  };

  const draftSlotRow = (slot) =>
    el(
      'div',
      { class: 'draft-slot' },
      pairNumberBadge(slot),
      el('span', { class: 'draft-subject', text: String(slot.subject || '') }),
      pairMeta(slot),
      slot.is_new_subject
        ? el('span', { class: 'draft-badge', text: 'новый' })
        : null,
    );

  const draftDayGroups = (slots) => {
    const byDay = new Map();
    for (const slot of slots) {
      const index = Number(slot.weekday);
      if (!byDay.has(index)) {
        byDay.set(index, []);
      }
      byDay.get(index).push(slot);
    }
    return [...byDay.keys()]
      .sort((a, b) => a - b)
      .map((index) =>
        el(
          'div',
          { class: 'draft-day' },
          el('div', { class: 'draft-day-title', text: WEEKDAYS_FULL[index] || 'День' }),
          ...byDay.get(index).map(draftSlotRow),
        ),
      );
  };

  const renderPreview = () => {
    setHead('Предпросмотр', () => {
      draft = null;
      renderComposer();
    });

    const slots = Array.isArray(draft?.slots) ? draft.slots : [];
    const hasParity = slots.some(
      (slot) => slot.week_type === 'odd' || slot.week_type === 'even',
    );
    // Двухнедельный формат: две чёткие вкладки-блока вместо хаотичного
    // смешивания с метками (чёт)/(нечёт). `every`-пары видны в обеих неделях.
    const sections = hasParity
      ? [
          {
            title: 'Нечётная неделя',
            slots: slots.filter(
              (slot) => (slot.week_type || 'every') === 'every' || slot.week_type === 'odd',
            ),
          },
          {
            title: 'Чётная неделя',
            slots: slots.filter(
              (slot) => (slot.week_type || 'every') === 'every' || slot.week_type === 'even',
            ),
          },
        ]
      : [{ title: null, slots }];

    const sectionNodes = sections
      .filter((section) => section.slots.length)
      .map((section) =>
        el(
          'div',
          { class: 'draft-section' },
          section.title
            ? el('div', { class: 'draft-section-title', text: section.title })
            : null,
          ...draftDayGroups(section.slots),
        ),
      );

    const saveButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: areaEmpty ? 'Сохранить' : 'Дополнить',
      onClick: () => save(false, saveButton),
    });

    body.replaceChildren(
      el(
        'div',
        { class: 'draft-list' },
        ...(sectionNodes.length
          ? sectionNodes
          : [el('p', { class: 'muted', text: 'Пары не распознаны' })]),
      ),
      newSubjectsNote(draft?.new_subjects),
      el('p', {
        class: 'settings-hint',
        text: areaEmpty
          ? 'Область пуста — просто сохраним распознанное.'
          : 'Дополнить добавит пары к текущим, заменить — сотрёт только эту область.',
      }),
      error,
    );

    if (areaEmpty) {
      footer.replaceChildren(saveButton);
    } else {
      const replaceButton = el('button', {
        class: 'btn btn-secondary btn-block',
        type: 'button',
        text: 'Заменить целиком',
        onClick: () => save(true, replaceButton),
      });
      footer.replaceChildren(saveButton, replaceButton);
    }
  };

  const render = () => {
    if (draft) {
      renderPreview();
    } else {
      renderComposer();
    }
  };

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
  render();
}

function newSubjectsNote(subjects) {
  const list = Array.isArray(subjects) ? subjects : [];
  if (!list.length) {
    return null;
  }
  return el(
    'div',
    { class: 'draft-note' },
    el('span', { class: 'draft-note-title', text: 'Новые предметы:' }),
    el('span', { class: 'draft-note-text', text: list.join(', ') }),
  );
}

/* --- Экран --- */

function emptyCard({ title, text, actions }) {
  return el(
    'div',
    { class: 'schedule-empty' },
    el('div', { class: 'schedule-empty-icon', html: icons.calendar(26) }),
    el('h2', { class: 'schedule-empty-title', text: title }),
    el('p', { class: 'schedule-empty-text', text }),
    actions.length ? el('div', { class: 'schedule-empty-actions' }, ...actions) : null,
  );
}

function emptyActions(ctx, view, data, reload, onSettings) {
  if (view.scope === 'group') {
    if (data.group?.is_owner) {
      return [
        el('button', {
          class: 'btn btn-primary btn-small',
          type: 'button',
          text: 'Добавить пары',
          onClick: () => openSettingsSheet(ctx, view, data, reload),
        }),
        el('button', {
          class: 'link-btn',
          type: 'button',
          text: 'Загрузить файл / фото',
          onClick: () => openImportSheet(ctx, view.scope, data, () => reload()),
        }),
      ];
    }
    return [
      el('button', {
        class: 'btn btn-secondary btn-small',
        type: 'button',
        text: 'Открыть личное',
        onClick: () => {
          ctx.state.scheduleScope = 'personal';
          onSettings();
        },
      }),
    ];
  }

  const actions = [];
  if (data.groupEntries.length) {
    actions.push(
      el('button', {
        class: 'btn btn-secondary btn-small',
        type: 'button',
        text: 'Скопировать из группы',
        onClick: async () => {
          try {
            await ctx.api.copyPersonalSchedule();
            ctx.haptic('success');
            ctx.toast('Скопировано из группы');
            await reload();
          } catch (error) {
            ctx.haptic('error');
            ctx.toast(error.detail || 'Не удалось скопировать');
          }
        },
      }),
    );
  }
  actions.push(
    el('button', {
      class: 'btn btn-primary btn-small',
      type: 'button',
      text: 'Добавить пары',
      onClick: () => openSettingsSheet(ctx, view, data, reload),
    }),
    el('button', {
      class: 'link-btn',
      type: 'button',
      text: 'Загрузить файл / фото',
      onClick: () => openImportSheet(ctx, view.scope, data, () => reload()),
    }),
  );
  return actions;
}

function dayView(ctx, view, data, reload) {
  const reference = todayDate();
  const target = view.period === 'tomorrow' ? addDays(reference, 1) : reference;
  const biweekly = isBiweekly(data);
  const parity = biweekly
    ? parityForDate(target, reference, data.group?.current_week_parity)
    : null;
  const source = entriesForScope(data, view.scope);
  const dayEntries = entriesForDay(source, target, parity, biweekly);
  const dayItems = data.items.filter((item) => item.deadline === isoDate(target));
  const { attached, outside } = attachHomework(dayEntries, dayItems);

  const rerender = () => paint(ctx.scheduleHost, ctx, data, reload);

  return el(
    'div',
    { class: 'day-card' },
    el(
      'div',
      { class: 'day-card-head' },
      el(
        'div',
        { class: 'day-card-titles' },
        el('div', { class: 'day-card-title', text: longDate(target) }),
        el('div', {
          class: 'day-card-sub',
          text: view.scope === 'personal' ? 'Личное расписание' : 'Общее расписание',
        }),
      ),
      parityBadge(parity),
    ),
    ...(dayEntries.length
      ? dayEntries.map((entry) =>
          pairCard(entry, attached.get(entry.id) || [], ctx, rerender),
        )
      : [
          el('p', {
            class: 'day-empty',
            text: view.period === 'tomorrow' ? 'На завтра пар нет' : 'На сегодня пар нет',
          }),
        ]),
    outside.length ? outsideBlock(outside, ctx, rerender) : null,
  );
}

function weekView(ctx, view, data, reload) {
  const reference = todayDate();
  const biweekly = isBiweekly(data);
  const source = entriesForScope(data, view.scope);
  const monday = weekMonday(reference, view.period);
  const sunday = addDays(monday, 6);
  const rerender = () => paint(ctx.scheduleHost, ctx, data, reload);
  const weekParity = biweekly
    ? parityForDate(monday, reference, data.group?.current_week_parity)
    : null;

  const days = Array.from({ length: 7 }, (_, index) => {
    const date = addDays(monday, index);
    const parity = biweekly
      ? parityForDate(date, reference, data.group?.current_week_parity)
      : null;
    const dayEntries = entriesForDay(source, date, parity, biweekly);
    const dayItems = data.items.filter((item) => item.deadline === isoDate(date));
    const { attached, outside } = attachHomework(dayEntries, dayItems);

    return el(
      'div',
      { class: `week-day${isoDate(date) === isoDate(reference) ? ' is-today' : ''}` },
      el(
        'div',
        { class: 'week-day-head' },
        el('span', { class: 'week-day-name', text: WEEKDAYS_SHORT[index] }),
        el('span', { class: 'week-day-date', text: dayDateLabel(date) }),
      ),
      el(
        'div',
        { class: 'week-day-body' },
        ...(dayEntries.length
          ? dayEntries.map((entry) =>
              el(
                'div',
                { class: 'week-pair' },
                el(
                  'div',
                  { class: 'week-pair-head' },
                  pairNumberBadge(entry),
                  el('span', {
                    class: 'week-pair-title',
                    text: entry.subject || 'Без предмета',
                  }),
                ),
                pairMeta(entry),
                ...(attached.get(entry.id) || []).map((item) =>
                  homeworkRow(item, ctx, rerender, { compact: true }),
                ),
              ),
            )
          : [el('span', { class: 'week-day-empty', text: 'Пар нет' })]),
        outside.length
          ? el(
              'div',
              { class: 'week-outside' },
              el('span', { class: 'week-outside-title', text: 'Вне пар' }),
              ...outside.map((item) => homeworkRow(item, ctx, rerender, { compact: true })),
            )
          : null,
      ),
    );
  });

  return el(
    'div',
    { class: 'week-view' },
    el(
      'div',
      { class: 'week-head' },
      el(
        'div',
        { class: 'week-head-titles' },
        el('div', {
          class: 'week-title',
          text: view.period === 'next_week' ? 'Следующая неделя' : 'Эта неделя',
        }),
        el('div', {
          class: 'week-range',
          text: `${shortDate(monday)} – ${shortDate(sunday)}`,
        }),
      ),
      parityBadge(weekParity),
    ),
    el('div', { class: 'week-list' }, ...days),
  );
}

function paint(container, ctx, data, reload) {
  if (!container.isConnected) {
    return;
  }
  // rerender-колбэки внутри вьюх рисуют этот же контейнер.
  ctx.scheduleHost = container;
  const view = currentView(ctx);
  const isOwner = Boolean(data.group?.is_owner);
  const canEdit = view.scope === 'personal' || isOwner;
  const source = entriesForScope(data, view.scope);
  const biweekly = isBiweekly(data);

  const scopeSwitch = el(
    'div',
    { class: 'pill-switch', role: 'tablist', 'aria-label': 'Область расписания' },
    pillButton('Общее', view.scope === 'group', () => {
      ctx.state.scheduleScope = 'group';
      ctx.haptic('selection');
      paint(container, ctx, data, reload);
    }),
    pillButton('Личное', view.scope === 'personal', () => {
      ctx.state.scheduleScope = 'personal';
      ctx.haptic('selection');
      paint(container, ctx, data, reload);
    }),
  );

  const periodSwitch = el(
    'div',
    { class: 'pill-switch pill-switch--periods', role: 'tablist', 'aria-label': 'Период' },
    ...PERIODS.map((period) =>
      pillButton(PERIOD_LABELS[period], view.period === period, () => {
        ctx.state.schedulePeriod = period;
        ctx.haptic('selection');
        paint(container, ctx, data, reload);
      }),
    ),
  );

  const settingsButton = canEdit
    ? el('button', {
        class: 'icon-btn',
        type: 'button',
        'aria-label': 'Настроить расписание',
        html: icons.settings(21),
        onClick: () => openSettingsSheet(ctx, view, data, reload),
      })
    : null;

  let content;
  if (!source.length) {
    content =
      view.scope === 'group'
        ? emptyCard({
            title: 'Общее расписание пока не настроено',
            text: isOwner
              ? 'Задания можно вести и без него. Добавьте пары или загрузите файл — они пригодятся для сроков и вкладок «Эта неделя» / «Следующая неделя».'
              : 'Общее расписание задаёт владелец группы. Своё расписание можно создать в «Личном».',
            actions: emptyActions(ctx, view, data, reload, () =>
              paint(container, ctx, data, reload),
            ),
          })
        : emptyCard({
            title: 'Личное расписание не задано',
            text: data.groupEntries.length
              ? 'Сейчас используется общее расписание группы. Можно скопировать его или собрать своё.'
              : 'Сейчас используется общее расписание, но оно пока пустое. Добавьте пары вручную или загрузите файл.',
            actions: emptyActions(ctx, view, data, reload, () =>
              paint(container, ctx, data, reload),
            ),
          });
  } else if (view.period === 'this_week' || view.period === 'next_week') {
    content = weekView(ctx, view, data, reload);
  } else {
    content = dayView(ctx, view, data, reload);
  }

  container.replaceChildren(
    el(
      'div',
      { class: 'schedule-view' },
      el(
        'header',
        { class: 'page-head schedule-head' },
        el('h1', { class: 'page-title', text: 'Расписание' }),
        settingsButton,
      ),
      scopeSwitch,
      periodSwitch,
      content,
      biweekly || source.length ? infoPlate() : null,
    ),
  );
}

export async function renderSchedule(container, ctx) {
  container.replaceChildren(skeletonList(3));
  let data;
  try {
    data = await loadSchedule(ctx);
  } catch (error) {
    container.replaceChildren(
      el(
        'div',
        { class: 'error-state' },
        el('p', { text: error.detail || 'Не удалось загрузить расписание' }),
        el('button', {
          class: 'btn btn-secondary',
          type: 'button',
          text: 'Повторить',
          onClick: () => renderSchedule(container, ctx),
        }),
      ),
    );
    return;
  }

  const reload = async () => {
    data = await loadSchedule(ctx);
    paint(container, ctx, data, reload);
    return data;
  };

  paint(container, ctx, data, reload);
}
