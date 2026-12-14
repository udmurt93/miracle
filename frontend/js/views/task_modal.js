/**
 * Карточка задания: просмотр, редактирование, вложения, удаление.
 *
 * Описание, имена файлов и любые пользовательские строки рендерятся только
 * через textContent. Вложения скачиваются с Bearer-заголовком через
 * api.fetchAttachmentBlob, а все выданные blobUrl освобождаются при закрытии
 * карточки или удалении задания (Шаг 23.2).
 */

import * as icons from '../icons.js';
import {
  attachmentName,
  deadlineInfo,
  el,
  fileToBase64,
  formatBytes,
  formatDate,
  icon,
  personalBadge,
} from '../ui.js';

const MAX_FILES = 5;
const MAX_FILE_BYTES = 10 * 1024 * 1024;
// Как в ботах: после пяти уточнений переходим к ручной правке.
const MAX_EDIT_CLARIFICATION_ROUNDS = 5;

const DEADLINE_SCHEDULE = 'schedule';
const DEADLINE_DATE = 'date';
const DEADLINE_NONE = 'none';

function closeWithAnimation(overlay) {
  overlay.classList.remove('is-open');
  setTimeout(() => overlay.remove(), 220);
}

function openLightbox(blobUrl) {
  const box = el(
    'div',
    { class: 'lightbox', role: 'dialog', 'aria-modal': 'true' },
    el('button', {
      class: 'lightbox-close',
      type: 'button',
      'aria-label': 'Закрыть',
      html: icons.close(22),
      onClick: () => box.remove(),
    }),
    el('img', { src: blobUrl, alt: 'Вложение' }),
  );
  box.addEventListener('click', (event) => {
    if (event.target === box) {
      box.remove();
    }
  });
  document.body.append(box);
}

function attachmentCard(attachment, index, ctx, urls) {
  const isImage = String(attachment.mime_type || '').startsWith('image/');
  const name = attachmentName(attachment, index);

  if (isImage) {
    const image = el('img', { alt: name, class: 'attachment-image' });
    const preview = el(
      'button',
      { class: 'attachment-preview is-loading', type: 'button', 'aria-label': name },
      el('span', { class: 'attachment-placeholder', html: icons.image(24) }),
      image,
    );

    if (attachment.download_url) {
      ctx.api
        .fetchAttachmentBlob(attachment.download_url)
        .then(({ blobUrl }) => {
          urls.push(blobUrl);
          image.src = blobUrl;
          preview.classList.remove('is-loading');
          preview.onclick = () => openLightbox(blobUrl);
        })
        .catch(() => {
          preview.classList.remove('is-loading');
          preview.classList.add('is-error');
        });
    } else {
      preview.classList.remove('is-loading');
      preview.classList.add('is-error');
    }

    return el(
      'div',
      { class: 'attachment-block' },
      preview,
      el('div', { class: 'attachment-caption', text: name }),
    );
  }

  const download = el('button', {
    class: 'icon-btn attachment-download',
    type: 'button',
    'aria-label': `Скачать ${name}`,
    html: icons.download(20),
    onClick: async () => {
      if (!attachment.download_url) {
        ctx.toast('Файл недоступен для скачивания');
        return;
      }
      try {
        const { blobUrl } = await ctx.api.fetchAttachmentBlob(attachment.download_url);
        urls.push(blobUrl);
        const link = el('a', { href: blobUrl, download: name });
        document.body.append(link);
        link.click();
        link.remove();
        ctx.haptic('success');
      } catch (error) {
        ctx.haptic('error');
        ctx.toast(error.detail || 'Не удалось скачать файл');
      }
    },
  });

  return el(
    'div',
    { class: 'file-card' },
    el('div', { class: 'file-icon', html: icons.file(22) }),
    el(
      'div',
      { class: 'file-body' },
      el('div', { class: 'file-name', text: name }),
      el('div', { class: 'file-size', text: formatBytes(attachment.file_size) || 'файл' }),
    ),
    download,
  );
}

function deadlineModeFrom(item) {
  if (item.deadline_from_schedule) {
    return DEADLINE_SCHEDULE;
  }
  if (item.deadline) {
    return DEADLINE_DATE;
  }
  return DEADLINE_NONE;
}

function editPayload(edit) {
  const payload = {
    subject: edit.subject.trim() ? edit.subject.trim() : null,
    description: edit.description.trim(),
  };
  if (edit.deadlineMode === DEADLINE_SCHEDULE) {
    payload.deadline_from_schedule = true;
  } else if (edit.deadlineMode === DEADLINE_DATE && edit.deadline) {
    payload.deadline = edit.deadline;
    payload.deadline_from_schedule = false;
  } else {
    // «Без срока» и пустая дата одинаково снимают срок.
    payload.deadline = null;
    payload.deadline_from_schedule = false;
  }
  return payload;
}

/**
 * Preview LLM-правки → PATCH. Повторяет ботовый маппинг: при сроке «по
 * расписанию» дату не отправляем вовсе, иначе явный deadline (в том числе
 * null) и признак deadline_from_schedule.
 */
function patchFromEditFields(fields) {
  const after = {};
  for (const entry of fields || []) {
    after[entry.field] = entry.after;
  }

  const patch = {};
  if ('subject' in after) {
    patch.subject = after.subject;
  }
  if ('description' in after) {
    patch.description = after.description;
  }
  if (after.deadline_from_schedule === true) {
    patch.deadline_from_schedule = true;
    return patch;
  }
  if ('deadline' in after) {
    patch.deadline = after.deadline;
  }
  if ('deadline_from_schedule' in after) {
    patch.deadline_from_schedule = Boolean(after.deadline_from_schedule);
  }
  return patch;
}

function editFieldValue(field, value) {
  if (field === 'subject') {
    return value || 'без предмета';
  }
  if (field === 'description') {
    return value || 'пусто';
  }
  if (field === 'deadline') {
    return value ? formatDate(value) : 'без срока';
  }
  return String(value ?? '');
}

function editFieldLine(entry) {
  if (entry.field === 'deadline_from_schedule') {
    return `Срок: ${entry.after ? 'по расписанию' : 'по дате'}`;
  }
  const labels = {
    subject: 'Предмет',
    description: 'Описание',
    deadline: 'Срок',
  };
  const label = labels[entry.field] || entry.field;
  return `${label}: ${editFieldValue(entry.field, entry.before)} → ${editFieldValue(
    entry.field,
    entry.after,
  )}`;
}

export function openTask(item, ctx) {
  const urls = [];
  let current = item;
  let mode = 'view';
  let edit = null;
  // Состояние свободной правки через ИИ: исходный текст, накопленные
  // уточнения и текущий preview от backend.
  let editAssist = null;
  let busy = false;

  const cleanup = () => {
    for (const url of urls.splice(0)) {
      URL.revokeObjectURL(url);
    }
  };

  const card = el('div', { class: 'modal-card' });
  const overlay = el(
    'div',
    { class: 'overlay', role: 'dialog', 'aria-modal': 'true' },
    card,
  );

  const close = () => {
    cleanup();
    closeWithAnimation(overlay);
  };

  const rerender = () => {
    card.replaceChildren(...(mode === 'edit' ? editNodes() : viewNodes()));
  };

  const startEdit = () => {
    edit = {
      subject: current.subject || '',
      description: current.description || '',
      deadlineMode: deadlineModeFrom(current),
      deadline: current.deadline || '',
    };
    editAssist = {
      rawText: '',
      clarifications: [],
      draft: null,
      clarifyText: '',
      view: 'fields',
      error: '',
    };
    mode = 'edit';
    ctx.haptic('selection');
    rerender();
  };

  const cancelEdit = () => {
    edit = null;
    editAssist = null;
    mode = 'view';
    rerender();
  };

  function finishEdit(updated, message) {
    current = updated || current;
    edit = null;
    editAssist = null;
    mode = 'view';
    ctx.haptic('success');
    ctx.toast(message);
    rerender();
    return ctx.refreshCurrent();
  }

  async function saveEdit(saveButton) {
    if (busy) {
      return;
    }
    if (!edit.description.trim()) {
      ctx.haptic('error');
      ctx.toast('Описание не может быть пустым');
      return;
    }
    busy = true;
    saveButton.disabled = true;
    saveButton.textContent = 'Сохраняем…';
    try {
      const updated = await ctx.api.updateHomework(current.id, editPayload(edit));
      await finishEdit(updated, 'Задание обновлено');
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось сохранить изменения');
    } finally {
      busy = false;
      saveButton.disabled = false;
      saveButton.textContent = 'Сохранить';
    }
  }

  function handleEditDraft(draft) {
    if (!editAssist) {
      return;
    }
    editAssist.draft = draft;
    editAssist.error = '';
    if (draft.needs_clarification) {
      if (editAssist.clarifications.length >= MAX_EDIT_CLARIFICATION_ROUNDS) {
        editAssist.view = 'fields';
        editAssist.draft = null;
        editAssist.error = 'Не удалось уточнить правку. Измените поля вручную.';
        rerender();
        return;
      }
      editAssist.clarifyText = '';
      editAssist.view = 'clarify';
      rerender();
      return;
    }
    editAssist.clarifyText = '';
    editAssist.view = 'preview';
    rerender();
  }

  async function requestEditDraft(button) {
    if (busy || !editAssist) {
      return;
    }
    const text = editAssist.rawText.trim();
    if (!text) {
      ctx.haptic('error');
      editAssist.error = 'Опишите, что изменить';
      rerender();
      return;
    }

    busy = true;
    button.disabled = true;
    button.textContent = 'Распознаём…';
    editAssist.error = '';
    try {
      const draft = await ctx.api.draftHomeworkEdit(
        current.id,
        text,
        editAssist.clarifications,
      );
      handleEditDraft(draft);
    } catch (error) {
      ctx.haptic('error');
      if (!editAssist) {
        return;
      }
      editAssist.error =
        error.status === 503 || error.status === 0
          ? 'ИИ временно недоступен. Измените поля вручную.'
          : error.detail || 'Не удалось распознать правку';
      rerender();
    } finally {
      busy = false;
      if (button.isConnected) {
        button.disabled = false;
        button.textContent = 'Распознать';
      }
    }
  }

  async function submitEditClarification(button) {
    if (busy || !editAssist) {
      return;
    }
    const text = editAssist.clarifyText.trim();
    if (!text) {
      editAssist.error = 'Введите уточнение';
      rerender();
      return;
    }
    if (editAssist.clarifications.length >= MAX_EDIT_CLARIFICATION_ROUNDS) {
      editAssist.view = 'fields';
      editAssist.error = 'Слишком много уточнений. Измените поля вручную.';
      rerender();
      return;
    }

    busy = true;
    button.disabled = true;
    button.textContent = 'Уточняем…';
    editAssist.error = '';
    const clarifications = [...editAssist.clarifications, text];
    try {
      const draft = await ctx.api.draftHomeworkEdit(
        current.id,
        editAssist.rawText,
        clarifications,
      );
      editAssist.clarifications = clarifications;
      handleEditDraft(draft);
    } catch (error) {
      ctx.haptic('error');
      if (!editAssist) {
        return;
      }
      editAssist.error =
        error.status === 503 || error.status === 0
          ? 'ИИ временно недоступен. Измените поля вручную.'
          : error.detail || 'Не удалось уточнить правку';
      rerender();
    } finally {
      busy = false;
      if (button.isConnected) {
        button.disabled = false;
        button.textContent = 'Уточнить';
      }
    }
  }

  async function applyEditDraft(button) {
    if (busy || !editAssist?.draft?.has_changes) {
      return;
    }
    const patch = patchFromEditFields(editAssist.draft.fields);
    if (!Object.keys(patch).length) {
      editAssist.error = 'Изменений нет';
      rerender();
      return;
    }

    busy = true;
    button.disabled = true;
    button.textContent = 'Применяем…';
    editAssist.error = '';
    try {
      const updated = await ctx.api.updateHomework(current.id, patch);
      await finishEdit(updated, 'Задание обновлено');
    } catch (error) {
      ctx.haptic('error');
      if (!editAssist) {
        return;
      }
      editAssist.error = error.detail || 'Не удалось применить изменения';
      rerender();
    } finally {
      busy = false;
      if (button.isConnected) {
        button.disabled = false;
        button.textContent = 'Применить изменения';
      }
    }
  }

  function showEditFields() {
    if (!editAssist) {
      return;
    }
    editAssist.view = 'fields';
    editAssist.error = '';
    rerender();
  }

  function openEditClarify() {
    if (!editAssist) {
      return;
    }
    editAssist.view = 'clarify';
    editAssist.clarifyText = '';
    editAssist.error = '';
    rerender();
  }

  async function removeAttachment(attachment) {
    if (busy) {
      return;
    }
    busy = true;
    try {
      await ctx.api.deleteAttachment(attachment.id);
      current = {
        ...current,
        attachments: (current.attachments || []).filter(
          (existing) => existing.id !== attachment.id,
        ),
      };
      ctx.haptic('success');
      ctx.toast('Файл удалён');
      rerender();
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось удалить файл');
    } finally {
      busy = false;
    }
  }

  async function addFiles(fileList) {
    if (busy) {
      return;
    }
    const files = Array.from(fileList || []);
    if (!files.length) {
      return;
    }
    const remaining = MAX_FILES - (current.attachments || []).length;
    if (remaining <= 0) {
      ctx.toast(`Можно приложить не больше ${MAX_FILES} файлов`);
      return;
    }
    busy = true;
    let added = 0;
    try {
      for (const file of files.slice(0, remaining)) {
        if (file.size > MAX_FILE_BYTES) {
          ctx.toast(`«${file.name}» больше 10 МБ`);
          continue;
        }
        const stored = await ctx.api.addAttachment(current.id, {
          file_base64: await fileToBase64(file),
          filename: file.name,
          mime_type: file.type || 'application/octet-stream',
          file_type: String(file.type || '').startsWith('image/')
            ? 'photo'
            : 'document',
        });
        current = {
          ...current,
          attachments: [...(current.attachments || []), stored],
        };
        added += 1;
      }
      if (added) {
        ctx.haptic('success');
        ctx.toast('Файл добавлен');
        rerender();
      }
    } catch (error) {
      ctx.haptic('error');
      ctx.toast(error.detail || 'Не удалось добавить файл');
    } finally {
      busy = false;
    }
  }

  function openDeleteConfirm() {
    const confirmButton = el('button', {
      class: 'btn btn-danger btn-block',
      type: 'button',
      text: 'Удалить',
      onClick: async () => {
        if (busy) {
          return;
        }
        busy = true;
        confirmButton.disabled = true;
        confirmButton.textContent = 'Удаляем…';
        try {
          await ctx.api.deleteHomework(current.id);
          cleanup();
          closeWithAnimation(confirmOverlay);
          close();
          ctx.haptic('success');
          ctx.toast('Задание удалено');
          await ctx.refreshCurrent();
        } catch (error) {
          ctx.haptic('error');
          ctx.toast(error.detail || 'Не удалось удалить задание');
          confirmButton.disabled = false;
          confirmButton.textContent = 'Удалить';
        } finally {
          busy = false;
        }
      },
    });

    const confirmOverlay = el(
      'div',
      { class: 'overlay overlay--sheet', role: 'dialog', 'aria-modal': 'true' },
      el(
        'div',
        { class: 'sheet' },
        el(
          'header',
          { class: 'sheet-head' },
          el('div'),
          el('h2', { class: 'sheet-title', text: 'Удалить задание?' }),
          el('button', {
            class: 'icon-btn',
            type: 'button',
            'aria-label': 'Закрыть',
            html: icons.close(21),
            onClick: () => closeWithAnimation(confirmOverlay),
          }),
        ),
        el(
          'div',
          { class: 'sheet-body' },
          el('p', {
            class: 'modal-text',
            text: 'Все прикреплённые файлы также будут удалены. Отменить это действие нельзя.',
          }),
        ),
        el(
          'div',
          { class: 'sheet-footer' },
          confirmButton,
          el('button', {
            class: 'btn btn-secondary btn-block',
            type: 'button',
            text: 'Отмена',
            onClick: () => closeWithAnimation(confirmOverlay),
          }),
        ),
      ),
    );
    confirmOverlay.addEventListener('click', (event) => {
      if (event.target === confirmOverlay) {
        closeWithAnimation(confirmOverlay);
      }
    });
    document.getElementById('overlay-root').append(confirmOverlay);
    requestAnimationFrame(() => confirmOverlay.classList.add('is-open'));
  }

  function viewNodes() {
    const completed =
      typeof current.completed === 'boolean'
        ? current.completed
        : Array.isArray(current.completed_by) &&
          current.completed_by.includes(ctx.state.myId);
    const deadline = deadlineInfo(current.deadline);
    const attachments = Array.isArray(current.attachments) ? current.attachments : [];

    const toggleButton = el('button', {
      class: 'btn btn-primary btn-block task-toggle-btn',
      type: 'button',
      onClick: async () => {
        toggleButton.disabled = true;
        try {
          const result = await ctx.api.toggleHomework(current.id);
          const set = new Set(current.completed_by || []);
          if (result.completed) {
            set.add(ctx.state.myId);
          } else {
            set.delete(ctx.state.myId);
          }
          current = {
            ...current,
            completed_by: [...set],
            completed: result.completed,
          };
          ctx.haptic(result.completed ? 'success' : 'selection');
          rerender();
          await ctx.refreshCurrent();
        } catch (error) {
          ctx.haptic('error');
          ctx.toast(error.detail || 'Не удалось изменить статус');
        } finally {
          toggleButton.disabled = false;
        }
      },
    },
    completed ? null : icon(icons.check(20)),
    el('span', {
      text: completed ? 'Вернуть в невыполненные' : 'Отметить как выполненное',
    }),
  );

    const actions = current.can_edit
      ? el(
          'div',
          { class: 'task-actions' },
          el(
            'button',
            {
              class: 'btn btn-secondary btn-small task-action-btn',
              type: 'button',
              onClick: startEdit,
            },
            icon(icons.pencil(17)),
            el('span', { text: 'Изменить' }),
          ),
          el(
            'button',
            {
              class: 'btn btn-danger btn-small task-action-btn',
              type: 'button',
              onClick: openDeleteConfirm,
            },
            icon(icons.trash(17)),
            el('span', { text: 'Удалить' }),
          ),
        )
      : null;

    return [
      el(
        'header',
        { class: 'modal-head' },
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Назад',
          html: icons.back(21),
          onClick: close,
        }),
        el(
          'h1',
          { class: 'modal-title modal-title--with-badge' },
          el('span', { class: 'modal-title-text', text: current.subject || 'Задание' }),
          personalBadge(current),
        ),
        el('div', { class: 'modal-head-spacer' }),
      ),
      el(
        'div',
        { class: 'modal-body' },
        actions,
        el(
          'div',
          { class: `task-due task-due--${deadline.tone}` },
          el('span', { class: 'task-due-label', text: 'Срок' }),
          el('span', { text: deadline.text }),
          current.deadline_from_schedule
            ? el('span', { class: 'task-due-note', text: 'по расписанию' })
            : null,
        ),
        el('div', { class: 'task-full-text', text: current.description || 'Без описания' }),
        el('h2', { class: 'modal-section-title', text: 'Вложения' }),
        attachments.length
          ? el(
              'div',
              { class: 'attachment-list' },
              ...attachments.map((attachment, index) =>
                attachmentCard(attachment, index, ctx, urls),
              ),
            )
          : el('p', { class: 'muted', text: 'Вложений нет.' }),
      ),
      el('footer', { class: 'modal-footer' }, toggleButton),
    ];
  }

  function editPreviewNodes() {
    const draft = editAssist?.draft || {};
    const hasChanges = Boolean(draft.has_changes);
    const lines = (draft.fields || []).map(editFieldLine);

    const applyButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Применить изменения',
      onClick: () => applyEditDraft(applyButton),
    });

    const backButton = el('button', {
      class: 'btn btn-secondary',
      type: 'button',
      text: 'Назад',
      onClick: showEditFields,
    });

    const clarifyButton = el('button', {
      class: 'btn btn-secondary',
      type: 'button',
      text: 'Уточнить',
      onClick: openEditClarify,
    });

    const cancelButton = el('button', {
      class: 'btn btn-secondary',
      type: 'button',
      text: 'Отмена',
      onClick: cancelEdit,
    });

    return [
      el(
        'header',
        { class: 'modal-head' },
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Назад',
          html: icons.back(21),
          onClick: showEditFields,
        }),
        el('h1', { class: 'modal-title', text: 'Предпросмотр изменений' }),
        el('div', { class: 'modal-head-spacer' }),
      ),
      el(
        'div',
        { class: 'modal-body' },
        el('p', {
          class: 'muted',
          text: 'Проверьте изменения. Пока ничего не сохранено.',
        }),
        hasChanges && lines.length
          ? el(
              'div',
              { class: 'preview-changes' },
              ...lines.map((line) =>
                el('div', { class: 'preview-change', text: line }),
              ),
            )
          : el('p', { class: 'muted', text: 'Изменений нет.' }),
        editAssist?.error
          ? el('p', { class: 'form-error', text: editAssist.error })
          : null,
      ),
      el(
        'footer',
        { class: 'modal-footer' },
        el(
          'div',
          { class: 'modal-footer-actions' },
          hasChanges ? applyButton : null,
          el(
            'div',
            { class: 'modal-footer--split' },
            hasChanges ? clarifyButton : backButton,
            cancelButton,
          ),
        ),
      ),
    ];
  }

  function editClarifyNodes() {
    const question =
      editAssist?.draft?.clarification_question || 'Что именно изменить?';

    const input = el('textarea', {
      class: 'textarea',
      rows: '3',
      placeholder: 'Напишите уточнение одним сообщением',
    });
    input.value = editAssist?.clarifyText || '';
    input.addEventListener('input', () => {
      if (editAssist) {
        editAssist.clarifyText = input.value;
        editAssist.error = '';
      }
    });

    const submit = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Уточнить',
      onClick: () => submitEditClarification(submit),
    });

    return [
      el(
        'header',
        { class: 'modal-head' },
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Назад',
          html: icons.back(21),
          onClick: showEditFields,
        }),
        el('h1', { class: 'modal-title', text: 'Уточнение правки' }),
        el('div', { class: 'modal-head-spacer' }),
      ),
      el(
        'div',
        { class: 'modal-body' },
        el('p', { class: 'modal-text', text: question }),
        el('p', {
          class: 'muted',
          text: 'Напишите уточнение одним сообщением.',
        }),
        input,
        editAssist?.error
          ? el('p', { class: 'form-error', text: editAssist.error })
          : null,
      ),
      el(
        'footer',
        { class: 'modal-footer' },
        el(
          'div',
          { class: 'modal-footer-actions' },
          submit,
          el(
            'div',
            { class: 'modal-footer--split' },
            el('button', {
              class: 'btn btn-secondary',
              type: 'button',
              text: 'Изменить вручную',
              onClick: showEditFields,
            }),
            el('button', {
              class: 'btn btn-secondary',
              type: 'button',
              text: 'Отмена',
              onClick: cancelEdit,
            }),
          ),
        ),
      ),
    ];
  }

  function editNodes() {
    if (editAssist?.view === 'preview') {
      return editPreviewNodes();
    }
    if (editAssist?.view === 'clarify') {
      return editClarifyNodes();
    }

    const attachments = Array.isArray(current.attachments) ? current.attachments : [];

    const assistInput = el('textarea', {
      class: 'textarea',
      rows: '3',
      placeholder: 'Например: «перенеси срок на пятницу»',
    });
    assistInput.value = editAssist?.rawText || '';
    assistInput.addEventListener('input', () => {
      if (!editAssist) {
        return;
      }
      editAssist.rawText = assistInput.value;
      editAssist.error = '';
    });

    const assistButton = el('button', {
      class: 'btn btn-secondary btn-block',
      type: 'button',
      text: 'Распознать изменения',
      onClick: () => requestEditDraft(assistButton),
    });

    const assistError = editAssist?.error
      ? el('p', { class: 'form-error', text: editAssist.error })
      : null;

    const assistBlock = el(
      'div',
      { class: 'edit-assist' },
      el(
        'div',
        { class: 'edit-assist-title' },
        icon(icons.spark(18)),
        el('span', { text: 'Описать изменение' }),
      ),
      el('p', {
        class: 'edit-assist-hint',
        text: 'Напишите, что поменять. ИИ покажет «было → станет», а вы подтвердите.',
      }),
      assistInput,
      assistButton,
      assistError,
    );

    const subjectInput = el('input', {
      class: 'input',
      type: 'text',
      placeholder: 'Предмет',
      autocomplete: 'off',
      value: edit.subject,
    });
    subjectInput.addEventListener('input', () => {
      edit.subject = subjectInput.value;
    });

    const descriptionInput = el('textarea', {
      class: 'textarea',
      rows: '4',
      placeholder: 'Описание задания',
    });
    descriptionInput.value = edit.description;
    descriptionInput.addEventListener('input', () => {
      edit.description = descriptionInput.value;
    });

    const dateInput = el('input', {
      class: 'input',
      type: 'date',
      value: edit.deadlineMode === DEADLINE_DATE ? edit.deadline : '',
    });
    dateInput.addEventListener('input', () => {
      edit.deadline = dateInput.value;
      if (dateInput.value) {
        edit.deadlineMode = DEADLINE_DATE;
        rebuildDeadline();
      }
    });

    const deadlineSlot = el('div', { class: 'deadline-block' });

    function rebuildDeadline() {
      const options = [
        { id: DEADLINE_SCHEDULE, label: 'По расписанию' },
        { id: DEADLINE_DATE, label: 'Дата' },
        { id: DEADLINE_NONE, label: 'Без срока' },
      ];
      deadlineSlot.replaceChildren(
        el(
          'div',
          { class: 'pill-switch', role: 'tablist', 'aria-label': 'Срок задания' },
          ...options.map((option) =>
            el('button', {
              class: `pill${edit.deadlineMode === option.id ? ' is-active' : ''}`,
              type: 'button',
              role: 'tab',
              'aria-selected': edit.deadlineMode === option.id ? 'true' : 'false',
              text: option.label,
              onClick: () => {
                edit.deadlineMode = option.id;
                ctx.haptic('selection');
                rebuildDeadline();
              },
            }),
          ),
        ),
        edit.deadlineMode === DEADLINE_DATE ? dateInput : null,
      );
    }
    rebuildDeadline();

    const fileInput = el('input', {
      type: 'file',
      multiple: true,
      accept: 'image/*,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt,.zip',
      class: 'visually-hidden',
    });
    fileInput.addEventListener('change', async () => {
      const files = Array.from(fileInput.files || []);
      fileInput.value = '';
      await addFiles(files);
    });

    const attachmentRows = attachments.map((attachment, index) =>
      el(
        'div',
        { class: 'file-pill' },
        el('span', { class: 'file-pill-icon', html: icons.file(18) }),
        el(
          'div',
          { class: 'file-pill-body' },
          el('span', { class: 'file-pill-name', text: attachmentName(attachment, index) }),
          el('span', {
            class: 'file-pill-size',
            text: formatBytes(attachment.file_size) || 'файл',
          }),
        ),
        el('button', {
          class: 'icon-btn icon-btn--small',
          type: 'button',
          'aria-label': 'Удалить файл',
          html: icons.close(17),
          onClick: () => removeAttachment(attachment),
        }),
      ),
    );

    const addFileButton = el(
      'button',
      {
        class: 'attach-row',
        type: 'button',
        disabled: attachments.length >= MAX_FILES,
        onClick: () => fileInput.click(),
      },
      el('span', { class: 'attach-row-icon', html: icons.paperclip(19) }),
      el('span', {
        class: 'attach-row-text',
        text: `Вложения (${attachments.length}/${MAX_FILES})`,
      }),
      el('span', {
        class: 'attach-row-hint',
        text: attachments.length >= MAX_FILES ? 'Лимит' : 'Добавить файл',
      }),
    );

    const saveButton = el('button', {
      class: 'btn btn-primary btn-block',
      type: 'button',
      text: 'Сохранить',
      onClick: () => saveEdit(saveButton),
    });

    return [
      el(
        'header',
        { class: 'modal-head' },
        el('button', {
          class: 'icon-btn',
          type: 'button',
          'aria-label': 'Отмена',
          html: icons.back(21),
          onClick: cancelEdit,
        }),
        el('h1', { class: 'modal-title', text: 'Редактирование' }),
        el('div', { class: 'modal-head-spacer' }),
      ),
      el(
        'div',
        { class: 'modal-body' },
        assistBlock,
        el(
          'label',
          { class: 'field' },
          el('span', { class: 'field-label', text: 'Предмет' }),
          subjectInput,
        ),
        el(
          'label',
          { class: 'field' },
          el('span', { class: 'field-label', text: 'Описание' }),
          descriptionInput,
        ),
        el(
          'div',
          { class: 'field' },
          el('span', { class: 'field-label', text: 'Срок' }),
          deadlineSlot,
        ),
        el(
          'div',
          { class: 'field' },
          el('span', { class: 'field-label', text: 'Вложения' }),
          el(
            'div',
            { class: 'files-block' },
            fileInput,
            addFileButton,
            attachmentRows.length
              ? el('div', { class: 'file-list' }, ...attachmentRows)
              : el('p', { class: 'muted', text: 'Вложений нет.' }),
          ),
        ),
      ),
      el('footer', { class: 'modal-footer' }, saveButton),
    ];
  }

  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      close();
    }
  });

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
  rerender();
}
