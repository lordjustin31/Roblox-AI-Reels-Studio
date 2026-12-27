"""Mocked OpenAI image provider tests for Milestone 05F-3A.

These tests mock the OpenAI client at the httpx request boundary so no live
API calls are made, no API keys are needed, and no credits are spent.
"""

from __future__ import annotations

import base64
import io
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from ai.image_config import image_settings
from ai.image_provider import (
    ImageProviderError,
    MockImageProvider,
    OpenAIImageProvider,
    get_image_provider,
)


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (50, 50), color="green")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_openai_json(b64_png: str) -> dict:
    return {"data": [{"b64_json": b64_png}]}


def _mock_httpx_client(json_body: dict, status: int = 200):
    mock_response = MagicMock()
    mock_response.status_code = status
    mock_response.json.return_value = json_body
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    return mock_client


def _set_openai_env(monkeypatch, api_key: str = "sk-test1234567890abcdef", model: str = "gpt-image-2.6-flare"):
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", api_key)
    monkeypatch.setenv("OPENAI_IMAGE_MODEL", model)
    monkeypatch.setattr(image_settings, "provider", "openai")
    monkeypatch.setattr(image_settings, "openai_api_key", api_key)
    monkeypatch.setattr(image_settings, "openai_model", model)


# ---------------------------------------------------------------------------
# Provider selection / configuration
# ---------------------------------------------------------------------------

def test_get_image_provider_defaults_to_mock(monkeypatch):
    """IMAGE_PROVIDER unset/empty yields MockImageProvider (safe default)."""
    monkeypatch.setenv("IMAGE_PROVIDER", "")
    monkeypatch.setattr(image_settings, "provider", "mock")
    monkeypatch.setattr(image_settings, "openai_api_key", "")
    assert isinstance(get_image_provider(), MockImageProvider)


def test_get_image_provider_selects_openai_when_configured(monkeypatch):
    """IMAGE_PROVIDER=openai with a key yields OpenAIImageProvider."""
    _set_openai_env(monkeypatch)
    assert isinstance(get_image_provider(), OpenAIImageProvider)


def test_openai_provider_missing_api_key_raises(monkeypatch):
    """OpenAI provider without a key raises ImageProviderError on generate."""
    monkeypatch.setenv("IMAGE_PROVIDER", "openai")
    monkeypatch.setattr(image_settings, "provider", "openai")
    monkeypatch.setattr(image_settings, "openai_api_key", "")
    monkeypatch.setattr(image_settings, "openai_model", "gpt-image-2.6-flare")
    provider = OpenAIImageProvider()
    import asyncio
    with pytest.raises(ImageProviderError, match="OPENAI_API_KEY is not configured"):
        asyncio.run(provider.generate("a prompt"))


def test_openai_provider_invalid_provider_not_usable(monkeypatch):
    """An unknown provider name is not configured."""
    monkeypatch.setenv("IMAGE_PROVIDER", "bogus")
    monkeypatch.setattr(image_settings, "provider", "bogus")
    monkeypatch.setattr(image_settings, "openai_api_key", "")
    assert not image_settings.is_configured


# ---------------------------------------------------------------------------
# Mocked OpenAI text-only generation
# ---------------------------------------------------------------------------

@patch("httpx.AsyncClient")
def test_openai_text_only_generation_uses_correct_model_and_params(
    mock_async_client, monkeypatch
):
    """Text-only generation POSTs to /v1/images/generations with the configured model and supported params."""
    _set_openai_env(monkeypatch)
    png_bytes = _make_png_bytes()
    b64 = base64.b64encode(png_bytes).decode("ascii")
    mock_async_client.return_value = _mock_httpx_client(_make_openai_json(b64))

    provider = OpenAIImageProvider()
    import asyncio
    result = asyncio.run(provider.generate("A Roblox-style keyframe", size="1024x1536"))

    assert result == png_bytes
    call_args = mock_async_client.return_value.post.call_args
    assert call_args is not None
    url, kwargs = call_args[0][0], call_args[1]
    assert "/v1/images/generations" in str(url)
    assert kwargs["json"]["model"] == "gpt-image-2.6-flare"
    assert kwargs["json"]["prompt"] == "A Roblox-style keyframe"
    assert kwargs["json"]["n"] == 1
    assert kwargs["json"]["size"] == "1024x1536"
    # GPT Image models return b64_json by default; response_format is not a
    # documented parameter for GPT Image models, so it must not be sent.
    assert "response_format" not in kwargs["json"]
    assert "Authorization" in kwargs["headers"]
    assert kwargs["headers"]["Authorization"].startswith("Bearer ")


@patch("httpx.AsyncClient")
def test_openai_generation_decodes_and_returns_image_bytes(mock_async_client, monkeypatch):
    """The provider base64-decodes the OpenAI response and returns raw image bytes."""
    _set_openai_env(monkeypatch)
    png_bytes = _make_png_bytes()
    b64 = base64.b64encode(png_bytes).decode("ascii")
    mock_async_client.return_value = _mock_httpx_client(_make_openai_json(b64))

    provider = OpenAIImageProvider()
    import asyncio
    result = asyncio.run(provider.generate("another prompt"))

    assert result == png_bytes
    img = Image.open(io.BytesIO(result))
    assert img.format == "PNG"


@patch("httpx.AsyncClient")
def test_openai_api_failure_maps_to_502_without_exposing_secret(
    mock_async_client, monkeypatch
):
    """OpenAI HTTP errors become ImageProviderError; the API key is never in the message."""
    _set_openai_env(monkeypatch)
    mock_async_client.return_value = _mock_httpx_client({"error": {"message": "boom"}}, status=401)

    provider = OpenAIImageProvider()
    import asyncio
    with pytest.raises(ImageProviderError) as excinfo:
        asyncio.run(provider.generate("prompt"))
    assert "sk-test1234567890abcdef" not in str(excinfo.value)


# ---------------------------------------------------------------------------
# Mocked OpenAI reference-image editing
# ---------------------------------------------------------------------------

@patch("httpx.AsyncClient")
def test_openai_reference_image_edit_sends_multipart(
    mock_async_client, monkeypatch
):
    """Reference-image editing POSTs multipart form data to /v1/images/edits."""
    _set_openai_env(monkeypatch)
    png_bytes = _make_png_bytes()
    b64 = base64.b64encode(png_bytes).decode("ascii")
    mock_async_client.return_value = _mock_httpx_client(_make_openai_json(b64))

    provider = OpenAIImageProvider()
    import asyncio
    result = asyncio.run(
        provider.edit(
            prompt="Edit with references",
            reference_images=[png_bytes, png_bytes],
            size="1024x1024",
        )
    )

    assert result == png_bytes
    call_args = mock_async_client.return_value.post.call_args
    url, kwargs = call_args[0][0], call_args[1]
    assert "/v1/images/edits" in str(url)
    assert kwargs["data"]["model"] == "gpt-image-2.6-flare"
    assert kwargs["data"]["prompt"] == "Edit with references"
    assert kwargs["data"]["n"] == "1"
    assert kwargs["data"]["size"] == "1024x1024"
    files = kwargs["files"]
    assert len(files) == 2
    for field_name, (fname, fbytes, ftype) in files:
        assert field_name == "image"
        assert fbytes == png_bytes
        assert ftype == "image/png"


# ---------------------------------------------------------------------------
# End-to-end: generate endpoint with mocked OpenAI provider
# ---------------------------------------------------------------------------

@patch("httpx.AsyncClient")
def test_generate_endpoint_openai_creates_keyframe_and_saves_image(
    mock_async_client, client, scene_id, monkeypatch, tmp_path, upload_image_bytes
):
    """Full /api/scenes/{id}/keyframes/generate flow with mocked OpenAI provider stores a valid PNG keyframe."""
    _set_openai_env(monkeypatch)
    png_bytes = _make_png_bytes()
    b64 = base64.b64encode(png_bytes).decode("ascii")
    mock_async_client.return_value = _mock_httpx_client(_make_openai_json(b64))

    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/generate",
        json={"size": "1024x1536"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["keyframe"]["scene_id"] == scene_id
    assert data["keyframe"]["version"] == 1
    assert data["keyframe"]["is_primary"] is False
    assert data["keyframe"]["file_path"].endswith(".png")
    assert data["provider"] == "openai"
    assert data["prompt_used"]

    # Verify the stored file is a valid, decodable image.
    from storage import resolve_relative_path
    resolved = resolve_relative_path(data["keyframe"]["file_path"])
    assert resolved.is_file()
    stored_bytes = resolved.read_bytes()
    img = Image.open(io.BytesIO(stored_bytes))
    assert img.format == "PNG"
