/**
 * Вкладка «Группа» и под-экран «Настройки группы».
 *
 * Объединённый экран показывает всё про группу сразу: аватар, код и ссылку
 * приглашения, QR, политику публикации и участников. Отдельный под-экран
 * (только владельцу) меняет права публикации и режим расписания.
 *
 * Имена/коды выводятся через textContent — данные приходят из Telegram/VK и
 * не должны интерпретироваться как HTML.
 */

import * as icons from '../icons.js';
import { copyText, haptic, inviteLinkFor } from '../platform.js';
import { el, icon, initials } from '../ui.js';
import * as notificationsView from './notifications.js';

const POLICY_LABELS = {
  owner_only: 'Только владелец',
  everyone: 'Все участники',
};

const POLICY_SHORT = {
  owner_only: 'только владелец',
  everyone: 'все участники',
};

function memberUsername(member) {
  return String(member.username || '').trim().replace(/^@+/, '');
}

function memberPlatformId(member) {
  const telegramId = member.telegram_user_id;
  if (telegramId !== null && telegramId !== undefined && telegramId !== '') {
    return `#${telegramId}`;
  }
  const vkId = member.vk_user_id;
  if (vkId !== null && vkId !== undefined && vkId !== '') {
    return `VK #${vkId}`;
  }
  return '';
}

function memberPrimary(member) {
  const firstName = String(member.first_name || '').trim();
  if (firstName) {
    return firstName;
  }
  const username = memberUsername(member);
  if (username) {
    return `@${username}`;
  }
  const fullName = String(member.full_name || '').trim();
  if (fullName) {
    return fullName;
  }
  const platformId = memberPlatformId(member);
  return platformId ? `Участник ${platformId}` : 'Участник';
}

function memberSecondary(member) {
  const firstName = String(member.first_name || '').trim();
  const username = memberUsername(member);
  return firstName && username ? `@${username}` : '';
}

function memberInitial(member) {
  const firstName = String(member.first_name || '').trim();
  if (firstName) {
    return firstName.slice(0, 1).toUpperCase();
  }
  const username = memberUsername(member);
  if (username) {
    return username.slice(0, 1).toUpperCase();
  }
  return '#';
}

function pluralMembers(count) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) {
    return `${count} участник`;
  }
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) {
    return `${count} участника`;
  }
  return `${count} участников`;
}

async function copyValue(ctx, value, message) {
  const ok = await copyText(value);
  haptic(ok ? 'success' : 'error');
  ctx.toast(ok ? message : 'Не удалось скопировать');
}

function closeOverlay(overlay) {
  overlay.classList.remove('is-open');
  setTimeout(() => overlay.remove(), 240);
}

function modalShell(title, body, footer, onClose = null) {
  let overlay = null;
  const requestClose = () => {
    if (onClose) {
      onClose(overlay);
      return;
    }
    closeOverlay(overlay);
  };

  overlay = el(
    'div',
    { class: 'overlay', role: 'dialog', 'aria-modal': 'true' },
    el(
      'div',
      { class: 'modal-card' },
      el(
        'header',
        { class: 'modal-head' },
        el('div', { class: 'modal-head-spacer' }),
        el('h1', { class: 'modal-title', text: title }),
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Закрыть',
          html: icons.close(21),
          onClick: requestClose,
        }),
      ),
      el('div', { class: 'modal-body' }, body),
      footer ? el('footer', { class: 'modal-footer' }, footer) : null,
    ),
  );
  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      requestClose();
    }
  });
  return overlay;
}

function memberCard(member) {
  const role = member.is_owner
    ? 'Владелец'
    : member.can_post
      ? 'Может добавлять ДЗ'
      : 'Участник';
  const roleClass = member.is_owner
    ? 'role-badge role-badge--owner'
    : member.can_post
      ? 'role-badge role-badge--poster'
      : 'role-badge';

  const secondary = memberSecondary(member);

  return el(
    'div',
    { class: 'member-card' },
    el('div', { class: 'member-avatar', text: memberInitial(member) }),
    el(
      'div',
      { class: 'member-body' },
      el('div', { class: 'member-name', text: memberPrimary(member) }),
      secondary
        ? el('div', { class: 'member-username', text: secondary })
        : null,
    ),
    el(
      'span',
      { class: roleClass },
      member.is_owner ? icon(icons.crown(13)) : null,
      el('span', { text: role }),
    ),
  );
}

function inviteItem({ label, value, toastText, ctx }) {
  return el(
    'div',
    { class: 'invite-item' },
    el(
      'div',
      { class: 'invite-item-body' },
      el('span', { class: 'invite-item-label', text: label }),
      el('span', { class: 'invite-item-value', text: value || '—' }),
    ),
    el('button', {
      class: 'icon-btn',
      type: 'button',
      'aria-label': `Скопировать: ${label.toLowerCase()}`,
      html: icons.copy(19),
      onClick: () => copyValue(ctx, value, toastText),
    }),
  );
}

async function openQrModal(ctx, group) {
  let blobUrl = '';
  const image = el('img', { class: 'qr-image', alt: 'QR-код приглашения', hidden: true });
  const loader = el('div', { class: 'qr-loading' }, el('div', { class: 'skeleton-card' }));
  const error = el('p', { class: 'form-error', hidden: true });

  const body = el(
    'div',
    { class: 'qr-body' },
    loader,
    image,
    el('div', { class: 'qr-code', text: group.invite_code || '' }),
    el('div', {
      class: 'qr-link',
      text: inviteLinkFor(group.invite_code, group.invite_link),
    }),
    error,
  );

  const overlay = modalShell(
    'QR-код приглашения',
    body,
    null,
    (node) => {
      if (blobUrl) {
        URL.revokeObjectURL(blobUrl);
        blobUrl = '';
      }
      closeOverlay(node);
    },
  );

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));


  try {
    const result = await ctx.api.fetchGroupQrBlob();
    blobUrl = result.blobUrl;
    image.src = blobUrl;
    image.hidden = false;
    loader.remove();
  } catch (e) {
    loader.remove();
    error.textContent = e.detail || 'Не удалось загрузить QR-код';
    error.hidden = false;
  }
}

function confirmLeave(ctx) {
  const leaveButton = el('button', {
    class: 'btn btn-danger btn-block',
    type: 'button',
    text: 'Покинуть группу',
    onClick: async () => {
      leaveButton.disabled = true;
      leaveButton.textContent = 'Выходим…';
      try {
        await ctx.leaveGroup();
        haptic('success');
        closeOverlay(overlay);
      } catch (e) {
        haptic('error');
        ctx.toast(e.detail || 'Не удалось покинуть группу');
        leaveButton.disabled = false;
        leaveButton.textContent = 'Покинуть группу';
      }
    },
  });

  const overlay = modalShell(
    'Покинуть группу?',
    el('p', {
      class: 'modal-text',
      text: 'Вы перестанете видеть задания и расписание этой группы. Вернуться можно будет по коду приглашения.',
    }),
    leaveButton,
  );

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
}

function renderGroupMain(container, ctx, group, members) {
  const isOwner = Boolean(group.is_owner);
  const policy = POLICY_SHORT[group.posting_policy] || 'только владелец';
  const inviteLink = inviteLinkFor(group.invite_code, group.invite_link);

  const qrButton = el(
    'button',
    {
      class: 'btn btn-secondary btn-block',
      type: 'button',
      onClick: () => openQrModal(ctx, group),
    },
    icon(icons.qr(19)),
    el('span', { text: 'Показать QR-код' }),
  );

  const actions = [];
  if (isOwner) {
    actions.push(
      el('button', {
        class: 'btn btn-primary btn-block',
        type: 'button',
        text: 'Настройки группы',
        onClick: () => {
          ctx.state.groupScreen = 'settings';
          renderGroup(container, ctx);
        },
      }),
    );
  }
  actions.push(
    el('button', {
      class: 'btn btn-danger btn-block',
      type: 'button',
      text: 'Покинуть группу',
      onClick: () => confirmLeave(ctx),
    }),
  );

  container.replaceChildren(
    el(
      'div',
      { class: 'group-view' },
      el('header', { class: 'page-head' }, el('h1', { class: 'page-title', text: 'Группа' })),
      el(
        'div',
        { class: 'group-hero' },
        el('div', {
          class: 'avatar-badge avatar-badge--large',
          text: initials(group.invite_code, 'MI'),
        }),
        el('h2', { class: 'group-hero-title', text: `Группа ${group.invite_code || ''}` }),
        el('div', { class: 'group-hero-subtitle', text: pluralMembers(members.length) }),
      ),
      el(
        'section',
        { class: 'group-section' },
        el('h3', { class: 'section-title section-title--small', text: 'Приглашение' }),
        el(
          'div',
          { class: 'invite-list' },
          inviteItem({
            label: 'Код приглашения',
            value: group.invite_code || '',
            toastText: 'Код скопирован',
            ctx,
          }),
          inviteItem({
            label: 'Ссылка-приглашение',
            value: inviteLink,
            toastText: 'Ссылка скопирована',
            ctx,
          }),
        ),
        qrButton,
      ),
      el(
        'div',
        { class: 'group-policy' },
        icon(icons.users(17)),
        el('span', { text: `Кто может добавлять ДЗ: ${policy}` }),
      ),
      // Переход в настройки уведомлений доступен ЛЮБОМУ участнику,
      // включая владельца: это личные настройки, а не группы.
      el(
        'button',
        {
          class: 'group-nav-item',
          type: 'button',
          onClick: () => {
            ctx.state.groupScreen = 'notifications';
            renderGroup(container, ctx);
          },
        },
        el('span', { class: 'group-nav-icon', html: icons.bell(19) }),
        el('span', { class: 'group-nav-label', text: 'Уведомления' }),
        el('span', { class: 'group-nav-chevron', html: icons.chevron(18) }),
      ),
      el(
        'section',
        { class: 'group-section' },
        el('h3', {
          class: 'section-title section-title--small',
          text: `Участники (${members.length})`,
        }),
        el(
          'div',
          { class: 'member-list' },
          ...(members.length
            ? members.map((member) => memberCard(member))
            : [el('p', { class: 'muted', text: 'Участники не загрузились' })]),
        ),
      ),
      el('div', { class: 'group-actions' }, ...actions),
    ),
  );
}

function settingsBlock(title, ...children) {
  return el(
    'section',
    { class: 'settings-block' },
    el('h3', { class: 'settings-block-title', text: title }),
    ...children,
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

function renderGroupSettings(container, ctx, group, members) {
  let askParity = false;

  const paint = (dataGroup = group, dataMembers = members) => {
    const isBiweekly = dataGroup.schedule_mode === 'biweekly';
    const parity = dataGroup.current_week_parity;
    const policy = dataGroup.posting_policy || 'owner_only';

    const rerender = async () => {
      await ctx.refreshGroup();
      await renderGroup(container, ctx);
    };

    const changePolicy = async (nextPolicy) => {
      if (nextPolicy === policy) {
        return;
      }
      try {
        await ctx.api.updatePublishPolicy(nextPolicy);
        haptic('success');
        ctx.toast('Политика публикации обновлена');
        await rerender();
      } catch (e) {
        haptic('error');
        ctx.toast(e.detail || 'Не удалось изменить политику');
      }
    };

    const applyMode = async (nextMode, currentParity) => {
      try {
        await ctx.api.updateScheduleMode({
          scheduleMode: nextMode,
          currentWeekParity: currentParity || null,
        });
        haptic('success');
        ctx.toast('Режим расписания обновлён');
        askParity = false;
        await rerender();
      } catch (e) {
        haptic('error');
        ctx.toast(e.detail || 'Не удалось изменить режим');
      }
    };

    const membersWithPermission = dataMembers.filter((member) => !member.is_owner);
    const memberSwitches = membersWithPermission.map((member) => {
      const toggle = el('input', {
        type: 'checkbox',
        class: 'switch-input switch-input--compact',
        'aria-label': `Право добавлять ДЗ: ${member.full_name || memberPrimary(member)}`,
      });
      toggle.checked = Boolean(member.can_post);
      toggle.addEventListener('change', async () => {
        toggle.disabled = true;
        try {
          await ctx.api.setMemberPermission(
            member.telegram_user_id,
            toggle.checked,
            member.vk_user_id,
          );
          haptic('success');
          ctx.toast(
            toggle.checked ? 'Право добавления ДЗ выдано' : 'Право добавления ДЗ отозвано',
          );
          await rerender();
        } catch (e) {
          toggle.checked = !toggle.checked;
          toggle.disabled = false;
          haptic('error');
          ctx.toast(e.detail || 'Не удалось изменить право');
        }
      });

      const secondary = memberSecondary(member);
      const roleText = member.can_post ? 'Может добавлять ДЗ' : 'Только чтение';

      return el(
        'label',
        { class: 'settings-member' },
        el('div', { class: 'member-avatar', text: memberInitial(member) }),
        el(
          'div',
          { class: 'member-body' },
          el('div', { class: 'member-name', text: memberPrimary(member) }),
          secondary
            ? el('div', { class: 'member-username', text: secondary })
            : null,
          el('div', {
            class: 'member-role',
            text: roleText,
          }),
        ),
        toggle,
      );
    });

    const modeChildren = [
      el(
        'div',
        { class: 'pill-switch pill-switch--compact' },
        pillButton('1 неделя', !isBiweekly, () => applyMode('weekly', null)),
        pillButton('2 недели', isBiweekly, () => {
          if (isBiweekly) {
            return;
          }
          if (parity === 'odd' || parity === 'even') {
            applyMode('biweekly', parity);
            return;
          }
          askParity = true;
          paint(dataGroup, dataMembers);
        }),
      ),
    ];

    if (isBiweekly) {
      modeChildren.push(
        el(
          'div',
          { class: 'settings-inline' },
          el('span', {
            class: 'settings-inline-text',
            text: parity === 'odd'
              ? 'Сейчас идёт нечётная неделя'
              : parity === 'even'
                ? 'Сейчас идёт чётная неделя'
                : 'Чётность не задана',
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

    if (askParity && !isBiweekly) {
      modeChildren.push(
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

    container.replaceChildren(
      el(
        'div',
        { class: 'group-view group-settings' },
        el(
          'header',
          { class: 'subpage-head' },
          el('button', {
            class: 'icon-btn',
            type: 'button',
            'aria-label': 'Назад к группе',
            html: icons.back(21),
            onClick: () => {
              ctx.state.groupScreen = 'main';
              renderGroup(container, ctx);
            },
          }),
          el('h1', { class: 'subpage-title', text: 'Настройки группы' }),
        ),
        settingsBlock(
          'Права публикации',
          el(
            'div',
            { class: 'pill-switch' },
            pillButton(POLICY_LABELS.owner_only, policy === 'owner_only', () =>
              changePolicy('owner_only'),
            ),
            pillButton(POLICY_LABELS.everyone, policy === 'everyone', () =>
              changePolicy('everyone'),
            ),
          ),
          el('p', {
            class: 'settings-hint',
            text: 'Политика для новых участников: кого допускать к добавлению ДЗ.',
          }),
          membersWithPermission.length
            ? el('div', { class: 'settings-members' }, ...memberSwitches)
            : el('p', { class: 'muted', text: 'В группе пока один владелец' }),
        ),
        settingsBlock('Режим расписания', ...modeChildren),
      ),
    );
  };

  paint(group, members);
}

export async function renderGroup(container, ctx) {
  let group = ctx.state.group;
  if (!group || !group.invite_code) {
    container.replaceChildren(
      el(
        'div',
        { class: 'error-state' },
        el('p', { text: 'Не удалось загрузить группу' }),
        el('button', {
          class: 'btn btn-secondary',
          type: 'button',
          text: 'Повторить',
          onClick: async () => {
            await ctx.refreshGroup();
            await renderGroup(container, ctx);
          },
        }),
      ),
    );
    return;
  }

  let members = Array.isArray(ctx.state.members) ? ctx.state.members : [];
  if (!members.length) {
    try {
      members = await ctx.api.getGroupMembers();
      ctx.state.members = members;
    } catch {
      members = [];
    }
  }

  if (ctx.state.groupScreen === 'notifications') {
    await notificationsView.renderNotifications(container, ctx);
    return;
  }

  if (ctx.state.groupScreen === 'settings' && group.is_owner) {
    renderGroupSettings(container, ctx, group, members);
    return;
  }

  renderGroupMain(container, ctx, group, members);
}
