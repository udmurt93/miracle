/** Вкладка «Группа» — заглушка Шага 20.1: реальные код и участники. */

import * as icons from '../icons.js';
import { copyText, haptic } from '../platform.js';
import { el, initials } from '../ui.js';

export async function renderGroup(container, ctx) {
  const group = ctx.state.group || {};
  const members = Array.isArray(ctx.state.members) ? ctx.state.members : [];

  const copyButton = el('button', {
    class: 'icon-btn',
    type: 'button',
    'aria-label': 'Скопировать ссылку-приглашение',
    html: icons.copy(20),
    onClick: async () => {
      const ok = await copyText(group.invite_link || group.invite_code || '');
      haptic(ok ? 'success' : 'error');
      ctx.toast(ok ? 'Ссылка-приглашение скопирована' : 'Не удалось скопировать');
    },
  });

  const memberRows = members.length
    ? members.map((member) =>
        el(
          'div',
          { class: 'member-row' },
          el('div', { class: 'member-avatar', text: initials(member.full_name, 'Я') }),
          el(
            'div',
            { class: 'member-body' },
            el('div', { class: 'member-name', text: member.full_name || 'Участник' }),
            el('div', { class: 'member-role', text: member.is_owner ? 'Владелец' : 'Участник' }),
          ),
        ),
      )
    : [el('p', { class: 'muted', text: 'Участники не загрузились' })];

  container.replaceChildren(
    el(
      'div',
      { class: 'group-view' },
      el('header', { class: 'page-head' }, el('h1', { class: 'page-title', text: 'Группа' })),
      el(
        'div',
        { class: 'group-hero' },
        el('div', { class: 'avatar-badge avatar-badge--large', text: initials(group.invite_code, 'MI') }),
        el('h2', { class: 'group-hero-title', text: `Группа ${group.invite_code || ''}` }),
        el('div', { class: 'group-hero-subtitle', text: `${members.length} участников` }),
        el(
          'div',
          { class: 'invite-row' },
          el(
            'div',
            { class: 'invite-code' },
            el('span', { class: 'invite-label', text: 'Приглашение по коду' }),
            el('strong', { text: group.invite_code || '—' }),
          ),
          copyButton,
        ),
      ),
      el('h3', { class: 'section-title section-title--small', text: 'Участники' }),
      el('div', { class: 'member-list' }, ...memberRows),
      el(
        'div',
        { class: 'placeholder-card placeholder-card--compact' },
        el('div', { class: 'placeholder-icon', html: icons.settings(24) }),
        el('h2', { text: 'Управление группой' }),
        el('p', { text: 'Права публикации и настройки появятся в следующем обновлении.' }),
      ),
    ),
  );
}
