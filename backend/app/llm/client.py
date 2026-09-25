from google import genai

from backend.app.config import settings


def get_llm_client() -> genai.Client:
    """Create a Google GenAI client using GOOGLE_API_KEY.

    Extraction/business logic is intentionally not implemented yet; this is a
    thin factory that later steps will build on.
    """
    if not settings.google_api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")
    return genai.Client(api_key=settings.google_api_key)
