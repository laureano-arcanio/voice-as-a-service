"""El LLM propio tal como lo arma la plataforma (app/runtime.py), para los dorados de test_llm_dialect.py."""
from app.llm.client import LLMClient
from app.llm.spec import env_spec


def local_client() -> LLMClient:
    return LLMClient(env_spec())
