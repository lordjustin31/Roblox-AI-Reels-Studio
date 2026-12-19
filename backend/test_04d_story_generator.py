"""Standalone verification tests for Milestone 04D: Backend AI Story Generator.

Tests the story generation service using mocked AI responses -- no real OmniRoute
API calls are made.

Run with:  python test_04d_story_generator.py   (from the backend directory)
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import sys
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import ai as ai_package
from ai.config import AISettings
from ai.exceptions import (
    AIConfigurationError,
    AIConnectionError,
    AIProviderError,
    AIResponseError,
    AITimeoutError,
    AIError,
)
from ai.providers.omniroute import OmniRouteClient
from ai.story_generator import (
    MAX_OUTPUT_TOKENS,
    StoryGenerationRequest,
    StoryGenerationResponse,
    generate_story,
    _extract_json,
    _parse_generated_story,
)
from ai.types import AIChatMessage, AIChatRequest

import main
from database import Base, engine as _db_engine, SessionLocal, get_db
from models import Story, Scene

passed: List[str] = []
failed: List[tuple] = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append((name, detail))
        print(f"  FAIL: {name}  {detail}")


def make_transport_handler(handler):
    """Wrap a handler into an httpx.MockTransport."""
    return httpx.MockTransport(handler)


def make_ai_client_for_app(transport):
    """Patch the AI package's module-level client to use MockTransport."""
    s = AISettings()
    s.api_key = "test-key-12345"
    client = OmniRouteClient(s)
    client._client = httpx.AsyncClient(transport=transport, base_url=s.base_url)
    ai_package._client = client
    return client


def make_test_engine():
    """Create an in-memory SQLite engine with all tables created."""
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    return eng


def make_app_client(transport):
    """Create a TestClient for main.app with the AI client mocked and DB overridden."""
    # Patch AI client for MockTransport
    make_ai_client_for_app(transport)

    # Override DB engine and dependency to use an in-memory test database
    test_engine = make_test_engine()
    main.database.engine = test_engine
    Base.metadata.create_all(bind=test_engine)

    def override_get_db():
        db = SessionLocal(bind=test_engine)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    client = TestClient(main.app)
    return client, test_engine


def build_chat_response(content: str) -> httpx.Response:
    """Build a mock chat completion response with the given content."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 200, "total_tokens": 250},
        },
    )

# ---------------------------------------------------------------------------
# Sample valid AI responses (as the AI would return them)
# ---------------------------------------------------------------------------

VALID_EN_STORY_JSON = {
    "title": "The Lost Block",
    "hook": "A young avatar searches for a missing block in a vast world.",
    "theme": "adventure",
    "language": "en",
    "estimated_duration_seconds": 60,
    "scenes": [
        {
            "scene_number": 1,
            "order_index": 0,
            "title": "The Beginning",
            "description": "Avatar wakes up in a blocky world.",
            "dialogue_en": ["Where am I?", "I need to find my way home."],
            "dialogue_filipino": None,
            "duration_seconds": 10,
            "visual_prompt": "A blocky avatar standing in a grassy Roblox world",
            "audio_cues": "Gentle ambient music",
            "status": "pending",
        },
        {
            "scene_number": 2,
            "order_index": 1,
            "title": "The Journey",
            "description": "Avatar travels through the world.",
            "dialogue_en": ["This is a long way.", "I hope I find it soon."],
            "dialogue_filipino": None,
            "duration_seconds": 10,
            "visual_prompt": "Avatar walking across a blocky landscape",
            "audio_cues": "Footsteps on blocks",
            "status": "pending",
        },
        {
            "scene_number": 3,
            "order_index": 2,
            "title": "The Conflict",
            "description": "Avatar faces a challenge.",
            "dialogue_en": ["Oh no!", "A wall blocks my path."],
            "dialogue_filipino": None,
            "duration_seconds": 15,
            "visual_prompt": "Avatar facing a tall blocky wall",
            "audio_cues": "Tense music",
            "status": "pending",
        },
        {
            "scene_number": 4,
            "order_index": 3,
            "title": "The Resolution",
            "description": "Avatar overcomes the challenge.",
            "dialogue_en": ["I can do this!", "I found the block."],
            "dialogue_filipino": None,
            "duration_seconds": 10,
            "visual_prompt": "Avatar holding a glowing block",
            "audio_cues": "Triumphant music",
            "status": "pending",
        },
        {
            "scene_number": 5,
            "order_index": 4,
            "title": "The Return",
            "description": "Avatar returns home.",
            "dialogue_en": ["I'm home!", "What an adventure."],
            "dialogue_filipino": None,
            "duration_seconds": 10,
            "visual_prompt": "Avatar back at home base",
            "audio_cues": "Happy music",
            "status": "pending",
        },
        {
            "scene_number": 6,
            "order_index": 5,
            "title": "The Ending",
            "description": "Story concludes.",
            "dialogue_en": ["The end.", "Until next time."],
            "dialogue_filipino": None,
            "duration_seconds": 5,
            "visual_prompt": "Avatar waving goodbye",
            "audio_cues": "Soft ending music",
            "status": "pending",
        },
    ],
}

VALID_FIL_STORY_JSON = {
    "title": "Ang Nawawalang Block",
    "hook": "Isang batang avatar ang naghahanap ng nawawalang block.",
    "theme": "adventure",
    "language": "fil",
    "estimated_duration_seconds": 60,
    "scenes": [
        {
            "scene_number": 1,
            "order_index": 0,
            "title": "Simula",
            "description": "Ang avatar ay gising sa isang blocky world.",
            "dialogue_en": None,
            "dialogue_filipino": ["Nasaan ako?", "Kailangan kong uwi."],
            "duration_seconds": 10,
            "visual_prompt": "Isang blocky avatar sa grassy Roblox world",
            "audio_cues": "Gentle ambient music",
            "status": "pending",
        },
        {
            "scene_number": 2,
            "order_index": 1,
            "title": "Lakbay",
            "description": "Ang avatar ay naglalakbay sa mundo.",
            "dialogue_en": None,
            "dialogue_filipino": ["Malayo ito.", "Sana natuknan ko ito agad."],
            "duration_seconds": 10,
            "visual_prompt": "Avatar na naglalakbay sa blocky landscape",
            "audio_cues": "Footsteps on blocks",
            "status": "pending",
        },
        {
            "scene_number": 3,
            "order_index": 2,
            "title": "Hamon",
            "description": "Ang avatar ay naghadlang sa isang hamon.",
            "dialogue_en": None,
            "dialogue_filipino": ["Ay nako!", "Isang pader ang nagpapigil sa akin."],
            "duration_seconds": 15,
            "visual_prompt": "Avatar na harapin ang mataas na blocky na pader",
            "audio_cues": "Tense music",
            "status": "pending",
        },
        {
            "scene_number": 4,
            "order_index": 3,
            "title": "Resolusyon",
            "description": "Ang avatar ay natamo ang hamon.",
            "dialogue_en": None,
            "dialogue_filipino": ["Kaya ko ito!", "Nakuha ko na ang block."],
            "duration_seconds": 10,
            "visual_prompt": "Avatar na niniyak ang glowing na block",
            "audio_cues": "Triumphant music",
            "status": "pending",
        },
        {
            "scene_number": 5,
            "order_index": 4,
            "title": "Pagbalik",
            "description": "Bumabalik ang avatar sa bahay.",
            "dialogue_en": None,
            "dialogue_filipino": ["Uwi na ako!", "Kabiguan na adventure."],
            "duration_seconds": 10,
            "visual_prompt": "Avatar na nasa home base",
            "audio_cues": "Happy music",
            "status": "pending",
        },
        {
            "scene_number": 6,
            "order_index": 5,
            "title": "Katapusan",
            "description": "Natapos na ang kuwento.",
            "dialogue_en": None,
            "dialogue_filipino": ["Tapos na.", "Hanggang sa muli."],
            "duration_seconds": 5,
            "visual_prompt": "Avatar na nakiwave para sa paalam",
            "audio_cues": "Soft ending music",
            "status": "pending",
        },
    ],
}

VALID_MIXED_STORY_JSON = {
    "title": "The Block / Ang Block",
    "hook": "A young avatar / Isang batang avatar searches for a missing block.",
    "theme": "adventure",
    "language": "mixed",
    "estimated_duration_seconds": 60,
    "scenes": [
        {
            "scene_number": 1,
            "order_index": 0,
            "title": "The Beginning / Simula",
            "description": "Avatar wakes up / Ang avatar ay gising.",
            "dialogue_en": ["Where am I?"],
            "dialogue_filipino": ["Nasaan ako?"],
            "duration_seconds": 10,
            "visual_prompt": "A blocky avatar in a grassy world",
            "audio_cues": "Ambient music",
            "status": "pending",
        },
        {
            "scene_number": 2,
            "order_index": 1,
            "title": "The Journey / Lakbay",
            "description": "Avatar travels / Naglalakbay ang avatar.",
            "dialogue_en": ["This is a long way."],
            "dialogue_filipino": ["Malayo ito."],
            "duration_seconds": 10,
            "visual_prompt": "Avatar walking across blocks",
            "audio_cues": "Footsteps",
            "status": "pending",
        },
        {
            "scene_number": 3,
            "order_index": 2,
            "title": "The Conflict / Hamon",
            "description": "Avatar faces a challenge / May hamon ang avatar.",
            "dialogue_en": ["Oh no!"],
            "dialogue_filipino": ["Ay nako!"],
            "duration_seconds": 15,
            "visual_prompt": "Avatar facing a wall",
            "audio_cues": "Tense music",
            "status": "pending",
        },
        {
            "scene_number": 4,
            "order_index": 3,
            "title": "The Resolution / Resolusyon",
            "description": "Avatar overcomes / Natamo ng avatar.",
            "dialogue_en": ["I can do this!"],
            "dialogue_filipino": ["Kaya ko ito!"],
            "duration_seconds": 10,
            "visual_prompt": "Avatar holding a glowing block",
            "audio_cues": "Triumphant music",
            "status": "pending",
        },
        {
            "scene_number": 5,
            "order_index": 4,
            "title": "The Return / Pagbalik",
            "description": "Avatar returns home / Bumabalik sa bahay.",
            "dialogue_en": ["I'm home!"],
            "dialogue_filipino": ["Uwi na ako!"],
            "duration_seconds": 10,
            "visual_prompt": "Avatar at home base",
            "audio_cues": "Happy music",
            "status": "pending",
        },
        {
            "scene_number": 6,
            "order_index": 5,
            "title": "The Ending / Katapusan",
            "description": "Story concludes / Tapos na.",
            "dialogue_en": ["The end."],
            "dialogue_filipino": ["Tapos na."],
            "duration_seconds": 5,
            "visual_prompt": "Avatar waving goodbye",
            "audio_cues": "Soft ending music",
            "status": "pending",
        },
    ],
}


# ---------------------------------------------------------------------------
# Mock transport handlers
# ---------------------------------------------------------------------------


def handler_en_story(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps(VALID_EN_STORY_JSON))


def handler_fil_story(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps(VALID_FIL_STORY_JSON))


def handler_mixed_story(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps(VALID_MIXED_STORY_JSON))


def handler_markdown_fence(request: httpx.Request) -> httpx.Response:
    content = "```json\n" + json.dumps(VALID_EN_STORY_JSON) + "\n```"
    return build_chat_response(content)


def handler_malformed_json(request: httpx.Request) -> httpx.Response:
    return build_chat_response("{not valid json")


def handler_refusal_null_content(request: httpx.Request) -> httpx.Response:
    """OmniRoute refusal shape: content is null, refusal is set."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_refusal_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "refusal": "I cannot fulfill this request.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5},
        },
    )


def handler_empty_choices(request: httpx.Request) -> httpx.Response:
    """Response with no choices at all."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_empty_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [],
            "usage": {"prompt_tokens": 5, "completion_tokens": 0, "total_tokens": 5},
        },
    )


def handler_missing_fields(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps({"title": "No scenes", "language": "en"}))


def handler_wrong_scene_count(request: httpx.Request) -> httpx.Response:
    data = dict(VALID_EN_STORY_JSON)
    data["scenes"] = data["scenes"][:3]
    return build_chat_response(json.dumps(data))


def handler_invalid_ordering(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EN_STORY_JSON))
    data["scenes"][1]["order_index"] = 0
    return build_chat_response(json.dumps(data))


def handler_invalid_durations(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EN_STORY_JSON))
    data["scenes"][0]["duration_seconds"] = -5
    return build_chat_response(json.dumps(data))


def handler_duration_mismatch(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EN_STORY_JSON))
    for s in data["scenes"]:
        s["duration_seconds"] = 50
    return build_chat_response(json.dumps(data))


def handler_missing_dialogue_en(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EN_STORY_JSON))
    for s in data["scenes"]:
        s["dialogue_en"] = None
    return build_chat_response(json.dumps(data))


def handler_http_error(request: httpx.Request) -> httpx.Response:
    return httpx.Response(502, json={"error": {"message": "upstream failure"}})


def test_valid_english_story():
    """Valid English story generation returns a properly structured response."""
    transport = make_transport_handler(handler_en_story)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A young avatar searches for a missing block.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        resp = asyncio.run(generate_story(req))
        check("response is StoryGenerationResponse", isinstance(resp, StoryGenerationResponse))
        check("title", resp.title == "The Lost Block")
        check("language en", resp.language == "en")
        check("estimated duration 60", resp.estimated_duration_seconds == 60)
        check("scene count 6", len(resp.scenes) == 6)
        check("scene 1 title", resp.scenes[0].title == "The Beginning")
        check("scene 6 scene_number", resp.scenes[5].scene_number == 6)
        check("scene 1 dialogue_en present", resp.scenes[0].dialogue_en is not None)
        check("scene 1 dialogue_filipino None", resp.scenes[0].dialogue_filipino is None)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_valid_filipino_story():
    """Valid Filipino story generation returns dialogue_filipino populated."""
    transport = make_transport_handler(handler_fil_story)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="Isang batang avatar ang naghahanap ng block.",
            language="fil",
            target_duration_seconds=60,
            scene_count=6,
        )
        resp = asyncio.run(generate_story(req))
        check("language fil", resp.language == "fil")
        check("scene count 6", len(resp.scenes) == 6)
        check("scene 1 dialogue_filipino present", resp.scenes[0].dialogue_filipino is not None)
        check("scene 1 dialogue_en None", resp.scenes[0].dialogue_en is None)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_valid_mixed_story():
    """Valid mixed-language generation has both dialogue fields populated."""
    transport = make_transport_handler(handler_mixed_story)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A mixed language story.",
            language="mixed",
            target_duration_seconds=60,
            scene_count=6,
        )
        resp = asyncio.run(generate_story(req))
        check("language mixed", resp.language == "mixed")
        check("scene count 6", len(resp.scenes) == 6)
        check("dialogue_en in at least one scene", any(s.dialogue_en for s in resp.scenes))
        check("dialogue_filipino in at least one scene", any(s.dialogue_filipino for s in resp.scenes))
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_requested_scene_count():
    """Requesting 5 scenes returns exactly 5 scenes."""
    data = json.loads(json.dumps(VALID_EN_STORY_JSON))
    data["scenes"] = data["scenes"][:5]
    for i, s in enumerate(data["scenes"]):
        s["scene_number"] = i + 1
        s["order_index"] = i

    def handler(request):
        return build_chat_response(json.dumps(data))

    transport = make_transport_handler(handler)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A short story.",
            language="en",
            target_duration_seconds=50,
            scene_count=5,
        )
        resp = asyncio.run(generate_story(req))
        check("scene count 5", len(resp.scenes) == 5)
        check("scene numbers 1-5", [s.scene_number for s in resp.scenes] == [1, 2, 3, 4, 5])
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_markdown_code_fence():
    """JSON wrapped in ```json fences is parsed correctly."""
    transport = make_transport_handler(handler_markdown_fence)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        resp = asyncio.run(generate_story(req))
        check("parsed despite fence", resp.title == "The Lost Block")
        check("scene count 6", len(resp.scenes) == 6)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_malformed_json():
    """Malformed JSON raises AIResponseError."""
    transport = make_transport_handler(handler_malformed_json)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("malformed json raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("malformed json raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_refusal_null_content():
    """Refusal shape (content=null + refusal set) raises AIResponseError classified as refusal."""
    transport = make_transport_handler(handler_refusal_null_content)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("refusal null content raises", False, "Expected AIResponseError")
        except AIResponseError as exc:
            check("refusal null content raises AIResponseError", True)
            check(
                "refusal error message",
                "refused" in str(exc).lower(),
                str(exc),
            )
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_empty_choices():
    """Empty choices list raises AIResponseError classified as empty response."""
    transport = make_transport_handler(handler_empty_choices)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("empty choices raises", False, "Expected AIResponseError")
        except AIResponseError as exc:
            check("empty choices raises AIResponseError", True)
            check(
                "empty response error message",
                "empty response" in str(exc).lower(),
                str(exc),
            )
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_missing_required_fields():
    """Missing required fields raises AIResponseError."""
    transport = make_transport_handler(handler_missing_fields)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("missing fields raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("missing required fields raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_incorrect_scene_count():
    """Scene count mismatch raises AIResponseError."""
    transport = make_transport_handler(handler_wrong_scene_count)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("wrong scene count raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("incorrect scene count raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_invalid_scene_ordering():
    """Duplicate order_index raises AIResponseError."""
    transport = make_transport_handler(handler_invalid_ordering)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("invalid ordering raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("invalid scene ordering raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_invalid_durations():
    """Negative duration raises AIResponseError."""
    transport = make_transport_handler(handler_invalid_durations)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("negative duration raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("invalid durations raise AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_duration_mismatch():
    """Durations far from target raise AIResponseError."""
    transport = make_transport_handler(handler_duration_mismatch)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("duration mismatch raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("duration mismatch raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_missing_dialogue_en():
    """English language without dialogue_en raises AIResponseError."""
    transport = make_transport_handler(handler_missing_dialogue_en)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("missing dialogue_en raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("missing dialogue_en raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_provider_http_error_propagated():
    """AIProviderError from a 502 response is propagated."""
    transport = make_transport_handler(handler_http_error)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("provider error propagates", False, "Expected AIProviderError")
        except AIProviderError:
            check("AIProviderError propagated", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_not_initialized_raises_config_error():
    """Calling generate_story without init raises AIConfigurationError."""
    ai_package._client = None
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check("not initialized raises", False, "Expected AIConfigurationError")
        except AIConfigurationError:
            check("AIConfigurationError raised when not initialized", True)
    finally:
        ai_package._client = None


# ---------------------------------------------------------------------------
# Endpoint tests: POST /api/ai/generate-story (via TestClient)
# ---------------------------------------------------------------------------

def test_endpoint_valid_english_generation():
    """POST /api/ai/generate-story with valid English premise returns 200 + story."""
    transport = make_transport_handler(handler_en_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A young avatar searches for a missing block.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("title present", data.get("title") == "The Lost Block", str(data))
        check("language en", data.get("language") == "en", str(data))
        check("estimated duration 60", data.get("estimated_duration_seconds") == 60)
        check("scene count 6", len(data.get("scenes", [])) == 6, str(data))
        check("scene 1 title", data["scenes"][0]["title"] == "The Beginning")
        check("scene 6 scene_number", data["scenes"][5]["scene_number"] == 6)
        check("dialogue_en present", data["scenes"][0].get("dialogue_en") is not None)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_valid_filipino_generation():
    """POST /api/ai/generate-story with valid Filipino premise returns 200 + story."""
    transport = make_transport_handler(handler_fil_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "Isang batang avatar ang naghahanap ng block.",
                "language": "fil",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("language fil", data.get("language") == "fil", str(data))
        check("scene count 6", len(data.get("scenes", [])) == 6)
        check(
            "dialogue_filipino present",
            data["scenes"][0].get("dialogue_filipino") is not None,
        )
        check("dialogue_en None", data["scenes"][0].get("dialogue_en") is None)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_valid_mixed_generation():
    """POST /api/ai/generate-story with mixed language returns both dialogue types."""
    transport = make_transport_handler(handler_mixed_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A mixed language story.",
                "language": "mixed",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("language mixed", data.get("language") == "mixed", str(data))
        check("scene count 6", len(data.get("scenes", [])) == 6)
        check(
            "dialogue_en present somewhere",
            any(s.get("dialogue_en") for s in data.get("scenes", [])),
        )
        check(
            "dialogue_filipino present somewhere",
            any(s.get("dialogue_filipino") for s in data.get("scenes", [])),
        )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_invalid_premise():
    """Empty premise returns 422 via FastAPI request validation."""
    transport = make_transport_handler(handler_en_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("empty premise returns 422", resp.status_code == 422, resp.text)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_invalid_scene_count():
    """scene_count below 5 returns 422 via FastAPI request validation."""
    transport = make_transport_handler(handler_en_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A short story.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 4,
            },
        )
        check("scene_count 4 returns 422", resp.status_code == 422, resp.text)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_invalid_duration():
    """target_duration_seconds below 30 returns 422 via FastAPI request validation."""
    transport = make_transport_handler(handler_en_story)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A story.",
                "language": "en",
                "target_duration_seconds": 20,
                "scene_count": 6,
            },
        )
        check("duration 20 returns 422", resp.status_code == 422, resp.text)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_provider_error_502():
    """AIProviderError (502 upstream) maps to HTTP 502."""
    transport = make_transport_handler(handler_http_error)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A story.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("provider error returns 502", resp.status_code == 502, resp.text)
        body = resp.json()
        check("detail key present", "detail" in body, str(body))
        check("no raw upstream body in detail", "upstream failure" not in str(body))
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_timeout_504():
    """AITimeoutError maps to HTTP 504."""
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")
    transport = make_transport_handler(timeout_handler)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A story.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("timeout returns 504", resp.status_code == 504, resp.text)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_configuration_error_500():
    """AIConfigurationError (no client) maps to HTTP 500."""
    client, _ = make_app_client(None)
    ai_package._client = None
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A story.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("configuration error returns 500", resp.status_code == 500, resp.text)
    finally:
        client.close()
        ai_package._client = None
        main.app.dependency_overrides.clear()


def test_endpoint_malformed_ai_response_502():
    """Malformed AI response maps to HTTP 502."""
    transport = make_transport_handler(handler_malformed_json)
    client, _ = make_app_client(transport)
    try:
        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A story.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("malformed response returns 502", resp.status_code == 502, resp.text)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_does_not_create_db_records():
    """Generation does not create Story or Scene records in SQLite."""
    transport = make_transport_handler(handler_en_story)
    client, test_engine = make_app_client(transport)
    try:
        with Session(test_engine) as db:
            before_count = db.query(Story).count()

        resp = client.post(
            "/api/ai/generate-story",
            json={
                "premise": "A young avatar searches for a missing block.",
                "language": "en",
                "target_duration_seconds": 60,
                "scene_count": 6,
            },
        )
        check("endpoint returns 200", resp.status_code == 200, resp.text)

        with Session(test_engine) as db:
            after_count = db.query(Story).count()
            scenes_count = db.query(Scene).count()

        check("no Story created", after_count == before_count, f"stories: {after_count}")
        check("no Scene created", scenes_count == 0, f"scenes: {scenes_count}")
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Endpoint tests: POST /api/stories/save-generated (via TestClient)
# ---------------------------------------------------------------------------


def _make_save_payload(project_id: int, scenes=None, **overrides) -> dict:
    """Build a valid save-generated-story payload."""
    if scenes is None:
        scenes = [
            {
                "scene_number": 1,
                "order_index": 0,
                "title": "The Beginning",
                "description": "Avatar wakes up.",
                "dialogue_en": ["Where am I?"],
                "dialogue_filipino": None,
                "duration_seconds": 10,
                "visual_prompt": "Avatar in grassy world",
                "audio_cues": "Ambient music",
                "status": "pending",
            },
            {
                "scene_number": 2,
                "order_index": 1,
                "title": "The Journey",
                "description": "Avatar travels.",
                "dialogue_en": ["This is a long way."],
                "dialogue_filipino": None,
                "duration_seconds": 10,
                "visual_prompt": "Avatar walking",
                "audio_cues": "Footsteps",
                "status": "pending",
            },
            {
                "scene_number": 3,
                "order_index": 2,
                "title": "The Ending",
                "description": "Avatar finds the block.",
                "dialogue_en": ["I found it!"],
                "dialogue_filipino": None,
                "duration_seconds": 5,
                "visual_prompt": "Avatar holding glowing block",
                "audio_cues": "Happy music",
                "status": "pending",
            },
        ]
    payload = {
        "project_id": project_id,
        "title": "The Lost Block",
        "hook": "A young avatar searches for a missing block.",
        "theme": "adventure",
        "language": "en",
        "status": "completed",
        "estimated_duration_seconds": 25,
        "scenes": scenes,
    }
    payload.update(overrides)
    return payload


def _make_test_project(client, title: str = "Test Project") -> int:
    """Create a project via the existing POST /api/projects and return its ID."""
    resp = client.post(
        "/api/projects",
        json={"title": title, "status": "planning", "duration": 0},
    )
    check("test project creation returns 201", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def test_save_generated_successful():
    """POST /api/stories/save-generated saves story + all scenes and returns IDs."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, test_engine = make_app_client(transport)
    try:
        project_id = _make_test_project(client)
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id),
        )
        check("save returns 201", resp.status_code == 201, resp.text)
        data = resp.json()
        check("response has story id", "id" in data and data["id"] > 0, str(data))
        check("response has project_id", data.get("project_id") == project_id, str(data))
        check("response has title", data.get("title") == "The Lost Block", str(data))
        check("scene count 3", len(data.get("scenes", [])) == 3, str(data))
        check(
            "each scene has id",
            all(s.get("id") > 0 for s in data.get("scenes", [])),
            str(data),
        )
        check(
            "each scene has story_id",
            all(s.get("story_id") == data["id"] for s in data.get("scenes", [])),
            str(data),
        )

        # Verify persisted rows exist and match.
        with Session(test_engine) as db:
            story_rows = db.query(Story).filter(Story.id == data["id"]).all()
            scene_rows = (
                db.query(Scene)
                .filter(Scene.story_id == data["id"])
                .order_by(Scene.order_index)
                .all()
            )
        check("story persisted in DB", len(story_rows) == 1)
        check("3 scenes persisted in DB", len(scene_rows) == 3, f"got {len(scene_rows)}")
        check(
            "scene order_index 0,1,2",
            [s.order_index for s in scene_rows] == [0, 1, 2],
            str([s.order_index for s in scene_rows]),
        )
        check(
            "scene_number 1,2,3",
            [s.scene_number for s in scene_rows] == [1, 2, 3],
            str([s.scene_number for s in scene_rows]),
        )
        check(
            "scene titles preserved",
            [s.title for s in scene_rows] == ["The Beginning", "The Journey", "The Ending"],
            str([s.title for s in scene_rows]),
        )
        check(
            "dialogue_en preserved",
            scene_rows[0].dialogue_en == ["Where am I?"],
            str(scene_rows[0].dialogue_en),
        )
        check(
            "story language preserved",
            story_rows[0].language == "en",
            str(story_rows[0].language),
        )
        check(
            "story duration preserved",
            story_rows[0].estimated_duration_seconds == 25,
            str(story_rows[0].estimated_duration_seconds),
        )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_project_association():
    """Saved story is correctly associated with the referenced project."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, _ = make_app_client(transport)
    try:
        project_id = _make_test_project(client, "Assoc Project")
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id),
        )
        check("save returns 201", resp.status_code == 201, resp.text)
        data = resp.json()
        check("story project_id matches", data.get("project_id") == project_id, str(data))

        # Verify via GET /api/stories/{id} it links to the same project.
        get_resp = client.get(f"/api/stories/{data['id']}")
        check("GET story returns 200", get_resp.status_code == 200, get_resp.text)
        check(
            "GET story project_id matches",
            get_resp.json().get("project_id") == project_id,
            str(get_resp.text),
        )

        # Verify via GET /api/stories?project_id= filter.
        list_resp = client.get("/api/stories", params={"project_id": project_id})
        check("list filtered by project returns 200", list_resp.status_code == 200, list_resp.text)
        stories = list_resp.json().get("stories", [])
        check(
            "filtered list contains saved story",
            any(s["id"] == data["id"] for s in stories),
            str(list_resp.text),
        )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_scene_ordering_and_numbering():
    """Scenes are saved in submitted order with correct order_index and scene_number."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, test_engine = make_app_client(transport)
    try:
        project_id = _make_test_project(client)
        # Deliberately submit scenes with non-contiguous order_index to confirm
        # the server preserves the client-provided order_index values.
        payload = _make_save_payload(
            project_id,
            scenes=[
                {
                    "scene_number": 1,
                    "order_index": 0,
                    "title": "First",
                    "description": None,
                    "dialogue_en": ["one"],
                    "dialogue_filipino": None,
                    "duration_seconds": 5,
                    "visual_prompt": None,
                    "audio_cues": None,
                    "status": "pending",
                },
                {
                    "scene_number": 2,
                    "order_index": 5,
                    "title": "Second",
                    "description": None,
                    "dialogue_en": ["two"],
                    "dialogue_filipino": None,
                    "duration_seconds": 5,
                    "visual_prompt": None,
                    "audio_cues": None,
                    "status": "pending",
                },
                {
                    "scene_number": 3,
                    "order_index": 9,
                    "title": "Third",
                    "description": None,
                    "dialogue_en": ["three"],
                    "dialogue_filipino": None,
                    "duration_seconds": 5,
                    "visual_prompt": None,
                    "audio_cues": None,
                    "status": "pending",
                },
            ],
        )
        resp = client.post("/api/stories/save-generated", json=payload)
        check("save returns 201", resp.status_code == 201, resp.text)
        data = resp.json()
        check("3 scenes returned", len(data.get("scenes", [])) == 3, str(data))

        with Session(test_engine) as db:
            rows = (
                db.query(Scene)
                .filter(Scene.story_id == data["id"])
                .order_by(Scene.order_index)
                .all()
            )
        check(
            "order_index preserved (0,5,9)",
            [s.order_index for s in rows] == [0, 5, 9],
            str([s.order_index for s in rows]),
        )
        check(
            "scene_number preserved (1,2,3)",
            [s.scene_number for s in rows] == [1, 2, 3],
            str([s.scene_number for s in rows]),
        )
        check(
            "titles in order",
            [s.title for s in rows] == ["First", "Second", "Third"],
            str([s.title for s in rows]),
        )

        # GET /api/stories/{id} returns scenes ordered by order_index.
        get_resp = client.get(f"/api/stories/{data['id']}")
        check("GET story returns 200", get_resp.status_code == 200, get_resp.text)
        scene_list = get_resp.json().get("scenes", [])
        check(
            "GET scenes ordered by order_index",
            [s["order_index"] for s in scene_list] == [0, 5, 9],
            str([s["order_index"] for s in scene_list]),
        )
        check(
            "GET scenes numbered 1,2,3",
            [s["scene_number"] for s in scene_list] == [1, 2, 3],
            str([s["scene_number"] for s in scene_list]),
        )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_missing_project_404():
    """POST /api/stories/save-generated with nonexistent project returns 404."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, test_engine = make_app_client(transport)
    try:
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(999999),  # nonexistent project id
        )
        check("missing project returns 404", resp.status_code == 404, resp.text)
        # Confirm nothing was persisted.
        with Session(test_engine) as db:
            check("no Story created on 404", db.query(Story).count() == 0)
            check("no Scene created on 404", db.query(Scene).count() == 0)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_invalid_story_data_422():
    """Invalid story-level data returns 422 via Pydantic validation."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, test_engine = make_app_client(transport)
    try:
        project_id = _make_test_project(client)

        # Empty title -> 422
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id, title=""),
        )
        check("empty title returns 422", resp.status_code == 422, resp.text)

        # Missing required project_id -> 422
        payload = _make_save_payload(project_id)
        payload.pop("project_id")
        resp = client.post("/api/stories/save-generated", json=payload)
        check("missing project_id returns 422", resp.status_code == 422, resp.text)

        # Missing required scene scene_number -> 422
        bad_scenes = [{"order_index": 0, "title": "No number"}]
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id, scenes=bad_scenes),
        )
        check("scene missing scene_number returns 422", resp.status_code == 422, resp.text)

        # scene_number out of range (9) -> 422
        bad_scenes2 = [{"scene_number": 9, "order_index": 0, "title": "Too many"}]
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id, scenes=bad_scenes2),
        )
        check("scene_number 9 returns 422", resp.status_code == 422, resp.text)

        # Negative duration -> 422
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id, estimated_duration_seconds=-1),
        )
        check("negative duration returns 422", resp.status_code == 422, resp.text)

        # Confirm no stories persisted from any failed validation attempt.
        # (All 422 responses fail validation before any DB insert, so the DB
        # should contain zero stories from this test.)
        with Session(test_engine) as db:
            check(
                "no Story persisted after validation failures",
                db.query(Story).count() == 0,
                str(db.query(Story).count()),
            )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_rollback_on_scene_failure():
    """If a scene save fails, the entire transaction rolls back (no partial story)."""
    transport = make_transport_handler(lambda r: httpx.Response(200))
    client, test_engine = make_app_client(transport)
    try:
        project_id = _make_test_project(client)

        # Duplicate order_index across scenes violates the unique constraint
        # (story_id, order_index). The second scene insert should fail, forcing
        # a rollback so the first scene does NOT persist.
        duplicate_scenes = [
            {
                "scene_number": 1,
                "order_index": 0,
                "title": "First",
                "description": None,
                "dialogue_en": ["one"],
                "dialogue_filipino": None,
                "duration_seconds": 5,
                "visual_prompt": None,
                "audio_cues": None,
                "status": "pending",
            },
            {
                "scene_number": 2,
                "order_index": 0,  # duplicate order_index -> IntegrityError
                "title": "Second (dup order)",
                "description": None,
                "dialogue_en": ["two"],
                "dialogue_filipino": None,
                "duration_seconds": 5,
                "visual_prompt": None,
                "audio_cues": None,
                "status": "pending",
            },
        ]
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id, scenes=duplicate_scenes),
        )
        check("duplicate order_index returns 409", resp.status_code == 409, resp.text)

        # Critical: the first scene must NOT have persisted (full rollback).
        with Session(test_engine) as db:
            story_count = db.query(Story).count()
            scene_count = db.query(Scene).count()
        check("no Story persisted after rollback", story_count == 0, f"stories: {story_count}")
        check("no Scene persisted after rollback", scene_count == 0, f"scenes: {scene_count}")
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_save_generated_no_ai_provider_call():
    """Saving does NOT call the AI provider (no outbound HTTP request)."""
    # Use a handler that fails if any request is made.
    def ai_call_detector(request: httpx.Request) -> httpx.Response:
        raise AssertionError(
            f"AI provider was called during save: {request.method} {request.url}"
        )

    transport = make_transport_handler(ai_call_detector)
    client, _ = make_app_client(transport)
    try:
        project_id = _make_test_project(client)
        resp = client.post(
            "/api/stories/save-generated",
            json=_make_save_payload(project_id),
        )
        check("save returns 201 without AI call", resp.status_code == 201, resp.text)
        data = resp.json()
        check("story saved with id", "id" in data and data["id"] > 0, str(data))
        check(
            "all 3 scenes saved with ids",
            len(data.get("scenes", [])) == 3
            and all(s.get("id") > 0 for s in data["scenes"]),
            str(data),
        )
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_request_model_defaults():
    """Request model has correct defaults."""
    req = StoryGenerationRequest(premise="A premise.")
    check("default language en", req.language == "en")
    check("default target duration 60", req.target_duration_seconds == 60)
    check("default scene count 6", req.scene_count == 6)


def test_request_model_scene_count_bounds():
    """Scene count must be 5-8."""
    try:
        StoryGenerationRequest(premise="x", scene_count=4)
        check("scene_count 4 rejected", False, "Expected ValidationError")
    except Exception:
        check("scene_count 4 rejected", True)

    try:
        StoryGenerationRequest(premise="x", scene_count=9)
        check("scene_count 9 rejected", False, "Expected ValidationError")
    except Exception:
        check("scene_count 9 rejected", True)


def test_request_model_premise_empty_rejected():
    """Empty premise is rejected."""
    try:
        StoryGenerationRequest(premise="")
        check("empty premise rejected", False, "Expected ValidationError")
    except Exception:
        check("empty premise rejected", True)


def test_request_model_duration_bounds():
    """Target duration must be 30-300."""
    try:
        StoryGenerationRequest(premise="x", target_duration_seconds=20)
        check("duration 20 rejected", False, "Expected ValidationError")
    except Exception:
        check("duration 20 rejected", True)

    try:
        StoryGenerationRequest(premise="x", target_duration_seconds=400)
        check("duration 400 rejected", False, "Expected ValidationError")
    except Exception:
        check("duration 400 rejected", True)


def test_extract_json_markdown_fence():
    """_extract_json strips markdown fences."""
    content = "Here is JSON:\n```json\n{\"key\": \"value\"}\n```"
    result = _extract_json(content)
    check("fence stripped", result == '{"key": "value"}')


def test_extract_json_plain():
    """_extract_json extracts plain JSON."""
    content = 'Some text {"key": "value"} more text'
    result = _extract_json(content)
    check("plain json extracted", result == '{"key": "value"}')


def test_extract_json_no_json():
    """_extract_json raises when no JSON present."""
    try:
        _extract_json("No JSON here at all.")
        check("no json raises", False, "Expected AIResponseError")
    except AIResponseError:
        check("no json raises AIResponseError", True)


def test_parse_missing_title():
    """_parse_generated_story rejects missing title."""
    data = {
        "language": "en",
        "estimated_duration_seconds": 60,
        "scenes": [],
    }
    req = StoryGenerationRequest(premise="x", language="en", scene_count=6)
    try:
        _parse_generated_story(json.dumps(data), req)
        check("missing title raises", False, "Expected AIResponseError")
    except AIResponseError:
        check("missing title raises AIResponseError", True)


# Regression tests: system prompt JSON formatting rules
# ---------------------------------------------------------------------------

def test_system_prompt_requires_single_valid_json_object() -> None:
    """The system prompt instructs the model to output exactly one valid JSON object."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: one valid JSON object only", "ONE valid JSON object only" in prompt)
    check("prompt: no markdown fences", "No markdown fences" in prompt)
    check("prompt: no explanations", "no explanations" in prompt)


def test_system_prompt_requires_double_quotes() -> None:
    """The system prompt requires double quotes for keys and string values."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: double quotes for property names", "double quotes for ALL property names" in prompt)
    check("prompt: no single quotes", "Never use single quotes" in prompt)
    check("prompt: no unquoted keys", "or unquoted keys" in prompt)


def test_system_prompt_bans_trailing_commas_and_comments() -> None:
    """The system prompt bans trailing commas, comments, and unquoted keys."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: no trailing commas", "Never use trailing commas" in prompt)
    check("prompt: no comments", "comments (// or /* */)" in prompt)


def test_system_prompt_requires_json_escaping() -> None:
    """The system prompt requires valid JSON escaping inside strings."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: escape double quotes", "Escape double quotes" in prompt)
    check("prompt: escape backslashes", "backslashes" in prompt)
    check("prompt: escape newlines", "newline" in prompt)
    check("prompt: valid JSON escaping", "valid JSON escaping" in prompt)


def test_system_prompt_dialogue_is_array_or_null() -> None:
    """The system prompt requires dialogue fields to be arrays of strings or null."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: dialogue_en array or null", "dialogue_en and dialogue_filipino must always be arrays of strings or null" in prompt)


def test_system_prompt_audio_cues_is_string_or_null() -> None:
    """The system prompt requires audio_cues to be string or null, never an array."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: audio_cues string or null", "audio_cues must be a single string or null — never an array" in prompt)


def test_system_prompt_uses_null_for_optional() -> None:
    """The system prompt instructs using null for optional fields."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: null for optional fields", "Use null for optional fields when appropriate" in prompt)


def test_system_prompt_requires_all_required_fields_and_scene_count() -> None:
    """The system prompt requires every required field and exact scene count."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    check("prompt: include every required field", "Include every required field" in prompt)
    check("prompt: exactly {scene_count} scenes", "exactly {scene_count} scenes" in prompt)


def test_system_prompt_example_is_valid_json() -> None:
    """The example embedded in the system prompt parses as valid JSON."""
    prompt = ai_package.story_generator._SYSTEM_PROMPT_TEMPLATE
    marker = "Example (valid JSON):"
    start = prompt.find(marker)
    check("prompt contains example block", start != -1)
    if start == -1:
        return
    example_text = prompt[start + len(marker):]
    open_brace = example_text.find("{")
    check("example starts with {", open_brace != -1)
    if open_brace == -1:
        return
    depth = 0
    in_string = False
    escape = False
    end = -1
    for i in range(open_brace, len(example_text)):
        ch = example_text[i]
        if escape:
            escape = False
            continue
        if in_string:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    check("example has balanced braces", end != -1)
    if end == -1:
        return
    example_json = example_text[open_brace:end]
    # The template is .format()-produced, so {{ and }} appear in source. Convert
    # them back to single braces before parsing, then verify valid JSON.
    example_json = example_json.replace("{{", "{").replace("}}", "}")
    try:
        data = json.loads(example_json)
        check("example parses as valid JSON", True)
        check("example has title", data.get("title") == "The Lost Block")
        check("example has scenes list", isinstance(data.get("scenes"), list) and len(data["scenes"]) == 1)
        scene = data["scenes"][0]
        check("example scene has dialogue_en array", isinstance(scene.get("dialogue_en"), list))
        check("example dialogue contains escaped quote", "hello" in scene["dialogue_en"][0])
        check("example audio_cues is string", isinstance(scene.get("audio_cues"), str))
    except json.JSONDecodeError as exc:
        check("example parses as valid JSON", False, str(exc))


# Regression tests: token budget and length-limited responses
# ---------------------------------------------------------------------------

def handler_request_echoes_max_tokens(request: httpx.Request) -> httpx.Response:
    """Mock handler that verifies max_tokens=4096 was sent and returns a valid story."""
    body = json.loads(request.content.decode())
    if body.get("max_tokens") != MAX_OUTPUT_TOKENS:
        return httpx.Response(
            400,
            json={
                "error": {
                    "message": f"expected max_tokens={MAX_OUTPUT_TOKENS}, got {body.get('max_tokens')!r}",
                }
            },
        )
    return build_chat_response(json.dumps(VALID_EN_STORY_JSON))


def handler_length_limited_null_content(request: httpx.Request) -> httpx.Response:
    """OmniRoute length-limited response: finish_reason=length, content=null."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_length_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": None},
                    "finish_reason": "length",
                }
            ],
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": 4096,
                "total_tokens": 4146,
            },
        },
    )


def test_outgoing_request_includes_max_tokens() -> None:
    """generate_story sends max_tokens=4096 (not 2048) to the provider."""
    transport = make_transport_handler(handler_request_echoes_max_tokens)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A young avatar searches for a missing block.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            resp = asyncio.run(generate_story(req))
            check(
                "max_tokens=4096 sent and story parsed",
                resp.title == "The Lost Block",
            )
        except AIResponseError as exc:
            check(
                "max_tokens=4096 sent and story parsed",
                False,
                f"Unexpected AIResponseError: {exc}",
            )
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_length_limited_null_content_raises_empty_response() -> None:
    """finish_reason=length with content=null raises AIResponseError (empty response)."""
    transport = make_transport_handler(handler_length_limited_null_content)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check(
                "length-limited null content raises",
                False,
                "Expected AIResponseError",
            )
        except AIResponseError as exc:
            check(
                "length-limited null content raises AIResponseError",
                True,
            )
            check(
                "empty response error message",
                "empty response" in str(exc).lower(),
                str(exc),
            )
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def handler_incomplete_json(request: httpx.Request) -> httpx.Response:
    """Mock handler returning non-null but incomplete/truncated JSON content."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_incomplete_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        # Truncated JSON: opens an object but never closes it.
                        "content": '{ "title": "The Lost Block", "scenes": [ { "scene_number": 1, "title": "The Beginning", "description": "Avatar wakes up."',
                    },
                    "finish_reason": "length",
                }
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 4096,
                "total_tokens": 4216,
            },
        },
    )


def test_diagnostic_logging_captures_metadata_for_incomplete_json() -> None:
    """Diagnostic logging captures finish_reason, content_length, model,
    completion_tokens, total_tokens, json_error_category, json_error_position
    for incomplete JSON failures, without exposing content, prompts, or secrets.
    """
    transport = make_transport_handler(handler_incomplete_json)
    make_ai_client_for_app(transport)
    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    logger_ai = logging.getLogger("ai.story_generator")
    logger_ai.setLevel(logging.WARNING)
    logger_ai.addHandler(handler)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check(
                "incomplete json raises AIResponseError",
                False,
                "Expected AIResponseError",
            )
        except AIResponseError as exc:
            check(
                "incomplete json raises AIResponseError",
                True,
            )
            check(
                "error message is incomplete JSON",
                "incomplete" in str(exc).lower(),
                str(exc),
            )
        log_output = log_stream.getvalue()
        check(
            "log contains finish_reason",
            "finish_reason=length" in log_output,
            log_output,
        )
        check(
            "log contains content_length",
            "content_length=" in log_output,
            log_output,
        )
        check(
            "log contains model",
            "model=kc/kilo-auto/free" in log_output,
            log_output,
        )
        check(
            "log contains completion_tokens",
            "completion_tokens=4096" in log_output,
            log_output,
        )
        check(
            "log contains total_tokens",
            "total_tokens=4216" in log_output,
            log_output,
        )
        check(
            "log contains json_error_category",
            "json_error_category=incomplete_json" in log_output,
            log_output,
        )
        check(
            "log contains json_error_position",
            "json_error_position=" in log_output,
            log_output,
        )
        # Never log generated story content.
        check(
            "log does not contain story content",
            "The Lost Block" not in log_output,
            log_output,
        )
        check(
            "log does not contain premise",
            "A story." not in log_output,
            log_output,
        )
        check(
            "log does not contain api key",
            "test-key-12345" not in log_output,
            log_output,
        )
    finally:
        logger_ai.removeHandler(handler)
        asyncio.run(ai_package.shutdown_ai_client())


def handler_stop_finished_malformed_json(request: httpx.Request) -> httpx.Response:
    """Mock handler returning non-null malformed JSON with finish_reason=stop."""
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_malformed_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        # Malformed JSON: unquoted key causes json.JSONDecodeError.
                        "content": '{ "title": Broken, "scenes": [] }',
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 80,
                "completion_tokens": 150,
                "total_tokens": 230,
            },
        },
    )


def test_diagnostic_logging_captures_metadata_for_malformed_json_stop() -> None:
    """Diagnostic logging captures required metadata for malformed JSON with
    finish_reason=stop (not truncated), without exposing content or secrets."""
    transport = make_transport_handler(handler_stop_finished_malformed_json)
    make_ai_client_for_app(transport)
    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    logger_ai = logging.getLogger("ai.story_generator")
    logger_ai.setLevel(logging.WARNING)
    logger_ai.addHandler(handler)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check(
                "malformed json raises AIResponseError",
                False,
                "Expected AIResponseError",
            )
        except AIResponseError as exc:
            check(
                "malformed json raises AIResponseError",
                True,
            )
        log_output = log_stream.getvalue()
        check(
            "log contains finish_reason=stop",
            "finish_reason=stop" in log_output,
            log_output,
        )
        check(
            "log contains json_error_category=malformed_json",
            "json_error_category=malformed_json" in log_output,
            log_output,
        )
        check(
            "log contains completion_tokens=150",
            "completion_tokens=150" in log_output,
            log_output,
        )
        check(
            "log contains total_tokens=230",
            "total_tokens=230" in log_output,
            log_output,
        )
        # Never log generated story content or secrets.
        check(
            "log does not contain story content",
            "Broken" not in log_output,
            log_output,
        )
        check(
            "log does not contain api key",
            "test-key-12345" not in log_output,
            log_output,
        )
    finally:
        logger_ai.removeHandler(handler)
        asyncio.run(ai_package.shutdown_ai_client())


def handler_malformed_json_unknown_finish_reason(request: httpx.Request) -> httpx.Response:
    """Mock handler returning malformed JSON with NO finish_reason field.

    Used to verify the conservative classification path: when finish_reason is
    unknown or missing, the category must come from the exception message only
    and must never falsely claim truncation (incomplete_json) just because
    parsing failed.
    """
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl_unknown_123",
            "object": "chat.completion",
            "model": "kc/kilo-auto/free",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        # Malformed JSON: unquoted key causes json.JSONDecodeError.
                        "content": '{ "title": Broken, "scenes": [] }',
                        # NOTE: no "finish_reason" key at all (unknown/missing).
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 80,
                "completion_tokens": 150,
                "total_tokens": 230,
            },
        },
    )


def test_diagnostic_logging_unknown_finish_reason_conservative() -> None:
    """With an unknown/missing finish_reason, json_error_category must come
    from the exception message only and must never falsely claim truncation.
    """
    transport = make_transport_handler(handler_malformed_json_unknown_finish_reason)
    make_ai_client_for_app(transport)
    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    logger_ai = logging.getLogger("ai.story_generator")
    logger_ai.setLevel(logging.WARNING)
    logger_ai.addHandler(handler)
    try:
        req = StoryGenerationRequest(
            premise="A story.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check(
                "malformed json with unknown finish reason raises AIResponseError",
                False,
                "Expected AIResponseError",
            )
        except AIResponseError as exc:
            check(
                "malformed json with unknown finish reason raises AIResponseError",
                True,
            )
        log_output = log_stream.getvalue()
        check(
            "log records finish_reason=None when unknown",
            "finish_reason=None" in log_output,
            log_output,
        )
        # Malformed content still yields malformed_json from the message...
        check(
            "log contains json_error_category=malformed_json from message",
            "json_error_category=malformed_json" in log_output,
            log_output,
        )
        # ...but never falsely claims truncation when finish_reason is unknown.
        check(
            "log does not falsely claim incomplete_json for unknown finish reason",
            "json_error_category=incomplete_json" not in log_output,
            log_output,
        )
        # Never log story content or secrets.
        check(
            "log does not contain story content",
            "Broken" not in log_output,
            log_output,
        )
        check(
            "log does not contain api key",
            "test-key-12345" not in log_output,
            log_output,
        )
    finally:
        logger_ai.removeHandler(handler)
        asyncio.run(ai_package.shutdown_ai_client())


def handler_timeout_on_chat(request: httpx.Request) -> httpx.Response:
    """Mock handler that raises httpx.TimeoutException (provider timeout)."""
    raise httpx.TimeoutException("read timeout")


def test_timeout_propagates_as_ai_timeout_error() -> None:
    """provider read timeout raises AITimeoutError (504) from generate_story."""
    transport = make_transport_handler(handler_timeout_on_chat)
    make_ai_client_for_app(transport)
    try:
        req = StoryGenerationRequest(
            premise="A young avatar searches for a missing block.",
            language="en",
            target_duration_seconds=60,
            scene_count=6,
        )
        try:
            asyncio.run(generate_story(req))
            check(
                "provider timeout raises AITimeoutError",
                False,
                "Expected AITimeoutError",
            )
        except AITimeoutError as exc:
            check(
                "provider timeout raises AITimeoutError",
                True,
            )
            check(
                "timeout message mentions seconds",
                "timed out after" in str(exc),
                str(exc),
            )
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import traceback

    print("=" * 60)
    print("Milestone 04D: Backend AI Story Generator - Verification Tests")
    print("=" * 60)

    tests = [
        # Request model validation
        test_request_model_defaults,
        test_request_model_scene_count_bounds,
        test_request_model_premise_empty_rejected,
        test_request_model_duration_bounds,
        # _extract_json helper
        test_extract_json_markdown_fence,
        test_extract_json_plain,
        test_extract_json_no_json,
        # _parse_generated_story helper
        test_parse_missing_title,
        # Regression: system prompt JSON formatting rules
        test_system_prompt_requires_single_valid_json_object,
        test_system_prompt_requires_double_quotes,
        test_system_prompt_bans_trailing_commas_and_comments,
        test_system_prompt_requires_json_escaping,
        test_system_prompt_dialogue_is_array_or_null,
        test_system_prompt_audio_cues_is_string_or_null,
        test_system_prompt_uses_null_for_optional,
        test_system_prompt_example_is_valid_json,
        test_system_prompt_requires_all_required_fields_and_scene_count,
        # Generation tests
        test_valid_english_story,
        test_valid_filipino_story,
        test_valid_mixed_story,
        test_requested_scene_count,
        test_markdown_code_fence,
        test_malformed_json,
        test_missing_required_fields,
        test_incorrect_scene_count,
        test_invalid_scene_ordering,
        test_invalid_durations,
        test_duration_mismatch,
        test_missing_dialogue_en,
        test_provider_http_error_propagated,
        test_not_initialized_raises_config_error,
        # Regression: token budget
        test_outgoing_request_includes_max_tokens,
        test_length_limited_null_content_raises_empty_response,
        # Regression: diagnostic logging for JSON failures
        test_diagnostic_logging_captures_metadata_for_incomplete_json,
        test_diagnostic_logging_captures_metadata_for_malformed_json_stop,
        test_diagnostic_logging_unknown_finish_reason_conservative,
        # Regression: timeout propagation
        test_timeout_propagates_as_ai_timeout_error,
        # Endpoint tests: POST /api/ai/generate-story
        test_endpoint_valid_english_generation,
        test_endpoint_valid_filipino_generation,
        test_endpoint_valid_mixed_generation,
        test_endpoint_invalid_premise,
        test_endpoint_invalid_scene_count,
        test_endpoint_invalid_duration,
        test_endpoint_provider_error_502,
        test_endpoint_timeout_504,
        test_endpoint_configuration_error_500,
        test_endpoint_malformed_ai_response_502,
        test_endpoint_does_not_create_db_records,
        # Endpoint tests: POST /api/stories/save-generated
        test_save_generated_successful,
        test_save_generated_project_association,
        test_save_generated_scene_ordering_and_numbering,
        test_save_generated_missing_project_404,
        test_save_generated_invalid_story_data_422,
        test_save_generated_rollback_on_scene_failure,
        test_save_generated_no_ai_provider_call,
    ]

    for test_fn in tests:
        print(f"\n{'=' * 60}")
        print(f"Running {test_fn.__name__}")
        print(f"{'=' * 60}")
        try:
            test_fn()
        except Exception as exc:
            print(f"  ERROR: {test_fn.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
            failed.append((test_fn.__name__, str(exc)))

    print("\n" + "=" * 60)
    print(f"RESULTS: {len(passed)} passed, {len(failed)} failed out of {len(tests)} tests")
    print("=" * 60)

    if failed:
        print("\nFAILED TESTS:")
        for name, detail in failed:
            print(f"  - {name}: {detail}")
        sys.exit(1)
    else:
        print("\nAll tests passed!")
        sys.exit(0)


# ---------------------------------------------------------------------------