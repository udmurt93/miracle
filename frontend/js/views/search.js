/**
 * Вкладка «Поиск»: по умолчанию показывает задания, после ввода — совпадения.
 *
 * Задания по умолчанию грузятся один раз (`listHomework`), поиск идёт через
 * `searchHomework` с debounce 300 мс. Расписание грузится один раз и
 * фильтруется на клиенте — API для него отдельный.
 */

import * as icons from '../icons.js';
import {
  deadlineInfo,
  el,
  icon,
  personalBadge,
  skeletonList,
} from '../ui.js';

const WEEKDAYS = [
  'Понедельник',
  'Вторник',
  'Среда',
  'Четверг',
  'Пятница',
  'Суббота',
  'Воскресенье',
];

const FILTERS = [
  { id: 'all', label: 'Все' },
  { id: 'homework', label: 'Задания' },
  { id: 'schedule', label: 'Расписание' },
];

function taskRow(item, ctx) {
  const done = item.completed === true;
  const due = deadlineInfo(item.deadline);
  const attachments = Array.isArray(item.attachments) ? item.attachments.length : 0;
  const meta = [
    el('span', {
      class: `result-deadline result-deadline--${due.tone}`,
      text: due.text,
    }),
  ];
  const badge = personalBadge(item);
  if (badge) {
    meta.push(badge);
  }
  if (attachments > 0) {
    meta.push(
      el(
        'span',
        { class: 'result-attach' },
        icon(icons.paperclip(14)),
        el('span', { text: String(attachments) }),
      ),
    );
  }

  return el(
    'button',
    {
      class: `search-result${done ? ' search-result--done' : ''}`,
      type: 'button',
      onClick: () => ctx.openTask(item),
    },
    el('span', {
      class: `result-icon${done ? ' result-icon--done' : ''}`,
      html: done ? icons.check(18) : icons.book(18),
    }),
    el(
      'span',
      { class: 'result-body' },
      el('span', { class: 'result-title', text: item.subject || 'Без предмета' }),
      item.description
        ? el('span', { class: 'result-subtitle', text: item.description })
        : null,
      el('span', { class: 'result-meta' }, ...meta),
    ),
    icon(icons.chevron(16)),
  );
}

function scheduleRow(entry) {
  const details = [WEEKDAYS[entry.weekday] || 'День'];
  if (entry.lesson_number) {
    details.push(`№ ${entry.lesson_number}`);
  }
  if (entry.lesson_time) {
    details.push(entry.lesson_time);
  }
  if (entry.room) {
    details.push(entry.room);
  }
  if (entry.week_type === 'odd') {
    details.push('нечётная');
  } else if (entry.week_type === 'even') {
    details.push('чётная');
  }
  return el(
    'div',
    { class: 'search-result search-result--static' },
    el('span', { class: 'result-icon', html: icons.calendar(18) }),
    el(
      'span',
      { class: 'result-body' },
      el('span', { class: 'result-title', text: entry.subject }),
      el('span', { class: 'result-subtitle', text: details.join(' · ') }),
    ),
  );
}

function groupSection(title, rows, showTitle) {
  return el(
    'section',
    { class: 'search-group' },
    showTitle ? el('h2', { class: 'search-group-title', text: title }) : null,
    el('div', { class: 'search-group-card' }, ...rows),
  );
}

function emptyState(searching, filter) {
  let title = 'Заданий пока нет';
  let text = 'Добавьте первое задание на «Главной»';
  if (searching) {
    title = 'Ничего не найдено';
    text = 'Попробуйте другой запрос';
  } else if (filter === 'schedule') {
    title = 'Расписание пока пустое';
    text = 'Добавьте пары на вкладке «Расписание»';
  }
  return el(
    'div',
    { class: 'search-empty' },
    el('div', { class: 'empty-illustration empty-illustration--small', html: icons.emptyCat(120) }),
    el('p', { class: 'search-empty-title', text: title }),
    el('span', { class: 'search-empty-text', text }),
  );
}

export function renderSearch(container, ctx) {
  let query = ctx.state.searchQuery || '';
  let filter = ctx.state.searchFilter || 'all';
  let schedule = [];
  let scheduleLoaded = false;
  let defaultHomework = [];
  let defaultLoaded = false;
  let defaultError = null;
  let searchResults = [];
  let searchLoading = false;
  let searchError = null;
  let searchSeq = 0;
  let timer = null;

  const results = el('div', { class: 'search-results' });
  const pushResults = (children, plain = false) => {
    results.classList.toggle('search-results--plain', plain);
    results.replaceChildren(...children);
  };

  const render = () => {
    if (!container.isConnected) {
      return;
    }
    const needle = query.trim().toLowerCase();
    const searching = Boolean(needle);
    const needsHomework = filter !== 'schedule';
    const needsSchedule = filter !== 'homework';
    const tasks = needsHomework
      ? (searching ? searchResults : defaultHomework)
      : [];
    const slots = needsSchedule && scheduleLoaded
      ? schedule.filter((entry) =>
          !needle || String(entry.subject || '').toLowerCase().includes(needle),
        )
      : [];

    const homeworkLoading = needsHomework && (searching ? searchLoading : !defaultLoaded);
    const homeworkError = needsHomework ? (searching ? searchError : defaultError) : null;
    // Пока расписание грузится, не показываем «пусто»: данные ещё в пути.
    const schedulePending = needsSchedule && !scheduleLoaded;

    if (homeworkLoading || (schedulePending && !tasks.length)) {
      pushResults([skeletonList(2)], true);
      return;
    }

    if (homeworkError) {
      pushResults(
        [
          el(
            'div',
            { class: 'error-state' },
            el('p', { text: homeworkError }),
            el('button', {
              class: 'btn btn-secondary',
              type: 'button',
              text: 'Повторить',
              onClick: () => (searching ? runSearch() : loadDefault()),
            }),
          ),
        ],
        true,
      );
      return;
    }

    const blocks = [];
    const showTitles = filter === 'all';
    if (tasks.length) {
      blocks.push(groupSection('Задания', tasks.map((item) => taskRow(item, ctx)), showTitles));
    }
    if (slots.length) {
      blocks.push(groupSection('Расписание', slots.map((entry) => scheduleRow(entry)), showTitles));
    }

    let empty = false;
    if (!blocks.length) {
      empty = true;
      blocks.push(emptyState(searching, filter));
    }
    pushResults(blocks, empty);
  };

  const runSearch = async () => {
    const needle = query.trim();
    const seq = ++searchSeq;

    if (!needle) {
      searchLoading = false;
      searchError = null;
      searchResults = [];
      render();
      return;
    }

    searchError = null;
    if (filter === 'schedule') {
      // Расписание фильтруется локально, API поиска по заданиям не нужен.
      searchLoading = false;
      render();
      return;
    }

    searchLoading = true;
    render();
    try {
      const items = await ctx.api.searchHomework(needle);
      if (seq !== searchSeq) {
        return;
      }
      searchResults = Array.isArray(items) ? items : [];
    } catch (error) {
      if (seq !== searchSeq) {
        return;
      }
      searchResults = [];
      searchError = error.detail || 'Поиск не удался';
    }
    searchLoading = false;
    render();
  };

  const loadDefault = async () => {
    defaultLoaded = false;
    defaultError = null;
    render();
    try {
      const items = await ctx.api.listHomework({ sortBy: 'deadline' });
      defaultHomework = Array.isArray(items) ? items : [];
    } catch (error) {
      defaultHomework = [];
      defaultError = error.detail || 'Не удалось загрузить задания';
    }
    defaultLoaded = true;
    render();
  };

  const clearButton = el('button', {
    class: 'search-clear',
    type: 'button',
    'aria-label': 'Очистить',
    html: icons.close(18),
    onClick: () => {
      input.value = '';
      query = '';
      ctx.state.searchQuery = '';
      clearButton.hidden = true;
      clearTimeout(timer);
      searchSeq += 1;
      searchLoading = false;
      searchError = null;
      render();
    },
  });
  clearButton.hidden = !query;

  const input = el('input', {
    class: 'search-input',
    type: 'search',
    placeholder: 'Поиск по заданиям и расписанию',
    autocomplete: 'off',
    value: query,
  });

  input.addEventListener('input', () => {
    query = input.value;
    ctx.state.searchQuery = query;
    clearButton.hidden = !query;
    clearTimeout(timer);
    if (!query.trim()) {
      searchSeq += 1;
      searchLoading = false;
      searchError = null;
      render();
      return;
    }
    // Пока идёт debounce, старые результаты под новым запросом не показываем.
    searchLoading = true;
    render();
    timer = setTimeout(runSearch, 300);
  });

  const filterRow = el('div', { class: 'chip-row', role: 'tablist' });

  const renderFilters = () => {
    filterRow.replaceChildren(
      ...FILTERS.map((option) =>
        el('button', {
          class: `chip${filter === option.id ? ' is-active' : ''}`,
          type: 'button',
          role: 'tab',
          'aria-selected': filter === option.id ? 'true' : 'false',
          text: option.label,
          onClick: () => {
            filter = option.id;
            ctx.state.searchFilter = filter;
            ctx.haptic('selection');
            renderFilters();
            runSearch();
          },
        }),
      ),
    );
  };
  renderFilters();

  container.replaceChildren(
    el(
      'div',
      { class: 'search-view' },
      el('header', { class: 'page-head' }, el('h1', { class: 'page-title', text: 'Поиск' })),
      el(
        'div',
        { class: 'search-field' },
        el('span', { class: 'search-icon', html: icons.search(20) }),
        input,
        clearButton,
      ),
      filterRow,
      results,
    ),
  );

  render();
  loadDefault();
  if (query.trim()) {
    // Запрос пережил переключение вкладок — сразу восстанавливаем результаты.
    runSearch();
  }

  // Расписание грузим один раз на экран: фильтрация по нему локальная.
  ctx.api
    .listSchedule('effective')
    .then((entries) => {
      schedule = Array.isArray(entries) ? entries : [];
    })
    .catch(() => {
      schedule = [];
    })
    .finally(() => {
      scheduleLoaded = true;
      render();
    });
}
