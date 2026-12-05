from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openrouter_api_key: str = ""
    openrouter_embed_model: str = "qwen/qwen3-embedding-8b"
    # Changing the model or dimensions requires `python scripts/reindex_kb.py`
    embed_dimensions: int = 1024
    openrouter_chat_model: str = "google/gemini-3.1-flash-lite"
    openrouter_http_referer: str = "http://localhost:8000"
    openrouter_app_title: str = "Team Knowledge Base"

    retrieval_top_k: int = 10
    retrieval_min_score: float = 0.45

    chunk_target_chars: int = 900
    chunk_max_chars: int = 1500

    import_concurrency: int = 8
    embed_batch_size: int = 32

    max_title_length: int = 200
    max_text_length: int = 200000
    max_question_length: int = 2000

    database_path: str = "data/kb.db"

    @property
    def db_path(self) -> Path:
        path = Path(self.database_path)
        if not path.is_absolute():
            path = ROOT_DIR / path
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()
