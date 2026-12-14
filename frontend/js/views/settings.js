/**
 * Под-экран «Оформление»: личные настройки пользователя.
 *
 * Живёт внутри вкладки «Группа» и доступен любому участнику, как и
 * «Уведомления». Сейчас здесь только тема: «Системная» следует за
 * Telegram / VK / браузером, «Светлая» и «Тёмная» — ручной выбор.
 */

import * as icons from '../icons.js';
import { haptic } from '../platform.js';
import { el, icon } from '../ui.js';
import {
  THEME_DARK,
  THEME_LIGHT,
  THEME_SYSTEM,
  THEME_OPTIONS,
  getThemePreference,
  resolveTheme,
  setThemePreference,
} from '../theme.js';

const OPTION_HINTS = {
  [THEME_SYSTEM]: 'Как в мессенджере или на устройстве',
  [THEME_LIGHT]: 'Всегда светлая',
  [THEME_DARK]: 'Всегда тёмная',
};

function themeHint(preference, scheme) {
  if (preference === THEME_SYSTEM) {
    return scheme === 'dark'
      ? 'Сейчас тёмная — как в мессенджере или на устройстве.'
      : 'Сейчас светлая — как в мессенджере или на устройстве.';
  }
  return preference === THEME_DARK
    ? 'Сейчас тёмная, выбрана вручную.'
    : 'Сейчас светлая, выбрана вручную.';
}

export function renderSettings(container, ctx) {
  let preference = getThemePreference();

  const back = () => {
    ctx.state.groupScreen = 'main';
    ctx.renderCurrent();
  };

  const paint = () => {
    const scheme = resolveTheme(preference);

    container.replaceChildren(
      el(
        'div',
        { class: 'group-view' },
        el(
          'header',
          { class: 'subpage-head' },
          el('button', {
            class: 'icon-btn',
            type: 'button',
            'aria-label': 'Назад к группе',
            html: icons.back(21),
            onClick: back,
          }),
          el('h1', { class: 'subpage-title', text: 'Оформление' }),
        ),
        el(
          'section',
          { class: 'settings-block' },
          el('h3', { class: 'settings-block-title', text: 'Тема' }),
          el(
            'div',
            {
              class: 'settings-card',
              role: 'radiogroup',
              'aria-label': 'Тема оформления',
            },
            ...THEME_OPTIONS.map((option) =>
              el(
                'button',
                {
                  class: 'settings-option',
                  type: 'button',
                  role: 'radio',
                  'aria-checked': preference === option.id ? 'true' : 'false',
                  onClick: () => {
                    if (preference === option.id) {
                      return;
                    }
                    preference = option.id;
                    setThemePreference(preference);
                    haptic('selection');
                    paint();
                  },
                },
                el(
                  'span',
                  { class: 'settings-option-label' },
                  el('span', { class: 'settings-option-title', text: option.label }),
                  el('span', {
                    class: 'settings-option-hint',
                    text: OPTION_HINTS[option.id] || '',
                  }),
                ),
                el(
                  'span',
                  { class: 'settings-option-check' },
                  preference === option.id ? icon(icons.check(18)) : null,
                ),
              ),
            ),
          ),
          el('p', {
            class: 'settings-note',
            text: `${themeHint(preference, scheme)} Выбор сохраняется на этом устройстве.`,
          }),
        ),
      ),
    );
  };

  paint();
}
