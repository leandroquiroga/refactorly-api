from app.api.dependencies import get_provider_config
from app.infrastructure.llm.openrouter_provider import OpenRouterProvider


def test_openrouter_uses_its_own_key():
    assert get_provider_config("openrouter").api_key == "test-openrouter"


def test_openrouter_disables_reasoning_and_uses_its_url():
    model = OpenRouterProvider(api_key="k", max_tokens=100)._build_chat_model()

    assert model.openai_api_base == "https://openrouter.ai/api/v1"
    assert model.extra_body == {"reasoning": {"enabled": False}}


def test_openrouter_is_listed_with_its_models(client):
    providers = client.get("/api/providers").json()["providers"]

    assert {"name": "openrouter", "models": ["nvidia/nemotron-3.5-lightning:free"]} in providers