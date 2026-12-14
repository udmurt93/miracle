/**
 * Вкладка «Главная»: ближайшие задания, фильтр, архив.
 *
 * Порядок задаёт бэкенд: по срочности или по предмету (как в ботах).
 * Просрочка считается по локальной дате.
 */

import * as icons from '../icons.js';
import {
  deadlineInfo,
  el,
  icon,
  initials,
  isOverdue,
  isoToday,
  personalBadge,
  skeletonList,
} from '../ui.js';

const FILTER_ACTIVE = 'active';
const FILTER_ALL = 'all';
const FILTER_PERSONAL = 'personal';

function isArchived(item) {
  if (typeof item.is_archived === 'boolean') {
    return item.is_archived;
  }
  // Fallback для закешированного старого ответа API.
  if (!item.deadline) {
    return false;
  }
  const cutoff = new Date();
  cutoff.setDate(cutoff.getDate() - 7);
  return item.deadline < cutoff.toISOString().slice(0, 10);
}

function isCompleted(item, myId) {
  // `completed` — авторитетный флаг запрашивающего: он одинаково работает
  // для Telegram и VK. `completed_by` содержит только Telegram id, поэтому
  // VK-пользователь по нему свою отметку не увидит.
  if (typeof item.completed === 'boolean') {
    return item.completed;
  }
  return Array.isArray(item.completed_by) && item.completed_by.includes(myId);
}

function groupHeader(ctx) {
  const group = ctx.state.group || {};
  const members = Array.isArray(ctx.state.members) ? ctx.state.members : [];
  const count = members.length;
  const memberLabel = count === 1 ? '1 участник' : `${count} участников`;

  return el(
    'header',
    { class: 'topbar' },
    el('div', {
      class: 'avatar-badge avatar-badge--group',
      text: initials(group.name || group.invite_code, 'MI'),
    }),
    el(
      'div',
      { class: 'topbar-titles' },
      el('div', {
        class: 'topbar-title',
        text: group.name || `Группа ${group.invite_code || ''}`,
      }),
      el('div', { class: 'topbar-subtitle', text: memberLabel }),
    ),
    el('button', {
      class: 'icon-btn',
      type: 'button',
      'aria-label': 'Настройки группы',
      html: icons.settings(21),
      onClick: () => ctx.openGroupSettings(),
    }),
  );
}

function statusBanner(items, myId) {
  const overdue = items.filter(
    (item) => !isCompleted(item, myId) && isOverdue(item.deadline),
  ).length;

  if (overdue === 0) {
    return el(
      'div',
      { class: 'status-banner' },
      el('div', { class: 'status-badge', html: icons.check(18) }),
      el(
        'div',
        { class: 'status-text' },
        el('strong', { text: 'Всё под контролем!' }),
        el('span', { text: 'Нет просроченных заданий' }),
      ),
    );
  }

  return el(
    'div',
    { class: 'status-banner status-banner--alert' },
    el('div', { class: 'status-badge status-badge--alert', html: icons.clock(18) }),
    el(
      'div',
      { class: 'status-text' },
      el('strong', { text: `Есть просроченные: ${overdue}` }),
      el('span', { text: 'Отметьте выполненное, чтобы список стал чище' }),
    ),
  );
}

function filterSwitch(ctx, onChange) {
  const current = ctx.state.homeFilter || FILTER_ACTIVE;
  const options = [
    { id: FILTER_ACTIVE, label: 'Активные' },
    { id: FILTER_ALL, label: 'Все' },
    { id: FILTER_PERSONAL, label: 'Личные' },
  ];
  return el(
    'div',
    { class: 'pill-switch home-filter', role: 'tablist', 'aria-label': 'Фильтр заданий' },
    ...options.map((option) =>
      el('button', {
        class: `pill${current === option.id ? ' is-active' : ''}`,
        type: 'button',
        role: 'tab',
        'aria-selected': current === option.id ? 'true' : 'false',
        text: option.label,
        onClick: () => {
          ctx.state.homeFilter = option.id;
          onChange();
        },
      }),
    ),
  );
}

function taskCard(item, ctx, onToggle) {
  const completed = isCompleted(item, ctx.state.myId);
  const deadline = deadlineInfo(item.deadline);
  const attachments = Array.isArray(item.attachments) ? item.attachments.length : 0;

  const checkbox = el('button', {
    class: `task-check${completed ? ' is-done' : ''}`,
    type: 'button',
    'aria-label': completed ? 'Вернуть в невыполненные' : 'Отметить выполненным',
    html: completed ? icons.check(16) : '',
    onClick: (event) => {
      event.stopPropagation();
      onToggle(item, checkbox);
    },
  });

  const meta = el(
    'div',
    { class: 'task-meta' },
    el('span', { class: `task-deadline task-deadline--${deadline.tone}`, text: deadline.text }),
    personalBadge(item),
    attachments
      ? el(
          'span',
          { class: 'task-attachments' },
          icon(icons.paperclip(15)),
          el('span', { text: String(attachments) }),
        )
      : null,
  );

  return el(
    'div',
    {
      class: `task-card${completed ? ' is-completed' : ''}`,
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
    el(
      'div',
      { class: 'task-body' },
      el('div', { class: 'task-subject', text: item.subject || 'Без предмета' }),
      item.description
        ? el('div', { class: 'task-description', text: item.description })
        : null,
      meta,
    ),
    icon(icons.chevron(18), 'task-chevron'),
  );
}

function emptyState(kind, filter = null) {
  const isArchive = kind === 'archive';
  const isPersonal = filter === FILTER_PERSONAL;
  return el(
    'div',
    { class: 'empty-state' },
    el('div', { class: 'empty-illustration', html: icons.emptyCat(156) }),
    el('h2', {
      class: 'empty-title',
      text: isArchive
        ? 'В архиве пусто'
        : isPersonal
          ? 'Личных заданий нет'
          : 'Актуальных заданий нет',
    }),
    el('p', {
      class: 'empty-text',
      text: isArchive
        ? 'Задания старше 7 дней появятся здесь автоматически.'
        : isPersonal
          ? 'Задания «Для себя» видны только вам и появятся здесь.'
          : 'Добавьте первое задание, и оно появится здесь.',
    }),
  );
}

function addButton(ctx) {
  return el(
    'button',
    {
      class: 'btn btn-primary btn-block add-task-btn',
      type: 'button',
      onClick: () => ctx.openAddSheet(),
    },
    icon(icons.plus(20)),
    el('span', { text: 'Добавить задание' }),
  );
}

async function toggle(item, ctx, rerender) {
  try {
    const result = await ctx.api.toggleHomework(item.id);
    const myId = ctx.state.myId;
    const completed = new Set(item.completed_by || []);
    if (result.completed) {
      completed.add(myId);
    } else {
      completed.delete(myId);
    }
    item.completed_by = [...completed];
    item.completed = result.completed;
    ctx.haptic(result.completed ? 'success' : 'selection');
    rerender();
  } catch (error) {
    ctx.haptic('error');
    ctx.toast(error.detail || 'Не удалось изменить статус');
  }
}

function renderContent(container, ctx, items) {
  const list = el('div', { class: 'task-list' });
  const bannerSlot = el('div', { class: 'banner-slot' });
  const switchSlot = el('div', { class: 'switch-slot' });

  const paint = () => {
    const current = ctx.state.homeFilter || FILTER_ACTIVE;
    let visible = items;
    if (current === FILTER_ACTIVE) {
      visible = items.filter((item) => !isCompleted(item, ctx.state.myId));
    } else if (current === FILTER_PERSONAL) {
      visible = items.filter((item) => item.is_personal === true);
    }
    list.replaceChildren(
      ...(visible.length
        ? visible.map((item) => taskCard(item, ctx, () => toggle(item, ctx, paint)))
        : [emptyState('home', current)]),
    );
    bannerSlot.replaceChildren(statusBanner(items, ctx.state.myId));
  };

  const rebuildSwitch = () => {
    switchSlot.replaceChildren(
      filterSwitch(ctx, () => {
        ctx.haptic('selection');
        rebuildSwitch();
        paint();
      }),
    );
  };

  container.replaceChildren(
    el(
      'div',
      { class: 'home-view' },
      groupHeader(ctx),
      bannerSlot,
      el(
        'div',
        { class: 'section-head' },
        el('h2', { class: 'section-title', text: 'Ближайшие задания' }),
        el(
          'div',
          { class: 'section-actions' },
          el('button', {
            class: 'link-btn',
            type: 'button',
            text: ctx.state.homeSort === 'subject' ? 'По сроку' : 'По предмету',
            'aria-label': 'Переключить сортировку заданий',
            onClick: () => {
              ctx.state.homeSort = ctx.state.homeSort === 'subject'
                ? 'deadline'
                : 'subject';
              ctx.haptic('selection');
              renderHome(container, ctx);
            },
          }),
          el('button', {
            class: 'link-btn',
            type: 'button',
            text: 'Архив',
            onClick: () => ctx.openArchive(),
          }),
        ),
      ),
      switchSlot,
      list,
      addButton(ctx),
    ),
  );

  rebuildSwitch();
  paint();
}

export async function renderHome(container, ctx) {
  container.replaceChildren(skeletonList(3));
  try {
    const [items, members] = await Promise.all([
      ctx.api.listHomework({
        sortBy: ctx.state.homeSort || 'deadline',
        includeArchived: false,
      }),
      ctx.api.getGroupMembers().catch(() => []),
    ]);
    ctx.state.members = members;
    if (!ctx.state.homeFilter) {
      ctx.state.homeFilter = FILTER_ACTIVE;
    }
    renderContent(container, ctx, items);
  } catch (error) {
    container.replaceChildren(
      el(
        'div',
        { class: 'error-state' },
        el('p', { text: error.detail || 'Не удалось загрузить задания' }),
        el('button', {
          class: 'btn btn-secondary',
          type: 'button',
          text: 'Повторить',
          onClick: () => renderHome(container, ctx),
        }),
      ),
    );
  }
}

export async function renderArchive(container, ctx) {
  container.replaceChildren(skeletonList(2));
  try {
    const items = await ctx.api.listHomework({
      sortBy: ctx.state.homeSort || 'deadline',
      includeArchived: true,
    });
    const archived = items.filter(isArchived);
    const list = el(
      'div',
      { class: 'task-list' },
      ...(archived.length
        ? archived.map((item) => taskCard(item, ctx, () => renderArchive(container, ctx)))
        : [emptyState('archive')]),
    );
    container.replaceChildren(
      el(
        'div',
        { class: 'home-view' },
        el(
          'header',
          { class: 'subpage-head' },
          el('button', {
            class: 'icon-btn',
            type: 'button',
            'aria-label': 'Назад',
            html: icons.back(21),
            onClick: () => ctx.openHome(),
          }),
          el('h1', { class: 'subpage-title', text: 'Архив' }),
        ),
        el(
          'div',
          { class: 'info-card' },
          el('div', { class: 'info-icon', html: icons.archive(20) }),
          el('div', { class: 'info-text', text: 'Архив хранит задания старше 7 дней' }),
        ),
        list,
      ),
    );
  } catch (error) {
    container.replaceChildren(
      el(
        'div',
        { class: 'error-state' },
        el('p', { text: error.detail || 'Не удалось загрузить архив' }),
        el('button', {
          class: 'btn btn-secondary',
          type: 'button',
          text: 'Повторить',
          onClick: () => renderArchive(container, ctx),
        }),
      ),
    );
  }
}
