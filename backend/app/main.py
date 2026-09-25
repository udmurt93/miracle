from fastapi import FastAPI

app = FastAPI(title="Miracle API")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
