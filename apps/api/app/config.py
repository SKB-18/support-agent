from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../../.env", ".env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/support"
    embed_model: str = "BAAI/bge-small-en-v1.5"  # 384-dim
    embed_dim: int = 384
    # Gate threshold: placeholder until tuned from the eval sweep (Day 3).
    gate_tau: float = 0.45
    retrieve_k: int = 8


settings = Settings()
