"""Environment-based application configuration.

All runtime configuration is sourced from environment variables (or a .env
file in development). Secrets must never be hardcoded; see .env.example.
"""
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # repo root .env first, CWD .env overrides (works from backend/ or root)
        env_file=(str(Path(__file__).resolve().parents[3] / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    APP_NAME: str = "AIOps Incident Intelligence Platform"
    APP_ENV: Literal["development", "sandbox", "production", "test"] = "development"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    API_V1_PREFIX: str = "/api/v1"

    # Security
    SECRET_KEY: str = "change-me-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    JWT_ALGORITHM: str = "HS256"

    # Datastores
    DATABASE_URL: str = "postgresql+psycopg2://aiops:aiops_dev_password@localhost:5432/aiops"
    REDIS_URL: str = "redis://localhost:6379/0"

    # Log search backend: "postgres" (default, lightweight) or "opensearch"
    LOG_SEARCH_BACKEND: Literal["postgres", "opensearch"] = "postgres"
    OPENSEARCH_URL: str = "http://localhost:9200"

    # Vector store backend: "pgvector" (default) or "qdrant"
    VECTOR_DB_BACKEND: Literal["pgvector", "qdrant"] = "pgvector"
    VECTOR_DB_URL: str = "http://localhost:6333"  # used by qdrant backend only

    # LLM
    LLM_PROVIDER: Literal["ollama", "stub"] = "ollama"
    LLM_MODEL: str = "llama3.1:8b"
    LLM_BASE_URL: str = "http://localhost:11434"
    LLM_TIMEOUT: int = 120
    LLM_MAX_TOKENS: int = 2048
    LLM_TEMPERATURE: float = 0.1
    LLM_MAX_RETRIES: int = 2

    # Embeddings
    EMBEDDING_PROVIDER: Literal["fastembed", "hash"] = "fastembed"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIM: int = 384

    # LLM context
    CONTEXT_TOKEN_BUDGET: int = 6000

    # RAG
    RAG_TOP_K: int = 5
    RAG_MIN_RELEVANCE: float = 0.58  # calibrated for bge-small similarity distribution
    RAG_CHUNK_SIZE: int = 800
    RAG_CHUNK_OVERLAP: int = 120

    # Ingestion limits (guardrails against oversized input)
    MAX_BATCH_EVENTS: int = 1000
    MAX_LOG_MESSAGE_CHARS: int = 8192
    MAX_DOCUMENT_CHARS: int = 200_000

    # --- Notifications (Microsoft Teams via Workflows webhook) ---
    # Off by default: with no webhook set, notifications log to console only,
    # so the platform works out of the box without any external setup.
    NOTIFICATIONS_ENABLED: bool = False
    TEAMS_WEBHOOK_URL: str = ""          # Teams "Workflows" (Power Automate) webhook URL
    TEAMS_TIMEOUT: int = 10
    # Per-event toggles (only fire when NOTIFICATIONS_ENABLED and a channel is configured)
    NOTIFY_ON_INCIDENT_CREATED: bool = True
    NOTIFY_ON_CRITICAL_ALERT: bool = True
    NOTIFY_ON_REMEDIATION_EXECUTED: bool = True
    # Public base URL used to build incident deep-links in notifications
    DASHBOARD_BASE_URL: str = "http://localhost:8080"

    # --- Analytics (PostHog; host-agnostic: Cloud or self-hosted) ---
    # Off by default. Set ANALYTICS_ENABLED=true and provide key + host.
    ANALYTICS_ENABLED: bool = False
    POSTHOG_PROJECT_KEY: str = ""
    POSTHOG_HOST: str = "https://us.i.posthog.com"  # or EU / your self-hosted URL
    # A service is flagged as a "recurring offender" at/above this incident count
    RECURRING_INCIDENT_THRESHOLD: int = 3


@lru_cache
def get_settings() -> Settings:
    return Settings()
