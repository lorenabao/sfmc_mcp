from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    # SFMC OAuth (Server-to-Server)
    sfmc_client_id: str
    sfmc_client_secret: str
    sfmc_auth_base_uri: str
    sfmc_account_id: str | None = None  # MID (optional)

    # Optional overrides (normally discovered from token response)
    sfmc_rest_base_uri: str | None = None
    sfmc_soap_base_uri: str | None = None

    # Studio / Ollama
    ollama_url: str = "http://127.0.0.1:11434/api/chat"
    ollama_model: str = "llama3.1:8b"

    # Guardrails
    max_list_limit: int = 200
    default_list_limit: int = 20


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Single source of truth for environment configuration.
    IMPORTANT: load dotenv in your entrypoints BEFORE calling this.
    """
    required = ["SFMC_CLIENT_ID", "SFMC_CLIENT_SECRET", "SFMC_AUTH_BASE_URI"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError(
            f"Missing required env vars: {missing}. "
            "Ensure .env is loaded (python-dotenv) before startup."
        )

    return Settings(
        sfmc_client_id=os.environ["SFMC_CLIENT_ID"],
        sfmc_client_secret=os.environ["SFMC_CLIENT_SECRET"],
        sfmc_auth_base_uri=os.environ["SFMC_AUTH_BASE_URI"].rstrip("/"),
        sfmc_account_id=os.getenv("SFMC_ACCOUNT_ID"),

        # Optional: allow manual override if you want
        sfmc_rest_base_uri=(os.getenv("SFMC_REST_BASE_URI") or None),
        sfmc_soap_base_uri=(os.getenv("SFMC_SOAP_BASE_URI") or None),

        # Ollama: prefer /api/chat (your studio uses chat-format)
        ollama_url=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/chat"),
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.1:8b"),

        max_list_limit=int(os.getenv("MAX_LIST_LIMIT", "200")),
        default_list_limit=int(os.getenv("DEFAULT_LIST_LIMIT", "20")),
    )
