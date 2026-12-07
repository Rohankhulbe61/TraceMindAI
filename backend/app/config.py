"""Application settings and configuration for TraceMind AI."""

from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TRACEMIND_",
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TraceMind AI"
    env: str = "development"
    db_url: str = f"sqlite:///{(BASE_DIR / 'tracemind.db').as_posix()}"
    upload_dir: str = str(BASE_DIR / "uploads")
    max_file_size_mb: int = 25
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174"

    # AI & Correlation defaults
    embedding_model: str = "all-MiniLM-L6-v2"
    spacy_model: str = "en_core_web_sm"
    weight_semantic: float = 0.45
    weight_entity: float = 0.35
    weight_temporal: float = 0.20
    correlation_threshold: float = 0.38

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def originals_dir(self) -> Path:
        return Path(self.upload_dir) / "originals"

    @property
    def working_dir(self) -> Path:
        return Path(self.upload_dir) / "working"

    @property
    def reports_dir(self) -> Path:
        return BASE_DIR / "reports_output"


settings = Settings()
