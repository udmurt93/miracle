/**
 * Вкладка «Поиск»: задания из бэкенда + фильтрация расписания на клиенте.
 * Debounce 300 мс, чтобы не дёргать API на каждый символ.
 */

import * as icons from '../icons.js';
import { el, icon, personalBadge, skeletonList } from '../ui.js';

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
  return el(
    'button',
    { class: 'search-result', type: 'button', onClick: () => ctx.openTask(item) },
    el('div', { class: 'result-icon', html: icons.check(18) }),
    el(
      'div',
      { class: 'result-body' },
      el(
        'div',
        { class: 'result-title' },
        el('span', { text: item.subject || 'Без предмета' }),
        personalBadge(item),
      ),
      el('div', { class: 'result-subtitle', text: item.description || 'Без описания' }),
    ),
    icon(icons.chevron(18)),
  );
}

function scheduleRow(entry) {
  const weekSuffix =
    entry.week_type === 'odd'
      ? ' · нечётная'
      : entry.week_type === 'even'
        ? ' · чётная'
        : '';
  return el(
    'div',
    { class: 'search-result search-result--static' },
    el('div', { class: 'result-icon', html: icons.calendar(18) }),
    el(
      'div',
      { class: 'result-body' },
      el('div', { class: 'result-title', text: entry.subject }),
      el('div', {
        class: 'result-subtitle',
        text: `${WEEKDAYS[entry.weekday] || 'День'}${weekSuffix}`,
      }),
    ),
  );
}

export function renderSearch(container, ctx) {
  let query = ctx.state.searchQuery || '';
  let filter = ctx.state.searchFilter || 'all';
  let schedule = [];
  let timer = null;
  let requestSeq = 0;

  const results = el('div', { class: 'search-results' });
  const pushResults = (children, plain = false) => {
    results.classList.toggle('search-results--plain', plain);
    results.replaceChildren(...children);
  };

  const showHint = () => {
    if (!query.trim()) {
      pushResults([
        el('div', { class: 'search-hint' },
          el('div', { class: 'search-hint-icon', html: icons.search(26) }),
          el('p', { text: 'Найдите задание по предмету или описанию' }),
        ),
      ], true);
      return true;
    }
    return false;
  };

  const runSearch = async () => {
    if (showHint()) {
      return;
    }
    const seq = ++requestSeq;
    pushResults([skeletonList(2)], true);

    let homework = [];
    if (filter !== 'schedule') {
      try {
        homework = await ctx.api.searchHomework(query.trim());
      } catch (error) {
        if (seq === requestSeq && query.trim()) {
          pushResults([
            el('div', { class: 'error-inline', text: error.detail || 'Поиск не удался' }),
          ], true);
          return;
        }
      }
    }
    if (seq !== requestSeq || !container.isConnected) {
      return;
    }

    const needle = query.trim().toLowerCase();
    const slots = filter === 'homework'
      ? []
      : schedule.filter((entry) =>
          String(entry.subject || '').toLowerCase().includes(needle),
        );

    const blocks = [];
    if (filter !== 'schedule' && homework.length) {
      blocks.push(el('h2', { class: 'search-group-title', text: 'Задания' }));
      blocks.push(...homework.map((item) => taskRow(item, ctx)));
    }
    if (filter !== 'homework' && slots.length) {
      blocks.push(el('h2', { class: 'search-group-title', text: 'Расписание' }));
      blocks.push(...slots.map((entry) => scheduleRow(entry)));
    }
    let empty = false;
    if (!blocks.length) {
      empty = true;
      blocks.push(
        el('div', { class: 'search-empty' },
          el('div', { class: 'empty-illustration empty-illustration--small', html: icons.emptyCat(120) }),
          el('p', { text: 'Ничего не найдено' }),
          el('span', { text: 'Попробуйте другой запрос' }),
        ),
      );
    }
    pushResults(blocks, empty);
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
      requestSeq += 1;
      showHint();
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
      requestSeq += 1;
      showHint();
      return;
    }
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

  showHint();

  // Расписание грузим один раз на экран: фильтрация по нему локальная.
  ctx.api
    .listSchedule('effective')
    .then((entries) => {
      schedule = Array.isArray(entries) ? entries : [];
      if (query.trim() && filter !== 'homework') {
        runSearch();
      }
    })
    .catch(() => {
      schedule = [];
    });
}