from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/support"

    # --- RAG ---
    embed_model: str = "BAAI/bge-small-en-v1.5"  # 384-dim
    embed_dim: int = 384
    gate_tau: float = 0.58  # placeholder; tuned from the eval sweep (EVAL-GATE)
    retrieve_k: int = 8

    # --- LLM providers (model ids change often: verify on each dashboard) ---
    groq_api_key: str = ""
    gemini_api_key: str = ""
    groq_model_primary: str = "llama-3.3-70b-versatile"
    groq_model_small: str = "llama-3.1-8b-instant"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    gemini_model: str = "gemini-2.0-flash"
    rate_chat_per_min: int = 20      # per IP; 0 disables
    rate_session_per_min: int = 10   # per IP
    daily_turn_budget: int = 1500    # global; 0 disables
    trust_proxy: bool = False        # honour X-Forwarded-For (set on HF Spaces / behind a proxy)
    stt_model: str = "whisper-large-v3-turbo"
    stt_timeout_s: float = 15.0
    local_llm_model: str = ""        # e.g. "llama3.1:8b" -> use a local OpenAI-compatible server (Ollama), no account needed
    local_llm_base_url: str = "http://localhost:11434/v1"
    llm_base_url_override: str = ""  # point at the mock LLM in tests / load tests

    llm_first_token_timeout: float = 12.0
    llm_total_timeout: float = 40.0
    llm_max_retries: int = 2
    backoff_base: float = 0.5
    backoff_cap: float = 8.0
    max_retry_after: float = 10.0  # a longer Retry-After means: don't wait, fall over
    max_tokens: int = 700
    cooldown_s: float = 30.0  # provider penalty after server/timeout/connection failures
    cooldown_rate_limit_s: float = 60.0  # ...after a (non-daily) 429

    # --- agent ---
    verify_answers: bool = True  # secondary grounding check on every final answer
    summary_trigger: int = 30  # fold older messages into a rolling summary beyond this many
    max_tool_iters: int = 6
    max_same_tool_calls: int = 2
    history_window: int = 20
    tool_timeout: float = 5.0
    tool_latency_scale: float = 1.0  # 0 in tests
    max_message_chars: int = 2000

    # --- sessions / transport ---
    session_secret: str = "dev-only-secret-change-me"
    token_ttl_s: int = 7 * 24 * 3600
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3100,http://127.0.0.1:3100"
    chaos_enabled: bool = True
    stream_grace_s: float = 15.0  # keep a turn alive this long after the client drops (resume window)
    heartbeat_s: float = 15.0
    db_pool_size: int = 5


settings = Settings()
