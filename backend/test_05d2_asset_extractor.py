"""Standalone verification tests for Milestone 05D-2: AI Asset Extraction.

Tests the asset extraction service using mocked AI responses -- no real
OmniRoute API calls are made. Uses an isolated in-memory SQLite database.

Run with:  python test_05d2_asset_extractor.py   (from the backend directory)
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
from ai.asset_extractor import (
    AssetExtractionRequest,
    AssetExtractionResponse,
    extract_assets,
)

import main
from database import Base, engine as _db_engine, SessionLocal, get_db
from models import (
    Project,
    Story,
    Scene,
    Character,
    Environment,
    CharacterReference,
    EnvironmentReference,
    StoryCharacter,
    StoryEnvironment,
)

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
    make_ai_client_for_app(transport)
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




ALL_TABLE_MODELS = [
    Project,
    Story,
    Scene,
    Character,
    Environment,
    CharacterReference,
    EnvironmentReference,
    StoryCharacter,
    StoryEnvironment,
]


def table_counts(engine):
    """Return counts for all nine DB tables in stable order."""
    with Session(engine) as db:
        return [db.query(m).count() for m in ALL_TABLE_MODELS]


def seed_project_story_scenes(engine, scene_titles=None):
    """Insert a project + story + scenes directly into the isolated test DB."""
    if scene_titles is None:
        scene_titles = ["Opening", "Journey", "Ending"]
    with Session(engine) as db:
        project = Project(title="Test Project", status="planning", duration=0)
        db.add(project)
        db.flush()
        story = Story(
            project_id=project.id,
            title="Test Story",
            language="en",
            status="draft",
            estimated_duration_seconds=60,
        )
        db.add(story)
        db.flush()
        scene_ids = []
        for i, title in enumerate(scene_titles):
            scene = Scene(
                story_id=story.id,
                scene_number=i + 1,
                order_index=i,
                title=title,
                description=f"Description {title}",
                dialogue_en=[f"Hello from scene {i + 1}"],
                dialogue_filipino=[f"Kumusta sa eksena {i + 1}"],
                visual_prompt=f"Visual {title}",
                audio_cues=f"Ambient sound {i + 1}",
                status="pending",
            )
            db.add(scene)
            db.flush()
            scene_ids.append(scene.id)
        db.commit()
        return project.id, story.id, scene_ids


def seed_asset(engine, kind, project_id, name, status="active"):
    """Insert a character or environment directly into the isolated test DB."""
    with Session(engine) as db:
        if kind == "character":
            obj = Character(
                project_id=project_id,
                name=name,
                description="existing",
                visual_description="existing visual",
                status=status,
            )
        else:
            obj = Environment(
                project_id=project_id,
                name=name,
                description="existing",
                visual_description="existing visual",
                status=status,
            )
        db.add(obj)
        db.commit()
        return obj.id


VALID_EXTRACTION_JSON = {
    "characters": [
        {
            "name": "Nova",
            "description": "A brave avatar",
            "visual_description": "Blocky hero with blue helmet",
            "scene_ids": [1, 2],
        },
        {
            "name": "Rival",
            "description": "A competing avatar",
            "visual_description": "Blocky rival with red armor",
            "scene_ids": [3],
        },
    ],
    "environments": [
        {
            "name": "Neon City",
            "description": "A bright city",
            "visual_description": "Glowing blocky skyscrapers",
            "scene_ids": [1, 3],
        }
    ],
}


def handler_valid_extraction(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps(VALID_EXTRACTION_JSON))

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


def handler_markdown_fence(request: httpx.Request) -> httpx.Response:
    content = "```json\n" + json.dumps(VALID_EXTRACTION_JSON) + "\n```"
    return build_chat_response(content)


def handler_malformed_json(request: httpx.Request) -> httpx.Response:
    return build_chat_response("{not valid json")


def handler_truncated_json(request: httpx.Request) -> httpx.Response:
    return build_chat_response('{"characters": [{"name": "Nova", "scene_ids": [1,')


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


def handler_http_error(request: httpx.Request) -> httpx.Response:
    return httpx.Response(502, json={"error": {"message": "upstream failure"}})


def handler_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.TimeoutException("read timeout")


def handler_capture_request(captured: dict):
    """Return a handler that captures the request and returns valid extraction."""
    def _handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return build_chat_response(json.dumps(VALID_EXTRACTION_JSON))
    return _handler


def handler_excess_fields(request: httpx.Request) -> httpx.Response:
    """AI returns fields that must NOT appear in the AI model (is_duplicate etc.)."""
    data = json.loads(json.dumps(VALID_EXTRACTION_JSON))
    data["characters"][0]["is_duplicate"] = True
    data["characters"][0]["existing_asset_id"] = 42
    data["characters"][0]["status"] = "active"
    data["characters"][0]["project_id"] = 7
    return build_chat_response(json.dumps(data))


def handler_missing_name(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EXTRACTION_JSON))
    data["characters"][0] = {"description": "no name", "scene_ids": [1]}
    return build_chat_response(json.dumps(data))


def handler_bad_scene_id_type(request: httpx.Request) -> httpx.Response:
    data = json.loads(json.dumps(VALID_EXTRACTION_JSON))
    data["characters"][0]["scene_ids"] = ["abc", None, 1]
    return build_chat_response(json.dumps(data))


def handler_empty_result(request: httpx.Request) -> httpx.Response:
    return build_chat_response(json.dumps({"characters": [], "environments": []}))



# ---------------------------------------------------------------------------
# Service-level tests (mocked AI + isolated in-memory DB)
# ---------------------------------------------------------------------------


def _run_extract(engine, handler, story_id):
    """Run extract_assets with a mocked AI client and a fresh session."""
    transport = make_transport_handler(handler)
    make_ai_client_for_app(transport)
    with Session(engine) as db:
        return asyncio.run(
            extract_assets(AssetExtractionRequest(story_id=story_id), db)
        )


def test_service_valid_extraction():
    """Valid AI output is validated and enriched; DB counts stay unchanged."""
    engine = make_test_engine()
    _, story_id, scene_ids = seed_project_story_scenes(engine)
    before = table_counts(engine)
    try:
        resp = _run_extract(engine, handler_valid_extraction, story_id)
        check("response type", isinstance(resp, AssetExtractionResponse))
        check("two characters", len(resp.characters) == 2)
        check("one environment", len(resp.environments) == 1)
        check("character name", resp.characters[0].name == "Nova")
        check("character description", resp.characters[0].description == "A brave avatar")
        check(
            "character visual_description",
            resp.characters[0].visual_description == "Blocky hero with blue helmet",
        )
        check("character scene_ids valid", resp.characters[0].scene_ids == scene_ids[:2])
        check("environment scene_ids valid", resp.environments[0].scene_ids == [scene_ids[0], scene_ids[2]])
        check("not duplicate", resp.characters[0].is_duplicate is False)
        check("no existing id", resp.characters[0].existing_asset_id is None)
        check("db counts unchanged", table_counts(engine) == before)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_drops_invalid_scene_ids():
    """Nonexistent and foreign-story scene IDs are dropped, valid ones kept."""
    engine = make_test_engine()
    project_id, story_id, scene_ids = seed_project_story_scenes(engine)
    _, _, foreign_ids = seed_project_story_scenes(engine, ["Foreign"])
    before = table_counts(engine)

    def handler(request):
        data = json.loads(json.dumps(VALID_EXTRACTION_JSON))
        data["characters"][0]["scene_ids"] = [
            scene_ids[0],
            999999,
            foreign_ids[0],
            scene_ids[1],
        ]
        return build_chat_response(json.dumps(data))

    try:
        resp = _run_extract(engine, handler, story_id)
        check(
            "invalid scene IDs dropped",
            resp.characters[0].scene_ids == [scene_ids[0], scene_ids[1]],
            str(resp.characters[0].scene_ids),
        )
        check("db counts unchanged", table_counts(engine) == before)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_empty_story_scenes():
    """Story with no scenes returns empty scene_ids arrays without error."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine, [])
    before = table_counts(engine)
    try:
        resp = _run_extract(engine, handler_valid_extraction, story_id)
        check("all character scene_ids empty", all(c.scene_ids == [] for c in resp.characters))
        check("all environment scene_ids empty", all(e.scene_ids == [] for e in resp.environments))
        check("db counts unchanged", table_counts(engine) == before)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())



def test_service_project_wide_duplicates():
    """Case-insensitive trimmed exact match finds duplicates across the project."""
    engine = make_test_engine()
    project_id, story_id, scene_ids = seed_project_story_scenes(engine)
    char_id = seed_asset(engine, "character", project_id, "  nova  ")
    env_id = seed_asset(engine, "environment", project_id, "NEON CITY")
    other_engine = make_test_engine()
    other_project_id, _, _ = seed_project_story_scenes(other_engine)
    seed_asset(other_engine, "character", other_project_id, "Rival")
    before = table_counts(engine)
    try:
        resp = _run_extract(engine, handler_valid_extraction, story_id)
        nova = resp.characters[0]
        check("trimmed/case-insensitive char duplicate", nova.is_duplicate is True)
        check("char existing_asset_id", nova.existing_asset_id == char_id)
        neon = resp.environments[0]
        check("case-insensitive env duplicate", neon.is_duplicate is True)
        check("env existing_asset_id", neon.existing_asset_id == env_id)
        rival = resp.characters[1]
        check(
            "foreign-project asset not matched",
            rival.is_duplicate is False and rival.existing_asset_id is None,
        )
        check("db counts unchanged", table_counts(engine) == before)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_duplicate_beyond_first_page():
    """Duplicate detection checks all assets, not just page 1 (limit=100)."""
    engine = make_test_engine()
    project_id, story_id, _ = seed_project_story_scenes(engine)
    target_id = None
    for i in range(105):
        name = "Nova" if i == 103 else f"Extra Character {i}"
        cid = seed_asset(engine, "character", project_id, name)
        if i == 103:
            target_id = cid
    before = table_counts(engine)

    def handler(request):
        data = {"characters": [
            {"name": "nova", "description": None, "visual_description": None, "scene_ids": []}
        ], "environments": []}
        return build_chat_response(json.dumps(data))

    try:
        resp = _run_extract(engine, handler, story_id)
        check("duplicate beyond first page found", resp.characters[0].is_duplicate is True)
        check("existing id beyond page correct", resp.characters[0].existing_asset_id == target_id)
        check("db counts unchanged", table_counts(engine) == before)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())



def test_service_ai_refusal():
    """AI refusal (content null + refusal set) raises AIResponseError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    try:
        try:
            _run_extract(engine, handler_refusal_null_content, story_id)
            check("refusal raises", False, "Expected AIResponseError")
        except AIResponseError as exc:
            check("refusal raises AIResponseError", "refused" in str(exc).lower(), str(exc))
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_malformed_json():
    """Malformed JSON raises AIResponseError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    try:
        try:
            _run_extract(engine, handler_malformed_json, story_id)
            check("malformed json raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("malformed json raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_truncated_json():
    """Truncated JSON raises AIResponseError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    try:
        try:
            _run_extract(engine, handler_truncated_json, story_id)
            check("truncated json raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("truncated json raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_invalid_proposal_fields():
    """Missing required name raises AIResponseError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    try:
        try:
            _run_extract(engine, handler_missing_name, story_id)
            check("missing name raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("missing name raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_bad_scene_id_type():
    """Non-integer scene_ids raise AIResponseError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    try:
        try:
            _run_extract(engine, handler_bad_scene_id_type, story_id)
            check("bad scene id type raises", False, "Expected AIResponseError")
        except AIResponseError:
            check("bad scene id type raises AIResponseError", True)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_missing_ai_configuration():
    """extract_assets without an initialized client raises AIConfigurationError."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    ai_package._client = None
    try:
        with Session(engine) as db:
            try:
                asyncio.run(
                    extract_assets(AssetExtractionRequest(story_id=story_id), db)
                )
                check("missing config raises", False, "Expected AIConfigurationError")
            except AIConfigurationError:
                check("AIConfigurationError raised when not initialized", True)
    finally:
        ai_package._client = None


def test_service_story_not_found():
    """Nonexistent story raises a not-found error (404 at the endpoint layer)."""
    engine = make_test_engine()
    ai_package._client = None
    try:
        with Session(engine) as db:
            try:
                asyncio.run(
                    extract_assets(AssetExtractionRequest(story_id=999999), db)
                )
                check("missing story raises", False, "Expected error")
            except Exception as exc:
                check("missing story raises error", True)
                check(
                    "missing story is not an AI error",
                    not isinstance(exc, AIError),
                    type(exc).__name__,
                )
    finally:
        ai_package._client = None



def test_service_prompt_includes_all_scene_fields():
    """Verify the AI prompt includes all non-empty scene content fields."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    captured = {}
    try:
        _run_extract(engine, handler_capture_request(captured), story_id)
        check("request captured", "payload" in captured)
        payload = captured["payload"]
        check("messages present", "messages" in payload)
        user_msg = payload["messages"][0]["content"]
        # Required identifiers
        check("scene id in prompt", "Scene ID:" in user_msg)
        check("scene_number in prompt", "scene_number:" in user_msg)
        # All content fields
        check("title in prompt", "title:" in user_msg)
        check("description in prompt", "description:" in user_msg)
        check("dialogue_en in prompt", "dialogue_en:" in user_msg)
        check("dialogue_filipino in prompt", "dialogue_filipino:" in user_msg)
        check("visual_prompt in prompt", "visual_prompt:" in user_msg)
        check("audio_cues in prompt", "audio_cues:" in user_msg)
        # Specific values
        check("scene title value", "Opening" in user_msg)
        check("dialogue_en value", "Hello from scene 1" in user_msg)
        check("dialogue_filipino value", "Kumusta sa eksena 1" in user_msg)
        check("audio_cues value", "Ambient sound 1" in user_msg)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_prompt_omits_empty_optional_fields():
    """Verify empty/None optional fields are omitted from the prompt."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine, ["Bare"])
    # Clear optional fields for the single scene
    with Session(engine) as db:
        scene = db.query(Scene).filter(Scene.story_id == story_id).first()
        scene.title = "Bare"
        scene.description = None
        scene.dialogue_en = None
        scene.dialogue_filipino = None
        scene.visual_prompt = None
        scene.audio_cues = None
        db.commit()
    captured = {}
    try:
        _run_extract(engine, handler_capture_request(captured), story_id)
        user_msg = captured["payload"]["messages"][0]["content"]
        check("scene id still present", "Scene ID:" in user_msg)
        check("scene_number still present", "scene_number:" in user_msg)
        check("title still present", "title:" in user_msg)
        check("description omitted", "description:" not in user_msg)
        check("dialogue_en omitted", "dialogue_en:" not in user_msg)
        check("dialogue_filipino omitted", "dialogue_filipino:" not in user_msg)
        check("visual_prompt omitted", "visual_prompt:" not in user_msg)
        check("audio_cues omitted", "audio_cues:" not in user_msg)
    finally:
        asyncio.run(ai_package.shutdown_ai_client())


def test_service_sanitized_logging():
    """Diagnostic logging never exposes AI output, prompts, or the API key."""
    engine = make_test_engine()
    _, story_id, _ = seed_project_story_scenes(engine)
    transport = make_transport_handler(handler_truncated_json)
    make_ai_client_for_app(transport)
    log_stream = io.StringIO()
    log_handler = logging.StreamHandler(log_stream)
    logger = logging.getLogger("ai.asset_extractor")
    logger.setLevel(logging.WARNING)
    logger.addHandler(log_handler)
    try:
        with Session(engine) as db:
            try:
                asyncio.run(
                    extract_assets(AssetExtractionRequest(story_id=story_id), db)
                )
            except AIResponseError:
                pass
        log_output = log_stream.getvalue()
        check("log does not contain asset name", "Nova" not in log_output, log_output)
        check("log does not contain api key", "test-key-12345" not in log_output, log_output)
        check("log does not contain story title", "Test Story" not in log_output, log_output)
    finally:
        logger.removeHandler(log_handler)
        asyncio.run(ai_package.shutdown_ai_client())


# ---------------------------------------------------------------------------
# Endpoint tests (POST /api/ai/extract-assets via TestClient)
# ---------------------------------------------------------------------------


def test_endpoint_valid_extraction():
    """Endpoint returns 200 with proposals; no DB rows are written."""
    transport = make_transport_handler(handler_valid_extraction)
    client, test_engine = make_app_client(transport)
    try:
        project_id, story_id, scene_ids = seed_project_story_scenes(test_engine)
        before = table_counts(test_engine)
        resp = client.post("/api/ai/extract-assets", json={"story_id": story_id})
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        data = resp.json()
        check("two characters in response", len(data.get("characters", [])) == 2, str(data))
        check("one environment in response", len(data.get("environments", [])) == 1, str(data))
        check("character fields present", data["characters"][0]["name"] == "Nova", str(data))
        check(
            "duplicate fields present",
            all(
                "is_duplicate" in c and "existing_asset_id" in c
                for c in data["characters"] + data["environments"]
            ),
            str(data),
        )
        check("db counts unchanged", table_counts(test_engine) == before)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_missing_story_404():
    """Nonexistent story returns 404 and no DB rows are written."""
    transport = make_transport_handler(handler_valid_extraction)
    client, test_engine = make_app_client(transport)
    try:
        before = table_counts(test_engine)
        resp = client.post("/api/ai/extract-assets", json={"story_id": 999999})
        check("missing story returns 404", resp.status_code == 404, resp.text)
        check("db counts unchanged after 404", table_counts(test_engine) == before)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()


def test_endpoint_all_db_tables_and_files_unchanged():
    """No writes to any of the nine tables and no asset storage files created."""
    transport = make_transport_handler(handler_valid_extraction)
    client, test_engine = make_app_client(transport)
    try:
        _, story_id, _ = seed_project_story_scenes(test_engine)
        before = table_counts(test_engine)
        storage_files = []
        for root, _dirs, files in os.walk(os.getcwd()):
            for name in files:
                if name.startswith("asset") and name.endswith((".png", ".jpg", ".jpeg", ".glb")):
                    storage_files.append(os.path.join(root, name))
        resp = client.post("/api/ai/extract-assets", json={"story_id": story_id})
        check("endpoint returns 200", resp.status_code == 200, resp.text)
        check("all nine table counts unchanged", table_counts(test_engine) == before)
        after_files = []
        for root, _dirs, files in os.walk(os.getcwd()):
            for name in files:
                if name.startswith("asset") and name.endswith((".png", ".jpg", ".jpeg", ".glb")):
                    after_files.append(os.path.join(root, name))
        check("no asset files created/modified", after_files == storage_files)
    finally:
        client.close()
        asyncio.run(ai_package.shutdown_ai_client())
        main.app.dependency_overrides.clear()



# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import traceback

    print("=" * 60)
    print("Milestone 05D-2: AI Asset Extraction - Verification Tests")
    print("=" * 60)

    tests = [
        # Service-level tests
        test_service_valid_extraction,
        test_service_drops_invalid_scene_ids,
        test_service_empty_story_scenes,
        test_service_project_wide_duplicates,
        test_service_duplicate_beyond_first_page,
        test_service_ai_refusal,
        test_service_malformed_json,
        test_service_truncated_json,
        test_service_invalid_proposal_fields,
        test_service_bad_scene_id_type,
        test_service_missing_ai_configuration,
        test_service_story_not_found,
        test_service_prompt_includes_all_scene_fields,
        test_service_prompt_omits_empty_optional_fields,
        test_service_sanitized_logging,
        # Endpoint tests
        test_endpoint_valid_extraction,
        test_endpoint_missing_story_404,
        test_endpoint_all_db_tables_and_files_unchanged,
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
