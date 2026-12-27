"""Image generation provider abstraction.

Provides a configurable image provider interface. The default ``mock`` provider
generates a minimal valid PNG for testing without any external API calls.
The ``openai`` provider (when configured) calls the OpenAI Images API.

No billable requests are made in this milestone; the OpenAI provider is
implemented but not exercised in automated tests.
"""

from __future__ import annotations

import base64
import io
import logging
from typing import Optional, Protocol

from PIL import Image

from .image_config import image_settings

logger = logging.getLogger(__name__)


class ImageProviderError(Exception):
    """Raised when image generation fails."""


class ImageProvider(Protocol):
    """Protocol for image generation providers."""

    async def generate(self, prompt: str, size: str = "1024x1536") -> bytes:
        """Generate an image from a prompt and return PNG bytes."""
        ...

    async def edit(
        self, prompt: str, reference_images: list[bytes], size: str = "1024x1536"
    ) -> bytes:
        """Edit/generate an image using reference images and return PNG bytes."""
        ...


class MockImageProvider:
    """Mock provider that generates a minimal valid PNG for testing.

    No external API calls are made. The generated image is a 1x1 white PNG.
    """

    async def generate(self, prompt: str, size: str = "1024x1536") -> bytes:
        return _make_mock_png()

    async def edit(
        self, prompt: str, reference_images: list[bytes], size: str = "1024x1536"
    ) -> bytes:
        return _make_mock_png()


class OpenAIImageProvider:
    """OpenAI image generation provider.

    Calls the OpenAI Images API (gpt-image-2.6-flare by default).
    Requires OPENAI_API_KEY to be configured.

    Per the OpenAI Images API reference, GPT Image models return ``b64_json``
    by default, so ``response_format`` is intentionally not sent: it is only
    meaningful for DALL-E models and is not documented as a supported
    parameter for GPT Image models.
    """

    def __init__(self) -> None:
        self._api_key = image_settings.openai_api_key
        self._model = image_settings.openai_model
        self._timeout = image_settings.timeout_seconds

    async def generate(self, prompt: str, size: str = "1024x1536") -> bytes:
        import httpx

        if not self._api_key:
            raise ImageProviderError("OPENAI_API_KEY is not configured")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                "https://api.openai.com/v1/images/generations",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "prompt": prompt,
                    "n": 1,
                    "size": size,
                },
            )
            if response.status_code >= 400:
                raise ImageProviderError(
                    f"OpenAI image API returned HTTP {response.status_code}"
                )
            data = response.json()
            b64 = data["data"][0]["b64_json"]
            return base64.b64decode(b64)

    async def edit(
        self, prompt: str, reference_images: list[bytes], size: str = "1024x1536"
    ) -> bytes:
        import httpx

        if not self._api_key:
            raise ImageProviderError("OPENAI_API_KEY is not configured")

        # OpenAI edits endpoint uses multipart form data
        files = [("image", ("ref.png", img, "image/png")) for img in reference_images]
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                "https://api.openai.com/v1/images/edits",
                headers={"Authorization": f"Bearer {self._api_key}"},
                data={"model": self._model, "prompt": prompt, "n": "1", "size": size},
                files=files,
            )
            if response.status_code >= 400:
                raise ImageProviderError(
                    f"OpenAI image edits API returned HTTP {response.status_code}"
                )
            data = response.json()
            b64 = data["data"][0]["b64_json"]
            return base64.b64decode(b64)


def _make_mock_png() -> bytes:
    """Generate a minimal valid 1x1 white PNG."""
    img = Image.new("RGB", (1, 1), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def get_image_provider() -> ImageProvider:
    """Return the configured image provider instance."""
    provider_name = image_settings.provider
    if provider_name == "openai":
        return OpenAIImageProvider()
    return MockImageProvider()
