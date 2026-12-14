import hashlib
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.db import get_db
from backend.app.routers import (
    attachments,
    auth,
    groups,
    homework,
    notifications,
    schedule,
)

logger = logging.getLogger("miracle.api.health")

# Корень репозитория вычисляем от файла, а не от текущей рабочей директории:
# uvicorn может быть запущен из любой папки, а frontend/ лежит рядом с backend/.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = PROJECT_ROOT / "frontend"
TOKENS_PATH = PROJECT_ROOT / "docs" / "design" / "tokens.css"


def _compute_asset_version() -> str:
    """Короткий хэш содержимого Mini App для URL-версии ассетов.

    Считается при старте процесса из реальных файлов в образе, поэтому любая
    правка frontend/ или токенов автоматически меняет путь `/app/v/<версия>/…`.
    """
    digest = hashlib.sha256()
    files: list[Path] = []
    if FRONTEND_DIR.is_dir():
        files.extend(p for p in FRONTEND_DIR.rglob("*") if p.is_file())
    if TOKENS_PATH.is_file():
        files.append(TOKENS_PATH)
    for path in sorted(files):
        digest.update(path.relative_to(PROJECT_ROOT).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


ASSET_VERSION = _compute_asset_version()

app = FastAPI(title="Miracle API")


@app.middleware("http")
async def webapp_cache_control(request: Request, call_next):
    """Mini App не должен залипать в кэше Telegram/VK WebView.

    Без Cache-Control клиент имеет право не перепроверять статику, и после
    редеплоя пользователь видит старый HTML/JS. `no-cache` заставляет браузер
    каждый раз сверяться по ETag/Last-Modified (неизменённые файлы получают
    304 и не скачиваются заново).
    """
    response = await call_next(request)
    path = request.url.path
    if path in {"/app", "/app/"} or path.startswith("/app/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.include_router(auth.router)
app.include_router(homework.router)
app.include_router(attachments.router)
app.include_router(groups.router)
app.include_router(schedule.router)
app.include_router(notifications.router)


@app.get("/health")
def health(session: Session = Depends(get_db)):
    """Лёгкий healthcheck: процесс жив И БД отвечает на `SELECT 1`.

    Railway (и любой балансировщик) должен видеть 503, пока БД недоступна:
    иначе трафик идёт в инстанс, который не может обслужить запросы.
    """
    try:
        session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 — любой сбой БД = 503, а не 500
        logger.exception("Healthcheck failed: database is unavailable")
        return JSONResponse(
            status_code=503,
            content={"status": "error", "detail": "database unavailable"},
        )
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    """Корень сайта → Mini App: чтобы домен не отдавал 404.

    307 сохраняет метод и явно сообщает клиенту, что это временный редирект
    на приложение, а не отдельная страница.
    """
    return RedirectResponse(url="/app", status_code=307)


# Mini App — обычная статика без сборщика. `/app` и `/app/` отдают один и тот
# же index.html, поэтому ссылка из бота работает без нормализации пути.
# Ссылки на CSS/JS подставляются с версией в пути: даже если Telegram/VK
# WebView закэшировал старые модули без Cache-Control, новый URL заставит
# скачать их заново. Относительные import внутри JS остаются в том же
# версионном префиксе, поэтому обновляется вся граф-модулей целиком.
@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
def webapp_index() -> HTMLResponse:
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace(
        'href="/app/css/', f'href="/app/v/{ASSET_VERSION}/css/'
    ).replace(
        'src="/app/js/', f'src="/app/v/{ASSET_VERSION}/js/'
    )
    return HTMLResponse(html)


# Токены дизайн-системы лежат в docs/design и остаются единственным
# источником значений. Отдаём файл по URL Mini App, чтобы не копировать его
# в frontend/css и не плодить расхождения.
@app.get("/app/css/tokens.css", include_in_schema=False)
@app.get(f"/app/v/{ASSET_VERSION}/css/tokens.css", include_in_schema=False)
def design_tokens() -> FileResponse:
    return FileResponse(TOKENS_PATH, media_type="text/css")


if (FRONTEND_DIR / "css").is_dir():
    app.mount(
        "/app/css",
        StaticFiles(directory=FRONTEND_DIR / "css"),
        name="webapp-css",
    )
    app.mount(
        f"/app/v/{ASSET_VERSION}/css",
        StaticFiles(directory=FRONTEND_DIR / "css"),
        name="webapp-css-versioned",
    )

if (FRONTEND_DIR / "js").is_dir():
    app.mount(
        "/app/js",
        StaticFiles(directory=FRONTEND_DIR / "js"),
        name="webapp-js",
    )
    app.mount(
        f"/app/v/{ASSET_VERSION}/js",
        StaticFiles(directory=FRONTEND_DIR / "js"),
        name="webapp-js-versioned",
    )
