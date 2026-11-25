/** Вкладка «Расписание» — заглушка Шага 20.1. Полная версия в 20.2. */

import * as icons from '../icons.js';
import { el } from '../ui.js';

export async function renderSchedule(container, ctx) {
  container.replaceChildren(
    el(
      'div',
      { class: 'placeholder-view' },
      el('header', { class: 'page-head' }, el('h1', { class: 'page-title', text: 'Расписание' })),
      el(
        'div',
        { class: 'placeholder-card' },
        el('div', { class: 'placeholder-icon', html: icons.calendar(30) }),
        el('h2', { text: 'Расписание уже в бэкенде' }),
        el('p', {
          text: 'Полное управление парами, импорт фото и режим чётности недель появятся в следующем обновлении.',
        }),
        el('div', { class: 'placeholder-count', text: 'Загружаем действующее расписание…' }),
      ),
      el('p', { class: 'placeholder-note', text: 'А пока смотрите расписание в боте — кнопка 📅 Расписание.' }),
    ),
  );

  try {
    const entries = await ctx.api.listSchedule('effective');
    const count = Array.isArray(entries) ? entries.length : 0;
    const slot = container.querySelector('.placeholder-count');
    if (slot) {
      slot.textContent = count
        ? `В действующем расписании: ${count} пар(ы)`
        : 'Действующее расписание пока пустое';
    }
  } catch {
    const slot = container.querySelector('.placeholder-count');
    if (slot) {
      slot.textContent = 'Не удалось загрузить расписание';
    }
  }
}
