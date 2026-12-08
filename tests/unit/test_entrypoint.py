"""Юнит-тесты единого entrypoint контейнера (Шаг 26.2).

Всё офлайн: подпроцессы, HTTP и сигналы подменяются подделками. Проверяется
сборка команд/окружения, ретраи миграций, healthcheck и супервизор.
"""

from __future__ import annotations

import itertools
import tomllib
from fnmatch import fnmatch
from pathlib import Path
from types import SimpleNamespace

import pytest

import entrypoint
from entrypoint import (
    EntrypointConfig,
    HealthCheckError,
    MigrationError,
    Supervisor,
    bot_disabled_reason,
    build_bot_command,
    build_bot_env,
    build_migration_command,
    build_uvicorn_command,
    build_vk_bot_command,
    load_config,
    run_migrations,
    vk_bot_disabled_reason,
    wait_for_health,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class FakeProcess:
    """Поддельный `Popen`: только то, что нужно супервизору."""

    def __init__(self, returncode: int | None = None, stop_on_terminate: bool = True):
        self.returncode = returncode
        self.stop_on_terminate = stop_on_terminate
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        if self.stop_on_terminate and self.returncode is None:
            self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waited = True
        return self.returncode


def _config(**overrides) -> EntrypointConfig:
    base = dict(
        port="8000",
        run_migrations=True,
        migration_max_retries=3,
        migration_retry_delay=0.01,
        run_bot=True,
        health_wait_timeout=30.0,
        telegram_bot_token="42:TEST",
    )
    base.update(overrides)
    return EntrypointConfig(**base)


# --- Конфигурация ---------------------------------------------------------


def test_load_config_defaults():
    config = load_config({})
    assert config.port == "8000"
    assert config.run_migrations is True
    assert config.migration_max_retries == 5
    assert config.migration_retry_delay == 2.0
    assert config.run_bot is True
    assert config.health_wait_timeout == 30.0
    assert config.telegram_bot_token == ""
    assert config.vk_bot_token == ""
    assert config.vk_group_id == ""


@pytest.mark.parametrize("value", ["0", "false", "no", "FALSE", " off "])
def test_load_config_false_values_disable(value):
    config = load_config({"RUN_MIGRATIONS": value, "RUN_BOT": value})
    assert config.run_migrations is False
    assert config.run_bot is False


def test_load_config_reads_numbers_and_port():
    config = load_config(
        {
            "PORT": "9000",
            "MIGRATION_MAX_RETRIES": "7",
            "MIGRATION_RETRY_DELAY": "1.5",
            "HEALTH_WAIT_TIMEOUT": "12",
            "TELEGRAM_BOT_TOKEN": "token",
        }
    )
    assert config.port == "9000"
    assert config.migration_max_retries == 7
    assert config.migration_retry_delay == 1.5
    assert config.health_wait_timeout == 12.0
    assert config.telegram_bot_token == "token"


def test_bot_disabled_reason():
    assert bot_disabled_reason(_config()) is None
    assert "RUN_BOT" in bot_disabled_reason(_config(run_bot=False))
    assert "TELEGRAM_BOT_TOKEN" in bot_disabled_reason(
        _config(telegram_bot_token="")
    )


def test_vk_bot_disabled_reason():
    assert (
        vk_bot_disabled_reason(
            _config(vk_bot_token="vk-token", vk_group_id="555")
        )
        is None
    )
    assert "RUN_BOT" in vk_bot_disabled_reason(_config(run_bot=False))
    assert "VK_BOT_TOKEN" in vk_bot_disabled_reason(_config(vk_group_id="555"))
    assert "VK_GROUP_ID" in vk_bot_disabled_reason(_config(vk_bot_token="vk-token"))


def test_load_config_reads_vk_settings():
    config = load_config(
        {"VK_BOT_TOKEN": "vk-token", "VK_GROUP_ID": "555"}
    )
    assert config.vk_bot_token == "vk-token"
    assert config.vk_group_id == "555"


# --- Команды и окружение --------------------------------------------------


def test_build_uvicorn_command():
    command = build_uvicorn_command("8080")
    assert command[0] == entrypoint.sys.executable
    assert command[1:3] == ["-m", "uvicorn"]
    assert entrypoint.APP_MODULE in command
    assert "--host" in command and "0.0.0.0" in command
    assert "--port" in command and "8080" in command
    assert "--proxy-headers" in command
    assert "--forwarded-allow-ips=*" in command


def test_build_migration_command_points_to_real_ini():
    command = build_migration_command()
    assert command[0] == entrypoint.sys.executable
    assert command[1:3] == ["-m", "alembic"]
    assert "-c" in command
    assert str(entrypoint.ALEMBIC_INI) in command
    assert command[-2:] == ["upgrade", "head"]
    assert entrypoint.ALEMBIC_INI.is_file()


def test_build_bot_command():
    assert build_bot_command() == [
        entrypoint.sys.executable,
        "-m",
        "bot.main",
    ]


def test_build_vk_bot_command():
    assert build_vk_bot_command() == [
        entrypoint.sys.executable,
        "-m",
        "vk_bot.main",
    ]


class _RecordingSupervisor:
    """Супервизор без циклов: запоминает порядок добавления процессов."""

    def __init__(self, *args, **kwargs) -> None:
        self.started: list[str] = []

    def add(self, name, process) -> None:
        self.started.append(name)

    def supervise(self) -> int:
        return 0


def _patch_run(monkeypatch, config) -> list[str]:
    supervisor = _RecordingSupervisor()
    monkeypatch.setattr(entrypoint, "Supervisor", lambda *a, **k: supervisor)
    monkeypatch.setattr(entrypoint, "_install_signal_handlers", lambda _: None)
    monkeypatch.setattr(entrypoint, "wait_for_health", lambda *a, **k: None)
    monkeypatch.setattr(entrypoint, "load_config", lambda: config)
    monkeypatch.setattr(
        entrypoint,
        "subprocess",
        SimpleNamespace(Popen=lambda *a, **k: FakeProcess()),
    )
    return supervisor.started


def test_run_starts_telegram_and_vk_bots(monkeypatch):
    started = _patch_run(
        monkeypatch,
        _config(
            run_migrations=False,
            vk_bot_token="vk-token",
            vk_group_id="555",
        ),
    )

    assert entrypoint.run() == 0
    assert started == ["uvicorn", "bot", "vk_bot"]


def test_run_skips_vk_bot_without_token_or_group(monkeypatch):
    started = _patch_run(monkeypatch, _config(run_migrations=False))

    assert entrypoint.run() == 0
    assert started == ["uvicorn", "bot"]


def test_build_bot_env_sets_loopback_by_default():
    env = build_bot_env({}, port="8000")
    assert env["BACKEND_URL"] == "http://127.0.0.1:8000"


def test_build_bot_env_uses_custom_port():
    env = build_bot_env({}, port="9100")
    assert env["BACKEND_URL"] == "http://127.0.0.1:9100"


def test_build_bot_env_keeps_explicit_override():
    env = build_bot_env({"BACKEND_URL": "https://api.example.com"}, port="8000")
    assert env["BACKEND_URL"] == "https://api.example.com"


def test_build_bot_env_copies_other_variables():
    env = build_bot_env({"TELEGRAM_BOT_TOKEN": "secret"}, port="8000")
    assert env["TELEGRAM_BOT_TOKEN"] == "secret"


# --- Миграции -------------------------------------------------------------


def test_run_migrations_success_first_attempt():
    calls = []

    def runner(command, cwd=None):
        calls.append((command, cwd))
        return SimpleNamespace(returncode=0)

    run_migrations(_config(), runner=runner, sleep=lambda _s: None)
    assert len(calls) == 1
    assert calls[0][1] == str(entrypoint.PROJECT_ROOT)


def test_run_migrations_retries_then_succeeds():
    results = [SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]
    sleeps = []

    def runner(command, cwd=None):
        return results.pop(0)

    run_migrations(
        _config(migration_max_retries=3),
        runner=runner,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    assert results == []
    assert sleeps == [0.01]


def test_run_migrations_raises_after_exhaustion():
    calls = []
    sleeps = []

    def runner(command, cwd=None):
        calls.append(1)
        return SimpleNamespace(returncode=2)

    with pytest.raises(MigrationError):
        run_migrations(
            _config(migration_max_retries=3),
            runner=runner,
            sleep=lambda seconds: sleeps.append(seconds),
        )
    assert len(calls) == 3
    # Пауза между попытками, но не после последней.
    assert sleeps == [0.01, 0.01]


# --- Healthcheck ----------------------------------------------------------


def test_wait_for_health_succeeds_after_retries():
    process = FakeProcess(returncode=None)
    probes = itertools.count()

    def probe(port):
        return next(probes) >= 2

    monotonic = iter([0, 0, 0, 0, 0, 0, 0, 0])
    wait_for_health(
        "8000",
        30.0,
        process,
        probe=probe,
        sleep=lambda _s: None,
        monotonic=lambda: next(monotonic),
    )


def test_wait_for_health_aborts_when_process_died():
    process = FakeProcess(returncode=1)
    probes = []

    with pytest.raises(HealthCheckError):
        wait_for_health(
            "8000",
            30.0,
            process,
            probe=lambda port: probes.append(port) or False,
            sleep=lambda _s: None,
            monotonic=lambda: 0.0,
        )
    assert probes == []


def test_wait_for_health_times_out():
    process = FakeProcess(returncode=None)
    ticks = itertools.count()

    with pytest.raises(HealthCheckError):
        wait_for_health(
            "8000",
            3.0,
            process,
            probe=lambda port: False,
            sleep=lambda _s: None,
            monotonic=lambda: next(ticks),
        )


# --- Супервизор -----------------------------------------------------------


def test_supervisor_stops_other_child_when_one_dies():
    uvicorn = FakeProcess(returncode=None)
    bot = FakeProcess(returncode=7)
    supervisor = Supervisor(
        sleep=lambda _s: None, monotonic=lambda: 0.0, poll_interval=0.0
    )
    supervisor.add("uvicorn", uvicorn)
    supervisor.add("bot", bot)

    assert supervisor.supervise() == 1
    assert uvicorn.terminated is True


def test_supervisor_returns_zero_on_stop_signal():
    uvicorn = FakeProcess(returncode=None)
    bot = FakeProcess(returncode=None)
    supervisor = Supervisor(
        sleep=lambda _s: None, monotonic=lambda: 0.0, poll_interval=0.0
    )
    supervisor.add("uvicorn", uvicorn)
    supervisor.add("bot", bot)

    supervisor.request_stop()
    assert supervisor.supervise() == 0
    assert uvicorn.terminated is True
    assert bot.terminated is True


def test_supervisor_kills_process_that_ignores_terminate():
    stubborn = FakeProcess(returncode=None, stop_on_terminate=False)
    supervisor = Supervisor(
        terminate_timeout=1.0,
        poll_interval=0.5,
        sleep=lambda _s: None,
        monotonic=itertools.count(step=0.5).__next__,
    )
    supervisor.add("uvicorn", stubborn)
    supervisor.request_stop()

    assert supervisor.supervise() == 0
    assert stubborn.terminated is True
    assert stubborn.killed is True


def test_supervisor_does_not_touch_already_exited_child():
    exited = FakeProcess(returncode=0)
    supervisor = Supervisor(sleep=lambda _s: None, monotonic=lambda: 0.0)
    supervisor.add("uvicorn", exited)
    supervisor.stop_all()
    assert exited.terminated is False


# --- Структурные проверки артефактов деплоя -------------------------------


def test_dockerfile_structure():
    content = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12-slim" in content
    assert "WORKDIR /app" in content
    assert "COPY requirements.txt" in content
    assert "COPY backend" in content
    assert "COPY bot" in content
    assert "COPY frontend" in content
    assert "COPY entrypoint.py" in content
    assert "useradd" in content and "appuser" in content
    assert "USER appuser" in content
    assert "EXPOSE 8000" in content
    assert 'CMD ["python", "entrypoint.py"]' in content
    assert "storage/attachments" in content


def test_dockerignore_excludes_sensitive_and_local_files():
    lines = {
        line.strip()
        for line in (PROJECT_ROOT / ".dockerignore")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    }
    for expected in (".env", ".venv", "labs", "референс.png", "tests", "storage"):
        assert expected in lines


def test_dockerfile_copies_vk_bot_and_dockerignore_allows_it():
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    for package in ("backend", "bot", "vk_bot", "frontend"):
        assert f"COPY {package} ./{package}" in dockerfile
    assert "COPY entrypoint.py ./entrypoint.py" in dockerfile

    patterns = [
        line.strip()
        for line in (PROJECT_ROOT / ".dockerignore")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    excluded = [
        pattern
        for pattern in patterns
        if not pattern.startswith("!") and fnmatch("vk_bot", pattern)
    ]
    assert excluded == []


def test_railway_toml_is_valid_and_has_healthcheck():
    with (PROJECT_ROOT / "railway.toml").open("rb") as handle:
        data = tomllib.load(handle)
    assert data["build"]["builder"] == "DOCKERFILE"
    assert data["build"]["dockerfilePath"] == "Dockerfile"
    assert data["deploy"]["healthcheckPath"] == "/health"
    assert data["deploy"]["restartPolicyType"] == "ON_FAILURE"


def test_deploy_doc_mentions_key_variables():
    content = (PROJECT_ROOT / "DEPLOY.md").read_text(encoding="utf-8")
    for name in (
        "DATABASE_URL",
        "TELEGRAM_BOT_TOKEN",
        "GOOGLE_API_KEY",
        "AUTH_SECRET",
        "INTERNAL_API_SECRET",
        "WEBAPP_DEV_MODE",
        "WEBAPP_URL",
        "STORAGE_BACKEND",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
    ):
        assert name in content, name
    assert "/health" in content
