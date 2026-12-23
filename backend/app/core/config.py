from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore")

    deveff_env: Literal["production", "development"] = "production"
    deveff_origin: str = "http://127.0.0.1:8000"
    deveff_state_dir: Path = REPO_ROOT
    deveff_bind_host: str = "127.0.0.1"
    deveff_tls_key: Path | None = None
    deveff_tls_cert: Path | None = None
    database_url: str = "sqlite:///data/deveff-linux.db"
    frontend_dist_dir: Path = REPO_ROOT / "frontend/dist"
    serve_frontend_dist: bool = True
    shenbing_selectors_file: Path | None = None

    @field_validator("deveff_origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or any(c.isspace() for c in value)
        ):
            raise ValueError("DEVEFF_ORIGIN must be an HTTP or HTTPS origin")
        default_port = 443 if parsed.scheme == "https" else 80
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        port = parsed.port
        suffix = f":{port}" if port is not None and port != default_port else ""
        return f"{parsed.scheme}://{host}{suffix}"

    @property
    def resolved_database_url(self) -> str:
        url = make_url(self.database_url)
        if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
            return self.database_url
        path = self.deveff_state_dir / url.database
        return str(url.set(database=path.resolve().as_posix()))

    @property
    def web_host(self) -> str:
        return urlsplit(self.deveff_origin).hostname or "127.0.0.1"

    @property
    def secure_cookies(self) -> bool:
        return self.deveff_origin.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=os.environ.get("DEVEFF_ENV_FILE"))  # type: ignore[call-arg]
