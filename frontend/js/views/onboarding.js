/**
 * Авторизация и онбординг Mini App.
 *
 * Приоритет источников входа: Telegram initData → подписанные launch params
 * VK → ?dev_user_id= (только при WEBAPP_DEV_MODE=true на бэкенде) → экран
 * «откройте из мессенджера». Инвайт из Telegram start_param или VK-хэша
 * `#join_CODE` применяется автоматически до запроса группы.
 */

import * as icons from '../icons.js';
import {
  getDevUserId,
  getInitData,
  getLaunchParams,
  getPlatform,
  getStartParam,
  getVkInviteCode,
  getVkProfile,
  haptic,
  PLATFORM_VK,
} from '../platform.js';
import { el, icon } from '../ui.js';

function normalizeInvite(raw) {
  const value = String(raw || '').trim();
  if (!value) {
    return '';
  }
  const withoutPrefix = value.toLowerCase().startsWith('join_')
    ? value.slice(5)
    : value;
  return withoutPrefix.trim().toUpperCase();
}

export async function authenticate(ctx) {
  const platformName = getPlatform();
  const initData = getInitData();
  const devUserId = getDevUserId();
  const startParam = getStartParam();
  const isVk = platformName === PLATFORM_VK;

  if (!isVk && !initData && devUserId === null) {
    return { status: 'no-telegram' };
  }

  let auth;
  try {
    if (isVk) {
      // VK Bridge может быть недоступен (офлайн/старый WebView) — имя тогда
      // возьмётся из launch params, а вход всё равно продолжится.
      const profile = await getVkProfile();
      auth = await ctx.api.loginVk(
        getLaunchParams(),
        profile.first_name,
        profile.username,
      );
    } else {
      auth = initData
        ? await ctx.api.loginTelegram(initData)
        : await ctx.api.loginDev(devUserId, `dev_${devUserId}`);
    }
  } catch (error) {
    return { status: 'error', error };
  }

  ctx.api.setToken(auth.access_token);
  ctx.state.auth = auth;
  // VK-пользователь не имеет telegram_user_id — для UI и отметок нужен
  // платформенный id.
  ctx.state.myId = auth.telegram_user_id ?? auth.vk_user_id ?? null;

  // Глубокий инвайт: группа ещё не выбрана, значит код можно применить.
  const inviteCode = normalizeInvite(
    isVk ? getVkInviteCode() : startParam,
  );
  if (auth.group_id === null && inviteCode) {
    try {
      await ctx.api.joinGroup(inviteCode);
    } catch (error) {
      // Неверный/устаревший код не должен блокировать вход: пользователь
      // увидит онбординг и сможет ввести код вручную.
      ctx.state.inviteError = error;
    }
  }

  try {
    ctx.state.group = await ctx.api.getMyGroup();
    return { status: 'ready' };
  } catch (error) {
    if (error.status === 404) {
      return { status: 'needs-group' };
    }
    return { status: 'error', error };
  }
}

function centered(content) {
  return el('section', { class: 'onboarding-screen' }, content);
}

export function renderNoTelegram(container, ctx) {
  container.replaceChildren(
    centered(
      el(
        'div',
        { class: 'onboarding-inner' },
        el('div', { class: 'logo-badge', html: icons.logoMark(72) }),
        el('h1', { class: 'brand-title', text: 'Miracle' }),
        el('p', { class: 'brand-subtitle', text: 'Умный трекер домашних заданий' }),
        el('p', {
          class: 'onboarding-hint',
          text: 'Откройте приложение из Telegram или ВКонтакте',
        }),
        ctx.state.authError
          ? el('p', {
              class: 'form-error',
              text: `Не удалось войти: ${ctx.state.authError.detail || ctx.state.authError.message}`,
            })
          : null,
      ),
    ),
  );
}

export function renderWelcome(container, ctx) {
  let busy = false;
  const error = el('p', { class: 'form-error', hidden: true });

  const showError = (message) => {
    error.textContent = message;
    error.hidden = false;
  };

  /**
   * Создание группы подтверждается шторкой, как в ботах. Заодно можно
   * задать название — иначе в шапке останется только код приглашения.
   */
  const openCreateDialog = () => {
    let creating = false;
    const nameInput = el('input', {
      class: 'input',
      type: 'text',
      placeholder: 'Например, БИ-21',
      autocomplete: 'organization',
      maxlength: '200',
    });
    const sheetError = el('p', { class: 'form-error', hidden: true });
    const createButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Создать группу',
    });
    const closeButton = el('button', {
      class: 'icon-btn',
      type: 'button',
      'aria-label': 'Закрыть',
      html: icons.close(21),
    });
    const overlay = el(
      'div',
      { class: 'overlay overlay--sheet', role: 'dialog', 'aria-modal': 'true' },
      el(
        'div',
        { class: 'sheet' },
        el(
          'header',
          { class: 'sheet-head' },
          el('h2', { class: 'sheet-title', text: 'Новая группа' }),
          closeButton,
        ),
        el(
          'div',
          { class: 'sheet-body' },
          el('p', {
            class: 'modal-text',
            text: 'Создайте группу — вы станете её владельцем.',
          }),
          el(
            'label',
            { class: 'field' },
            el('span', { class: 'field-label', text: 'Название группы' }),
            nameInput,
          ),
          el('p', {
            class: 'scope-hint',
            text: 'Необязательно. Если оставить пустым, в шапке будет код приглашения.',
          }),
          sheetError,
        ),
        el('div', { class: 'sheet-footer' }, createButton),
      ),
    );
    const close = () => {
      overlay.classList.remove('is-open');
      setTimeout(() => overlay.remove(), 240);
    };
    closeButton.addEventListener('click', close);
    overlay.addEventListener('click', (event) => {
      if (event.target === overlay) {
        close();
      }
    });
    createButton.addEventListener('click', async () => {
      if (creating) {
        return;
      }
      creating = true;
      createButton.disabled = true;
      createButton.textContent = 'Создаём…';
      sheetError.hidden = true;
      try {
        haptic('impact');
        await ctx.api.createGroup(
          ctx.state.auth?.username || 'Студент',
          nameInput.value.trim() || null,
        );
        close();
        await ctx.finishOnboarding();
      } catch (e) {
        sheetError.textContent = e.detail || 'Не удалось создать группу';
        sheetError.hidden = false;
        creating = false;
        createButton.disabled = false;
        createButton.textContent = 'Создать группу';
      }
    });
    document.getElementById('overlay-root').append(overlay);
    requestAnimationFrame(() => overlay.classList.add('is-open'));
    nameInput.focus();
  };

  const createButton = el('button', {
    class: 'btn btn-primary btn-block',
    type: 'button',
    text: 'Создать группу',
    onClick: () => {
      if (!busy) {
        haptic('selection');
        openCreateDialog();
      }
    },
  });

  const codeInput = el('input', {
    class: 'input',
    type: 'text',
    placeholder: 'Инвайт-код группы',
    autocomplete: 'off',
    autocapitalize: 'characters',
    spellcheck: 'false',
    inputmode: 'text',
    maxlength: '24',
  });

  const joinButton = el('button', {
    class: 'btn btn-secondary btn-block',
    type: 'button',
    onClick: async () => {
      if (busy) {
        return;
      }
      const code = normalizeInvite(codeInput.value);
      if (!code) {
        showError('Введите инвайт-код');
        return;
      }
      busy = true;
      joinButton.disabled = true;
      error.hidden = true;
      try {
        haptic('impact');
        await ctx.api.joinGroup(code);
        await ctx.finishOnboarding();
      } catch (e) {
        showError(
          e.status === 404
            ? 'Код не найден — проверьте написание'
            : e.detail || 'Не удалось войти в группу',
        );
      } finally {
        busy = false;
        joinButton.disabled = false;
      }
    },
  }, 'Войти в группу');

  codeInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      joinButton.click();
    }
  });

  container.replaceChildren(
    centered(
      el(
        'div',
        { class: 'onboarding-inner onboarding-inner--welcome' },
        el('div', { class: 'logo-badge', html: icons.logoMark(64) }),
        el('h1', { class: 'brand-title', text: 'Miracle' }),
        el('p', { class: 'brand-subtitle', text: 'Умный трекер домашних заданий' }),
        el('div', {
          class: 'hero-illustration',
          html: icons.onboardingCalendar(172),
        }),
        el('p', {
          class: 'onboarding-lead',
          text: 'Создайте группу для своей академической группы или присоединитесь по коду от старосты.',
        }),
        el('div', { class: 'onboarding-actions' }, createButton),
        el('div', { class: 'onboarding-divider' }, el('span', { text: 'или' })),
        el(
          'div',
          { class: 'join-row' },
          codeInput,
          joinButton,
        ),
        error,
        ctx.state.inviteError
          ? el('p', {
              class: 'onboarding-note',
              text: `Код из ссылки не сработал: ${ctx.state.inviteError.detail || ''}`,
            })
          : null,
      ),
    ),
  );
}

export function renderAuthError(container, ctx) {
  container.replaceChildren(
    centered(
      el(
        'div',
        { class: 'onboarding-inner' },
        el('div', { class: 'logo-badge', html: icons.logoMark(72) }),
        el('h1', { class: 'brand-title', text: 'Miracle' }),
        el('p', { class: 'onboarding-hint', text: 'Не удалось авторизоваться' }),
        el('p', {
          class: 'form-error',
          text: ctx.state.authError?.detail || ctx.state.authError?.message || 'Неизвестная ошибка',
        }),
        el('button', {
          class: 'btn btn-primary btn-block',
          type: 'button',
          text: 'Повторить',
          onClick: () => ctx.retryAuth(),
        }),
      ),
    ),
  );
}
