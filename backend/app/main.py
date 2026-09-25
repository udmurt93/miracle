from fastapi import FastAPI

from backend.app.routers import homework

app = FastAPI(title="Miracle API")
app.include_router(homework.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
