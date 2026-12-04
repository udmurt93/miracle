/** Мелкие UI-хелперы: DOM, даты, размеры файлов.
 *
 * Весь пользовательский текст выводится через textContent — HTML из ответов
 * API/LLM никогда не интерпретируется, поэтому XSS через описание задания
 * невозможен.
 */

import * as icons from './icons.js';

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) {
      continue;
    }
    if (key === 'class') {
      node.className = value;
    } else if (key === 'text') {
      node.textContent = value;
    } else if (key === 'html') {
      node.innerHTML = value;
    } else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) {
      node.setAttribute(key, '');
    } else {
      node.setAttribute(key, String(value));
    }
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

export function icon(html, className = 'icon') {
  return el('span', { class: className, html });
}

/**
 * Монохромный бейдж «Личное» для личного задания (Шаг 23.2).
 *
 * Контурный замок + текст, без цвета: дизайн-система Mini App монохромная.
 * Возвращает null для групповых заданий, чтобы вызывающий код мог вставить
 * результат в список детей без условий.
 */
export function personalBadge(item, { compact = false } = {}) {
  if (!item || item.is_personal !== true) {
    return null;
  }
  return el(
    'span',
    {
      class: `personal-badge${compact ? ' personal-badge--compact' : ''}`,
      title: 'Личное задание: видно только вам',
    },
    el('span', { class: 'personal-badge-icon', html: icons.lock(compact ? 12 : 13) }),
    compact ? null : el('span', { text: 'Личное' }),
  );
}

export function isoToday() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

function isoTomorrow() {
  const now = new Date();
  now.setDate(now.getDate() + 1);
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

/** Срок задания: {"text", "tone"} где tone = overdue | soon | normal | none. */
export function deadlineInfo(deadline) {
  if (!deadline) {
    return { text: 'без срока', tone: 'none' };
  }
  const today = isoToday();
  if (deadline < today) {
    return { text: `просрочено · ${formatDate(deadline)}`, tone: 'overdue' };
  }
  if (deadline === today) {
    return { text: 'сегодня', tone: 'soon' };
  }
  if (deadline === isoTomorrow()) {
    return { text: 'завтра', tone: 'soon' };
  }
  return { text: formatDate(deadline), tone: 'normal' };
}

export function formatDate(isoDate) {
  if (!isoDate) {
    return 'без срока';
  }
  const [year, month, day] = String(isoDate).split('-');
  if (!year || !month || !day) {
    return String(isoDate);
  }
  return `${day}.${month}.${year}`;
}

export function isOverdue(deadline) {
  return Boolean(deadline) && deadline < isoToday();
}

export function formatBytes(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) {
    return '';
  }
  if (value < 1024) {
    return `${value} Б`;
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(0)} КБ`;
  }
  return `${(value / (1024 * 1024)).toFixed(1)} МБ`;
}

const MIME_EXTENSIONS = {
  'application/pdf': '.pdf',
  'application/zip': '.zip',
  'image/jpeg': '.jpg',
  'image/png': '.png',
  'image/webp': '.webp',
  'text/plain': '.txt',
  'text/csv': '.csv',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
};

export function extensionForMime(mimeType) {
  return MIME_EXTENSIONS[mimeType] || '';
}

/** Имя файла вложения: API не хранит клиентское имя, поэтому собираем из id. */
export function attachmentName(attachment, index = 0) {
  const ext = extensionForMime(attachment.mime_type);
  return `Вложение ${index + 1}${ext}`;
}

export function initials(value, fallback = 'ГБ') {
  const text = String(value || '').trim();
  if (!text) {
    return fallback;
  }
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length >= 2) {
    return (words[0][0] + words[1][0]).toUpperCase();
  }
  return text.slice(0, 2).toUpperCase();
}

/** Файл → base64 без data-префикса (формат AttachmentCreate.file_base64). */
export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error || new Error('read failed'));
    reader.onload = () => {
      const result = String(reader.result || '');
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

export function skeletonList(count = 3) {
  return el(
    'div',
    { class: 'skeletons' },
    ...Array.from({ length: count }, () => el('div', { class: 'skeleton-card' })),
  );
}
