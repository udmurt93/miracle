from __future__ import annotations

import base64
import csv
import io
import json
import logging
import re
import zipfile
from datetime import date, datetime, time as time_type
from typing import Iterable
from xml.etree import ElementTree

import httpx
import openpyxl
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from openpyxl.utils.exceptions import InvalidFileException
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    wait_exponential,
)

try:  # google-genai 3.x возит собственный форк клиента — пакет httpx2.
    from httpx2 import TransportError as _httpx2_TransportError
except ImportError:  # pragma: no cover — более старые версии google-genai
    _httpx2_TransportError = None

from backend.app.config import get_settings
from backend.app.llm.client import get_llm_client
from backend.app.llm.schemas import (
    DuplicateCheckResult,
    HomeworkEditPatch,
    HomeworkSearchRanking,
    ParsedHomework,
    ParsedSchedule,
    ParsedScheduleSlot,
    SubjectMatchResult,
)

# Логгер llm-слоя: сбои Gemini и разбора ответа видны в консоли uvicorn сразу,
# без похода в трейсбек. Причина ошибки (код, статус, текст Google) — здесь,
# а HTTP-код для клиента остаётся прежним (503/502).
logger = logging.getLogger("miracle.llm")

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

# Названия дней недели для промпта быстрого заполнения дня (Шаг 19).
# Индекс совпадает с `weekday`: 0 = понедельник … 6 = воскресенье.
WEEKDAY_NAMES = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)

# Что google-genai умеет принимать как изображение.
SUPPORTED_IMAGE_MIME_TYPES = ("image/jpeg", "image/png", "image/webp")

SUPPORTED_TABLE_EXTENSIONS = (".csv", ".xlsx")

# Сетевые сбои, которые имеет смысл повторять. `httpx.TransportError` —
# обычный httpx, которым пользовались прежние версии google-genai;
# `httpx2.TransportError` — собственный форк внутри google-genai 3.x.
# Это РАЗНЫЕ классы, поэтому одного `httpx.TransportError` мало: живой прогон
# Шага 18 поймал RemoteProtocolError из httpx2, не пойманный плашкой ретрая —
# он вылетал наружу сырым исключением вместо 503.
TRANSPORT_ERROR_TYPES: tuple[type[BaseException], ...] = (
    httpx.TransportError,
    *((_httpx2_TransportError,) if _httpx2_TransportError is not None else ()),
)

# Пределы для подготовки входа: реальные фото с телефона — 4000×3000, а в
# Excel-расписаниях часто тысячи пустых отформатированных строк. Без обрезки
# промпт раздувается и Gemini отвечает 400 INVALID_ARGUMENT / таймаутом.
MAX_IMAGE_SIDE = 1800
IMAGE_JPEG_QUALITY = 85
IMAGE_REENCODE_THRESHOLD_BYTES = 1024 * 1024
MAX_TABLE_TEXT_LENGTH = 30_000

# Резервный OpenAI-совместимый провайдер (NVIDIA NIM и аналоги) принимает
# картинку как data-URL в base64, а у NIM жёсткий лимит на размер запроса.
# Поэтому для резерва фото ужимается сильнее, чем для Gemini, и всегда
# перекодируется в JPEG q=75.
FALLBACK_MAX_IMAGE_SIDE = 1280
FALLBACK_IMAGE_JPEG_QUALITY = 75
FALLBACK_REQUEST_TIMEOUT_SECONDS = 60.0

# Сколько раз повторять временную ошибку Gemini. Если настроен резервный
# провайдер, долгие повторы бессмысленны: 503 «high demand» у Gemini обычно
# живёт минутами, а демонстрация ждать не может — переключаемся сразу.
FAST_TRANSIENT_ATTEMPTS = 1

_JSON_FENCE_RE = re.compile(
    r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE
)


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
    if isinstance(exc, TRANSPORT_ERROR_TYPES):
        return True
    return (
        isinstance(exc, genai_errors.APIError)
        and exc.code in RETRYABLE_STATUS_CODES
    )


def _describe_exception(exc: BaseException | None) -> str:
    """Короткое описание ошибки для лога: класс, HTTP-код, статус, текст.

    genai APIError несёт и числовой `code`, и строковый `status`, и `message`
    от Google: без них 400 INVALID_ARGUMENT и 503 UNAVAILABLE в консоли
    выглядели одинаково («сервис недоступен»), и настоящая причина терялась.
    """
    if exc is None:
        return "unknown error"
    if isinstance(exc, genai_errors.APIError):
        return (
            f"{type(exc).__name__} code={exc.code} status={exc.status!r} "
            f"message={exc.message!r}"
        )
    return f"{type(exc).__name__}: {exc}"


def _log_retry(retry_state) -> None:
    """WARNING на каждую неудачную попытку перед повтором (tenacity hook)."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    model = _resolve_model(retry_state.kwargs.get("model"))
    logger.warning(
        "Gemini attempt %s/%s failed: model=%s error=%s elapsed=%.2fs; retrying",
        retry_state.attempt_number,
        _transient_attempt_limit(),
        model,
        _describe_exception(exc),
        retry_state.seconds_since_start,
    )


def _stop_after_transient_attempts(retry_state) -> bool:
    """Стоп-условие tenacity, зависящее от наличия резервного провайдера.

    Обычно 3 попытки (1s + 2s паузы). Если задан резервный провайдер — одна
    попытка на модель: при 503 «high demand» быстрее уйти на резерв, чем
    ждать 10–15 секунд.
    """
    return retry_state.attempt_number >= _transient_attempt_limit()


_transient_retry = retry(
    # reraise=True — после последней попытки поднимаем исходную ошибку,
    # а не tenacity.RetryError, чтобы отличить её причину.
    reraise=True,
    stop=_stop_after_transient_attempts,
    # Экспоненциальная задержка: 1s, 2s (и 4s, если попыток станет больше).
    wait=wait_exponential(multiplier=1, min=1, max=4),
    retry=retry_if_exception(_is_transient_error),
    before_sleep=_log_retry,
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


def _subject_key(name: str) -> str:
    """Ключ сравнения предметов в промпте: регистр и лишние пробелы не важны."""
    return (name or "").strip().casefold()


def _build_schedule_subjects_block(
    known_subjects: list[str], schedule_subjects: list[str]
) -> str:
    """Два блока промпта: приоритетные предметы расписания и прочие.

    Предметы расписания — главный источник канонического написания (Шаг 18):
    если староста пишет «матан», а в расписании стоит «Математический
    анализ», задание должно попасть именно к паре из расписания, иначе
    автодедлайн считать не по чему. Остальные ранее использованные предметы —
    вторичный список: для написания, но не для выбора.
    """
    schedule_keys = {_subject_key(name) for name in schedule_subjects}
    others = [
        name for name in known_subjects if _subject_key(name) not in schedule_keys
    ]
    schedule_text = ", ".join(schedule_subjects)
    others_text = ", ".join(others) if others else "(список пуст)"
    return (
        f"Предметы из расписания (ПРИОРИТЕТНЫЙ список): {schedule_text}. "
        f"Прочие ранее использованные предметы (вторичный список): "
        f"{others_text}. "
        "ЖЁСТКОЕ ПРАВИЛО: если в сообщении речь идёт о предмете из расписания "
        "под сокращением, разговорным названием, синонимом или с опечаткой "
        "('матан' → 'Математический анализ', 'бд' → 'Базы данных', 'физра' → "
        "'Физическая культура', 'англ' → 'Иностранный язык'), ОБЯЗАТЕЛЬНО "
        "верни ТОЧНОЕ название из списка расписания, символ в символ. "
        "Подходящий по смыслу предмет из расписания важнее общего названия: "
        "в этом режиме правило «не сужай предмет» не действует. "
        "Новый предмет возвращай ТОЛЬКО если в расписании явно нет "
        "подходящего: тогда бери название из вторичного списка (если это тот "
        "же предмет) или верни новый в разумной короткой форме. "
        "Предмет из расписания в ответе не перефразируй и не сокращай: "
        "он сопоставляется с расписанием по точной строке."
    )


def _build_system_prompt(
    known_subjects: list[str],
    today: date,
    raw_text: str,
    clarifications: list[str] | None = None,
    schedule_subjects: list[str] | None = None,
) -> str:
    date_rule = (
        f"Сегодняшняя дата: {today.isoformat()} — используй её, чтобы посчитать "
        "deadline, если в тексте есть относительная дата ('через неделю', "
        "'до пятницы'). Если дедлайн не указан или не вычислим — верни "
        "deadline=null, это НЕ повод для needs_clarification. "
    )
    clarification_rule = (
        "Если из текста нельзя понять предмет — верни subject=null и "
        "needs_clarification=true с вопросом что уточнить. "
    )

    if schedule_subjects:
        # Режим «есть расписание» (Шаг 18): каноническое название берётся из
        # него, иначе задание не привяжется к паре и автодедлайн не посчитать.
        prompt = (
            "Ты помощник, который превращает сообщение старосты студенческой "
            "группы в структурированное домашнее задание. "
            + _build_schedule_subjects_block(known_subjects, schedule_subjects)
            + " "
            + clarification_rule
            + date_rule
            + "Примеры: 'матан лаба 3' → subject='Математический анализ' "
            "(название из расписания); 'бд практика 2' → subject='Базы данных'; "
            "'физра кроссовки' → subject='Физическая культура'; 'курсовая по "
            "экономике' → новый предмет 'Экономика', если в расписании его нет."
        )
    else:
        subjects_text = (
            ", ".join(known_subjects) if known_subjects else "(список пуст)"
        )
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
            + clarification_rule
            + date_rule
            + "Примеры: 'математика стр 5' → subject='Математика'; 'матан номер 5 и 6 "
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


def _fallback_model(primary: str) -> str | None:
    """Резервная модель, если она задана и отличается от основной.

    Живая проверка Шага 17 показала: основная `gemini-3.5-flash-lite` отвечает
    503 UNAVAILABLE («This model is currently experiencing high demand»), из-за
    чего пользователь видел «сервис временно недоступен». Резервная модель
    даёт шанс разобрать расписание, пока основная перегружена.
    """
    fallback = (get_settings().gemini_fallback_model or "").strip()
    if not fallback or fallback == primary:
        return None
    return fallback


def _models_to_try(model: str | None) -> list[str]:
    """Порядок моделей: основная, затем резервная (если настроена)."""
    primary = _resolve_model(model)
    fallback = _fallback_model(primary)
    return [primary] if fallback is None else [primary, fallback]


def _fallback_provider_config() -> tuple[str, str, str] | None:
    """Настройки резервного OpenAI-совместимого провайдера или None.

    Провайдер считается заданным, только когда заполнены все три поля:
    base_url, api_key и model. Иначе — None, и поведение прежнее (только
    Gemini с обычными повторами). Настройки читаются в момент вызова, поэтому
    смена `.env` не требует правки кода.
    """
    settings = get_settings()
    base_url = (settings.fallback_llm_base_url or "").strip().rstrip("/")
    api_key = (settings.fallback_llm_api_key or "").strip()
    model = (settings.fallback_llm_model or "").strip()
    if not (base_url and api_key and model):
        return None
    return base_url, api_key, model


def _transient_attempt_limit() -> int:
    """Сколько раз повторять временную ошибку Gemini.

    С настроенным резервным провайдером — одна попытка на модель (быстрое
    переключение), иначе — прежние `MAX_TRANSIENT_ATTEMPTS`.
    """
    if _fallback_provider_config() is not None:
        return FAST_TRANSIENT_ATTEMPTS
    return MAX_TRANSIENT_ATTEMPTS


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
    после лимита попыток (`_transient_attempt_limit`: 3 обычно, 1 при
    настроенном резервном провайдере) временные ошибки и сетевые сбои
    поднимаются исходным исключением (reraise=True) — их обрабатывает
    `_call_llm_and_parse`.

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
        if not _is_transient_error(exc):
            # Клиентская/фатальная ошибка (400 INVALID_ARGUMENT,
            # 400 FAILED_PRECONDITION, 403, 404): повторять бессмысленно, но
            # именно здесь лежит настоящая причина (неверная модель, слишком
            # большой запрос, битая картинка). Пишем её в ERROR до проброса,
            # иначе в консоли остаётся только «сервис временно недоступен».
            logger.error(
                "Gemini rejected the request (fatal, not retried): model=%s "
                "schema=%s error=%s",
                _resolve_model(model),
                getattr(response_schema, "__name__", response_schema),
                _describe_exception(exc),
            )
        raise


def _parse_structured_response(response, response_schema):
    """Разобрать structured output Gemini в pydantic-схему.

    Пустой ответ и невалидный JSON/форма — LLMParsingError с сырым текстом:
    это не недоступность сервиса, а мусор в ответе. Фрагмент ответа пишется в
    ERROR-лог: по нему видно, что именно вернула модель (обрезка по лимиту,
    отказ, текст вместо JSON).
    """
    raw_response = response.text or ""
    schema_name = getattr(response_schema, "__name__", str(response_schema))
    if not raw_response:
        logger.error(
            "Gemini returned an empty response: schema=%s candidates=%s",
            schema_name,
            len(getattr(response, "candidates", None) or []),
        )
        raise LLMParsingError(raw_response, "LLM returned an empty response")

    try:
        return response_schema.model_validate_json(raw_response)
    except ValidationError as exc:
        logger.error(
            "Gemini response failed validation: schema=%s error=%s response=%r",
            schema_name,
            exc,
            raw_response[:500],
        )
        raise LLMParsingError(
            raw_response, f"LLM response failed validation: {exc}"
        ) from exc


def _strip_json_fences(raw: str) -> str:
    """Убрать ```json ... ``` обёртку, которую добавляют OpenAI-совместимые модели."""
    text = (raw or "").strip()
    match = _JSON_FENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    return text


def _fallback_system_prompt(system_instruction: str, response_schema) -> str:
    """Системный промпт резерва: исходные правила + JSON-схема ответа.

    `response_format={"type": "json_object"}` гарантирует только синтаксис
    JSON, но не поля. Поэтому схема pydantic целиком уходит в промпт: без неё
    OpenAI-совместимая модель легко вернёт «похожий» объект с другими ключами.
    """
    schema_json = json.dumps(
        response_schema.model_json_schema(), ensure_ascii=False
    )
    return (
        f"{system_instruction}\n\n"
        "Формат ответа: верни РОВНО один JSON-объект без пояснений и без "
        "markdown-разметки. Все обязательные поля схемы должны присутствовать, "
        "лишних полей быть не должно. JSON-схема ответа: "
        f"{schema_json}"
    )


def _fallback_user_content(contents):
    """Превратить `contents` Gemini в content OpenAI-совместимого запроса.

    Текст остаётся строкой. Картинки (types.Part с inline_data) становятся
    `image_url` с data-URL; для резерва они дополнительно ужимаются до
    ~1280 px и JPEG q=75, чтобы уложиться в лимиты NVIDIA NIM.
    """
    if isinstance(contents, str):
        return contents

    parts = contents if isinstance(contents, (list, tuple)) else [contents]
    text_chunks: list[str] = []
    image_urls: list[str] = []

    for part in parts:
        if isinstance(part, str):
            text_chunks.append(part)
            continue

        inline_data = getattr(part, "inline_data", None)
        data = getattr(inline_data, "data", None)
        if data:
            image_bytes, mime_type = _prepare_image_for_fallback(
                bytes(data), getattr(inline_data, "mime_type", None) or "image/jpeg"
            )
            encoded = base64.b64encode(image_bytes).decode("ascii")
            image_urls.append(f"data:{mime_type};base64,{encoded}")
            continue

        text = getattr(part, "text", None)
        if text:
            text_chunks.append(text)

    text = "\n\n".join(chunk for chunk in text_chunks if chunk)
    if not image_urls:
        return text

    content: list[dict] = []
    if text:
        content.append({"type": "text", "text": text})
    for url in image_urls:
        content.append({"type": "image_url", "image_url": {"url": url}})
    return content


def _fallback_message_text(payload) -> str:
    """Достать текст ответа из JSON OpenAI-совместимого провайдера.

    `content` бывает строкой или списком частей (некоторые NIM-модели
    отвечают списком). Любая другая форма — пустая строка: решение об ошибке
    принимает вызывающий код.
    """
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return ""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                chunks.append(item["text"])
        return "".join(chunks)
    return ""


def _call_fallback_provider(
    *,
    contents,
    system_instruction: str,
    response_schema,
    config: tuple[str, str, str],
):
    """Запросить резервного провайдера и разобрать ответ в pydantic-схему.

    Один POST на `{base_url}/chat/completions` с Bearer-токеном и
    `response_format=json_object`. Сетевые сбои и не-2xx — LLMUnavailableError
    (как и недоступность Gemini), мусор в ответе — LLMParsingError.
    """
    base_url, api_key, model = config
    url = f"{base_url}/chat/completions"
    schema_name = getattr(response_schema, "__name__", response_schema)
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": _fallback_system_prompt(
                    system_instruction, response_schema
                ),
            },
            {"role": "user", "content": _fallback_user_content(contents)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }

    logger.warning(
        "Gemini unavailable; switching to fallback LLM provider: url=%s "
        "model=%s schema=%s",
        url,
        model,
        schema_name,
    )

    try:
        with httpx.Client(timeout=FALLBACK_REQUEST_TIMEOUT_SECONDS) as client:
            response = client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.error(
            "Fallback LLM provider failed: url=%s model=%s error=%s: %s",
            url,
            model,
            type(exc).__name__,
            exc,
        )
        raise LLMUnavailableError(
            f"Fallback LLM error {type(exc).__name__}: {exc}"
        ) from exc

    raw_response = _strip_json_fences(_fallback_message_text(data))
    if not raw_response:
        logger.error(
            "Fallback LLM provider returned an empty response: url=%s "
            "model=%s schema=%s payload=%r",
            url,
            model,
            schema_name,
            str(data)[:500],
        )
        raise LLMParsingError(
            str(data), "Fallback LLM returned an empty response"
        )

    try:
        parsed = response_schema.model_validate_json(raw_response)
    except ValidationError as exc:
        logger.error(
            "Fallback LLM response failed validation: schema=%s error=%s "
            "response=%r",
            schema_name,
            exc,
            raw_response[:500],
        )
        raise LLMParsingError(
            raw_response, f"Fallback LLM response failed validation: {exc}"
        ) from exc

    logger.info(
        "Fallback LLM provider succeeded: model=%s schema=%s",
        model,
        schema_name,
    )
    return parsed


def _call_llm_and_parse(
    client: genai.Client,
    *,
    contents,
    system_instruction: str,
    response_schema,
    model: str | None = None,
):
    """Вызвать Gemini (с резервной моделью при сбое) и разобрать ответ.

    Сетевой обрыв, исчерпанные 503/429 и фатальные ответы API превращаются в
    LLMUnavailableError здесь, а не в каждом из публичных парсеров. Если
    настроена `GEMINI_FALLBACK_MODEL`, после сбоя основной модели делается
    одна серия попыток с резервной: перегруженная или выведенная из
    эксплуатации модель иначе валит весь импорт расписания. Если настроен
    ещё и OpenAI-совместимый резерв (`FALLBACK_LLM_*`), последним шагом
    запрос уходит туда — иначе — LLMUnavailableError.
    """
    models = _models_to_try(model)
    schema_name = getattr(response_schema, "__name__", response_schema)
    last_exc: BaseException | None = None

    for index, attempt_model in enumerate(models):
        try:
            response = _generate_with_retry(
                client,
                contents=contents,
                system_instruction=system_instruction,
                response_schema=response_schema,
                model=attempt_model,
            )
        except (genai_errors.APIError, *TRANSPORT_ERROR_TYPES) as exc:
            last_exc = exc
            logger.error(
                "Gemini unavailable: model=%s schema=%s error=%s",
                attempt_model,
                schema_name,
                _describe_exception(exc),
            )
            if index + 1 < len(models):
                logger.warning(
                    "Falling back to Gemini model=%s after %s failed",
                    models[index + 1],
                    attempt_model,
                )
            continue

        return _parse_structured_response(response, response_schema)

    # Обе модели Gemini не справились. Если настроен резервный провайдер —
    # последний шанс разобрать задание, вместо отказа пользователю.
    fallback_config = _fallback_provider_config()
    if fallback_config is not None:
        return _call_fallback_provider(
            contents=contents,
            system_instruction=system_instruction,
            response_schema=response_schema,
            config=fallback_config,
        )

    assert last_exc is not None
    raise _unavailable_from_exception(last_exc) from last_exc


def parse_homework_text(
    raw_text: str,
    known_subjects: list[str],
    today: date,
    clarifications: list[str] | None = None,
    client: genai.Client | None = None,
    model: str | None = None,
    schedule_subjects: list[str] | None = None,
) -> ParsedHomework:
    """Разобрать сообщение в структурированное ДЗ.

    clarifications — уточнения пользователя к этому же сообщению (повторный
    разбор). Пустой список или None → обычный разбор без блока уточнений.
    model — явное имя модели; None → `Settings.gemini_model` (Шаг 14.2в).

    schedule_subjects — предметы активного расписания (Шаг 18). Непустой
    список включает режим приоритета расписания: сокращение или разговорное
    название возвращается точным именем из расписания, чтобы задание
    привязалось к паре и получило автодедлайн. Пусто/None — прежнее поведение.
    """
    if client is None:
        client = get_llm_client()

    parsed = _call_llm_and_parse(
        client,
        contents=raw_text,
        system_instruction=_build_system_prompt(
            known_subjects,
            today,
            raw_text,
            clarifications,
            schedule_subjects=schedule_subjects,
        ),
        response_schema=ParsedHomework,
        model=model,
    )

    return _enforce_clarification_contract(parsed)


DEFAULT_EDIT_CLARIFICATION_QUESTION = (
    "Уточните, пожалуйста, что именно изменить в задании."
)


def _format_edit_value(value) -> str:
    """Значение текущего задания для промпта: дата — ISO, None — словами."""
    if value is None:
        return "(срока нет)"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _build_edit_system_prompt(
    raw_text: str,
    current: dict,
    clarifications: list[str] | None,
    today: date,
    known_subjects: list[str],
) -> str:
    """Промпт правки: на входе текущее задание и просьба, на выходе patch.

    Модель обязана вернуть только изменяемые поля. Пустое описание и пустой
    предмет запрещены по смыслу, а снятие срока — только по явной просьбе;
    всё это дублируется кодом роутера, потому что модель не обязана соблюдать
    промпт.
    """
    subjects_text = ", ".join(known_subjects) if known_subjects else "(список пуст)"
    schedule_deadline = (
        "true — срок считается по ближайшей паре этого предмета, конкретной "
        "даты у задания нет"
        if current.get("deadline_from_schedule")
        else "false — у задания явный срок или его нет"
    )
    deadline_text = (
        "по расписанию"
        if current.get("deadline_from_schedule")
        else _format_edit_value(current.get("deadline"))
    )
    prompt = (
        "Ты помощник, который применяет правку к УЖЕ существующему домашнему "
        "заданию студенческой группы. "
        f"Текущее задание: subject={current.get('subject')!r}, "
        f"description={current.get('description')!r}, deadline={deadline_text}, "
        f"deadline_from_schedule={schedule_deadline}. "
        f"Сегодняшняя дата: {today.isoformat()} — считай от неё относительные "
        "даты ('до пятницы', 'через неделю'). "
        "Пользователь просит изменить задание. Верни ТОЛЬКО те поля, которые "
        "реально меняются: неизменённые поля не возвращай вообще и не "
        "дублируй их текущее значение. "
        f"Известные предметы группы: {subjects_text}. "
        "subject: меняй только на непустое название; не придумывай новый "
        "предмет, используй написание из списка известных предметов, если это "
        "тот же предмет. "
        "description: новый текст задания; description не может стать пустым — "
        "если пользователь просит удалить текст, верни needs_clarification=true. "
        "deadline: явная дата в формате YYYY-MM-DD. deadline=null возвращай "
        "ТОЛЬКО если пользователь явно просит убрать срок; если срок не "
        "упоминается — не возвращай поле deadline вовсе. "
        "deadline_from_schedule=true означает 'срок по расписанию ближайшей "
        "пары этого предмета'; в этом случае конкретную дату в deadline не "
        "возвращай — расписание важнее даты. "
        "Если просьба неоднозначна (непонятно, что и на что менять) — верни "
        "needs_clarification=true и ровно ОДИН короткий вопрос, без остальных "
        "полей patch: частичная правка не применяется. "
        "Если менять нечего — верни пустой patch (все поля null) и "
        "needs_clarification=false. Вложения через правку не меняются."
    )
    if clarifications:
        prompt += _build_clarifications_block(raw_text, clarifications)
    return prompt


def parse_homework_edit(
    raw_text: str,
    current: dict,
    clarifications: list[str] | None = None,
    today: date | None = None,
    known_subjects: list[str] | None = None,
    client: genai.Client | None = None,
    model: str | None = None,
) -> HomeworkEditPatch:
    """Извлечь из свободного текста patch к существующему заданию.

    `current` — текущие значения (subject, description, deadline,
    deadline_from_schedule): только для промпта и для того, чтобы модель
    вернула именно изменения. В БД эта функция ничего не пишет.

    needs_clarification=True очищает patch целиком: неоднозначная просьба не
    должна применяться частично. Пустой patch при needs_clarification=False —
    «изменений нет».
    """
    if client is None:
        client = get_llm_client()
    if today is None:
        today = date.today()

    patch = _call_llm_and_parse(
        client,
        contents=raw_text,
        system_instruction=_build_edit_system_prompt(
            raw_text,
            current,
            clarifications,
            today,
            known_subjects or [],
        ),
        response_schema=HomeworkEditPatch,
        model=model,
    )

    if patch.needs_clarification:
        return HomeworkEditPatch(
            needs_clarification=True,
            clarification_question=(
                patch.clarification_question or DEFAULT_EDIT_CLARIFICATION_QUESTION
            ),
        )
    return patch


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


def _build_subject_match_prompt(schedule_subjects: list[str]) -> str:
    """Системный промпт сопоставления СТАРЫХ заданий с новым расписанием."""
    subjects_text = ", ".join(schedule_subjects)
    return (
        "Ты сопоставляешь уже сохранённые домашние задания с предметами из "
        "АКТУАЛЬНОГО расписания группы. "
        f"Вот предметы расписания: {subjects_text}. "
        "Для каждого задания (id, текущее название предмета и текст описания) "
        "реши, к какому предмету из этого списка оно относится. "
        "Сопоставляй ТОЛЬКО при уверенном смысловом совпадении: сокращение, "
        "разговорное название, полное или короткое имя, опечатка, падеж. "
        "Приоритет — текущее название предмета, описание только уточняет его. "
        "Если совпадение неочевидно, задание постороннее или подходящего "
        "предмета в списке нет — верни matched_subject=null: лучше пропустить "
        "задание, чем привязать его не к той паре. "
        "matched_subject возвращай ТОЧНО в написании из списка расписания: "
        f"{subjects_text}."
    )


def _format_match_items(items: list[dict]) -> str:
    """Задания для промпта: id, текущий предмет и описание — одна строка на item."""
    lines: list[str] = []
    for item in items:
        subject = (item.get("subject") or "").strip() or "(не указан)"
        description = " ".join((item.get("description") or "").split())
        lines.append(
            f"id={item['id']} | предмет={subject} | описание={description!r}"
        )
    return "\n".join(lines)


def match_homework_subjects(
    items: list[dict],
    schedule_subjects: list[str],
    *,
    client: genai.Client | None = None,
    model: str | None = None,
) -> dict[int, str]:
    """Сопоставить старые задания с предметами нового расписания.

    items — список {"id": int, "subject": str | None, "description": str}.
    Возвращает {homework_id: точное название из schedule_subjects}; задания
    без уверенного совпадения в словарь не попадают (остаются с прежним
    предметом). Пустые входы — {} без вызова LLM.

    Ответ модели проверяется кодом: принимаются только id из входа и только
    названия, которые действительно есть в schedule_subjects (регистр и
    лишние пробелы не важны). Иначе галлюцинация модели переписала бы предмет
    задания на несуществующий.
    """
    if not items or not schedule_subjects:
        return {}

    if client is None:
        client = get_llm_client()

    result = _call_llm_and_parse(
        client,
        contents=_format_match_items(items),
        system_instruction=_build_subject_match_prompt(schedule_subjects),
        response_schema=SubjectMatchResult,
        model=model,
    )

    known_ids = {item["id"] for item in items}
    canonical = {
        _subject_key(name): name
        for name in schedule_subjects
        if _subject_key(name)
    }

    matches: dict[int, str] = {}
    for match in result.matches:
        if match.homework_id not in known_ids:
            continue
        if match.matched_subject is None:
            continue
        exact_name = canonical.get(_subject_key(match.matched_subject))
        if exact_name is None:
            continue
        matches[match.homework_id] = exact_name
    return matches


# --- Семантический поиск: переранжирование кандидатов (Шаг 29.7) -----------

# Сколько символов описания кандидата отправлять в промпт. Без обрезки 30
# длинных заданий раздувают prompt, а смысла в хвосте описания обычно нет.
SEARCH_RERANK_MAX_DESCRIPTION = 300


def _format_search_candidates(candidates: list[dict]) -> str:
    """Кандидаты для промпта: id, предмет и обрезанное описание — по строке."""
    lines: list[str] = []
    for candidate in candidates:
        subject = " ".join((candidate.get("subject") or "").split()) or "(не указан)"
        description = " ".join((candidate.get("description") or "").split())
        if len(description) > SEARCH_RERANK_MAX_DESCRIPTION:
            description = description[:SEARCH_RERANK_MAX_DESCRIPTION].rstrip() + "…"
        lines.append(
            f"id={candidate['id']} | предмет={subject} | описание={description!r}"
        )
    return "\n".join(lines)


def _build_search_rerank_prompt(query: str, candidates: list[dict]) -> str:
    """Системный промпт семантического переранжирования результатов поиска."""
    return (
        "Ты упорядочиваешь уже найденные домашние задания по СМЫСЛОВОЙ "
        "релевантности запросу пользователя. "
        f"Запрос пользователя: {query!r}. "
        "Кандидаты (id, предмет, описание):\n"
        f"{_format_search_candidates(candidates)}\n"
        "Верни ordered_ids — ТОЛЬКО id кандидатов, которые действительно "
        "подходят запросу по смыслу (синонимы, тема, суть задания), в порядке "
        "убывания релевантности. Случайное совпадение одного слова — не "
        "повод включать кандидата. Если кандидат не относится к запросу — "
        "не включай его. Не придумывай id: бери только id из списка выше. "
        "Не повторяй id дважды. Если ни один кандидат не подходит — верни "
        "пустой ordered_ids."
    )


def rerank_homework_search(
    query: str,
    candidates: list[dict],
    *,
    client: genai.Client | None = None,
    model: str | None = None,
) -> list[int]:
    """Переранжировать keyword/fuzzy-кандидатов поиска по смыслу через LLM.

    candidates — список {"id": int, "subject": str | None, "description": str}
    (уже отфильтрованный по видимости: чужие личные задания сюда не попадают).
    Возвращает id подходящих кандидатов в порядке убывания релевантности;
    пустой список — ничего не подошло.

    Один вызов модели. Ответ проверяется кодом: выдуманные id, дубли и id вне
    candidates отбрасываются, порядок модели сохраняется. Если модель вернула
    непустой список, но в нём нет ни одного валидного id, — LLMParsingError
    (роутер откатывается на keyword-порядок). Пустой запрос или пустые
    кандидаты — [] без вызова LLM.
    """
    if not query.strip() or not candidates:
        return []

    if client is None:
        client = get_llm_client()

    result = _call_llm_and_parse(
        client,
        contents=query,
        system_instruction=_build_search_rerank_prompt(query, candidates),
        response_schema=HomeworkSearchRanking,
        model=model,
    )

    known_ids = {candidate["id"] for candidate in candidates}
    ordered: list[int] = []
    seen: set[int] = set()
    for homework_id in result.ordered_ids:
        if homework_id not in known_ids or homework_id in seen:
            continue
        seen.add(homework_id)
        ordered.append(homework_id)

    # Модель вернула только выдуманные id — это мусор, а не «ничего не нашлось»:
    # роутер по этому сигналу откатывается на keyword-порядок. Пустой ответ
    # модели сюда не попадает и остаётся законным «ничего не подходит».
    if not ordered and result.ordered_ids:
        raise LLMParsingError(
            raw_response=str(result.ordered_ids),
            reason="LLM returned only unknown homework ids",
        )
    return ordered


# --- Расписание: текст, таблицы, изображения -------------------------------

def _build_schedule_prompt(
    known_subjects: list[str],
    schedule_mode: str,
    fixed_weekday: int | None = None,
    multiple_sources: bool = False,
) -> str:
    """Системный промпт разбора расписания (текст, таблица или фото).

    `fixed_weekday` (Шаг 19) — режим быстрого заполнения одного дня: бот уже
    знает, какой это день, и просит модель извлечь ВСЕ предметы из сообщения
    без поиска названия дня. День недели всё равно выставляется кодом после
    разбора (`_normalize_parsed_schedule`), чтобы модель не «придумала» другой.

    `multiple_sources` (Шаг 22.1) — в одном запросе несколько частей ОДНОГО
    расписания (фото будней и субботы, чётная/нечётная неделя, таблица + фото).
    Модель должна объединить их в один список, а не разбирать по отдельности.
    """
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

    day_rule = ""
    if fixed_weekday is not None and 0 <= fixed_weekday < len(WEEKDAY_NAMES):
        day_name = WEEKDAY_NAMES[fixed_weekday]
        day_rule = (
            f"Пользователь заполняет расписание строго на конкретный день "
            f"недели: {day_name} (weekday={fixed_weekday}). Название дня в "
            "сообщении может отсутствовать — это нормально. Извлеки ВСЕ "
            "предметы из сообщения (через запятую, с новой строки, списком, "
            "с временем или номерами пар) и для каждого предмета верни "
            "weekday="
            f"{fixed_weekday}. Тип недели (week_type) по-прежнему определяй "
            "по пометкам чётности: 'odd' — нечётная, 'even' — чётная, без "
            "пометки — 'every'. Не добавляй дни и пары, которых нет во входе. "
        )

    sources_rule = ""
    if multiple_sources:
        sources_rule = (
            "ВХОД СОСТОИТ ИЗ НЕСКОЛЬКИХ ЧАСТЕЙ ОДНОГО РАСПИСАНИЯ (несколько "
            "файлов/фото: разные дни, разные листы, будни и суббота, чётная и "
            "нечётная недели). Разбери ВСЕ части и ОБЪЕДИНИ результат в ОДИН "
            "общий список slots. Не возвращай отдельные списки по частям и не "
            "теряй слоты из второй и следующих частей. "
        )

    return (
        "Ты помощник, который извлекает расписание занятий из текста, таблицы "
        "или изображения и возвращает список пар. "
        "Это ПОЛНОЦЕННОЕ университетское расписание, а не список уникальных "
        "предметов: если один и тот же предмет стоит в один день дважды "
        "(1-я и 2-я пара, лекция и практика, разные подгруппы), верни "
        "ОТДЕЛЬНЫЙ слот на КАЖДУЮ пару. Никогда не склеивай две пары одного "
        "предмета в один слот и не выбрасывай «повтор»: в вузе две пары "
        "одного предмета в день — норма. "
        "Поля каждой пары: "
        "weekday — день недели числом: 0 = понедельник, 1 = вторник, "
        "2 = среда, 3 = четверг, 4 = пятница, 5 = суббота, 6 = воскресенье "
        "(название дня в ответ не переноси, только число). "
        "subject — название предмета в каноническом написании (первая буква "
        "заглавная). "
        "week_type — на какой неделе проходит пара: 'every' — каждую неделю; "
        "'odd' — только нечётная неделя (во входе может называться 'нечётная', "
        "'первая', 'верхняя', 'числитель'); 'even' — только чётная ('чётная', "
        "'вторая', 'нижняя', 'знаменатель'). "
        "lesson_number — номер пары в дне целым числом (1, 2, 3…), если он "
        "явно указан во входе (колонка «№», «пара», «1 пара»). "
        "lesson_time — время начала или интервал пары строкой, как во входе, "
        "например '08:00' или '08:00–09:30'. "
        "room — аудитория/кабинет ('305', 'ауд. 12', 'online'). "
        "teacher — преподаватель (фамилия и инициалы), если указан. "
        "СТРОГОЕ ПРАВИЛО: lesson_number, lesson_time, room и teacher заполняй "
        "ТОЛЬКО если эти данные ЯВНО присутствуют в тексте, таблице или на "
        "фото. НИКОГДА не выдумывай время, номера пар, аудитории и фамилии, "
        "не угадывай их по типу предмета и не восстанавливай по порядку строк. "
        "Если данных нет — верни null (или не указывай поле). "
        f"Вот список предметов этой группы: {subjects_text}. "
        "Список — подсказка ТОЛЬКО про написание уже существующего предмета "
        "ТОЙ ЖЕ общности: не сужай предмет до вузовской специализации "
        "('матан' — это 'Математика', а не 'Математический анализ') и не "
        "объединяй разные предметы. Если предмета в списке нет — это "
        "нормально, верни его в разумной короткой форме. "
        f"{sources_rule}"
        f"{day_rule}"
        f"{mode_rule} "
        "Не выдумывай пары: бери только то, что есть во входе. Если во входе "
        "нет ни одного предмета или ни одного дня недели — верни пустой "
        "список slots=[]."
    )


SCHEDULE_IMAGE_INSTRUCTION = (
    "Распознай расписание занятий на этом изображении (фотография доски, "
    "скриншот таблицы или снимок расписания) и верни слоты расписания: день "
    "недели, предмет, тип недели, а также номер пары, время, аудиторию и "
    "преподавателя — но только те, что реально видны на изображении. Если "
    "на изображении нет расписания или не видно ни одного предмета — верни "
    "пустой список slots=[]."
)

# Дописывается к запросу, когда частей несколько: модель видит общий промпт,
# но напоминание про объединение лишним не бывает.
SCHEDULE_MULTI_SOURCE_INSTRUCTION = (
    "Выше и ниже — части ОДНОГО расписания. Разбери все части и верни один "
    "общий список slots без потерь."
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


# Тире в строке времени: любое типографское приводим к короткому «–», а
# пробелы вокруг него убираем — иначе сортировка по lesson_time сравнивала бы
# "08:00 - 09:30" и "08:00–09:30" как разные строки.
_LESSON_TIME_DASH = re.compile(r"\s*[-\u2012\u2013\u2014\u2212]\s*")


def _clean_slot_text(value: str | None) -> str | None:
    """Строковая деталь слота: trim, схлопнутые пробелы, пустое → None.

    Модель часто возвращает `""` вместо `null`; в БД и API пустая строка
    отличалась бы от NULL и ломала сортировку по времени.
    """
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


def _normalize_lesson_time(value: str | None) -> str | None:
    """Время пары: строка без лишних пробелов, тире — единое короткое."""
    cleaned = _clean_slot_text(value)
    if cleaned is None:
        return None
    return _LESSON_TIME_DASH.sub("–", cleaned)


def _normalize_lesson_number(value: int | None) -> int | None:
    """Номер пары 1..20 или None: вне диапазона — считаем, что данных нет."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if 1 <= number <= 20:
        return number
    return None


def _normalize_parsed_schedule(
    parsed: ParsedSchedule,
    schedule_mode: str,
    fixed_weekday: int | None = None,
) -> ParsedSchedule:
    """Привести ответ модели к виду, который можно писать в расписание.

    Гарантии кодом, а не только промптом:
    - слоты с пустым предметом и день вне 0..6 отбрасываются;
    - имя предмета канонизируется (trim + заглавная первая буква);
    - при `fixed_weekday` (Шаг 19) день недели принудительно выставляется
      кодом: пользователь заполняет конкретный день, и галлюцинация модели
      не должна перенести пару на другой день;
    - в режиме `weekly` week_type принудительно становится 'every': иначе
      бэкенд 13.2 всё равно ответит 400 на odd/even, и весь импорт упадёт;
    - детали пары (Шаг 22.1) чистятся: пустые строки → None, номер вне 1..20
      → None, тире в времени нормализуется;
    - дедупликация — ТОЛЬКО точные накладки: два перекрывающихся скриншота
      одного и того же дня дают один слот. Если у слотов нет ни номера, ни
      времени, они неотличимы от двух разных пар, поэтому НЕ схлопываются:
      «Математика, Математика» в один день — это две пары.
    """
    slots: list[ParsedScheduleSlot] = []
    # Ключ точной накладки → уже добавленный слот (нужен, чтобы добрать
    # непустые room/teacher из дубля).
    seen: dict[tuple, ParsedScheduleSlot] = {}

    forced_weekday = (
        fixed_weekday
        if fixed_weekday is not None and 0 <= fixed_weekday <= 6
        else None
    )

    for slot in parsed.slots:
        subject = _canonical_subject(slot.subject)
        if not subject:
            continue
        weekday = forced_weekday if forced_weekday is not None else slot.weekday
        if not 0 <= weekday <= 6:
            continue
        week_type = (
            slot.week_type
            if slot.week_type in ALLOWED_WEEK_TYPES
            else WEEK_TYPE_EVERY
        )
        if schedule_mode == SCHEDULE_MODE_WEEKLY:
            week_type = WEEK_TYPE_EVERY

        lesson_number = _normalize_lesson_number(slot.lesson_number)
        lesson_time = _normalize_lesson_time(slot.lesson_time)
        room = _clean_slot_text(slot.room)
        teacher = _clean_slot_text(slot.teacher)

        if lesson_number is None and lesson_time is None:
            # Нечем отличить две пары одного предмета в один день — значит
            # это и есть две пары. Дубликаты не схлопываем.
            slots.append(
                ParsedScheduleSlot(
                    weekday=weekday,
                    subject=subject,
                    week_type=week_type,
                    lesson_number=lesson_number,
                    lesson_time=lesson_time,
                    room=room,
                    teacher=teacher,
                )
            )
            continue

        key = (
            weekday,
            week_type,
            lesson_number,
            lesson_time,
            subject.casefold(),
        )
        existing = seen.get(key)
        if existing is not None:
            # Точная накладка (один и тот же слот с двух фото): оставляем
            # первый, но добираем детали, которых в нём не было.
            if existing.room is None and room:
                existing.room = room
            if existing.teacher is None and teacher:
                existing.teacher = teacher
            continue

        entry = ParsedScheduleSlot(
            weekday=weekday,
            subject=subject,
            week_type=week_type,
            lesson_number=lesson_number,
            lesson_time=lesson_time,
            room=room,
            teacher=teacher,
        )
        seen[key] = entry
        slots.append(entry)

    return ParsedSchedule(slots=slots)


def _limit_sources_text(text: str) -> str:
    """Общий лимит текста нескольких источников (Шаг 22.1).

    Один файл ограничивается в `_limit_table_text`; здесь тот же предел
    применяется к СУММЕ текста и таблиц в одном запросе, иначе 10 файлов
    по 30 000 символов раздуют промпт сверх лимитов модели.
    """
    if len(text) <= MAX_TABLE_TEXT_LENGTH:
        return text
    logger.warning(
        "Schedule sources text truncated: %s -> %s characters",
        len(text),
        MAX_TABLE_TEXT_LENGTH,
    )
    return text[:MAX_TABLE_TEXT_LENGTH]


def parse_schedule_sources(
    *,
    raw_text: str | None = None,
    extracted_tables: list[tuple[str, str]] | None = None,
    images: list[tuple[bytes, str]] | None = None,
    known_subjects: list[str] | None = None,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    client: genai.Client | None = None,
    model: str | None = None,
    fixed_weekday: int | None = None,
) -> ParsedSchedule:
    """Разобрать расписание из нескольких источников ОДНИМ запросом к LLM.

    `raw_text` — свободный текст или текст таблицы, `extracted_tables` —
    готовые тексты файлов (filename, text), `images` — уже подготовленные
    через `_prepare_image_for_llm` изображения (bytes, mime).

    Все текстовые части склеиваются с заголовком `--- Файл: <filename> ---`,
    изображения идут отдельными частями того же запроса: модель видит ОДНО
    расписание, разложенное по частям, и возвращает единый список слотов.

    Пустой вход (ни текста, ни картинок) — пустой результат без вызова LLM.
    Неподдерживаемый mime/пустые байты картинки — `ValueError` (роутер
    переводит в 400) ещё до платного запроса.
    """
    text_parts: list[str] = []
    if raw_text and raw_text.strip():
        text_parts.append(raw_text.strip())
    for filename, table_text in extracted_tables or []:
        if not (table_text or "").strip():
            continue
        title = (filename or "").strip() or "таблица"
        text_parts.append(f"--- Файл: {title} ---\n{table_text.strip()}")

    combined_text = _limit_sources_text("\n\n".join(text_parts))

    prepared_images: list[tuple[bytes, str]] = []
    for image_bytes, mime_type in images or []:
        normalized_mime = (mime_type or "").strip().lower()
        if normalized_mime not in SUPPORTED_IMAGE_MIME_TYPES:
            raise ValueError(f"Unsupported image mime type: {mime_type!r}")
        if not image_bytes:
            raise ValueError("Image data is empty")
        prepared_images.append((image_bytes, normalized_mime))

    if not combined_text and not prepared_images:
        return ParsedSchedule(slots=[])

    multiple_sources = len(text_parts) + len(prepared_images) > 1
    system_instruction = _build_schedule_prompt(
        known_subjects or [],
        schedule_mode,
        fixed_weekday=fixed_weekday,
        multiple_sources=multiple_sources,
    )

    if prepared_images:
        intro = combined_text or SCHEDULE_IMAGE_INSTRUCTION
        if multiple_sources:
            intro = f"{intro}\n\n{SCHEDULE_MULTI_SOURCE_INSTRUCTION}"
        contents = [
            intro,
            *(
                types.Part.from_bytes(data=data, mime_type=mime)
                for data, mime in prepared_images
            ),
        ]
    else:
        # Текст без картинок уходит строкой, как раньше: контракт
        # `parse_schedule_text` не меняется.
        contents = combined_text

    if client is None:
        client = get_llm_client()

    parsed = _call_llm_and_parse(
        client,
        contents=contents,
        system_instruction=system_instruction,
        response_schema=ParsedSchedule,
        model=model,
    )
    return _normalize_parsed_schedule(
        parsed, schedule_mode, fixed_weekday=fixed_weekday
    )


def parse_schedule_text(
    raw_text: str,
    known_subjects: list[str] | None = None,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    client: genai.Client | None = None,
    model: str | None = None,
    fixed_weekday: int | None = None,
) -> ParsedSchedule:
    """Разобрать расписание из свободного текста или текста таблицы.

    Тонкая обёртка над `parse_schedule_sources` (Шаг 22.1): один источник —
    тот же промпт и тот же разбор, что и у мультифайлового импорта.

    Пустой текст — пустой результат без вызова LLM: просить модель разобрать
    ничего не значит, а платный вызов тратится.

    `fixed_weekday` (Шаг 19) — быстрое заполнение конкретного дня из бота:
    все извлечённые предметы получают этот день недели (промпт просит модель
    вернуть его же, а нормализация выставляет день кодом).
    """
    return parse_schedule_sources(
        raw_text=raw_text,
        known_subjects=known_subjects,
        schedule_mode=schedule_mode,
        client=client,
        model=model,
        fixed_weekday=fixed_weekday,
    )


def _prepare_image_for_llm(
    image_bytes: bytes,
    mime_type: str,
    *,
    max_side: int = MAX_IMAGE_SIDE,
    jpeg_quality: int = IMAGE_JPEG_QUALITY,
    force_reencode: bool = False,
) -> tuple[bytes, str]:
    """Подготовить фото к отправке в Gemini.

    Зачем это нужно (живые сбои):
    - телефонные фото содержат EXIF-ориентацию — без `exif_transpose` Gemini
      читает повёрнутое на 90° изображение и «не видит» таблицу;
    - кадры 4000×3000 весят мегабайты и рискуют таймаутом/413 на стороне API —
      большая сторона ужимается до `MAX_IMAGE_SIDE`;
    - PNG с палитрой/прозрачностью (скриншоты) и CMYK-фото плохо читаются —
      такие режимы конвертируются в RGB на белом фоне и сохраняются в JPEG.

    Возвращает (байты, mime). Битой картинке — `ValueError` → HTTP 400 до
    вызова LLM: платный запрос на нечитаемый файл не нужен.
    """
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        logger.warning(
            "Cannot open image for LLM: mime=%s size=%s error=%s",
            mime_type,
            len(image_bytes),
            exc,
        )
        raise ValueError(f"Broken image file: {exc}") from exc

    original_size = image.size
    image = ImageOps.exif_transpose(image)
    changed = image.size != original_size

    if max(image.size) > max_side:
        image.thumbnail((max_side, max_side))
        changed = True

    if image.mode not in ("RGB", "L"):
        # Прозрачность кладём на белый фон: иначе после конвертации в RGB
        # прозрачные области станут чёрными и текст пропадёт.
        if image.mode in ("RGBA", "LA", "P"):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            image = background
        else:
            image = image.convert("RGB")
        changed = True

    needs_reencode = (
        force_reencode
        or changed
        or len(image_bytes) > IMAGE_REENCODE_THRESHOLD_BYTES
        or mime_type != "image/jpeg"
    )
    if not needs_reencode:
        return image_bytes, mime_type

    buffer = io.BytesIO()
    if image.mode == "L":
        image = image.convert("RGB")
    image.save(buffer, format="JPEG", quality=jpeg_quality, optimize=True)
    prepared = buffer.getvalue()
    logger.info(
        "Image prepared for LLM: %sx%s -> %sx%s pixels, %s -> %s bytes, mime=image/jpeg",
        original_size[0],
        original_size[1],
        image.size[0],
        image.size[1],
        len(image_bytes),
        len(prepared),
    )
    return prepared, "image/jpeg"


def _prepare_image_for_fallback(
    image_bytes: bytes, mime_type: str
) -> tuple[bytes, str]:
    """Ужать фото для резервного провайдера: ~1280 px и JPEG q=75.

    NVIDIA NIM ограничивает размер запроса, а base64 раздувает картинку на
    треть. Поэтому для резерва пережимаем всегда, даже если фото уже JPEG.
    """
    return _prepare_image_for_llm(
        image_bytes,
        mime_type,
        max_side=FALLBACK_MAX_IMAGE_SIDE,
        jpeg_quality=FALLBACK_IMAGE_JPEG_QUALITY,
        force_reencode=True,
    )


def parse_schedule_image(
    image_bytes: bytes,
    mime_type: str,
    known_subjects: list[str] | None = None,
    schedule_mode: str = SCHEDULE_MODE_WEEKLY,
    client: genai.Client | None = None,
    model: str | None = None,
    fixed_weekday: int | None = None,
) -> ParsedSchedule:
    """Распознать расписание на фото/скриншоте.

    Байты и mime_type приходят снаружи (бот в 14.3 сам скачает файл из
    Telegram): llm-слой не знает про Telegram file_id. Всё, что не является
    картинкой поддерживаемого формата, отклоняется сразу — без вызова LLM.

    Перед отправкой изображение нормализуется (`_prepare_image_for_llm`):
    ориентация по EXIF, уменьшение до 1800 px, RGB-JPEG для PNG/CMYK.

    Шаг 22.1: это тонкая обёртка над `parse_schedule_sources` — одиночное
    фото разбирается тем же промптом и тем же путём, что и мультифайловый
    импорт.
    """
    normalized_mime = (mime_type or "").strip().lower()
    if normalized_mime not in SUPPORTED_IMAGE_MIME_TYPES:
        raise ValueError(f"Unsupported image mime type: {mime_type!r}")
    if not image_bytes:
        raise ValueError("Image data is empty")

    image_bytes, normalized_mime = _prepare_image_for_llm(
        image_bytes, normalized_mime
    )

    return parse_schedule_sources(
        images=[(image_bytes, normalized_mime)],
        known_subjects=known_subjects,
        schedule_mode=schedule_mode,
        client=client,
        model=model,
        fixed_weekday=fixed_weekday,
    )


# --- Чтение таблиц: CSV и XLSX --------------------------------------------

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


# Порядок проб кодировок для CSV: Excel на Windows сохраняет либо UTF-8 с BOM,
# либо cp1251, а «Юникод-текст» из Excel — UTF-16 с BOM (0xFF 0xFE).
CSV_ENCODINGS = ("utf-8-sig", "cp1251")
UNICODE_BOMS = (b"\xff\xfe", b"\xfe\xff")


def _has_utf16_bom(file_bytes: bytes) -> bool:
    return file_bytes.startswith(UNICODE_BOMS)


def _decode_csv(file_bytes: bytes) -> str:
    """Декодировать CSV, никогда не поднимая `UnicodeDecodeError` наружу.

    Порядок: UTF-16 (только если есть BOM — иначе utf-16 «успешно» декодирует
    любой чётный набор байтов в мусор), UTF-8 с BOM, cp1251. Если не подошла
    ни одна кодировка, декодируем utf-8 с заменой битых байтов: показать
    расписание с заменённым символом в одном слове лучше, чем отклонить
    весь файл.
    """
    encodings = CSV_ENCODINGS
    if _has_utf16_bom(file_bytes):
        encodings = ("utf-16", *CSV_ENCODINGS)

    for encoding in encodings:
        try:
            return file_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue

    logger.warning(
        "CSV decoded with utf-8/replace: none of %s fit (%s bytes)",
        encodings,
        len(file_bytes),
    )
    return file_bytes.decode("utf-8", errors="replace")


def _detect_csv_delimiter(text: str) -> str:
    """Разделитель CSV: Sniffer, а при его отказе — подсчёт частот.

    `csv.Sniffer` бросает `csv.Error` (НЕ наследник `ValueError`) на
    одностолбцовых таблицах, неравномерных строках и русских Excel-файлах с
    кавычками. Раньше это исключение уходило наружу и давало HTTP 500 на
    реальных файлах — теперь откат на подсчёт `;`, `,`, `\t`.
    """
    sample_lines = [line for line in text.splitlines() if line.strip()][:10]
    sample = "\n".join(sample_lines)
    if sample:
        try:
            return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
        except csv.Error as exc:
            logger.warning(
                "CSV Sniffer failed (%s), falling back to delimiter counting",
                exc,
            )

    counts = {delimiter: sample.count(delimiter) for delimiter in (";", ",", "\t")}
    # При равенстве предпочитаем ";": так выглядят русские Excel-выгрузки.
    best = max(counts, key=lambda delimiter: (counts[delimiter], delimiter == ";"))
    return best if counts[best] else ","


def _read_csv_rows(text: str, delimiter: str) -> list[list[str]]:
    """Прочитать все строки CSV; при сбое парсера — построчный fallback.

    `csv.reader` тоже бросает `csv.Error` (например, «new-line character seen
    in unquoted field» на файлах, где перенос строки внутри значения без
    кавычек). Это не ошибка пользователя, а особенность реальных выгрузок:
    откатываемся на простое деление строк по разделителю.
    """
    try:
        return list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        logger.warning(
            "CSV parser failed (%s), falling back to line splitting by %r",
            exc,
            delimiter,
        )
        return [line.split(delimiter) for line in text.splitlines()]


def _extract_csv_text(file_bytes: bytes) -> str:
    text = _decode_csv(file_bytes)
    rows = _read_csv_rows(text, _detect_csv_delimiter(text))
    return _join_table_rows(rows)


def _format_cell_value(value) -> str:
    """Значение ячейки Excel в текст для промпта.

    Без этого числа выглядели как «3.0», а даты — как порядковый номер дня
    (45000), и Gemini не понимал ни время пары, ни день.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.strftime("%d.%m.%Y")
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, time_type):
        return value.strftime("%H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    # Переносы внутри ячейки склеиваем в пробел: иначе одна пара со списком
    # кабинетов ломает построчный формат таблицы.
    return " ".join(str(value).split())


def _merged_cell_values(worksheet) -> dict[tuple[int, int], tuple[object, bool]]:
    """Значение верхней левой ячейки для каждой ячейки объединённого диапазона.

    Второй элемент значения — «это продолжение горизонтального объединения».
    Вертикальные объединения (день недели на 4–6 пар) повторяем в каждой
    строке: без этого модель теряет дни целиком. Горизонтальные (предмет на
    две подгруппы) внутри одной строки не дублируем — иначе текст выглядит
    как «Математика | Математика».
    """
    values: dict[tuple[int, int], tuple[object, bool]] = {}
    for cell_range in worksheet.merged_cells.ranges:
        anchor = worksheet.cell(
            row=cell_range.min_row, column=cell_range.min_col
        ).value
        for row in range(cell_range.min_row, cell_range.max_row + 1):
            for column in range(cell_range.min_col, cell_range.max_col + 1):
                is_horizontal_continuation = (
                    cell_range.max_col > cell_range.min_col
                    and column > cell_range.min_col
                )
                values[(row, column)] = (anchor, is_horizontal_continuation)
    return values


def _worksheet_rows(worksheet) -> list[list[str]]:
    """Все непустые строки листа с раскрытыми объединёнными ячейками.

    Хвостовые пустые строки/столбцы отбрасываются: реальные файлы Excel
    содержат тысячи пустых отформатированных строк, которые раздувают промпт
    и валят Gemini. Полностью пустые строки пропускаются.
    """
    merged_values = _merged_cell_values(worksheet)
    rows: list[list[str]] = []

    for row_index in range(1, worksheet.max_row + 1):
        cells: list[str] = []
        for column_index in range(1, worksheet.max_column + 1):
            value = worksheet.cell(row=row_index, column=column_index).value
            if value is None:
                merged = merged_values.get((row_index, column_index))
                if merged is not None:
                    value, is_horizontal_continuation = merged
                    if is_horizontal_continuation:
                        # Правая часть горизонтального объединения: повтор
                        # верхней левой ячейки в той же строке не нужен.
                        value = None
            cells.append(_format_cell_value(value))

        # Обрезаем только хвостовые пустые ячейки: позиции колонок внутри
        # строки сохраняются, пустые значения отбросит `_join_table_rows`.
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            rows.append(cells)

    return rows


def _extract_xlsx_text(file_bytes: bytes) -> str:
    """Прочитать XLSX через openpyxl: объединённые ячейки, даты, все листы."""
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    except (
        zipfile.BadZipFile,
        ElementTree.ParseError,
        KeyError,
        InvalidFileException,
        OSError,
        ValueError,
        TypeError,
        IndexError,
    ) as exc:
        logger.warning(
            "Cannot open XLSX workbook: %s: %s (request will be 400, not 500)",
            type(exc).__name__,
            exc,
        )
        raise ValueError(
            "Broken XLSX file: cannot read workbook; resave it in .xlsx or .csv"
        ) from exc

    try:
        sheets: list[tuple[str, str]] = []
        for worksheet in workbook.worksheets:
            text = _join_table_rows(_worksheet_rows(worksheet))
            if text:
                sheets.append((worksheet.title, text))
    except (ElementTree.ParseError, KeyError, ValueError) as exc:
        logger.warning(
            "Cannot read XLSX sheets: %s: %s", type(exc).__name__, exc
        )
        raise ValueError("Broken XLSX file: invalid sheet data") from exc
    finally:
        workbook.close()

    if not sheets:
        raise ValueError("XLSX file contains no data")

    if len(sheets) == 1:
        return sheets[0][1]
    # Заголовок листа нужен только когда листов несколько: иначе модель
    # может склеить два разных расписания подряд в одно.
    return "\n".join(f"--- Лист: {title} ---\n{text}" for title, text in sheets)


def _limit_table_text(text: str) -> str:
    """Ограничить текст таблицы разумным пределом для промпта."""
    if len(text) <= MAX_TABLE_TEXT_LENGTH:
        return text
    logger.warning(
        "Table text truncated: %s -> %s characters",
        len(text),
        MAX_TABLE_TEXT_LENGTH,
    )
    return text[:MAX_TABLE_TEXT_LENGTH]


def extract_text_from_table(file_bytes: bytes, filename: str) -> str:
    """Вытащить текст из CSV/XLSX программно, без обращения к LLM.

    Таблица — детерминированный формат, поэтому она читается кодом (как
    автодедлайн 10.2), а модель получает уже готовый текст: так результат не
    зависит от того, «увидела» ли модель строки и колонки.

    Любая проблема формата — `ValueError` (роутер переводит её в HTTP 400):
    500 на битом или старом файле — это баг сервера, а не пользователя.
    """
    if not file_bytes:
        raise ValueError("Table file is empty")

    extension = _table_extension(filename)
    if extension == ".csv":
        text = _extract_csv_text(file_bytes)
    elif extension == ".xlsx":
        text = _extract_xlsx_text(file_bytes)
    elif (filename or "").strip().lower().endswith(".xls"):
        raise ValueError(
            "Формат .xls не поддерживается, пересохраните файл в .xlsx или .csv"
        )
    else:
        raise ValueError(f"Unsupported table format: {filename!r}")

    if not text.strip():
        raise ValueError("Table contains no text")
    return _limit_table_text(text)
