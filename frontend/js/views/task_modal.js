/**
 * Карточка задания: полный текст, вложения, отметка выполнения.
 *
 * Описание и имена файлов рендерятся только через textContent. Вложения
 * скачиваются с Bearer-заголовком через api.fetchAttachmentBlob.
 */

import * as icons from '../icons.js';
import { attachmentName, deadlineInfo, el, formatBytes } from '../ui.js';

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
        ctx.toast('Файл доступен только в Telegram');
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

export function openTask(item, ctx) {
  const myId = ctx.state.myId;
  let completed = Array.isArray(item.completed_by) && item.completed_by.includes(myId);
  const deadline = deadlineInfo(item.deadline);
  const urls = [];

  const toggleButton = el('button', {
    class: 'btn btn-primary btn-block task-toggle-btn',
    type: 'button',
    text: completed ? 'Вернуть в невыполненные' : '✓ Отметить как выполненное',
    onClick: async () => {
      toggleButton.disabled = true;
      try {
        const result = await ctx.api.toggleHomework(item.id);
        completed = result.completed;
        const set = new Set(item.completed_by || []);
        if (completed) {
          set.add(myId);
        } else {
          set.delete(myId);
        }
        item.completed_by = [...set];
        toggleButton.textContent = completed
          ? 'Вернуть в невыполненные'
          : '✓ Отметить как выполненное';
        ctx.haptic(completed ? 'success' : 'selection');
        ctx.refreshCurrent();
      } catch (error) {
        ctx.haptic('error');
        ctx.toast(error.detail || 'Не удалось изменить статус');
      } finally {
        toggleButton.disabled = false;
      }
    },
  });

  const attachments = Array.isArray(item.attachments) ? item.attachments : [];
  const cleanup = () => {
    for (const url of urls) {
      URL.revokeObjectURL(url);
    }
  };

  const close = () => {
    cleanup();
    closeWithAnimation(overlay);
  };

  const overlay = el(
    'div',
    { class: 'overlay', role: 'dialog', 'aria-modal': 'true' },
    el(
      'div',
      { class: 'modal-card' },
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
        el('h1', { class: 'modal-title', text: item.subject || 'Задание' }),
        el('div', { class: 'modal-head-spacer' }),
      ),
      el(
        'div',
        { class: 'modal-body' },
        el(
          'div',
          { class: `task-due task-due--${deadline.tone}` },
          el('span', { class: 'task-due-label', text: 'Срок' }),
          el('span', { text: deadline.text }),
          item.deadline_from_schedule
            ? el('span', { class: 'task-due-note', text: 'по расписанию' })
            : null,
        ),
        el('div', { class: 'task-full-text', text: item.description || 'Без описания' }),
        el('h2', { class: 'modal-section-title', text: 'Вложения' }),
        attachments.length
          ? el(
              'div',
              { class: 'attachment-list' },
              ...attachments.map((attachment, index) =>
                attachmentCard(attachment, index, ctx, urls),
              ),
            )
          : el('p', { class: 'muted', text: 'Файлов нет' }),
      ),
      el('footer', { class: 'modal-footer' }, toggleButton),
    ),
  );

  overlay.addEventListener('click', (event) => {
    if (event.target === overlay) {
      close();
    }
  });

  document.getElementById('overlay-root').append(overlay);
  requestAnimationFrame(() => overlay.classList.add('is-open'));
}
