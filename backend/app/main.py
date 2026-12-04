from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.routers import (
    attachments,
    auth,
    groups,
    homework,
    notifications,
    schedule,
)

# Корень репозитория вычисляем от файла, а не от текущей рабочей директории:
# uvicorn может быть запущен из любой папки, а frontend/ лежит рядом с backend/.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = PROJECT_ROOT / "frontend"

app = FastAPI(title="Miracle API")
app.include_router(auth.router)
app.include_router(homework.router)
app.include_router(attachments.router)
app.include_router(groups.router)
app.include_router(schedule.router)
app.include_router(notifications.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# Mini App — обычная статика без сборщика. `/app` и `/app/` отдают один и тот
# же index.html, поэтому ссылка из бота работает без нормализации пути.
@app.get("/app", include_in_schema=False)
@app.get("/app/", include_in_schema=False)
def webapp_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html", media_type="text/html")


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
