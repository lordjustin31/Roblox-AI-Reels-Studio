"""OmniRoute OpenAI-compatible AI provider.

Implements GET /v1/models (health check) and POST /v1/chat/completions
using a reusable httpx.AsyncClient. Bearer authentication, configurable
timeouts, strict response parsing, and secret redaction throughout.
"""

from __future__ import annotations

from typing import Optional

import httpx

from ..config import AISettings
from ..exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AIProviderError,
    AIResponseError,
    AITimeoutError,
)
from ..types import AIChatRequest, AIChatResponse, ProviderHealth

_HEALTH_PATH = "/v1/models"
_CHAT_PATH = "/v1/chat/completions"


class OmniRouteClient:
    """Client for the OmniRoute AI gateway.

    Args:
        settings: AI configuration. The client does not raise on missing
            API key at construction time; use ``is_configured`` to check.
    """

    def __init__(self, settings: AISettings) -> None:
        self._settings = settings
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def is_configured(self) -> bool:
        """Return True if the client has an API key configured."""
        return self._settings.is_configured

    async def _ensure_client(self) -> httpx.AsyncClient:
        """Lazily create and return the shared httpx.AsyncClient."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._settings.base_url,
                timeout=httpx.Timeout(self._settings.timeout_seconds),
                headers={
                    "Authorization": f"Bearer {self._settings.api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def health_check(self) -> ProviderHealth:
        """Check provider health via GET /v1/models.

        Returns ProviderHealth with status 'healthy' or 'unhealthy'.
        Never exposes raw upstream error responses.
        """
        if not self.is_configured:
            return ProviderHealth(
                provider="omniroute",
                status="unconfigured",
                detail="AI_API_KEY is not configured",
            )
        try:
            client = await self._ensure_client()
            response = await client.get(_HEALTH_PATH)
            if response.status_code >= 400:
                return ProviderHealth(
                    provider="omniroute",
                    status="unhealthy",
                    detail=f"provider returned HTTP {response.status_code}",
                )
            return ProviderHealth(
                provider="omniroute", status="healthy", detail=None
            )
        except httpx.TimeoutException as exc:
            return ProviderHealth(
                provider="omniroute",
                status="unhealthy",
                detail="request timed out",
            )
        except httpx.TransportError:
            return ProviderHealth(
                provider="omniroute",
                status="unhealthy",
                detail="connection failed",
            )
        except Exception:  # pragma: no cover - defensive
            return ProviderHealth(
                provider="omniroute",
                status="unhealthy",
                detail="unexpected error",
            )

    async def chat_completion(self, request: AIChatRequest) -> AIChatResponse:
        """Perform a chat completion via POST /v1/chat/completions.

        Raises:
            AIConfigurationError: if no API key is configured.
            AIConnectionError: if the provider cannot be reached.
            AITimeoutError: if the request times out.
            AIProviderError: if the provider returns a non-success status.
            AIResponseError: if the response body is malformed.
        """
        if not self.is_configured:
            raise AIConfigurationError(
                "AI_API_KEY is not configured; AI functionality is unavailable."
            )

        payload: dict = {
            "model": request.model or self._settings.model_id,
            "messages": [m.model_dump() for m in request.messages],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.stream:
            payload["stream"] = True

        try:
            client = await self._ensure_client()
            response = await client.post(_CHAT_PATH, json=payload)
        except httpx.TimeoutException as exc:
            raise AITimeoutError(
                f"AI provider request timed out after {self._settings.timeout_seconds}s"
            ) from exc
        except httpx.TransportError as exc:
            raise AIConnectionError(
                "Failed to connect to AI provider"
            ) from exc

        if response.status_code >= 400:
            raise AIProviderError(
                f"AI provider returned HTTP {response.status_code}"
            )

        try:
            data = response.json()
        except Exception as exc:
            raise AIResponseError(
                "AI provider returned a malformed response"
            ) from exc

        try:
            return AIChatResponse.model_validate(data)
        except Exception as exc:
            raise AIResponseError(
                "AI provider returned an unexpected response shape"
            ) from exc

    async def __aenter__(self) -> "OmniRouteClient":
        await self._ensure_client()
        return self

    async def __aexit__(self, *args) -> None:
        await self.close()