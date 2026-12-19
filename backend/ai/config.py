"""AI configuration sourced from environment variables.

Loads the root .env file for local development when python-dotenv is
available. No secrets are ever hardcoded or exposed in logs/errors.
"""

from __future__ import annotations

import os
from typing import Optional

try:  # pragma: no cover - optional dependency for local development
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv not installed
    load_dotenv = None  # type: ignore[assignment]

# Load root .env for local development if available (silently if missing).
# config.py lives at <root>/backend/ai/config.py, so go up three levels to
# reach the project root where .env lives.
if load_dotenv is not None:
    _ROOT_ENV = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".env"
    )
    load_dotenv(_ROOT_ENV, override=False)


class AISettings:
    """AI provider configuration from environment variables.

    Attributes:
        base_url: OmniRoute gateway base URL (no trailing slash).
        api_key: Bearer token for the gateway. May be empty if not set.
        model_id: Default model to use for chat completions.
        timeout_seconds: Per-request timeout in seconds.
    """

    def __init__(self) -> None:
        self.base_url: str = os.getenv("AI_BASE_URL", "http://localhost:20128").strip().rstrip("/")
        self.api_key: str = os.getenv("AI_API_KEY", "").strip()
        self.model_id: str = os.getenv("AI_MODEL_ID", "kc/kilo-auto/free")
        try:
            self.timeout_seconds: float = float(os.getenv("AI_TIMEOUT_SECONDS", "60"))
        except ValueError:
            self.timeout_seconds = 60.0

    @property
    def is_configured(self) -> bool:
        """Return True if minimum required configuration (API key) is present."""
        return bool(self.api_key)

    def mask_api_key(self) -> str:
        """Return a redacted form of the API key for safe logging."""
        if not self.api_key:
            return ""
        if len(self.api_key) <= 4:
            return "****"
        return f"{self.api_key[:4]}...{'*' * (len(self.api_key) - 8)}****"

    def __repr__(self) -> str:  # pragma: no cover - debug only
        return (
            f"AISettings(base_url={self.base_url!r}, "
            f"api_key={self.mask_api_key()!r}, "
            f"model_id={self.model_id!r}, "
            f"timeout_seconds={self.timeout_seconds!r})"
        )