from google import genai
from google.genai import types

from backend.app.config import settings

# Таймаут HTTP-запроса к Gemini. google-genai по умолчанию ждёт ответа без
# ограничения, а бот рвёт соединение через 60 с (bot/api_client.py): без этого
# зависший вызов занимал воркер uvicorn и пользователь видел только
# «сервис недоступен».
LLM_REQUEST_TIMEOUT_MS = 60_000


def get_llm_client() -> genai.Client:
    """Create a Google GenAI client using GOOGLE_API_KEY.

    Тонкая фабрика: ключ и таймаут — единственное, что здесь настраивается.
    """
    if not settings.google_api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")
    return genai.Client(
        api_key=settings.google_api_key,
        http_options=types.HttpOptions(timeout=LLM_REQUEST_TIMEOUT_MS),
    )
