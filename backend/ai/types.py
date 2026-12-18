"""Data types shared by the AI provider layer.

Strict Pydantic models for request/response parsing and health reporting.
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AIChatMessage(BaseModel):
    """A single chat message."""

    role: str = Field(..., description="Message role (system/user/assistant).")
    content: str = Field(..., description="Message content.")


class AIChatRequest(BaseModel):
    """Request payload for a chat completion."""

    messages: List[AIChatMessage] = Field(..., description="Conversation messages.")
    model: Optional[str] = Field(
        None, description="Model ID (defaults to configured model)."
    )
    temperature: Optional[float] = Field(
        None, ge=0.0, le=2.0, description="Sampling temperature."
    )
    max_tokens: Optional[int] = Field(
        None, gt=0, description="Maximum tokens to generate."
    )
    stream: Optional[bool] = Field(False, description="Streaming not supported.")


class AIChatChoice(BaseModel):
    """A single chat completion choice."""

    index: int = 0
    message: AIChatMessage
    finish_reason: Optional[str] = None


class AIChatResponse(BaseModel):
    """Parsed chat completion response."""

    id: Optional[str] = None
    model: str
    choices: List[AIChatChoice] = Field(default_factory=list)
    usage: Optional[Dict[str, Any]] = None

    @property
    def first_content(self) -> Optional[str]:
        """Return the text content of the first choice, if present."""
        if self.choices:
            return self.choices[0].message.content
        return None


class ProviderHealth(BaseModel):
    """Health status of an AI provider."""

    provider: str = "omniroute"
    status: str = "healthy"
    detail: Optional[str] = None