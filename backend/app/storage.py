"""Серверное хранилище вложений: сохранение, чтение и удаление файлов.

Файлы лежат на локальном диске под `ATTACHMENTS_DIR`, путь в БД —
относительный POSIX (`<group_id>/<uuid><ext>`). Здесь же белый список
форматов: принимаем только то, что безопасно отдать обратно браузеру или
боту. HTML/SVG/JS и исполняемые файлы запрещены, потому что они открываются
в контексте домена (stored XSS) или запускаются на клиенте.

Модуль не знает ни про БД, ни про HTTP: только байты и пути. Так его можно
тестировать на tmp_path и переиспользовать в любом роутере.
"""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path

# Белый список расширений → канонический MIME. Один источник правды: и
# проверка, и нормализация mime_type при сохранении идут отсюда.
MIME_TYPES_BY_EXTENSION: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ),
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".zip": "application/zip",
}

ALLOWED_MIME_TYPES: frozenset[str] = frozenset(MIME_TYPES_BY_EXTENSION.values())

# Явный список опасных расширений нужен только для понятного текста ошибки:
# их и так нет в белом списке выше.
FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset(
    {".html", ".htm", ".svg", ".js", ".exe", ".sh"}
)

# Клиенты часто присылают обобщённый тип вместо реального (особенно для
# docx). Это не повод отклонять файл: расширение проверим отдельно.
GENERIC_MIME_TYPES: frozenset[str] = frozenset(
    {"application/octet-stream", "binary/octet-stream"}
)

INLINE_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp"}
)


class UnsupportedFileTypeError(ValueError):
    """Формат файла не входит в белый список."""


class FileTooLargeError(ValueError):
    """Файл больше допустимого размера."""


class InvalidFileContentError(ValueError):
    """Содержимое файла не совпадает с заявленным MIME-типом."""


MAGIC_BYTES_ERROR = "Содержимое файла не соответствует заявленному типу"

_OOXML_MIME_TYPES: frozenset[str] = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/zip",
    }
)
_TEXT_MIME_TYPES: frozenset[str] = frozenset({"text/plain", "text/csv"})


def _looks_like_text(data: bytes) -> bool:
    """Текст без NUL-байтов, декодируемый как UTF-8 или cp1251."""
    head = data[:4096]
    if bytes([0]) in head:
        return False
    for encoding in ("utf-8", "cp1251"):
        try:
            head.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


def validate_file_magic_bytes(data: bytes, mime_type: str) -> None:
    """Проверить, что байты соответствуют заявленному MIME-типу.

    Защищает от подмены: HTML с `image/png` или скрипт с `application/pdf`
    не должны попасть в хранилище и отдаваться браузеру. Неизвестный MIME
    сюда не доходит — его отсекает белый список выше.
    """
    normalized = _normalize_mime_type(mime_type) or ""
    if normalized == "image/jpeg":
        valid = data.startswith(bytes([0xFF, 0xD8, 0xFF]))
    elif normalized == "image/png":
        valid = data.startswith(
            bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A])
        )
    elif normalized == "image/webp":
        valid = (
            len(data) >= 12
            and data[:4] == b"RIFF"
            and data[8:12] == b"WEBP"
        )
    elif normalized == "application/pdf":
        valid = data.startswith(b"%PDF-")
    elif normalized in _OOXML_MIME_TYPES:
        valid = data.startswith(b"PK" + bytes([3, 4])) or data.startswith(
            b"PK" + bytes([5, 6])
        )
    elif normalized in _TEXT_MIME_TYPES:
        valid = _looks_like_text(data)
    else:
        # Белый список не должен пропускать типы без проверки; если это
        # случилось, лучше отказать, чем сохранить непроверенные байты.
        valid = False
    if not valid:
        raise InvalidFileContentError(MAGIC_BYTES_ERROR)


def _normalize_mime_type(mime_type: str | None) -> str | None:
    """MIME без параметров (`text/csv; charset=utf-8` → `text/csv`)."""
    if mime_type is None:
        return None
    normalized = mime_type.split(";", 1)[0].strip().lower()
    return normalized or None


def _extension_from_filename(filename: str | None) -> str:
    """Расширение в нижнем регистре ('.pdf') или пустая строка."""
    name = (filename or "").strip()
    suffix = Path(name).suffix
    return suffix.lower()


def _extension_for_mime_type(mime_type: str) -> str | None:
    """Обратное соответствие mime → расширение (первое подходящее)."""
    for extension, candidate in MIME_TYPES_BY_EXTENSION.items():
        if candidate == mime_type:
            return extension
    return None


def _resolve_extension_and_mime(
    filename: str | None, mime_type: str | None
) -> tuple[str, str]:
    """Проверить формат по белому списку и вернуть (расширение, mime).

    Достаточно одного из двух источников: расширения файла или MIME. Если
    указаны оба, они должны быть допустимыми по отдельности — расхождение
    (например, `x.pdf` с `text/html`) тоже отклоняется: клиент не должен
    обходить белый список подменой одного поля.
    """
    extension = _extension_from_filename(filename)
    normalized_mime = _normalize_mime_type(mime_type)

    if extension in FORBIDDEN_EXTENSIONS:
        raise UnsupportedFileTypeError(f"File extension {extension!r} is forbidden")

    extension_allowed = extension in MIME_TYPES_BY_EXTENSION
    mime_allowed = normalized_mime in ALLOWED_MIME_TYPES
    mime_is_generic = normalized_mime in GENERIC_MIME_TYPES

    if not extension_allowed and not mime_allowed:
        raise UnsupportedFileTypeError(
            f"Unsupported file type: extension={extension!r}, mime={normalized_mime!r}"
        )
    if (
        normalized_mime is not None
        and not mime_is_generic
        and not mime_allowed
    ):
        raise UnsupportedFileTypeError(
            f"Unsupported mime type: {normalized_mime!r}"
        )

    if extension_allowed:
        return extension, MIME_TYPES_BY_EXTENSION[extension]

    # MIME без безопасного расширения: подбираем расширение по MIME, чтобы
    # на диске не появилось безымянное расширение из имени клиента.
    resolved_extension = _extension_for_mime_type(normalized_mime)
    if resolved_extension is None:  # pragma: no cover — mime_allowed гарантирует
        raise UnsupportedFileTypeError(
            f"Unsupported mime type: {normalized_mime!r}"
        )
    return resolved_extension, normalized_mime


def save_attachment_bytes(
    base_dir: Path | str,
    group_id: int,
    data: bytes,
    *,
    filename: str | None = None,
    mime_type: str | None = None,
    max_bytes: int = 10 * 1024 * 1024,
) -> tuple[str, str, int]:
    """Сохранить байты файла и вернуть (relative_path, mime_type, size).

    relative_path — POSIX-путь относительно base_dir, его и кладём в
    `Attachment.storage_path`. Имя файла генерируется (uuid4), поэтому
    клиентское имя не влияет на путь и path traversal невозможен по
    построению.

    ValueError — пустые данные; FileTooLargeError — размер;
    UnsupportedFileTypeError — формат.
    """
    if not data:
        raise ValueError("Attachment data must not be empty")
    if len(data) > max_bytes:
        raise FileTooLargeError(
            f"Attachment is too large: {len(data)} > {max_bytes} bytes"
        )

    extension, normalized_mime = _resolve_extension_and_mime(filename, mime_type)
    validate_file_magic_bytes(data, normalized_mime)

    group_dir = Path(base_dir) / str(group_id)
    group_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    target = group_dir / stored_name
    target.write_bytes(data)

    # relative_to(base_dir) даёт путь без ведущего слеша; as_posix хранит
    # одинаковый вид на Windows и Linux.
    relative_path = target.relative_to(Path(base_dir)).as_posix()
    return relative_path, normalized_mime, len(data)


def resolve_attachment_path(base_dir: Path | str, relative_path: str) -> Path:
    """Абсолютный путь к файлу с защитой от path traversal.

    `resolve()` раскрывает `..` и симлинки; итоговый путь обязан оставаться
    строго внутри base_dir. Иначе ValueError. Отсутствующий файл —
    FileNotFoundError (это отдельный случай: путь валиден, файла нет).
    """
    base = Path(base_dir).resolve()
    candidate = (base / relative_path).resolve()
    if not candidate.is_relative_to(base):
        raise ValueError("Attachment path escapes the storage directory")
    if not candidate.is_file():
        raise FileNotFoundError(str(candidate))
    return candidate


def delete_attachment_file(
    base_dir: Path | str, relative_path: str | None
) -> None:
    """Тихо удалить файл вложения, если он есть.

    Ошибки пути (traversal, битый относительный путь) и отсутствие файла
    игнорируются: это уборка после сбоя, она не должна маскировать исходную
    ошибку.
    """
    if not relative_path:
        return
    try:
        path = resolve_attachment_path(base_dir, relative_path)
    except (ValueError, FileNotFoundError, OSError):
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover — права/занятость файла в Windows
        return


def is_inline_mime(mime_type: str | None) -> bool:
    """True только для изображений, которые безопасно открывать inline."""
    return _normalize_mime_type(mime_type) in INLINE_IMAGE_MIME_TYPES


def guess_extension_for_mime_type(mime_type: str | None) -> str:
    """Расширение для mime — для безопасного имени файла в Content-Disposition.

    Использует белый список, иначе — `mimetypes`; на неизвестном типе даёт
    пустую строку, а не выдуманное расширение.
    """
    normalized = _normalize_mime_type(mime_type)
    if normalized is None:
        return ""
    by_allowlist = _extension_for_mime_type(normalized)
    if by_allowlist is not None:
        return by_allowlist
    guessed = mimetypes.guess_extension(normalized)
    return guessed or ""
