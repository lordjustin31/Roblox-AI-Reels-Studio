"""Image generation configuration sourced from environment variables.

This module is separate from ``ai/config.py`` (which handles text chat via
OmniRoute). It configures image generation providers independently.
"""

from __future__ import annotations

import os
from typing import Optional


class ImageSettings:
    """Image provider configuration from environment variables.

    Attributes:
        provider: Which image provider to use. Supported: ``mock``, ``openai``.
        openai_api_key: Bearer token for OpenAI image API. May be empty.
        openai_model: OpenAI image model ID. Defaults to ``gpt-image-2.6-flare``.
        timeout_seconds: Per-request timeout in seconds.
    """

    def __init__(self) -> None:
        self.provider: str = os.getenv("IMAGE_PROVIDER", "mock").strip().lower()
        self.openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_model: str = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.6-flare").strip()
        try:
            self.timeout_seconds: float = float(os.getenv("IMAGE_TIMEOUT_SECONDS", "60"))
        except ValueError:
            self.timeout_seconds = 60.0

    @property
    def is_configured(self) -> bool:
        """Return True if the selected provider is usable."""
        if self.provider == "mock":
            return True
        if self.provider == "openai":
            return bool(self.openai_api_key)
        return False

    def mask_api_key(self) -> str:
        """Return a redacted form of the API key for safe logging."""
        if not self.openai_api_key:
            return ""
        if len(self.openai_api_key) <= 4:
            return "****"
        return f"{self.openai_api_key[:4]}...{'*' * (len(self.openai_api_key) - 8)}****"

    def __repr__(self) -> str:  # pragma: no cover - debug only
        return (
            f"ImageSettings(provider={self.provider!r}, "
            f"openai_api_key={self.mask_api_key()!r}, "
            f"openai_model={self.openai_model!r}, "
            f"timeout_seconds={self.timeout_seconds!r})"
        )


# Module-level singleton.
image_settings = ImageSettings()
