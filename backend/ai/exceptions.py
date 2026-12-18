"""Custom exception hierarchy for the AI provider layer.

Exceptions map to FastAPI HTTP status codes following the existing
rollback pattern in the application. Sensitive upstream error details
are never included in public-facing messages.
"""

from typing import Optional


class AIError(Exception):
    """Base exception for all AI provider errors."""

    status_code: int = 500

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code


class AIConfigurationError(AIError):
    """Raised when AI configuration is missing or invalid.

    Maps to HTTP 500 (server misconfiguration).
    """

    status_code = 500


class AIConnectionError(AIError):
    """Raised when the AI provider cannot be reached.

    Maps to HTTP 502 (bad gateway).
    """

    status_code = 502


class AITimeoutError(AIError):
    """Raised when a request to the AI provider times out.

    Maps to HTTP 504 (gateway timeout).
    """

    status_code = 504


class AIProviderError(AIError):
    """Raised when the AI provider returns a non-success status code.

    Maps to HTTP 502 (bad gateway).
    """

    status_code = 502


class AIResponseError(AIError):
    """Raised when the AI provider returns a malformed or unexpected response.

    Maps to HTTP 502 (bad gateway).
    """

    status_code = 502