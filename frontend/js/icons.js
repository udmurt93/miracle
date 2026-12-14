/**
 * Контурные inline SVG: stroke-width 1.75, currentColor, без внешних иконок.
 */

function svg(paths, size = 22, viewBox = '0 0 24 24') {
  return (
    `<svg class="svg-icon" width="${size}" height="${size}" viewBox="${viewBox}" ` +
    'fill="none" stroke="currentColor" stroke-width="1.75" ' +
    `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`
  );
}

export const home = (size = 22) => svg(
  '<path d="M3.5 10.5 12 3.5l8.5 7"/><path d="M5.5 9.5V20h13V9.5"/>',
  size,
);

export const calendar = (size = 22) => svg(
  '<rect x="3.5" y="5" width="17" height="15.5" rx="3"/>' +
  '<path d="M8 3v4M16 3v4M3.5 9.5h17"/>',
  size,
);

export const search = (size = 22) => svg(
  '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  size,
);

export const users = (size = 22) => svg(
  '<circle cx="9" cy="8" r="3.25"/>' +
  '<path d="M3.5 20c.5-3.6 2.6-5.5 5.5-5.5s5 1.9 5.5 5.5"/>' +
  '<path d="M16 5.2a3 3 0 0 1 0 5.6M17.5 14.8c1.8.6 2.8 2.4 3 5.2"/>',
  size,
);

export const settings = (size = 22) => svg(
  '<circle cx="12" cy="12" r="3"/>' +
  '<path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.56V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.11-1.56 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.56-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.6 8.9a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 8.96 4.6a1.7 1.7 0 0 0 1-1.56V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.56 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V8.9a1.7 1.7 0 0 0 1.56 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1.1Z"/>',
  size,
);

export const sun = (size = 22) => svg(
  '<circle cx="12" cy="12" r="4"/>' +
  '<path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  size,
);

export const plus = (size = 22) => svg('<path d="M12 5v14M5 12h14"/>', size);

export const check = (size = 22) => svg('<path d="m4.5 12.5 5 5 10-11"/>', size);

export const clock = (size = 22) => svg(
  '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3.2 2"/>',
  size,
);

export const archive = (size = 22) => svg(
  '<rect x="3.5" y="4" width="17" height="5" rx="1.5"/>' +
  '<path d="M5 9v9.5A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5V9M10 13h4"/>',
  size,
);

export const book = (size = 22) => svg(
  '<path d="M12 6.5C10.4 5 8.3 4.5 4.5 4.5v13c3.8 0 5.9.5 7.5 2 1.6-1.5 3.7-2 7.5-2v-13c-3.8 0-5.9.5-7.5 2Z"/>' +
  '<path d="M12 6.5v13"/>',
  size,
);

export const paperclip = (size = 18) => svg(
  '<path d="m20 11.5-8.6 8.6a5 5 0 0 1-7.1-7.1l9-9a3.4 3.4 0 0 1 4.8 4.8l-9 9a1.7 1.7 0 0 1-2.4-2.4l8.2-8.2"/>',
  size,
);

export const file = (size = 22) => svg(
  '<path d="M13.5 3.5H7A2 2 0 0 0 5 5.5v13A2 2 0 0 0 7 20.5h10a2 2 0 0 0 2-2V9z"/>' +
  '<path d="M13.5 3.5V9H19M8.5 13.5h7M8.5 17h5"/>',
  size,
);

export const image = (size = 22) => svg(
  '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/>' +
  '<circle cx="9" cy="9.5" r="1.6"/><path d="m4.5 17 5-5 3.5 3.5 2.5-2.5 4 4"/>',
  size,
);

export const download = (size = 22) => svg(
  '<path d="M12 3.5v11M7.5 10 12 14.5 16.5 10M4.5 19.5h15"/>',
  size,
);

export const close = (size = 22) => svg('<path d="M6 6l12 12M18 6 6 18"/>', size);

export const back = (size = 22) => svg(
  '<path d="M14.5 5 7.5 12l7 7"/>',
  size,
);

export const chevron = (size = 20) => svg('<path d="m9 5 7 7-7 7"/>', size);

export const copy = (size = 20) => svg(
  '<rect x="9" y="9" width="11" height="11" rx="2"/>' +
  '<path d="M15 5.5H6A1.5 1.5 0 0 0 4.5 7v9"/>',
  size,
);

export const trash = (size = 20) => svg(
  '<path d="M4.5 7h15M9 7V4.5h6V7M6.5 7l.8 12.5h9.4L17.5 7M10 10.5v6M14 10.5v6"/>',
  size,
);

export const arrowRight = (size = 18) => svg('<path d="M4 12h15M13 6l6 6-6 6"/>', size);

export const spark = (size = 22) => svg(
  '<path d="m12 3 1.7 5.3L19 10l-5.3 1.7L12 17l-1.7-5.3L5 10l5.3-1.7z"/>' +
  '<path d="M18.5 15.5l.7 2.3 2.3.7-2.3.7-.7 2.3-.7-2.3-2.3-.7 2.3-.7z"/>',
  size,
);

export const info = (size = 18) => svg(
  '<circle cx="12" cy="12" r="8.5"/><path d="M12 11.2v5.3M12 7.9h.01"/>',
  size,
);

/** Контурный колокольчик: экран настроек уведомлений (Шаг 24.2). */
export const bell = (size = 20) => svg(
  '<path d="M6.5 9.5a5.5 5.5 0 0 1 11 0c0 4 1.5 5.5 2.5 6.5H4c1-1 2.5-2.5 2.5-6.5Z"/>' +
  '<path d="M10 19.2a2.2 2.2 0 0 0 4 0"/>',
  size,
);

/** Контурный замок: пометка личного задания (Шаг 23.2). */
export const lock = (size = 14) => svg(
  '<rect x="5.5" y="10.5" width="13" height="9" rx="2.2"/>' +
  '<path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>',
  size,
);

/** Контурный карандаш: кнопка «Изменить». */
export const pencil = (size = 20) => svg(
  '<path d="M4.5 19.5h4l10-10a2.4 2.4 0 0 0-3.4-3.4l-10 10z"/>' +
  '<path d="M14.5 6.5l3.4 3.4"/>',
  size,
);

/** Контурный силуэт пользователя: личная область. */
export const user = (size = 18) => svg(
  '<circle cx="12" cy="8.5" r="3.4"/>' +
  '<path d="M5.5 20c.6-3.8 3-5.8 6.5-5.8s5.9 2 6.5 5.8"/>',
  size,
);

export const crown = (size = 14) => svg(
  '<path d="M4 17.5h16l-1.4-8.6-4.1 3.5L12 5.8 8.5 12.4 4.4 8.9z"/>',
  size,
);

export const qr = (size = 20) => svg(
  '<rect x="4" y="4" width="6" height="6" rx="1.2"/>' +
  '<rect x="14" y="4" width="6" height="6" rx="1.2"/>' +
  '<rect x="4" y="14" width="6" height="6" rx="1.2"/>' +
  '<path d="M14 14h3v3h-3zM19.5 14h.5M14 19.5h.5M17.5 19.5h3"/>',
  size,
);

export const link = (size = 20) => svg(
  '<path d="M10.2 14.1a3.6 3.6 0 0 0 5.1 0l2.1-2.1a3.6 3.6 0 0 0-5.1-5.1l-1.1 1.1"/>' +
  '<path d="M13.8 9.9a3.6 3.6 0 0 0-5.1 0l-2.1 2.1a3.6 3.6 0 0 0 5.1 5.1l1.1-1.1"/>',
  size,
);

export const upload = (size = 20) => svg(
  '<path d="M12 15.5V4M7.5 8 12 3.5 16.5 8M4.5 19.5h15"/>',
  size,
);

/* --- Иллюстрации (линейный монохром по мотивам референса) --- */

export function logoMark(size = 64) {
  return (
    `<svg class="illustration logo-mark" width="${size}" height="${size}" ` +
    'viewBox="0 0 64 64" fill="none" stroke="currentColor" ' +
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" ' +
    'aria-hidden="true">' +
    '<rect x="7" y="7" width="50" height="50" rx="14"/>' +
    '<path d="m21 32.5 8.5 8.5L45 24"/>' +
    '</svg>'
  );
}

export function onboardingCalendar(size = 176) {
  return (
    `<svg class="illustration onboarding-calendar" width="${size}" height="${size}" ` +
    'viewBox="0 0 176 176" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ' +
    'aria-hidden="true">' +
    '<rect x="25" y="35" width="104" height="104" rx="16"/>' +
    '<path d="M25 61h104M51 25v20M103 25v20"/>' +
    '<path d="m46 80 7 7 13-14M46 103l7 7 13-14M46 126l7 7 13-14"/>' +
    '<circle cx="126" cy="122" r="31" fill="var(--bg)"/>' +
    '<circle cx="126" cy="122" r="25"/>' +
    '<path d="M126 109v13l9 6"/>' +
    '</svg>'
  );
}

/* Подготовленная иллюстрация «спящий кот на книгах» из
 * docs/design/illustrations. Две версии — для светлой и тёмной темы;
 * показывается нужная через CSS, без инверсии фильтром. */
const SLEEPING_CAT_PATHS = `
  <g transform="translate(8 0)">
    <g stroke-width="2.2">
      <rect x="17" y="100" width="88" height="18" rx="5.5" />
      <line x1="27" y1="100" x2="27" y2="118" />
    </g>
    <g stroke-width="1.8">
      <line x1="79" y1="106.5" x2="96" y2="106.5" />
      <line x1="79" y1="111.5" x2="96" y2="111.5" />
    </g>

    <g stroke-width="2.2">
      <rect x="22" y="82" width="80" height="18" rx="5.5" />
      <line x1="32" y1="82" x2="32" y2="100" />
    </g>
    <g stroke-width="1.8">
      <line x1="76" y1="88.5" x2="93" y2="88.5" />
      <line x1="76" y1="93.5" x2="93" y2="93.5" />
    </g>

    <g stroke-width="2.2">
      <path d="M 67.1 56.5 C 78.5 55 89.5 59.5 94.8 68.5 C 97.2 72.8 97.6 77.5 96.5 82" />
      <path d="M 97.1 78.5 C 105 78.5 111 74.5 111 68.5 C 111 63.8 108 61.8 104.8 62.5 C 101.8 63.2 101.2 66.8 103.5 68.8 C 105.2 70.3 107.5 69.5 107.5 67.5" />
      <path d="M 43.3 77.8 C 38 76.6 35 71.8 35 65.5 C 35 57.5 42 52.5 52 52.5 C 62 52.5 69 57.5 69 65.5 C 69 71.8 66 76.6 60.7 77.8" />
      <path d="M 50.2 78.2 Q 52 78.6 53.8 78.2" />
      <path d="M 37.4 58.3 C 36.2 52.5 36.2 46.5 37.2 43.4 C 37.6 42.4 38.6 42.4 39.4 43.1 C 42.4 45.7 45.2 49.2 47.2 52.9" />
      <path d="M 56.8 52.9 C 58.8 49.2 61.6 45.7 64.6 43.1 C 65.4 42.4 66.4 42.4 66.8 43.4 C 67.8 46.5 67.8 52.5 66.6 58.3" />
      <path d="M 42 82 C 42 78.2 43.9 76.5 46.5 76.5 C 49.1 76.5 51 78.2 51 82" />
      <path d="M 53 82 C 53 78.2 54.9 76.5 57.5 76.5 C 60.1 76.5 62 78.2 62 82" />
    </g>

    <g stroke-width="1.8">
      <path d="M 42.5 63.8 Q 45.5 66.6 48.5 63.8" />
      <path d="M 55.5 63.8 Q 58.5 66.6 61.5 63.8" />
      <path d="M 51 67.6 L 52 68.5 L 53 67.6" />
      <line x1="52" y1="68.5" x2="52" y2="70.3" />
      <path d="M 49.2 70.6 C 49.8 71.8 51.4 71.8 52 70.3 C 52.6 71.8 54.2 71.8 54.8 70.6" />
      <line x1="46.5" y1="79.5" x2="46.5" y2="82" />
      <line x1="57.5" y1="79.5" x2="57.5" y2="82" />
    </g>

    <g stroke-width="1.7">
      <line x1="37.5" y1="66.8" x2="30.5" y2="65.8" />
      <line x1="37.5" y1="70.0" x2="31.0" y2="71.2" />
      <line x1="66.5" y1="66.8" x2="73.5" y2="65.8" />
      <line x1="66.5" y1="70.0" x2="73.0" y2="71.2" />
    </g>
  </g>

  <path d="M 101 38 H 111 L 101 49 H 111" stroke-width="2" />
  <path d="M 112 26 H 120 L 112 35 H 120" stroke-width="1.85" />
  <path d="M 121 16 H 127.5 L 121 23 H 127.5" stroke-width="1.7" />
`;

function sleepingCatSvg(size, variant) {
  const height = Math.round((size * 132) / 144);
  return (
    `<svg class="illustration empty-cat-svg empty-cat-svg--${variant}" ` +
    `width="${size}" height="${height}" viewBox="0 0 144 132" fill="none" ` +
    'stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" ' +
    'aria-hidden="true">' +
    SLEEPING_CAT_PATHS +
    '</svg>'
  );
}

export function emptyCat(size = 156) {
  return (
    '<span class="empty-cat" aria-hidden="true">' +
    sleepingCatSvg(size, 'light') +
    sleepingCatSvg(size, 'dark') +
    '</span>'
  );
}
