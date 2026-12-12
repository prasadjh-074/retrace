from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RETRACE_", env_file=".env", extra="ignore")

    database_url: str
    signing_key: SecretStr
    redis_url: str = "redis://127.0.0.1:6379/0"
    s3_endpoint: str = "http://127.0.0.1:9000"
    s3_bucket: str = "retrace-private"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    device: Literal["auto", "mps", "cpu"] = "auto"
    translation_mode: Literal["grounded", "marian"] = "grounded"
    visual_enabled: bool = True
    region_features: bool = False
    ocr_enabled: bool = True
    retention_days: int = Field(90, ge=1, le=730)
    evidence_days: int = Field(45, ge=1, le=365)
    session_hours: int = Field(12, ge=1, le=48)
    snapshot_dir: Path = Path("runtime/indexes")
    artifact_dir: Path = Path("experiments")
    acceptance_policy_path: Path | None = None
    ranker_dir: Path | None = None
    ranking_weights: dict[str, float] = {}
    candidate_k: int = Field(50, ge=5, le=150)
    main_refine_k: int = Field(0, ge=0, le=1600)
    faiss_threads: int = Field(2, ge=1, le=16)
    metrics_token: SecretStr | None = None
    stream_prefix: str = "retrace"
    smtp_host: str | None = None
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_sender: str | None = None
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    metrics_port: int = Field(9101, ge=1, le=65535)
    metrics_bind: str = "127.0.0.1"

    @field_validator("signing_key")
    @classmethod
    def sufficient_key(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("Use at least 32 characters from a secure random generator.")
        return value
