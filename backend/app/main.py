import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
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
@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
def webapp_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html", media_type="text/html")


# Токены дизайн-системы лежат в docs/design и остаются единственным
# источником значений. Отдаём файл по URL Mini App, чтобы не копировать его
# в frontend/css и не плодить расхождения.
@app.get("/app/css/tokens.css", include_in_schema=False)
def design_tokens() -> FileResponse:
    return FileResponse(
        PROJECT_ROOT / "docs" / "design" / "tokens.css",
        media_type="text/css",
    )


if (FRONTEND_DIR / "css").is_dir():
    app.mount(
        "/app/css",
        StaticFiles(directory=FRONTEND_DIR / "css"),
        name="webapp-css",
    )

if (FRONTEND_DIR / "js").is_dir():
    app.mount(
        "/app/js",
        StaticFiles(directory=FRONTEND_DIR / "js"),
        name="webapp-js",
    )
