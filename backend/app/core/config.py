from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.platform_utils import split_command_args, sqlite_path_to_url

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"

OFFLINE_MCP_JS_ENTRIES: dict[str, str] = {
    "playwright": "offline-packages/runtime/node_modules/@playwright/mcp/cli.js",
    "browser-mcp": "offline-packages/runtime/node_modules/@browsermcp/mcp/dist/index.js",
    "opencode-browse": "offline-packages/runtime/node_modules/@opencode/browse/dist/cli.mjs",
}


def _resolve_repo_relative_path(raw_path: str) -> Path:
    cleaned = raw_path.strip()
    path = Path(cleaned)
    if path.is_absolute():
        return path
    if cleaned.startswith("../") or cleaned.startswith("..\\"):
        return (BACKEND_DIR / cleaned).resolve()
    while cleaned.startswith("./") or cleaned.startswith(".\\"):
        cleaned = cleaned[2:]
    return (REPO_ROOT / cleaned).resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    deveff_env: Literal["production", "development", "demo"] = "development"
    deveff_host: str = "127.0.0.1"
    deveff_port: int = 8000

    # Real operational SQLite DB (keep strictly separate from mock demo DB!)
    database_url: str = "sqlite:///data/deveff.db"
    mock_database_url: str = "sqlite:///data/deveff_mock.db"
    # Safety guard: Mock write endpoints disabled by default to prevent real DB pollution
    allow_mock_write: bool = False

    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    serve_frontend_dist: bool = False

    # Trusted local role & optional token guard (NEVER trust arbitrary client X-DevEff-Role headers)
    deveff_default_role: Literal["member", "manager"] = "member"
    deveff_manager_token: str = ""
    deveff_ingest_token: str = ""
    deveff_trust_role_header: bool = False

    # Shenbing & Offline Browser MCP Collector settings (NEVER store passwords/cookies here)
    shenbing_base_url: str = "https://tracker.example.test"
    shenbing_list_url: str = "https://tracker.example.test/requirements"
    shenbing_selectors_file: str = "backend/config/shenbing_selectors.example.yaml"

    # Phase 1 MVP formally supports 'playwright' only; others raise explicit unsupported error
    mcp_browser_provider: Literal[
        "playwright", "browser-mcp", "opencode-browse", "chrome-devtools"
    ] = "playwright"
    # Default: reuse user's current daily logged-in Chrome Profile via MV3 extension
    mcp_mode: Literal["extension", "cdp_endpoint", "persistent_profile"] = "extension"
    mcp_launch_strategy: Literal["auto", "offline_kit", "npx"] = "auto"
    mcp_offline_kit_dir: str = "agent-browser-offline-kit"
    mcp_node_command: str = "node"
    mcp_executable_path: str = ""

    # Online npx fallback (used only when offline kit absent or strategy=npx)
    mcp_playwright_command: str = "npx"
    mcp_playwright_args: str = "-y @playwright/mcp@latest"

    # Playwright MCP Extension Mode options (reusing current Chrome profile)
    playwright_mcp_extension_token: str = ""
    mcp_profile_dir_name: str = ""
    mcp_background: bool = True
    mcp_close_tabs_on_disconnect: bool = True

    # Optional fallbacks (only used when explicitly switching MCP_MODE)
    mcp_user_data_dir: str = "data/browser_profile"
    mcp_cdp_endpoint: str = "http://127.0.0.1:9222"
    mcp_allowed_origins: str = ""
    mcp_redact_url_params: str = (
        "token,access_token,refresh_token,id_token,code,ticket,session,sessionid,auth,key,password,secret"
    )
    mcp_save_raw_snapshot: bool = False
    mcp_headless: bool = True
    mcp_timeout_seconds: int = Field(default=60, ge=5, le=600)

    # OpenCode ACP AI Bridge (NO direct LLM API keys!)
    acp_mode: Literal["mock_acp", "opencode_acp"] = "mock_acp"
    acp_opencode_command: str = "opencode"
    acp_opencode_args: str = "acp"
    # Isolated sandbox directory (NOT repo root!) so OpenCode cannot access .env or deveff.db
    acp_working_dir: str = "data/acp_sandbox"
    acp_timeout_seconds: int = Field(default=120, ge=5, le=600)

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        # Include self single-process origins for Origin CSRF checks
        for host in ("127.0.0.1", "localhost"):
            self_origin = f"http://{host}:{self.deveff_port}"
            if self_origin not in origins:
                origins.append(self_origin)
        return origins

    @property
    def effective_allow_mock_write(self) -> bool:
        return self.allow_mock_write or self.deveff_env == "demo"

    def _resolve_sqlite_url(self, raw_url: str) -> str:
        url = raw_url.strip()
        if not url.startswith("sqlite:///"):
            return url
        raw_path = url.removeprefix("sqlite:///")
        if raw_path in ("", ":memory:") or raw_path.startswith(":memory:"):
            return url
        path = _resolve_repo_relative_path(raw_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite_path_to_url(path)

    @property
    def resolved_database_url(self) -> str:
        return self._resolve_sqlite_url(self.database_url)

    @property
    def resolved_mock_database_url(self) -> str:
        return self._resolve_sqlite_url(self.mock_database_url)

    @property
    def resolved_database_path(self) -> Path | None:
        url = self.database_url.strip()
        if not url.startswith("sqlite:///"):
            return None
        raw_path = url.removeprefix("sqlite:///")
        if raw_path in ("", ":memory:") or raw_path.startswith(":memory:"):
            return None
        return _resolve_repo_relative_path(raw_path)

    @property
    def resolved_user_data_dir(self) -> Path:
        target = _resolve_repo_relative_path(self.mcp_user_data_dir)
        target.mkdir(parents=True, exist_ok=True)
        return target

    @property
    def resolved_offline_kit_dir(self) -> Path:
        return _resolve_repo_relative_path(self.mcp_offline_kit_dir)

    def resolve_offline_mcp_js_entry(self) -> Path | None:
        """Resolve real JS entrypoint inside agent-browser-offline-kit (NEVER .bin/* symlinks)."""
        rel = OFFLINE_MCP_JS_ENTRIES.get(self.mcp_browser_provider)
        if not rel:
            return None
        candidate = (self.resolved_offline_kit_dir / rel).resolve()
        return candidate if candidate.exists() else None

    @property
    def resolved_selectors_path(self) -> Path:
        value = self.shenbing_selectors_file.strip()
        example = Path("backend/config/shenbing_selectors.example.yaml")
        local = BACKEND_DIR / "config/shenbing_selectors.yaml"
        if not value or Path(value) == example or Path(value) == Path("config") / example.name:
            return local if local.is_file() else REPO_ROOT / example
        raw = Path(value)
        if raw.is_absolute():
            return raw
        candidate_repo = (REPO_ROOT / raw).resolve()
        if candidate_repo.exists():
            return candidate_repo
        return (BACKEND_DIR / raw).resolve()

    @property
    def allowed_origins_list(self) -> list[str]:
        if self.mcp_allowed_origins.strip():
            # Accept either comma or semicolon in .env; normalize cleanly
            raw = self.mcp_allowed_origins.replace(";", ",")
            return [o.strip() for o in raw.split(",") if o.strip()]
        parsed = urlparse(self.shenbing_base_url)
        if parsed.scheme and parsed.netloc:
            return [f"{parsed.scheme}://{parsed.netloc}"]
        return []

    @property
    def playwright_base_args(self) -> list[str]:
        return split_command_args(self.mcp_playwright_args)

    @property
    def acp_opencode_args_list(self) -> list[str]:
        return split_command_args(self.acp_opencode_args)

    @property
    def resolved_acp_working_dir(self) -> Path:
        return _resolve_repo_relative_path(self.acp_working_dir)

    @property
    def frontend_dist_dir(self) -> Path:
        return (REPO_ROOT / "frontend" / "dist").resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
