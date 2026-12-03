"""Application settings, loaded from environment / .env (never hardcode model names)."""
import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    google_api_key: str | None = None
    groq_api_key: str | None = None
    models_config_path: Path = ROOT / "models.yaml"
    data_dir: Path = ROOT / "data"
    max_concurrent_llm_calls: int = 3
    max_upload_bytes: int = 20 * 1024 * 1024
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    # LangChain provider clients read keys from the process environment, not from our settings.
    for name, value in (("GOOGLE_API_KEY", settings.google_api_key),
                        ("GROQ_API_KEY", settings.groq_api_key)):
        if value:
            os.environ.setdefault(name, value)
    return settings
