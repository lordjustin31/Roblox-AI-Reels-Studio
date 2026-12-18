"""AI provider foundation for Roblox AI Reels Studio.

Provides a provider-agnostic AI client interface with OmniRoute as the
initial OpenAI-compatible implementation. Configuration is sourced from
environment variables; no secrets are ever hardcoded or logged.
"""

from typing import Optional

from .providers.omniroute import OmniRouteClient
from .config import AISettings
from .exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AITimeoutError,
    AIProviderError,
    AIResponseError,
    AIError,
)
from .types import AIChatRequest, AIChatResponse, AIChatMessage, ProviderHealth

_client: Optional[OmniRouteClient] = None


def get_ai_settings() -> AISettings:
    """Build AI settings from environment variables."""
    return AISettings()


def init_ai_client(settings: Optional[AISettings] = None) -> OmniRouteClient:
    """Initialize the module-level AI client.

    Does not perform I/O beyond object construction; the underlying
    httpx.AsyncClient is created lazily on first use (or via FastAPI
    lifespan). Missing AI_API_KEY does not raise here -- use
    ``is_configured`` to check availability.
    """
    global _client
    if settings is None:
        settings = get_ai_settings()
    _client = OmniRouteClient(settings)
    return _client


async def shutdown_ai_client() -> None:
    """Shutdown the module-level AI client and close its HTTP session."""
    global _client
    if _client is not None:
        await _client.close()
        _client = None


def get_ai_client() -> OmniRouteClient:
    """Return the initialized AI client.

    Raises ``AIConfigurationError`` if the client has not been initialized
    (e.g. called before FastAPI lifespan startup).
    """
    if _client is None:
        raise AIConfigurationError(
            "AI client has not been initialized. "
            "Call init_ai_client() during application startup."
        )
    return _client