"""Единая точка входа контейнера Miracle (Railway / Docker).

Скрипт последовательно:
1. применяет Alembic-миграции (с ретраями — Postgres на хостинге может
   стартовать позже контейнера);
2. запускает FastAPI через uvicorn;
3. ждёт готовности `/health`;
4. запускает Telegram-бота (если задан токен и он не отключён);
5. запускает VK-бота на Groups Long Poll (если заданы токен и ID сообщества);
6. присматривает за дочерними процессами и корректно гасит их по SIGTERM.

Логика вынесена в чистые функции, чтобы её можно было проверить юнит-тестами
без Docker, сети и реальных сигналов (см. `tests/unit/test_entrypoint.py`).
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("miracle.entrypoint")

# Корень репозитория — относительно файла, а не текущей директории: контейнер
# и локальный запуск дают одинаковый результат.
PROJECT_ROOT = Path(__file__).resolve().parent
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"

# Точки входа подпроцессов (модули запускаются через sys.executable -m).
APP_MODULE = "backend.app.main:app"
BOT_MODULE = "bot.main"
VK_BOT_MODULE = "vk_bot.main"

# Имя переменной URL бэкенда для бота (см. bot/config.py).
BOT_BACKEND_URL_ENV = "BACKEND_URL"
TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
VK_BOT_TOKEN_ENV = "VK_BOT_TOKEN"
VK_GROUP_ID_ENV = "VK_GROUP_ID"

# Значения, отключающие булеву настройку.
_FALSE_VALUES = {"0", "false", "no", "off"}


class MigrationError(RuntimeError):
    """Все попытки `alembic upgrade head` исчерпаны."""


class HealthCheckError(RuntimeError):
    """API не поднялся за отведённое время или процесс умер."""


@dataclass(frozen=True)
class EntrypointConfig:
    """Параметры запуска, прочитанные из окружения."""

    port: str
    run_migrations: bool
    migration_max_retries: int
    migration_retry_delay: float
    run_bot: bool
    health_wait_timeout: float
    telegram_bot_token: str
    vk_bot_token: str = ""
    vk_group_id: str = ""


def _env_bool(environ: dict[str, str], name: str, default: bool = True) -> bool:
    """Разобрать булеву переменную окружения.

    Пустая строка не считается выключением — только явные `0/false/no/off`.
    """
    raw = environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value == "":
        return default
    return value not in _FALSE_VALUES


def load_config(environ: dict[str, str] | None = None) -> EntrypointConfig:
    """Собрать `EntrypointConfig` из окружения (без побочных эффектов)."""
    env = os.environ if environ is None else environ
    return EntrypointConfig(
        port=env.get("PORT", "8000"),
        run_migrations=_env_bool(env, "RUN_MIGRATIONS", default=True),
        migration_max_retries=int(env.get("MIGRATION_MAX_RETRIES", "5")),
        migration_retry_delay=float(env.get("MIGRATION_RETRY_DELAY", "2.0")),
        run_bot=_env_bool(env, "RUN_BOT", default=True),
        health_wait_timeout=float(env.get("HEALTH_WAIT_TIMEOUT", "30.0")),
        telegram_bot_token=env.get(TELEGRAM_TOKEN_ENV, ""),
        vk_bot_token=env.get(VK_BOT_TOKEN_ENV, ""),
        vk_group_id=env.get(VK_GROUP_ID_ENV, ""),
    )


def bot_disabled_reason(config: EntrypointConfig) -> str | None:
    """Причина, по которой бот не запускается, или `None`, если запускается."""
    if not config.run_bot:
        return "RUN_BOT is disabled"
    if not config.telegram_bot_token.strip():
        return "TELEGRAM_BOT_TOKEN is empty"
    return None


def vk_bot_disabled_reason(config: EntrypointConfig) -> str | None:
    """Причина, по которой VK-бот не запускается, или `None`.

    VK-бот — необязательный третий процесс: без токена/ID сообщества
    контейнер продолжает работать с Telegram-ботом и API.
    """
    if not config.run_bot:
        return "RUN_BOT is disabled"
    if not config.vk_bot_token.strip():
        return "VK_BOT_TOKEN is empty"
    if not config.vk_group_id.strip():
        return "VK_GROUP_ID is empty"
    return None


def build_migration_command() -> list[str]:
    """Команда Alembic с явным `-c` на фактический alembic.ini."""
    return [
        sys.executable,
        "-m",
        "alembic",
        "-c",
        str(ALEMBIC_INI),
        "upgrade",
        "head",
    ]


def build_uvicorn_command(port: str) -> list[str]:
    """Команда FastAPI за reverse proxy Railway."""
    return [
        sys.executable,
        "-m",
        "uvicorn",
        APP_MODULE,
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
        "--proxy-headers",
        "--forwarded-allow-ips=*",
    ]


def build_bot_command() -> list[str]:
    """Команда Telegram-бота."""
    return [sys.executable, "-m", BOT_MODULE]


def build_vk_bot_command() -> list[str]:
    """Команда VK-бота (Groups Long Poll)."""
    return [sys.executable, "-m", VK_BOT_MODULE]


def build_bot_env(
    environ: dict[str, str] | None = None, port: str = "8000"
) -> dict[str, str]:
    """Окружение бота: локальный URL бэкенда, если он не задан явно."""
    env = dict(os.environ if environ is None else environ)
    if not env.get(BOT_BACKEND_URL_ENV):
        env[BOT_BACKEND_URL_ENV] = f"http://127.0.0.1:{port}"
    return env


def run_migrations(
    config: EntrypointConfig,
    *,
    runner=subprocess.run,
    sleep=time.sleep,
) -> None:
    """Применить миграции с повторами; бросить `MigrationError` при провале."""
    command = build_migration_command()
    attempts = max(1, config.migration_max_retries)
    for attempt in range(1, attempts + 1):
        logger.info(
            "Running migrations (attempt %s/%s): %s",
            attempt,
            attempts,
            " ".join(command),
        )
        result = runner(command, cwd=str(PROJECT_ROOT))
        if result.returncode == 0:
            logger.info("Migrations applied successfully")
            return
        logger.warning(
            "Migration attempt %s/%s failed with code %s",
            attempt,
            attempts,
            result.returncode,
        )
        if attempt < attempts:
            sleep(config.migration_retry_delay)
    raise MigrationError(
        f"alembic upgrade head failed after {attempts} attempt(s)"
    )


def _probe_health(port: str) -> bool:
    """Один HTTP-запрос к `/health`; `True` только при статусе 200."""
    url = f"http://127.0.0.1:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_for_health(
    port: str,
    timeout: float,
    process,
    *,
    probe=_probe_health,
    sleep=time.sleep,
    monotonic=time.monotonic,
) -> None:
    """Дождаться HTTP 200 от `/health` или упасть с `HealthCheckError`.

    Если процесс uvicorn умер раньше — прерываемся сразу, не тратя таймаут.
    """
    deadline = monotonic() + timeout
    while True:
        if process.poll() is not None:
            raise HealthCheckError(
                f"uvicorn exited with code {process.returncode} before healthcheck"
            )
        if probe(port):
            logger.info("API is healthy on port %s", port)
            return
        if monotonic() >= deadline:
            raise HealthCheckError(
                f"API did not become healthy within {timeout} s"
            )
        sleep(1.0)


class Supervisor:
    """Присмотр за дочерними процессами и корректное завершение.

    Тестируется на поддельных процессах: достаточно `poll`, `terminate`,
    `kill` и `wait`.
    """

    def __init__(
        self,
        *,
        terminate_timeout: float = 10.0,
        poll_interval: float = 0.1,
        sleep=time.sleep,
        monotonic=time.monotonic,
    ) -> None:
        self.terminate_timeout = terminate_timeout
        self.poll_interval = poll_interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._children: list[tuple[str, object]] = []
        self._stop_requested = False

    def add(self, name: str, process) -> None:
        self._children.append((name, process))

    def request_stop(self, signum=None, frame=None) -> None:
        """Обработчик SIGTERM/SIGINT: только выставляет флаг."""
        logger.info("Received stop signal (%s)", signum)
        self._stop_requested = True

    def _terminate(self, name: str, process) -> None:
        if process.poll() is not None:
            return
        logger.info("Stopping %s (terminate)", name)
        process.terminate()
        deadline = self._monotonic() + self.terminate_timeout
        while self._monotonic() < deadline:
            if process.poll() is not None:
                return
            self._sleep(self.poll_interval)
        logger.warning("Process %s did not stop in time, killing", name)
        process.kill()
        try:
            process.wait(timeout=5)
        except Exception:  # noqa: BLE001 — kill уже отправлен
            pass

    def stop_all(self) -> None:
        """Остановить детей в обратном порядке регистрации (бот, затем uvicorn)."""
        for name, process in reversed(self._children):
            self._terminate(name, process)

    def supervise(self) -> int:
        """Блокирующий цикл: `0` при сигнале, ненулевой код при падении ребёнка."""
        while True:
            if self._stop_requested:
                self.stop_all()
                return 0
            for name, process in self._children:
                code = process.poll()
                if code is not None:
                    logger.error(
                        "Child process %s exited unexpectedly with code %s",
                        name,
                        code,
                    )
                    self.stop_all()
                    return 1
            self._sleep(self.poll_interval)


def _install_signal_handlers(supervisor: Supervisor) -> None:
    """Повесить обработчик на SIGTERM/SIGINT, где это поддерживается."""
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(signum, supervisor.request_stop)
        except (ValueError, OSError):  # pragma: no cover — не главный поток
            logger.warning("Cannot install handler for signal %s", signum)


def run() -> int:
    """Полный сценарий запуска контейнера. Возвращает код выхода."""
    config = load_config()

    if config.run_migrations:
        try:
            run_migrations(config)
        except MigrationError as exc:
            logger.error("%s", exc)
            return 1
    else:
        logger.warning("RUN_MIGRATIONS is disabled; skipping migrations")

    supervisor = Supervisor()
    _install_signal_handlers(supervisor)

    logger.info("Starting uvicorn on port %s", config.port)
    uvicorn_process = subprocess.Popen(
        build_uvicorn_command(config.port), cwd=str(PROJECT_ROOT)
    )
    supervisor.add("uvicorn", uvicorn_process)

    try:
        wait_for_health(config.port, config.health_wait_timeout, uvicorn_process)
    except HealthCheckError as exc:
        logger.error("%s", exc)
        supervisor.stop_all()
        return 1

    reason = bot_disabled_reason(config)
    if reason is not None:
        logger.warning("Telegram bot is not started: %s", reason)
    else:
        logger.info("Starting Telegram bot")
        bot_process = subprocess.Popen(
            build_bot_command(),
            cwd=str(PROJECT_ROOT),
            env=build_bot_env(port=config.port),
        )
        supervisor.add("bot", bot_process)

    vk_reason = vk_bot_disabled_reason(config)
    if vk_reason is not None:
        logger.info("VK bot is not started: %s", vk_reason)
    else:
        logger.info("Starting VK bot")
        vk_bot_process = subprocess.Popen(
            build_vk_bot_command(),
            cwd=str(PROJECT_ROOT),
            env=build_bot_env(port=config.port),
        )
        supervisor.add("vk_bot", vk_bot_process)

    return supervisor.supervise()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    sys.exit(run())


if __name__ == "__main__":
    main()
