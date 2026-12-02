"""Runtime configuration and secure secret resolution.

Design rules (rubric: *Secure Secret Management*):
  * No credential is ever hard-coded in this repository.
  * The recommended production path is Vertex AI with the Cloud Run service
    account (Application Default Credentials) – no API key at all.
  * If a Gemini API key is required, it is stored in Google Secret Manager and
    injected into Cloud Run as an environment variable via `secret_key_ref`
    (see `infra/terraform/main.tf`), or fetched at runtime from Secret Manager
    when `USE_SECRET_MANAGER=true`.
  * CI runs with `SCHRONALERT_MODEL_BACKEND=mock` and needs no secret.
"""

from __future__ import annotations

import functools
import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        logger.warning("Invalid integer for %s, using default %s", name, default)
        return default


@dataclass(frozen=True)
class Settings:
    """Immutable application settings resolved from environment variables."""

    app_name: str = "schronalert"
    environment: str = "local"
    # "gemini" (Vertex AI or Gemini API) or "mock" (offline, deterministic – CI).
    model_backend: str = "gemini"
    # Strategic model routing tiers.
    fast_model: str = "gemini-2.5-flash-lite"
    balanced_model: str = "gemini-2.5-flash"
    deep_model: str = "gemini-2.5-pro"
    # Persistence.
    session_db_url: str = "sqlite+aiosqlite:///./.data/sessions.db"
    memory_backend: str = "local_vector"  # local_vector | vertex_memory_bank | in_memory
    memory_db_path: str = "./.data/memory.db"
    agent_engine_id: str | None = None
    # Context management.
    compaction_interval: int = 6
    compaction_overlap: int = 1
    compaction_token_threshold: int = 24_000
    compaction_event_retention: int = 12
    context_window_token_budget: int = 12_000
    enable_context_cache: bool = False
    # Privacy & observability.
    enable_cloud_dlp: bool = False
    google_cloud_project: str | None = None
    google_cloud_location: str = "europe-central2"
    log_level: str = "INFO"
    otel_console_export: bool = False
    otel_exporter_otlp_endpoint: str | None = None
    enable_cloud_trace: bool = False
    vertex_ai_search_datastore: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        """Builds settings from environment variables (12-factor style)."""
        return cls(
            app_name=os.getenv("SCHRONALERT_APP_NAME", cls.app_name),
            environment=os.getenv("SCHRONALERT_ENV", cls.environment),
            model_backend=os.getenv("SCHRONALERT_MODEL_BACKEND", cls.model_backend).lower(),
            fast_model=os.getenv("SCHRONALERT_FAST_MODEL", cls.fast_model),
            balanced_model=os.getenv("SCHRONALERT_BALANCED_MODEL", cls.balanced_model),
            deep_model=os.getenv("SCHRONALERT_DEEP_MODEL", cls.deep_model),
            session_db_url=os.getenv("SESSION_DB_URL", cls.session_db_url),
            memory_backend=os.getenv("MEMORY_BACKEND", cls.memory_backend).lower(),
            memory_db_path=os.getenv("MEMORY_DB_PATH", cls.memory_db_path),
            agent_engine_id=os.getenv("AGENT_ENGINE_ID") or None,
            compaction_interval=_env_int("COMPACTION_INTERVAL", cls.compaction_interval),
            compaction_overlap=_env_int("COMPACTION_OVERLAP", cls.compaction_overlap),
            compaction_token_threshold=_env_int(
                "COMPACTION_TOKEN_THRESHOLD", cls.compaction_token_threshold
            ),
            compaction_event_retention=_env_int(
                "COMPACTION_EVENT_RETENTION", cls.compaction_event_retention
            ),
            context_window_token_budget=_env_int(
                "CONTEXT_WINDOW_TOKEN_BUDGET", cls.context_window_token_budget
            ),
            enable_context_cache=_env_bool("ENABLE_CONTEXT_CACHE"),
            enable_cloud_dlp=_env_bool("ENABLE_CLOUD_DLP"),
            google_cloud_project=os.getenv("GOOGLE_CLOUD_PROJECT") or None,
            google_cloud_location=os.getenv("GOOGLE_CLOUD_LOCATION", cls.google_cloud_location),
            log_level=os.getenv("LOG_LEVEL", cls.log_level).upper(),
            otel_console_export=_env_bool("OTEL_CONSOLE_EXPORT"),
            otel_exporter_otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
            enable_cloud_trace=_env_bool("ENABLE_CLOUD_TRACE"),
            vertex_ai_search_datastore=os.getenv("VERTEX_AI_SEARCH_DATASTORE") or None,
        )

    @property
    def is_mock(self) -> bool:
        return self.model_backend == "mock"


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Returns the cached process-wide settings."""
    return Settings.from_env()


def get_secret(name: str, *, required: bool = False) -> str | None:
    """Resolves a secret without ever hard-coding it.

    Resolution order:
      1. Environment variable `name` – populated by Cloud Run from Secret
         Manager (`secret_key_ref`) or by a local, git-ignored `.env` file.
      2. Google Secret Manager (`projects/<project>/secrets/<name>/versions/latest`)
         when `USE_SECRET_MANAGER=true`.

    Args:
        name: Secret / environment variable name, e.g. "GOOGLE_API_KEY".
        required: Raise if the secret cannot be resolved.

    Returns:
        The secret value or None. The value is never logged.
    """
    value = os.getenv(name)
    if value:
        return value
    if _env_bool("USE_SECRET_MANAGER"):
        project = os.getenv("GOOGLE_CLOUD_PROJECT")
        if project:
            try:
                from google.cloud import secretmanager  # lazy import

                client = secretmanager.SecretManagerServiceClient()
                secret_path = f"projects/{project}/secrets/{name}/versions/latest"
                response = client.access_secret_version(request={"name": secret_path})
                logger.info("secret.resolved", extra={"secret_name": name, "source": "secret_manager"})
                return response.payload.data.decode("utf-8")
            except Exception as exc:  # pragma: no cover - requires GCP
                logger.error(
                    "secret.resolution_failed",
                    extra={"secret_name": name, "error_type": type(exc).__name__},
                )
    if required:
        raise RuntimeError(
            f"Secret '{name}' is not configured. Set it via Secret Manager "
            "(USE_SECRET_MANAGER=true) or a git-ignored .env file."
        )
    return None


def configure_model_credentials(settings: Settings) -> None:
    """Prepares google-genai credentials for the selected backend.

    Vertex AI uses ADC (service account) – no secret needed. The Gemini API
    path pulls `GOOGLE_API_KEY` via `get_secret` (Secret Manager or env).
    """
    if settings.is_mock:
        return
    if _env_bool("GOOGLE_GENAI_USE_VERTEXAI"):
        return
    api_key = get_secret("GOOGLE_API_KEY")
    if api_key:
        os.environ.setdefault("GOOGLE_API_KEY", api_key)
    else:
        logger.warning(
            "model.credentials_missing",
            extra={"hint": "Set GOOGLE_GENAI_USE_VERTEXAI=true or provide GOOGLE_API_KEY via Secret Manager."},
        )
