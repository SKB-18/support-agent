from app.config import Settings
from app.providers import build_providers


def test_no_keys_no_providers():
    assert build_providers(Settings(_env_file=None, groq_api_key="", gemini_api_key="", local_llm_model="", llm_base_url_override="")) == []


def test_local_model_adds_a_keyless_provider_last():
    s = Settings(_env_file=None, groq_api_key="g", gemini_api_key="", local_llm_model="llama3.1:8b", llm_base_url_override="")
    names = [p.name for p in build_providers(s)]
    assert names[-1] == "local" and names[0] == "groq-70b"


def test_local_only():
    (p,) = build_providers(Settings(_env_file=None, groq_api_key="", gemini_api_key="", local_llm_model="m", llm_base_url_override=""))
    assert (p.name, p.model, p.base_url.endswith("/v1")) == ("local", "m", True)
