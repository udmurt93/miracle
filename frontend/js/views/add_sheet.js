/**
 * Шторка «Добавить задание».
 *
 * Два пути: распознавание через LLM и ручное заполнение (нужно, чтобы
 * добавление работало даже без Gemini/сети — при 503 предлагаем ручной ввод).
 */

import * as icons from '../icons.js';
import { el, fileToBase64, formatBytes, icon } from '../ui.js';

const MAX_FILES = 5;
const MAX_FILE_BYTES = 10 * 1024 * 1024;
const SCOPE_GROUP = 'group';
const SCOPE_PERSONAL = 'personal';
// Как в ботах: не крутим уточнения бесконечно, после лимита — ручной ввод.
const MAX_CLARIFICATION_ROUNDS = 5;

/**
 * Есть ли у текущего пользователя право публиковать в группу (Шаг 23.2).
 *
 * Источник истины — `can_post` из `GET /groups/me` (лежит в `state.group`).
 * Если поля нет (старый ответ), смотрим состав участников: право есть
 * у владельца и у участника с флагом `can_post`.
 */
function canPostHomework(ctx) {
  const group = ctx.state.group || {};
  if (typeof group.can_post === 'boolean') {
    return group.can_post;
  }
  const myId = ctx.state.myId;
  const members = Array.isArray(ctx.state.members) ? ctx.state.members : [];
  const me = members.find(
    (member) =>
      (member.telegram_user_id != null && member.telegram_user_id === myId) ||
      (member.vk_user_id != null && member.vk_user_id === myId),
  );
  return Boolean(me && (me.can_post || me.is_owner));
}

function closeSheet(overlay) {
  overlay.classList.remove('is-open');
  setTimeout(() => overlay.remove(), 240);
}

function pills(options, active, onPick) {
  return el(
    'div',
    { class: 'pill-switch', role: 'tablist' },
    ...options.map((option) =>
      el('button', {
        class: `pill${option.id === active ? ' is-active' : ''}`,
        type: 'button',
        role: 'tab',
        'aria-selected': option.id === active ? 'true' : 'false',
        text: option.label,
        onClick: () => onPick(option.id),
      }),
    ),
  );
}

export function openAddSheet(ctx) {
  const canPost = canPostHomework(ctx);
  const state = {
    mode: 'text',
    files: [],
    rawText: '',
    draft: null,
    manual: false,
    edits: null,
    // Ответы на уточняющие вопросы ИИ: исходный текст остаётся rawText,
    // а clarifications накапливаются между повторными запросами.
    clarifications: [],
    clarifyOpen: false,
    clarifyText: '',
    busy: false,
    // Без права публикации единственная возможная область — личная.
    scope: canPost ? SCOPE_GROUP : SCOPE_PERSONAL,
  };

  const body = el('div', { class: 'sheet-body' });
  const footer = el('div', { class: 'sheet-footer' });
  const error = el('p', { class: 'form-error', hidden: true });

  const showError = (message) => {
    error.textContent = message;
    error.hidden = false;
  };
  const hideError = () => {
    error.hidden = true;
  };

  const overlay = el(
    'div',
    { class: 'overlay overlay--sheet', role: 'dialog', 'aria-modal': 'true' },
    el(
      'div',
      { class: 'sheet' },
      el(
        'header',
        { class: 'sheet-head' },
        el('h2', { class: 'sheet-title', text: 'Добавить задание' }),
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Закрыть',
          html: icons.close(21),
          onClick: () => closeSheet(overlay),
        }),
      ),
      body,
      footer,
    ),
  );

  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      closeSheet(overlay);
    }
  });

  const filePicker = () => {
    const input = el('input', {
      type: 'file',
      multiple: true,
      accept: 'image/*,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.zip',
      class: 'visually-hidden',
    });
    input.addEventListener('change', () => {
      hideError();
      for (const file of Array.from(input.files || [])) {
        if (state.files.length >= MAX_FILES) {
          showError(`Можно приложить не больше ${MAX_FILES} файлов`);
          break;
        }
        if (file.size > MAX_FILE_BYTES) {
          showError(`«${file.name}» больше 10 МБ`);
          continue;
        }
        const duplicate = state.files.some(
          (existing) =>
            existing.name === file.name &&
            existing.size === file.size &&
            existing.lastModified === file.lastModified,
        );
        if (!duplicate) {
          state.files.push(file);
        }
      }
      input.value = '';
      render();
    });
    return input;
  };

  const filesBlock = () => {
    const input = filePicker();
    const list = el(
      'div',
      { class: 'file-list' },
      ...state.files.map((file, index) =>
        el(
          'div',
          { class: 'file-pill' },
          el('span', { class: 'file-pill-icon', html: icons.file(18) }),
          el(
            'div',
            { class: 'file-pill-body' },
            el('span', { class: 'file-pill-name', text: file.name }),
            el('span', { class: 'file-pill-size', text: formatBytes(file.size) }),
          ),
          el('button', {
            class: 'icon-btn icon-btn--small',
            type: 'button',
            'aria-label': 'Убрать файл',
            html: icons.trash(18),
            onClick: () => {
              state.files.splice(index, 1);
              render();
            },
          }),
        ),
      ),
    );

    const choose = el('button', {
      class: 'attach-row',
      type: 'button',
      onClick: () => input.click(),
    },
      el('span', { class: 'attach-row-icon', html: icons.paperclip(19) }),
      el('span', { class: 'attach-row-text', text: `Вложения (${state.files.length}/${MAX_FILES})` }),
      el('span', { class: 'attach-row-hint', text: state.files.length ? 'Добавить ещё' : 'До 10 МБ на файл' }),
    );

    return el('div', { class: 'files-block' }, input, choose, state.files.length ? list : null);
  };

  const scopeBlock = () => {
    const options = [
      { id: SCOPE_GROUP, label: 'Для группы' },
      { id: SCOPE_PERSONAL, label: 'Для себя' },
    ];
    const switchRow = el(
      'div',
      { class: 'pill-switch scope-switch', role: 'tablist', 'aria-label': 'Кому видно задание' },
      ...options.map((option) => {
        const locked = !canPost && option.id === SCOPE_GROUP;
        return el('button', {
          class: `pill${state.scope === option.id ? ' is-active' : ''}`,
          type: 'button',
          role: 'tab',
          disabled: locked,
          'aria-selected': state.scope === option.id ? 'true' : 'false',
          text: option.label,
          onClick: () => {
            if (locked || state.scope === option.id) {
              return;
            }
            state.scope = option.id;
            ctx.haptic('selection');
            render();
          },
        });
      }),
    );

    return el(
      'div',
      { class: 'scope-block' },
      switchRow,
      canPost
        ? null
        : el('p', {
            class: 'scope-hint',
            text:
              'Публиковать для всей группы могут только участники с правами — ' +
              'задание сохранится как личное',
          }),
    );
  };

  const switchMode = (mode) => {
    state.mode = mode;
    ctx.haptic('selection');
    render();
  };

  const renderComposer = () => {
    hideError();
    const textarea = el('textarea', {
      class: 'textarea composer-textarea',
      rows: '4',
      placeholder: 'Например: матан №1–5 — ИИ сам подберёт предмет из расписания и дату пары',
    });
    textarea.value = state.rawText;
    textarea.addEventListener('input', () => {
      state.rawText = textarea.value;
      // Старые уточнения относились к другому тексту — не подмешиваем их.
      state.clarifications = [];
      state.clarifyOpen = false;
      state.clarifyText = '';
    });

    const recognize = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Распознать',
      onClick: async () => {
        if (state.busy) {
          return;
        }
        const text = state.rawText.trim();
        if (!text) {
          showError('Введите текст задания — или заполните его вручную');
          return;
        }
        state.busy = true;
        recognize.disabled = true;
        recognize.textContent = 'Распознаём…';
        hideError();
        try {
          state.draft = await ctx.api.draftHomework(
            text,
            state.scope,
            state.clarifications,
          );
          ctx.haptic('success');
          openPreview(state.draft, false);
        } catch (e) {
          ctx.haptic('error');
          showError(
            e.status === 503
              ? 'ИИ временно недоступен. Заполните задание вручную.'
              : e.detail || 'Не удалось распознать задание',
          );
        } finally {
          state.busy = false;
          recognize.disabled = false;
          recognize.textContent = 'Распознать';
        }
      },
    });

    const manual = el('button', {
      class: 'link-btn link-btn--center',
      type: 'button',
      text: 'Заполнить вручную без ИИ',
      onClick: () => {
        openPreview(null, true);
      },
    });

    body.replaceChildren(
      scopeBlock(),
      pills(
        [
          { id: 'text', label: 'Текст' },
          { id: 'file', label: 'Файл / Фото' },
        ],
        state.mode,
        switchMode,
      ),
      state.mode === 'text'
        ? textarea
        : el(
            'div',
            { class: 'file-mode-hint' },
            el('div', { class: 'file-mode-icon', html: icons.image(30) }),
            el('p', {
              text: 'Приложите фото или файл с заданием. После сохранения их можно открыть в карточке.',
            }),
          ),
      filesBlock(),
      error,
    );
    footer.replaceChildren(recognize, manual);
  };

  const openPreview = (draft, manual) => {
    state.draft = draft;
    state.manual = manual;
    state.edits = {
      subject: draft?.subject || '',
      description: draft?.description || state.rawText || '',
      deadline: draft?.deadline || '',
      fromSchedule: Boolean(draft?.deadline_from_schedule) && !manual,
    };
    // Если модель просит уточнение — сразу показываем поле ответа, но не
    // блокируем ручную правку и сохранение.
    state.clarifyOpen = !manual && Boolean(draft?.needs_clarification);
    state.clarifyText = '';
    renderPreview();
  };

  const renderPreview = () => {
    hideError();
    const draft = state.draft || {};
    const edits = state.edits || {
      subject: '',
      description: state.rawText || '',
      deadline: '',
      fromSchedule: false,
    };

    const subject = el('input', {
      class: 'input',
      type: 'text',
      placeholder: 'Предмет',
      autocomplete: 'off',
    });
    subject.value = edits.subject;
    subject.addEventListener('input', () => {
      edits.subject = subject.value;
    });

    const description = el('textarea', {
      class: 'textarea',
      rows: '4',
      placeholder: 'Описание задания',
    });
    description.value = edits.description;
    description.addEventListener('input', () => {
      edits.description = description.value;
    });

    const deadline = el('input', {
      class: 'input',
      type: 'date',
      value: edits.deadline,
    });

    const scheduleToggle = el('input', { type: 'checkbox', class: 'switch-input' });
    scheduleToggle.checked = edits.fromSchedule;
    scheduleToggle.addEventListener('change', () => {
      edits.fromSchedule = scheduleToggle.checked;
    });
    deadline.addEventListener('input', () => {
      edits.deadline = deadline.value;
      edits.fromSchedule = false;
      scheduleToggle.checked = false;
    });

    const fields = el(
      'div',
      { class: 'preview-fields' },
      el('label', { class: 'field' }, el('span', { class: 'field-label', text: 'Предмет' }), subject),
      el(
        'label',
        { class: 'field' },
        el('span', { class: 'field-label', text: 'Описание' }),
        description,
      ),
      el(
        'label',
        { class: 'field' },
        el('span', { class: 'field-label', text: 'Срок' }),
        deadline,
      ),
      el(
        'label',
        { class: 'switch-row' },
        el('span', { class: 'switch-label' }, el('strong', { text: 'Срок по расписанию' }), el('span', { class: 'switch-hint', text: 'Дата пары из активного расписания' })),
        scheduleToggle,
      ),
    );

    const clarifyBlock = () => {
      if (state.manual || !state.draft) {
        return null;
      }
      const question = state.draft.clarification_question || '';
      if (!state.clarifyOpen && !state.draft.needs_clarification) {
        return null;
      }

      if (!state.clarifyOpen) {
        return el(
          'div',
          { class: 'clarify-banner' },
          el(
            'div',
            { class: 'clarify-title' },
            icon(icons.spark(18)),
            el('span', { text: 'Нужно уточнение' }),
          ),
          question ? el('div', { class: 'clarify-text', text: question }) : null,
          el(
            'div',
            { class: 'clarify-actions' },
            el('button', {
              class: 'btn btn-secondary btn-small',
              type: 'button',
              text: 'Уточнить',
              onClick: () => {
                state.clarifyOpen = true;
                renderPreview();
              },
            }),
          ),
        );
      }

      const input = el('textarea', {
        class: 'textarea',
        rows: '3',
        placeholder: 'Напишите уточнение одним сообщением',
      });
      input.value = state.clarifyText;
      input.addEventListener('input', () => {
        state.clarifyText = input.value;
      });

      const submit = el('button', {
        class: 'btn btn-primary btn-small',
        type: 'button',
        text: 'Уточнить',
        onClick: () => submitClarification(submit),
      });

      return el(
        'div',
        { class: 'clarify-banner' },
        el(
          'div',
          { class: 'clarify-title' },
          icon(icons.spark(18)),
          el('span', { text: 'Нужно уточнение' }),
        ),
        question ? el('div', { class: 'clarify-text', text: question }) : null,
        input,
        el('div', { class: 'clarify-actions' }, submit),
      );
    };

    async function submitClarification(button) {
      if (state.busy) {
        return;
      }
      const text = state.clarifyText.trim();
      if (!text) {
        showError('Введите уточнение');
        return;
      }
      if (state.clarifications.length >= MAX_CLARIFICATION_ROUNDS) {
        state.manual = true;
        state.clarifyOpen = false;
        renderPreview();
        showError('Слишком много уточнений. Заполните задание вручную.');
        return;
      }

      state.busy = true;
      button.disabled = true;
      button.textContent = 'Уточняем…';
      hideError();
      const clarifications = [...state.clarifications, text];
      try {
        const nextDraft = await ctx.api.draftHomework(
          state.rawText,
          state.scope,
          clarifications,
        );
        state.clarifications = clarifications;
        ctx.haptic('success');
        if (
          nextDraft.needs_clarification &&
          clarifications.length >= MAX_CLARIFICATION_ROUNDS
        ) {
          openPreview(nextDraft, true);
          showError('Не удалось уточнить задание. Заполните его вручную.');
          return;
        }
        openPreview(nextDraft, false);
      } catch (e) {
        ctx.haptic('error');
        state.clarifyOpen = true;
        renderPreview();
        showError(
          e.status === 503
            ? 'ИИ временно недоступен. Заполните задание вручную.'
            : e.detail || 'Не удалось уточнить задание',
        );
      } finally {
        state.busy = false;
      }
    }

    const duplicateBanner =
      draft.is_duplicate && !state.manual
        ? el(
            'div',
            { class: 'duplicate-banner' },
            el('div', { class: 'duplicate-title', text: 'Похоже, такое задание уже есть' }),
            draft.duplicate_description
              ? el('div', { class: 'duplicate-text', text: draft.duplicate_description })
              : null,
            el(
              'div',
              { class: 'duplicate-actions' },
              el('button', {
                class: 'btn btn-secondary btn-small',
                type: 'button',
                text: 'Это то же самое',
                onClick: () => closeSheet(overlay),
              }),
              el('button', {
                class: 'btn btn-primary btn-small',
                type: 'button',
                text: 'Добавить всё равно',
                onClick: () => save({ forceDuplicate: true }),
              }),
            ),
          )
        : null;

    const saveButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Сохранить',
      onClick: () => save(),
    });

    const back = el(
      'button',
      {
        class: 'link-btn link-btn--center',
        type: 'button',
        onClick: () => {
          state.draft = null;
          state.manual = false;
          state.edits = null;
          state.clarifications = [];
          state.clarifyOpen = false;
          state.clarifyText = '';
          renderComposer();
        },
      },
      icon(icons.back(18)),
      el('span', { text: 'Назад к тексту' }),
    );

    body.replaceChildren(
      scopeBlock(),
      fields,
      clarifyBlock(),
      duplicateBanner,
      filesBlock(),
      error,
    );
    footer.replaceChildren(saveButton, back);

    async function save({ forceDuplicate = false } = {}) {
      if (state.busy) {
        return;
      }
      state.busy = true;
      saveButton.disabled = true;
      saveButton.textContent = 'Сохраняем…';
      hideError();
      try {
        const attachments = [];
        for (const file of state.files) {
          attachments.push({
            file_base64: await fileToBase64(file),
            filename: file.name,
            mime_type: file.type || 'application/octet-stream',
            file_type: String(file.type || '').startsWith('image/') ? 'photo' : 'document',
          });
        }

        const payload = {
          raw_text: state.rawText || edits.description || '',
          subject: edits.subject.trim() || null,
          description: edits.description.trim() || null,
          deadline: edits.deadline || null,
          deadline_from_schedule: state.manual ? false : edits.fromSchedule,
          duplicate_of_id:
            !state.manual && draft.is_duplicate && !forceDuplicate
              ? draft.duplicate_of_id ?? null
              : null,
          attachments,
          // Область выбирается вверху шторки: групповое задание требует права
          // публикации, личное сохраняется для одного человека.
          scope: state.scope,
        };

        const saved = await ctx.api.saveHomework(payload);
        if (saved?.is_duplicate) {
          ctx.toast('Такое задание уже есть');
        } else {
          ctx.toast('Задание добавлено');
        }
        ctx.haptic('success');
        closeSheet(overlay);
        await ctx.refreshCurrent();
      } catch (e) {
        ctx.haptic('error');
        showError(e.detail || 'Не удалось сохранить задание');
      } finally {
        state.busy = false;
        saveButton.disabled = false;
        saveButton.textContent = 'Сохранить';
      }
    }
  };

  const render = () => {
    if (state.draft || state.manual) {
      renderPreview();
    } else {
      renderComposer();
    }
  };

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
  render();

  return { close: () => closeSheet(overlay) };
}
