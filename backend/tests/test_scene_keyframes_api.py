"""API integration tests for Scene Keyframe endpoints (Milestone 05F-1).

These tests use a FastAPI TestClient bound to an isolated in-memory SQLite
database (configured by conftest.py). No writes ever touch the recovered
``backend/reels_studio.db``.
"""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from models import SceneKeyframe


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (50, 50), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_text_bytes() -> bytes:
    return b"this is not an image"


# ---------------------------------------------------------------------------
# Upload endpoint tests
# ---------------------------------------------------------------------------

def test_upload_valid_keyframe(client: TestClient, scene_id: int, upload_image_bytes: bytes):
    """A valid PNG upload creates a keyframe with version=1."""
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("frame1.png", upload_image_bytes, "image/png")},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["scene_id"] == scene_id
    assert data["version"] == 1
    assert data["is_primary"] is False
    assert data["file_path"].endswith(".png")
    assert "keyframes/keyframe_" in data["file_path"]
    assert "id" in data


def test_upload_assigns_incremental_versions(client: TestClient, scene_id: int, upload_image_bytes: bytes):
    """Multiple uploads to the same scene get sequential version numbers."""
    r1 = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("v1.png", upload_image_bytes, "image/png")},
    )
    assert r1.status_code == 201
    assert r1.json()["version"] == 1

    r2 = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("v2.png", upload_image_bytes, "image/png")},
    )
    assert r2.status_code == 201
    assert r2.json()["version"] == 2


def test_upload_invalid_image_rejected(
    client: TestClient, scene_id: int, invalid_file_bytes: bytes
):
    """Non-image bytes are rejected with 400."""
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("bad.txt", invalid_file_bytes, "text/plain")},
    )
    assert response.status_code == 400, response.text


def test_upload_nonexistent_scene(client: TestClient, upload_image_bytes: bytes):
    """Uploading to a nonexistent scene returns 404."""
    response = client.post(
        "/api/scenes/999999/keyframes/upload",
        files={"file": ("frame.png", upload_image_bytes, "image/png")},
    )
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# List endpoint tests
# ---------------------------------------------------------------------------

def test_list_keyframes_empty(client: TestClient, scene_id: int):
    """Listing keyframes for a scene with none returns empty list."""
    response = client.get(f"/api/scenes/{scene_id}/keyframes")
    assert response.status_code == 200
    data = response.json()
    assert data["keyframes"] == []
    assert data["total"] == 0


def test_list_keyframes_after_uploads(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """Listing returns all uploaded keyframes ordered by version."""
    for i in range(3):
        client.post(
            f"/api/scenes/{scene_id}/keyframes/upload",
            files={"file": (f"v{i+1}.png", upload_image_bytes, "image/png")},
        )

    response = client.get(f"/api/scenes/{scene_id}/keyframes")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    assert len(data["keyframes"]) == 3
    versions = [kf["version"] for kf in data["keyframes"]]
    assert versions == [1, 2, 3]


def test_list_keyframes_nonexistent_scene(client: TestClient):
    """Listing keyframes for a nonexistent scene returns 404."""
    response = client.get("/api/scenes/999999/keyframes")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Set primary endpoint tests
# ---------------------------------------------------------------------------

def test_set_primary_keyframe(client: TestClient, scene_id: int, upload_image_bytes: bytes):
    """Setting a keyframe as primary demotes any previous primary."""
    r1 = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("v1.png", upload_image_bytes, "image/png")},
    )
    r2 = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("v2.png", upload_image_bytes, "image/png")},
    )
    kf1_id = r1.json()["id"]
    kf2_id = r2.json()["id"]

    resp = client.put(f"/api/scene-keyframes/{kf1_id}/primary")
    assert resp.status_code == 200
    assert resp.json()["is_primary"] is True

    list_resp = client.get(f"/api/scenes/{scene_id}/keyframes")
    keyframes = list_resp.json()["keyframes"]
    primaries = [kf for kf in keyframes if kf["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["id"] == kf1_id

    resp = client.put(f"/api/scene-keyframes/{kf2_id}/primary")
    assert resp.status_code == 200
    assert resp.json()["is_primary"] is True

    list_resp = client.get(f"/api/scenes/{scene_id}/keyframes")
    keyframes = list_resp.json()["keyframes"]
    primaries = [kf for kf in keyframes if kf["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["id"] == kf2_id


def test_set_primary_nonexistent_keyframe(client: TestClient):
    """Setting primary on a nonexistent keyframe returns 404."""
    response = client.put("/api/scene-keyframes/999999/primary")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Delete endpoint tests
# ---------------------------------------------------------------------------

def test_delete_keyframe_and_file(client: TestClient, scene_id: int, upload_image_bytes: bytes):
    """Deleting a keyframe removes its DB record and stored image file."""
    resp = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("frame.png", upload_image_bytes, "image/png")},
    )
    assert resp.status_code == 201
    keyframe_id = resp.json()["id"]
    file_path = resp.json()["file_path"]

    from storage import resolve_relative_path
    resolved = resolve_relative_path(file_path)
    assert resolved.is_file()

    del_resp = client.delete(f"/api/scene-keyframes/{keyframe_id}")
    assert del_resp.status_code == 204, del_resp.text

    list_resp = client.get(f"/api/scenes/{scene_id}/keyframes")
    assert list_resp.json()["total"] == 0

    assert not resolved.is_file()


def test_delete_nonexistent_keyframe(client: TestClient):
    """Deleting a nonexistent keyframe returns 404."""
    response = client.delete("/api/scene-keyframes/999999")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# File serving endpoint tests
# ---------------------------------------------------------------------------

def test_serve_keyframe_file(client: TestClient, scene_id: int, upload_image_bytes: bytes):
    """Serving a keyframe returns the image bytes with correct content type."""
    resp = client.post(
        f"/api/scenes/{scene_id}/keyframes/upload",
        files={"file": ("frame.png", upload_image_bytes, "image/png")},
    )
    assert resp.status_code == 201
    keyframe_id = resp.json()["id"]

    serve_resp = client.get(f"/api/scene-keyframes/{keyframe_id}/file")
    assert serve_resp.status_code == 200
    assert serve_resp.content == upload_image_bytes
    assert serve_resp.headers["content-type"] == "image/png"


def test_serve_nonexistent_keyframe_file(client: TestClient):
    """Serving a nonexistent keyframe file returns 404."""
    response = client.get("/api/scene-keyframes/999999/file")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Model-level CRUD tests (via isolated session)
# ---------------------------------------------------------------------------

def test_crud_create_keyframe(db_session, scene_id: int):
    """CRUD create_scene_keyframe_upload creates a keyframe with server-assigned version."""
    from crud import create_scene_keyframe_upload

    kf = create_scene_keyframe_upload(
        db=db_session,
        scene_id=scene_id,
        file_path="project_1/keyframes/scene_1/v1_abc.png",
        is_primary=False,
    )
    assert kf.id is not None
    assert kf.version == 1
    assert kf.scene_id == scene_id
    assert kf.is_primary is False


def test_crud_set_primary_demotes_previous(db_session, scene_id: int):
    """CRUD set_primary_scene_keyframe demotes previous primary."""
    from crud import create_scene_keyframe_upload, set_primary_scene_keyframe

    kf1 = create_scene_keyframe_upload(
        db=db_session, scene_id=scene_id,
        file_path="p1/k/scene_1/v1.png", is_primary=False,
    )
    kf2 = create_scene_keyframe_upload(
        db=db_session, scene_id=scene_id,
        file_path="p1/k/scene_1/v2.png", is_primary=False,
    )

    result = set_primary_scene_keyframe(db=db_session, keyframe_id=kf1.id)
    assert result.is_primary is True

    result = set_primary_scene_keyframe(db=db_session, keyframe_id=kf2.id)
    assert result.is_primary is True

    from crud import get_scene_keyframes
    keyframes = get_scene_keyframes(db=db_session, scene_id=scene_id)
    primaries = [kf for kf in keyframes if kf.is_primary]
    assert len(primaries) == 1
    assert primaries[0].id == kf2.id


def test_crud_delete_scene_keyframe(db_session, scene_id: int):
    """CRUD delete_scene_keyframe removes the record."""
    from crud import create_scene_keyframe_upload, delete_scene_keyframe

    kf = create_scene_keyframe_upload(
        db=db_session, scene_id=scene_id,
        file_path="p1/k/scene_1/v1.png", is_primary=False,
    )

    assert delete_scene_keyframe(db=db_session, keyframe_id=kf.id) is True
    assert delete_scene_keyframe(db=db_session, keyframe_id=kf.id) is False

    from crud import get_scene_keyframes
    assert get_scene_keyframes(db=db_session, scene_id=scene_id) == []


def test_model_version_constraint(db_session, scene_id: int):
    """Model check constraint: version >= 1."""
    from sqlalchemy.exc import IntegrityError
    from models import SceneKeyframe

    kf = SceneKeyframe(
        scene_id=scene_id, version=0, file_path="p1/k/scene_1/v0.png"
    )
    db_session.add(kf)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_model_unique_version_per_scene(db_session, scene_id: int):
    """Model unique constraint: (scene_id, version) must be unique."""
    from sqlalchemy.exc import IntegrityError
    from models import SceneKeyframe

    kf1 = SceneKeyframe(
        scene_id=scene_id, version=1, file_path="p1/k/scene_1/v1_a.png"
    )
    db_session.add(kf1)
    db_session.commit()

    kf2 = SceneKeyframe(
        scene_id=scene_id, version=1, file_path="p1/k/scene_1/v1_b.png"
    )
    db_session.add(kf2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ---------------------------------------------------------------------------
# Generate endpoint tests (Milestone 05F-3A)
# ---------------------------------------------------------------------------

def test_generate_keyframe_uses_mock_provider(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """Generate endpoint with mock provider creates a keyframe and returns 201."""
    # Mock provider is default (IMAGE_PROVIDER not set), no API key needed.
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/generate",
        json={},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["keyframe"]["scene_id"] == scene_id
    assert data["keyframe"]["version"] == 1
    assert data["keyframe"]["is_primary"] is False
    assert data["keyframe"]["file_path"].endswith(".png")
    assert data["prompt_used"]
    assert data["provider"] == "mock"


def test_generate_keyframe_assigns_incremental_versions(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """Multiple generates get sequential version numbers."""
    r1 = client.post(f"/api/scenes/{scene_id}/keyframes/generate", json={})
    assert r1.status_code == 201
    assert r1.json()["keyframe"]["version"] == 1

    r2 = client.post(f"/api/scenes/{scene_id}/keyframes/generate", json={})
    assert r2.status_code == 201
    assert r2.json()["keyframe"]["version"] == 2


def test_generate_keyframe_nonexistent_scene(client: TestClient):
    """Generating for a nonexistent scene returns 404."""
    response = client.post("/api/scenes/999999/keyframes/generate", json={})
    assert response.status_code == 404, response.text


def test_generate_keyframe_prompt_override(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """prompt_override replaces the auto-built prompt."""
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/generate",
        json={"prompt_override": "A custom prompt for testing"},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["prompt_used"] == "A custom prompt for testing"


def test_generate_keyframe_use_reference_images_false(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """use_reference_images=false skips reference collection."""
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/generate",
        json={"use_reference_images": False},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["keyframe"]["version"] == 1


def test_generate_keyframe_invalid_size(client: TestClient, scene_id: int):
    """Invalid size returns 422."""
    response = client.post(
        f"/api/scenes/{scene_id}/keyframes/generate",
        json={"size": "invalid"},
    )
    assert response.status_code == 422, response.text


def test_generate_keyframe_prompt_contains_scene_info(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """Auto-built prompt contains scene description and title."""
    response = client.post(f"/api/scenes/{scene_id}/keyframes/generate", json={})
    assert response.status_code == 201, response.text
    data = response.json()
    prompt = data["prompt_used"]
    assert "Scene 1" in prompt  # scene title


def test_generate_keyframe_refreshes_list(
    client: TestClient, scene_id: int, upload_image_bytes: bytes
):
    """After generation, the keyframe appears in the list endpoint."""
    gen_resp = client.post(f"/api/scenes/{scene_id}/keyframes/generate", json={})
    assert gen_resp.status_code == 201
    keyframe_id = gen_resp.json()["keyframe"]["id"]

    list_resp = client.get(f"/api/scenes/{scene_id}/keyframes")
    assert list_resp.status_code == 200
    data = list_resp.json()
    assert data["total"] == 1
    assert data["keyframes"][0]["id"] == keyframe_id
