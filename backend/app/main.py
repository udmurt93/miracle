from fastapi import FastAPI

from backend.app.routers import attachments, auth, groups, homework, schedule

app = FastAPI(title="Miracle API")
app.include_router(auth.router)
app.include_router(homework.router)
app.include_router(attachments.router)
app.include_router(groups.router)
app.include_router(schedule.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
