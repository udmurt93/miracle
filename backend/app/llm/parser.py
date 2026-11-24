from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from typing import Iterable
from xml.etree import ElementTree

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from backend.app.config import get_settings
from backend.app.llm.client import get_llm_client
from backend.app.llm.schemas import (
    DuplicateCheckResult,
    ParsedHomework,
    ParsedSchedule,
    ParsedScheduleSlot,
)

# Дефолтное имя модели. Оставлено константой для обратной совместимости
# импортов; фактическое значение берётся из настроек (GEMINI_MODEL), а сама
# константа — только последний резерв, если настройка пустая.
DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Временные ответы Gemini, которые имеет смысл повторять:
# 503 UNAVAILABLE и 429 RESOURCE_EXHAUSTED.
# В google-genai класс исключения выбирается по HTTP-статусу
# (4xx -> ClientError, 5xx -> ServerError), поэтому 429 приходит как
# ClientError, а не ServerError. Ориентируемся на код, а не только на тип.
RETRYABLE_STATUS_CODES = (503, 429)

MAX_TRANSIENT_ATTEMPTS = 3

# Режимы расписания группы (как crud.SCHEDULE_MODE_*). Здесь они нужны, чтобы
# не тянуть в llm-слой зависимость от CRUD: правило одно, строки те же.
SCHEDULE_MODE_WEEKLY = "weekly"
SCHEDULE_MODE_BIWEEKLY = "biweekly"

WEEK_TYPE_EVERY = "every"
WEEK_TYPE_ODD = "odd"
WEEK_TYPE_EVEN = "even"
ALLOWED_WEEK_TYPES = (WEEK_TYPE_EVERY, WEEK_TYPE_ODD, WEEK_TYPE_EVEN)

# Что google-genai умеет принимать как изображение.
SUPPORTED_IMAGE_MIME_TYPES = ("image/jpeg", "image/png", "image/webp")

SUPPORTED_TABLE_EXTENSIONS = (".csv", ".xlsx")


def _is_transient_error(exc: BaseException) -> bool:
    """True для ошибок, которые имеет смысл повторить.

    Две группы:
    - временные ответы Gemini (503/429). 400/401/403 — постоянные (плохой
      запрос, неверный ключ): их повторять бессмысленно.
    - сетевые сбои транспорта (`httpx.TransportError`): RemoteProtocolError,
      ConnectError, ReadTimeout и прочие. Живой чек 13.2 поймал
      `RemoteProtocolError: Server disconnected without sending a response` — до
      14.1 такой обрыв не повторялся и уходил наружу необработанным 500.
    """
    if isinstance(exc, httpx.TransportError):
        return True
    return (
        isinstance(exc, genai_errors.APIError)
        and exc.code in RETRYABLE_STATUS_CODES
    )


_transient_retry = retry(
    # reraise=True — после последней попытки поднимаем исходную ошибку,
    # а не tenacity.RetryError, чтобы отличить её причину.
    reraise=True,
    stop=stop_after_attempt(MAX_TRANSIENT_ATTEMPTS),
    # Экспоненциальная задержка: 1s, 2s (и 4s, если попыток станет больше).
    wait=wait_exponential(multiplier=1, min=1, max=4),
    retry=retry_if_exception(_is_transient_error),
)


def _retry_transient(func):
    """Общий декоратор для всех вызовов Gemini из этого модуля.

    Одна retry-политика (3 попытки, экспоненциальная задержка, только 503/429
    и сетевые сбои транспорта) на парсер ДЗ, проверку дубликатов, разбор
    расписания из текста и из изображения.
    """
    return _transient_retry(func)

DEFAULT_CLARIFICATION_QUESTION = (
    "Не могу понять, к какому предмету относится это задание. "
    "Уточните, пожалуйста, предмет."
)


def _enforce_clarification_contract(parsed: ParsedHomework) -> ParsedHomework:
    """Гарантировать связку «нет предмета → нужно уточнение».

    Промпт просит модель так делать, но модель не обязана это соблюдать.
    Если subject=None, а needs_clarification=False — доисправляем ответ кодом.
    """
    if parsed.subject is not None or parsed.needs_clarification:
        return parsed

    question = parsed.clarification_question or DEFAULT_CLARIFICATION_QUESTION
    return parsed.model_copy(
        update={"needs_clarification": True, "clarification_question": question}
    )


class LLMParsingError(Exception):
    """Raised when the LLM response cannot be turned into ParsedHomework."""

    def __init__(self, raw_response: str, reason: str) -> None:
        self.raw_response = raw_response
        self.reason = reason
        super().__init__(f"{reason}. Raw response: {raw_response!r}")


class LLMUnavailableError(Exception):
    """Raised when Gemini stays unavailable after all transient retries.

    Отличается от LLMParsingError: здесь модель не смогла ответить из-за
    временной недоступности (503/429) или сетевого обрыва, а не вернула мусор.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _unavailable_from_exception(exc: BaseException) -> LLMUnavailableError:
    """Единый текст LLMUnavailableError для ответа Gemini и сетевого сбоя."""
    if isinstance(exc, genai_errors.APIError):
        return LLMUnavailableError(
            f"Gemini API error {exc.code} {exc.status}: {exc.message}"
        )
    return LLMUnavailableError(
        f"Gemini transport error {type(exc).__name__}: {exc}"
    )


def _build_clarifications_block(raw_text: str, clarifications: list[str]) -> str:
    """Блок промпта для повторного разбора: исходное сообщение + уточнения."""
    numbered = "; ".join(
        f"{index}. {text}" for index, text in enumerate(clarifications, start=1)
    )
    return (
        " Это повторный разбор: пользователь уже отправлял сообщение и теперь "
        f"уточнил его. Исходное сообщение: '{raw_text}'. "
        f"Уточнения пользователя: {numbered}. "
        "Учитывай исходное сообщение и уточнения ВМЕСТЕ: уточнение может быть "
        "неполным (например, только предмет или только дата) — недостающее "
        "бери из исходного сообщения, а сказанное в уточнении считай "
        "приоритетным. Если и после уточнений предмет непонятен — верни "
        "subject=null и needs_clarification=true."
    )


def _build_system_prompt(
    known_subjects: list[str],
    today: date,
    raw_text: str,
    clarifications: list[str] | None = None,
) -> str:
    subjects_text = ", ".join(known_subjects) if known_subjects else "(список пуст)"
    prompt = (
        "Ты помощник, который превращает сообщение старосты студенческой группы "
        "в структурированное домашнее задание. "
        f"Вот список предметов этой группы: {subjects_text}. "
        "Предмет возвращай в общепринятой ОБЩЕЙ форме и в каноническом "
        "написании (первая буква заглавная): так, как предмет назвал "
        "пользователь, но без сужения. "
        "НЕ сужай и НЕ достраивай предмет: разговорные и сокращённые названия "
        "раскрывай в общее название предмета — 'математика' и 'матан' — это "
        "'Математика', 'русский' — 'Русский язык', 'физра' — 'Физкультура'. "
        "Узкие вузовские специализации ('Математический анализ', 'Дискретная "
        "математика') допустимы ТОЛЬКО если пользователь назвал их сам. "
        "Список предметов группы — подсказка ТОЛЬКО про написание уже "
        "выбранного тобой предмета: бери название из списка, только если это "
        "тот же предмет ТОЙ ЖЕ общности. Он НЕ влияет на выбор предмета: если "
        "в списке есть лишь более узкое название, верни общее, а не узкое — "
        "наличие в списке 'Математический анализ' не превращает 'матан' "
        "в 'Математический анализ'. "
        "Список предметов группы НЕ закрытый: если предмет новый (его в списке "
        "нет) — это нормально, верни его в разумной короткой форме, а не "
        "отказывайся и не проси уточнение только из-за отсутствия в списке. "
        "Если из текста нельзя понять предмет — верни subject=null и "
        "needs_clarification=true с вопросом что уточнить. "
        f"Сегодняшняя дата: {today.isoformat()} — используй её, чтобы посчитать "
        "deadline, если в тексте есть относительная дата ('через неделю', "
        "'до пятницы'). Если дедлайн не указан или не вычислим — верни "
        "deadline=null, это НЕ повод для needs_clarification. "
        "Примеры: 'математика стр 5' → subject='Математика'; 'матан номер 5 и 6 "
        "до пятницы' → subject='Математика' (даже если в списке группы есть "
        "'Математический анализ'); 'русский упражнение 12' → "
        "subject='Русский язык'; 'физра' → subject='Физкультура'."
    )
    if clarifications:
        prompt += _build_clarifications_block(raw_text, clarifications)
    return prompt


def _resolve_model(model: str | None) -> str:
    """Решить, какая модель уходит в Gemini (Шаг 14.2в).

    Приоритет: явный аргумент → `Settings.gemini_model` (env `GEMINI_MODEL` или
    `.env`) → константа `DEFAULT_MODEL`. Настройка читается в момент вызова, а
    не при импорте, поэтому смена модели — правка `.env` без перезапуска кода
    на уровне исходников.
    """
    if model:
        return model
    return get_settings().gemini_model or DEFAULT_MODEL


@_retry_transient
def _generate_with_retry(
    client: genai.Client,
    *,
    contents,
    system_instruction: str,
    response_schema,
    model: str | None = None,
):
    """Вызвать Gemini с повтором на временных ошибках и сетевых обрывах.

    Декоратор повторяет 503/429 и httpx.TransportError. Постоянные ответы API
    (400/401/403) оборачиваются в LLMUnavailableError сразу, без повторов;
    после MAX_TRANSIENT_ATTEMPTS временные ошибки и сетевые сбои поднимаются
    исходным исключением (reraise=True) — их оборачивает `_call_llm_and_parse`.

    `contents` — строка или список частей (мультимодальный ввод), поэтому
    функция одна на текст, таблицы и изображения.
    `model` — явное переопределение; None → имя из настроек.
    """
    try:
        return client.models.generate_content(
            model=_resolve_model(model),
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=response_schema,
            ),
        )
    except genai_errors.APIError as exc:
        if _is_transient_error(exc):
            raise
        raise _unavailable_from_exception(exc) from exc


def _parse_structured_response(response, response_schema):
    """Разобрать structured output Gemini в pydantic-схему.

    Пустой ответ и невалидный JSON/форма — LLMParsingError с сырым текстом:
    это не недоступность сервиса, а мусор в ответе.
    """
    raw_response = response.text or ""
    if not raw_response:
        raise LLMParsingError(raw_response, "LLM returned an empty response")

    try:
        return response_schema.model_validate_json(raw_response)
    except ValidationError as exc:
        raise LLMParsingError(
            raw_response, f"LLM response failed validation: {exc}"
        ) from exc


def _call_llm_and_parse(
    client: genai.Client,
    *,
    contents,
    system_instruction: str,
    response_schema,
    model: str | None = None,
):
    """Один вызов Gemini + разбор ответа с общей обработкой ошибок.

    Сетевой обрыв и исчерпанные 503/429 превращаются в LLMUnavailableError
    здесь, а не в каждом из четырёх публичных парсеров.
    """
    try:
        response = _generate_with_retry(
            client,
            contents=contents,
            system_instruction=system_instruction,
            response_schema=response_schema,
            model=model,
        )
    except (genai_errors.APIError, httpx.TransportError) as exc:
        # Сюда попадают только ошибки, исчерпавшие все попытки: постоянные
        # уже превращены в LLMUnavailableError внутри _generate_with_retry.
        raise _unavailable_from_exception(exc) from exc

    return _parse_structured_response(response, response_schema)


def parse_homework_text(
    raw_text: str,
    known_subjects: list[str],
    today: date,
    clarifications: list[str] | None = None,
    client: genai.Client | None = None,
    model: str | None = None,
) -> ParsedHomework:
    """Разобрать сообщение в структурированное ДЗ.

    clarifications — уточнения пользователя к этому же сообщению (повторный
    разбор). Пустой список или None → обычный разбор без блока уточнений.
    model — явное имя модели; None → `Settings.gemini_model` (Шаг 14.2в).
    """
    if client is None:
        client = get_llm_client()

    parsed = _call_llm_and_parse(
        client,
        contents=raw_text,
        system_instruction=_build_system_prompt(
            known_subjects, today, raw_text, clarifications
        ),
        response_schema=ParsedHomework,
        model=model,
    )

    return _enforce_clarification_contract(parsed)


def _build_duplicate_prompt(raw_text: str, candidates: list[dict]) -> str:
    candidates_text = "; ".join(
        f"id={candidate['id']}, текст={candidate['raw_text']!r}"
        for candidate in candidates
    )
    return (
        "Ты проверяешь, не является ли новое сообщение дубликатом уже "
        "существующего домашнего задания по тому же предмету. "
        f"Вот существующие задания (id и как они были сформулированы): "
        f"{candidates_text}. Новое сообщение: '{raw_text}'. "
        "Если оно описывает РОВНО ТО ЖЕ САМОЕ задание (возможно, другими "
        "словами, от другого человека) — верни duplicate_of_id с id этого "
        "задания. Если это новое или заметно другое задание по этому же "
        "предмету — верни null. Будь консервативен: если не уверен — считай, "
        "что это НЕ дубликат."
    )


def check_duplicate(
    raw_text: str,
    candidates: list[dict],
    client: genai.Client | None = None,
    model: str | None = None,
) -> int | None:
    """Вернуть id существующего задания, если новое сообщение — его дубликат.

    candidates — список {"id": int, "raw_text": str, "description": str}.
    Пустой список кандидатов — сразу None, без вызова LLM.
    """
    if not candidates:
        return None

    if client is None:
        client = get_llm_client()

    result = _call_llm_and_parse(
        client,
        contents=raw_text,
        system_instruction=_build_duplicate_prompt(raw_text, candidates),
        response_schema=DuplicateCheckResult,
        model=model,
    )

    # Защита от галлюцинации: id, которого нет среди кандидатов, не принимаем.
    known_ids = {candidate["id"] for candidate in candidates}
    if result.duplicate_of_id not in known_ids:
        return None
    return result.duplicate_of_id


# --- Расписание: текст, таблицы, изображения -------------------------------

def _build_schedule_prompt(known_subjects: list[str], schedule_mode: str) -> str:
    """Системный промпт разбора расписания (текст, таблица или фото)."""
    subjects_text = ", ".join(known_subjects) if known_subjects else "(список пуст)"
    if schedule_mode == SCHEDULE_MODE_BIWEEKLY:
        mode_rule = (
            "Расписание этой группы ведётся по ДВУМ неделям (числитель и "
            "знаменатель). Если неделя пары во входе не указана, считай, что "
            "пара проходит каждую неделю (week_type='every')."
        )
    else:
        mode_rule = (
            "Расписание этой группы ведётся по ОДНОЙ неделе: у всех пар "
            "week_type='every', даже если во входе упомянуты чётность недели "
            "или числитель/знаменатель."
        )
    return (
        "Ты помощник, который извлекает расписание занятий из текста, таблицы "
        "или изображения и возвращает список пар. Для каждой пары нужны три "
        "поля. weekday — день недели числом: 0 = понедельник, 1 = вторник, "
        "2 = среда, 3 = четверг, 4 = пятница, 5 = суббота, 6 = воскресенье "
        "(название дня в ответ не переноси, только число). subject — название "
        "предмета в каноническом написании (первая буква заглавная). "
        "week_type — на какой неделе проходит пара: 'every' — каждую неделю; "
        "'odd' — только нечётная неделя (во входе может называться 'нечётная', "
        "'первая', 'верхняя', 'числитель'); 'even' — только чётная ('чётная', "
        "'вторая', 'нижняя', 'знаменатель'). "
        f"Вот список предметов этой группы: {subjects_text}. "
        "Список — подсказка ТОЛЬКО про написание уже существующего предмета "
        "ТОЙ ЖЕ общности: не сужай предмет до вузовской специализации "
        "('матан' — это 'Математика', а не 'Математический анализ') и не "
        "объединяй разные предметы. Если предмета в списке нет — это "
        "нормально, верни его в разумной короткой форме. "
        f"{mode_rule} "
        "Не выдумывай пары: бери только то, что есть во входе. Если во входе "
        "нет ни одного предмета или ни одного дня недели — верни пустой "
        "список slots=[]."
    )


SCHEDULE_IMAGE_INSTRUCTION = (
    "Распознай расписание занятий на этом изображении (фотография доски, "
    "скриншот таблицы или снимок расписания) и верни слоты расписания: день "
    "недели, предмет и тип недели. Если на изображении нет расписания или не "
    "видно ни одного предмета — верни пустой список slots=[]."
)


def _canonical_subject(name: str) -> str:
    """trim + заглавная первая буква — то же правило, что в crud (Шаг 9.1).

    Остальные буквы не трогаются, иначе «ОБЖ» превратилось бы в «Обж». Код
    продублирован, а не импортирован из `crud`: llm-слой не должен зависеть от
    слоя БД (он остаётся заменяемым вместе с провайдером).
    """
    trimmed = (name or "").strip()
    if not trimmed:
        return ""
    return trimmed[0].upper() + trimmed[1:]


def _normalize_parsed_schedule(
    parsed: ParsedSchedule, schedule_mode: str
) -> ParsedSchedule:
    """Привести ответ модели к виду, который можно писать в расписание.

    Гарантии кодом, а не только промптом:
    - слоты с пустым предметом и день вне 0..6 отбрасываются;
    - имя предмета канонизируется (trim + заглавная первая буква);
    - в режиме `weekly` week_type принудительно становится 'every': иначе
      бэкенд 13.2 всё равно ответит 400 на odd/even, и весь импорт упадёт;
    - полные дубликаты (weekday, предмет, week_type) схлопываются с
      сохранением порядка первых вхождений.
    """
    slots: list[ParsedScheduleSlot] = []
    seen: set[tuple[int, str, str]] = set()

    for slot in parsed.slots:
        subject = _canonical_subject(slot.subject)
        if not subject:
            continue
        if not 0 <= slot.weekday <= 6:
            continue
        week_type = (
            slot.week_type
            if slot.week_type in ALLOWED_WEEK_TYPES
            else WEEK_TYPE_EVERY
        )
        if schedule_mode == SCHEDULE_MODE_WEEKLY:
            week_type = WEEK_TYPE_EVERY

        key = (slot.weekday, subject, week_type)
        if key in seen:
            continue
        seen.add(key)
        slots.append(
            ParsedScheduleSlot(
                weekday=slot.weekday, subject=subject, week_type=week_type
            )
        )

    return ParsedSchedule(slots=slots)


def parse_schedule_text(
    raw_text: str,
    known_subjects: list[str] | None = None,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    client: genai.Client | None = None,
    model: str | None = None,
) -> ParsedSchedule:
    """Разобрать расписание из свободного текста или текста таблицы.

    Пустой текст — пустой результат без вызова LLM: просить модель разобрать
    ничего не значит, а платный вызов тратится.
    """
    if not raw_text or not raw_text.strip():
        return ParsedSchedule(slots=[])

    if client is None:
        client = get_llm_client()

    parsed = _call_llm_and_parse(
        client,
        contents=raw_text,
        system_instruction=_build_schedule_prompt(
            known_subjects or [], schedule_mode
        ),
        response_schema=ParsedSchedule,
        model=model,
    )
    return _normalize_parsed_schedule(parsed, schedule_mode)


def parse_schedule_image(
    image_bytes: bytes,
    mime_type: str,
    known_subjects: list[str] | None = None,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    client: genai.Client | None = None,
    model: str | None = None,
) -> ParsedSchedule:
    """Распознать расписание на фото/скриншоте.

    Байты и mime_type приходят снаружи (бот в 14.3 сам скачает файл из
    Telegram): llm-слой не знает про Telegram file_id. Всё, что не является
    картинкой поддерживаемого формата, отклоняется сразу — без вызова LLM.
    """
    if mime_type not in SUPPORTED_IMAGE_MIME_TYPES:
        raise ValueError(f"Unsupported image mime type: {mime_type!r}")
    if not image_bytes:
        raise ValueError("Image data is empty")

    if client is None:
        client = get_llm_client()

    contents = [
        SCHEDULE_IMAGE_INSTRUCTION,
        types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
    ]
    parsed = _call_llm_and_parse(
        client,
        contents=contents,
        system_instruction=_build_schedule_prompt(
            known_subjects or [], schedule_mode
        ),
        response_schema=ParsedSchedule,
        model=model,
    )
    return _normalize_parsed_schedule(parsed, schedule_mode)


# --- Чтение таблиц без внешних зависимостей -------------------------------

# Основной namespace OOXML: без него ElementTree ищет теги вида
# '{http://...}row' и не находит ни одного литерального 'row'.
_XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _xlsx_tag(name: str) -> str:
    return f"{{{_XLSX_NS}}}{name}"


def _table_extension(filename: str) -> str:
    name = (filename or "").strip().lower()
    for extension in SUPPORTED_TABLE_EXTENSIONS:
        if name.endswith(extension):
            return extension
    return ""


def _join_table_rows(rows: Iterable[Iterable[str]]) -> str:
    """Склеить строки таблицы в текст: строки через '\n', ячейки через ' | '."""
    lines: list[str] = []
    for row in rows:
        cells = [str(cell).strip() for cell in row]
        non_empty = [cell for cell in cells if cell]
        if non_empty:
            lines.append(" | ".join(non_empty))
    return "\n".join(lines)


def _decode_csv(file_bytes: bytes) -> str:
    """utf-8-sig, затем cp1251 — так выглядят реальные Excel-CSV на Windows.

    Если не подошла ни одна кодировка, декодируем utf-8 с заменой битых байтов:
    показать расписание с «�» в одном слове лучше, чем отклонить весь файл
    (и получить необработанный ValueError при подключении импорта).
    """
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return file_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="replace")


def _detect_csv_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:5])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def _extract_csv_text(file_bytes: bytes) -> str:
    text = _decode_csv(file_bytes)
    reader = csv.reader(io.StringIO(text), delimiter=_detect_csv_delimiter(text))
    return _join_table_rows(reader)


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    """Строки из xl/sharedStrings.xml: в ячейках лежат только их индексы."""
    try:
        data = archive.read("xl/sharedStrings.xml")
    except KeyError:
        return []

    root = ElementTree.fromstring(data)
    strings: list[str] = []
    for item in root.iter(_xlsx_tag("si")):
        strings.append("".join(t.text or "" for t in item.iter(_xlsx_tag("t"))))
    return strings


def _column_index(reference: str | None) -> int | None:
    """Номер колонки (0-based) из ссылки вида 'C12'. None, если ссылки нет."""
    if not reference:
        return None

    letters = ""
    for char in reference:
        if not char.isalpha():
            break
        letters += char.upper()
    if not letters:
        return None

    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _xlsx_cell_text(cell: ElementTree.Element, shared_strings: list[str]) -> str:
    cell_type = cell.get("t")

    if cell_type == "inlineStr":
        return "".join(
            t.text or "" for t in cell.iter(_xlsx_tag("t"))
        ).strip()

    value = cell.find(_xlsx_tag("v"))
    if value is None or value.text is None:
        return ""

    raw = value.text.strip()
    if cell_type == "s":
        try:
            return shared_strings[int(raw)]
        except (ValueError, IndexError):
            return ""
    return raw


def _xlsx_sheet_rows(
    data: bytes, shared_strings: list[str]
) -> list[list[str]]:
    root = ElementTree.fromstring(data)
    rows: list[list[str]] = []

    for row in root.iter(_xlsx_tag("row")):
        cells: dict[int, str] = {}
        next_index = 0
        for cell in row.iter(_xlsx_tag("c")):
            index = _column_index(cell.get("r"))
            if index is None:
                index = next_index
            cells[index] = _xlsx_cell_text(cell, shared_strings)
            next_index = index + 1

        if not cells:
            continue
        width = max(cells) + 1
        # Пустые ячейки сохраняют позиции: иначе «Понедельник | | Физика»
        # превратилось бы в «Понедельник | Физика» и колонки бы съехали.
        rows.append([cells.get(position, "") for position in range(width)])

    return rows


def _xlsx_sheet_names(archive: zipfile.ZipFile) -> list[str]:
    """Листы в порядке номеров (sheet2.xml раньше sheet10.xml)."""
    names = [
        name
        for name in archive.namelist()
        if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
    ]

    def sort_key(name: str) -> tuple[int, str]:
        digits = "".join(char for char in name if char.isdigit())
        return (int(digits) if digits else 0, name)

    return sorted(names, key=sort_key)


def _extract_xlsx_text(file_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            shared_strings = _xlsx_shared_strings(archive)
            sheets = _xlsx_sheet_names(archive)
            if not sheets:
                raise ValueError("XLSX file contains no worksheets")

            parts: list[str] = []
            for sheet in sheets:
                text = _join_table_rows(
                    _xlsx_sheet_rows(archive.read(sheet), shared_strings)
                )
                if text:
                    parts.append(text)
    except zipfile.BadZipFile as exc:
        raise ValueError("Broken XLSX file: not a zip archive") from exc
    except ElementTree.ParseError as exc:
        raise ValueError("Broken XLSX file: invalid XML") from exc

    return "\n".join(parts)


def extract_text_from_table(file_bytes: bytes, filename: str) -> str:
    """Вытащить текст из CSV/XLSX программно, без обращения к LLM.

    Таблица — детерминированный формат, поэтому она читается кодом (как
    автоделайн 10.2), а модель получает уже готовый текст: так результат не
    зависит от того, «увидела» ли модель строки и колонки.

    XLSX читается стандартной библиотекой (`zipfile` + `xml.etree`): XLSX — это
    zip с XML внутри, и ради двух файлов тянуть в venv openpyxl не нужно.
    """
    if not file_bytes:
        raise ValueError("Table file is empty")

    extension = _table_extension(filename)
    if extension == ".csv":
        text = _extract_csv_text(file_bytes)
    elif extension == ".xlsx":
        text = _extract_xlsx_text(file_bytes)
    else:
        raise ValueError(f"Unsupported table format: {filename!r}")

    if not text.strip():
        raise ValueError("Table contains no text")
    return text
