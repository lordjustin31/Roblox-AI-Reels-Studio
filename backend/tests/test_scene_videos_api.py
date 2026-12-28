"""API integration tests for Scene Video endpoints (Milestone 05F-4B).

These tests use a FastAPI TestClient bound to an isolated in-memory SQLite
database (configured by conftest.py). No writes ever touch the recovered
``backend/reels_studio.db``.
"""

import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import database
import main
from crud import create_scene_video_upload
from models import Project, Scene, SceneVideo, Story


# ---------------------------------------------------------------------------
# Test video byte fixtures
# ---------------------------------------------------------------------------


def _mp4_bytes() -> bytes:
    """Minimal MP4 ftyp box that passes signature validation."""
    return b"\x00\x00\x00\x1cftypisom\x00\x00\x02\x00isomiso2avc1mp41"


def _webm_bytes() -> bytes:
    """Minimal WebM EBML header with DocType "webm" that passes signature validation.

    Structure: EBML header (1A 45 DF A3) + DocType element (42 82 04 "webm").
    The DocType element distinguishes WebM from Matroska.
    """
    return b"\x1a\x45\xdf\xa3\x42\x82\x04webm"


def _mov_bytes() -> bytes:
    """Minimal MOV ftyp box (should be rejected)."""
    return b"\x00\x00\x00\x1cftypqt  \x00\x00\x00\x00qt  "


def _non_video_bytes() -> bytes:
    return b"this is not a video file"


# ---------------------------------------------------------------------------
# Upload endpoint tests
# ---------------------------------------------------------------------------


def test_upload_valid_mp4(client: TestClient, scene_id: int):
    """A valid MP4 upload creates a video with version=1."""
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video1.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["scene_id"] == scene_id
    assert data["version"] == 1
    assert data["is_primary"] is False
    assert data["status"] == "pending"
    assert data["file_path"].endswith(".mp4")
    assert "videos/video_" in data["file_path"]
    assert "id" in data


def test_upload_valid_webm(client: TestClient, scene_id: int):
    """A valid WebM upload creates a video with version=1."""
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video1.webm", _webm_bytes(), "video/webm")},
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["version"] == 1
    assert data["file_path"].endswith(".webm")


def test_upload_assigns_incremental_versions(client: TestClient, scene_id: int):
    """Multiple uploads to the same scene get sequential version numbers."""
    r1 = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v1.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert r1.status_code == 201
    assert r1.json()["version"] == 1

    r2 = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v2.webm", _webm_bytes(), "video/webm")},
    )
    assert r2.status_code == 201
    assert r2.json()["version"] == 2


def test_upload_mov_rejected(client: TestClient, scene_id: int):
    """MOV files are rejected even though they share an ftyp-like header."""
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mov", _mov_bytes(), "video/quicktime")},
    )
    assert response.status_code == 400, response.text


def test_upload_non_video_rejected(client: TestClient, scene_id: int):
    """Non-video bytes are rejected with 400."""
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("bad.txt", _non_video_bytes(), "text/plain")},
    )
    assert response.status_code == 400, response.text


def test_upload_empty_file_rejected(client: TestClient, scene_id: int):
    """Empty uploads are rejected with 400."""
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("empty.mp4", b"", "video/mp4")},
    )
    assert response.status_code == 400, response.text


def test_upload_nonexistent_scene(client: TestClient):
    """Uploading to a nonexistent scene returns 404."""
    response = client.post(
        "/api/scenes/999999/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert response.status_code == 404, response.text


def test_upload_size_limit_enforced(client: TestClient, scene_id: int):
    """Uploads exceeding max_video_upload_bytes return 413."""
    from config import settings

    oversize = b"\x00" * (settings.max_video_upload_bytes + 1)
    response = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("big.mp4", oversize, "video/mp4")},
    )
    assert response.status_code == 413, response.text


# ---------------------------------------------------------------------------
# List endpoint tests
# ---------------------------------------------------------------------------


def test_list_videos_empty(client: TestClient, scene_id: int):
    """Listing videos for a scene with none returns empty list."""
    response = client.get(f"/api/scenes/{scene_id}/videos")
    assert response.status_code == 200
    data = response.json()
    assert data["videos"] == []
    assert data["total"] == 0


def test_list_videos_after_uploads(client: TestClient, scene_id: int):
    """Listing returns all uploaded videos ordered by version."""
    client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v1.mp4", _mp4_bytes(), "video/mp4")},
    )
    client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v2.webm", _webm_bytes(), "video/webm")},
    )

    response = client.get(f"/api/scenes/{scene_id}/videos")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert len(data["videos"]) == 2
    versions = [v["version"] for v in data["videos"]]
    assert versions == [1, 2]


def test_list_videos_pagination(client: TestClient, scene_id: int):
    """Pagination parameters skip and limit are respected."""
    for i in range(5):
        client.post(
            f"/api/scenes/{scene_id}/videos/upload",
            files={"file": (f"v{i+1}.mp4", _mp4_bytes(), "video/mp4")},
        )

    # First page
    r1 = client.get(f"/api/scenes/{scene_id}/videos?skip=0&limit=2")
    assert r1.status_code == 200
    assert r1.json()["total"] == 5
    assert len(r1.json()["videos"]) == 2

    # Second page
    r2 = client.get(f"/api/scenes/{scene_id}/videos?skip=2&limit=2")
    assert r2.status_code == 200
    assert len(r2.json()["videos"]) == 2
    versions = [v["version"] for v in r2.json()["videos"]]
    assert versions == [3, 4]


def test_list_videos_nonexistent_scene(client: TestClient):
    """Listing videos for a nonexistent scene returns 404."""
    response = client.get("/api/scenes/999999/videos")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Get video metadata endpoint tests
# ---------------------------------------------------------------------------


def test_get_video_metadata(client: TestClient, scene_id: int):
    """Retrieving video metadata returns the correct fields."""
    upload_resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    video_id = upload_resp.json()["id"]

    response = client.get(f"/api/scene-videos/{video_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == video_id
    assert data["scene_id"] == scene_id
    assert data["version"] == 1
    assert data["file_path"].endswith(".mp4")


def test_get_nonexistent_video_metadata(client: TestClient):
    """Retrieving metadata for a nonexistent video returns 404."""
    response = client.get("/api/scene-videos/999999")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Set primary endpoint tests
# ---------------------------------------------------------------------------


def test_set_primary_video(client: TestClient, scene_id: int):
    """Setting a video as primary demotes any previous primary."""
    r1 = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v1.mp4", _mp4_bytes(), "video/mp4")},
    )
    r2 = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("v2.webm", _webm_bytes(), "video/webm")},
    )
    v1_id = r1.json()["id"]
    v2_id = r2.json()["id"]

    resp = client.put(f"/api/scene-videos/{v1_id}/primary")
    assert resp.status_code == 200
    assert resp.json()["is_primary"] is True

    list_resp = client.get(f"/api/scenes/{scene_id}/videos")
    primaries = [v for v in list_resp.json()["videos"] if v["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["id"] == v1_id

    resp = client.put(f"/api/scene-videos/{v2_id}/primary")
    assert resp.status_code == 200
    assert resp.json()["is_primary"] is True

    list_resp = client.get(f"/api/scenes/{scene_id}/videos")
    primaries = [v for v in list_resp.json()["videos"] if v["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["id"] == v2_id


def test_set_primary_nonexistent_video(client: TestClient):
    """Setting primary on a nonexistent video returns 404."""
    response = client.put("/api/scene-videos/999999/primary")
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# Delete endpoint tests
# ---------------------------------------------------------------------------


def test_delete_video_and_file(client: TestClient, scene_id: int):
    """Deleting a video removes its DB record and stored file."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]
    file_path = resp.json()["file_path"]

    from storage import resolve_relative_path

    resolved = resolve_relative_path(file_path)
    assert resolved.is_file()

    del_resp = client.delete(f"/api/scene-videos/{video_id}")
    assert del_resp.status_code == 204, del_resp.text

    list_resp = client.get(f"/api/scenes/{scene_id}/videos")
    assert list_resp.json()["total"] == 0

    assert not resolved.is_file()


def test_delete_nonexistent_video(client: TestClient):
    """Deleting a nonexistent video returns 404."""
    response = client.delete("/api/scene-videos/999999")
    assert response.status_code == 404, response.text


def test_delete_unsafe_path_preserves_record(client: TestClient, db_session, scene_id: int):
    """An unsafe stored path preserves the DB record and returns 409.

    The file is never deleted outside the storage root.
    """
    from crud import create_scene_video_upload

    # Insert a video record with an unsafe path directly
    video = create_scene_video_upload(
        db=db_session,
        scene_id=scene_id,
        file_path="../../../etc/passwd",
        is_primary=False,
    )

    response = client.delete(f"/api/scene-videos/{video.id}")
    assert response.status_code == 409, response.text
    assert "unsafe" in response.json()["detail"].lower()

    # DB record must still exist
    from crud import get_scene_video

    assert get_scene_video(db=db_session, video_id=video.id) is not None


# ---------------------------------------------------------------------------
# File serving endpoint tests
# ---------------------------------------------------------------------------


def test_serve_video_file(client: TestClient, scene_id: int):
    """Serving a video returns the stored bytes with correct content type."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]

    serve_resp = client.get(f"/api/scene-videos/{video_id}/file")
    assert serve_resp.status_code == 200
    assert serve_resp.content == _mp4_bytes()
    assert serve_resp.headers["content-type"] == "video/mp4"


def test_serve_nonexistent_video_file(client: TestClient):
    """Serving a nonexistent video file returns 404."""
    response = client.get("/api/scene-videos/999999/file")
    assert response.status_code == 404, response.text


def test_serve_webm_video_file(client: TestClient, scene_id: int):
    """Serving a WebM video returns the correct content type."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.webm", _webm_bytes(), "video/webm")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]

    serve_resp = client.get(f"/api/scene-videos/{video_id}/file")
    assert serve_resp.status_code == 200
    assert serve_resp.content == _webm_bytes()
    assert serve_resp.headers["content-type"] == "video/webm"


# ---------------------------------------------------------------------------
# HTTP Range request tests
# ---------------------------------------------------------------------------


def test_serve_video_supports_range_request(client: TestClient, scene_id: int):
    """FileResponse supports HTTP Range requests for video seeking."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]

    # Request the first 4 bytes
    range_resp = client.get(
        f"/api/scene-videos/{video_id}/file",
        headers={"Range": "bytes=0-3"},
    )
    assert range_resp.status_code == 206, range_resp.text
    assert range_resp.content == _mp4_bytes()[:4]
    assert "content-range" in range_resp.headers


# ---------------------------------------------------------------------------
# Quarantine-based deletion failure tests
# ---------------------------------------------------------------------------


def test_delete_successful_quarantine_and_file(client: TestClient, scene_id: int):
    """Successful deletion: file quarantined, DB record deleted, quarantine removed."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]
    file_path = resp.json()["file_path"]

    from storage import resolve_relative_path

    resolved = resolve_relative_path(file_path)
    assert resolved.is_file()

    del_resp = client.delete(f"/api/scene-videos/{video_id}")
    assert del_resp.status_code == 204, del_resp.text

    list_resp = client.get(f"/api/scenes/{scene_id}/videos")
    assert list_resp.json()["total"] == 0

    assert not resolved.is_file()


def test_delete_missing_physical_file(client: TestClient, scene_id: int):
    """DB record exists but physical file is missing: record still deleted, no
    unrelated filesystem error."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]
    file_path = resp.json()["file_path"]

    # Physically remove the file but leave the DB record intact
    from storage import resolve_relative_path
    import os

    resolved = resolve_relative_path(file_path)
    os.unlink(resolved)
    assert not resolved.is_file()

    # Delete should still succeed (DB record removed, no filesystem error)
    del_resp = client.delete(f"/api/scene-videos/{video_id}")
    assert del_resp.status_code == 204, del_resp.text


def _seed_video_row(db_session, scene_id: int, version: int = 1) -> tuple[int, str]:
    """Upload a video row directly via db_session and commit it.

    Returns (video_id, file_path) so the test can reference the row and
    its physical file without going through the HTTP client (which would
    share the outer transaction and get rolled back by the endpoint's
    rollback).

    NOTE: For the delete-failure tests this helper is not used. Those tests
    build their own isolated in-memory engine (see
    ``_create_isolated_delete_fixture_engine``) because the endpoint runs on
    a worker thread and the default conftest in-memory engine is not
    thread-safe for cross-thread reads.
    """
    from storage import save_file, build_relative_path, ASSET_VIDEO
    from models import Story, Scene
    from crud import create_scene_video_upload

    scene = db_session.get(Scene, scene_id)
    story = db_session.get(Story, scene.story_id)
    project_id = story.project_id

    rel_path = build_relative_path(
        project_id=project_id,
        asset_type=ASSET_VIDEO,
        asset_id=scene_id,
        version=version,
        extension=".mp4",
    )
    save_file(_mp4_bytes(), rel_path)

    video = create_scene_video_upload(
        db=db_session,
        scene_id=scene_id,
        file_path=rel_path,
        is_primary=False,
    )
    db_session.commit()
    return video.id, rel_path


def _isolate_client_db(client: TestClient):
    """Redirect the client's DB dependency to a fresh session on the test engine.

    This prevents the endpoint's ``db.rollback()`` from rolling back the
    transaction-wrapped ``db_session`` that also holds seeded data. The
    seed row is committed to the in-memory engine by ``_seed_video_row``,
    so a separate session can still see it while the endpoint's rollback
    only affects its own session.
    """
    def _override_get_db():
        verify_session = sessionmaker(bind=database.engine, autocommit=False, autoflush=False)()
        try:
            yield verify_session
        finally:
            verify_session.close()

    main.app.dependency_overrides[database.get_db] = _override_get_db


def _create_delete_failure_engine():
    """Create an in-memory engine that is safe for the TestClient's worker thread.

    The default ``conftest._TEST_ENGINE`` is a plain ``SingletonThreadPool``
    in-memory database. Starlette's ``TestClient`` runs the ASGI app (and thus
    the endpoint) on a separate thread from the test, so a session created in
    the endpoint's thread cannot see the tables created on the test thread and
    fails with ``sqlite3.OperationalError: no such table``.

    ``StaticPool`` keeps a single shared connection so all threads see the same
    in-memory database, and ``check_same_thread=False`` permits that shared
    connection to be used across threads. Tables are created once and the
    seed row is committed before the request, so the endpoint's ``rollback``
    cannot undo it.

    Returns ``(engine, session_factory)``. The caller must dispose the engine
    when finished.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base = database.Base

    # Ensure models are registered before creating the schema.
    import models  # noqa: F401  (registers tables on Base.metadata)

    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return engine, session_factory


def _restore_client_db(client: TestClient):
    main.app.dependency_overrides.clear()


def test_delete_db_failure_restores_file(monkeypatch):
    """DB deletion failure with successful restoration.

    Simulates a failure AFTER the row has been marked for deletion by the
    original CRUD implementation (pending DELETE) but BEFORE commit. The
    endpoint must roll back, restoring the file and leaving the DB record
    intact.

    Uses a dedicated ``StaticPool`` in-memory engine because the TestClient
    runs the endpoint on a worker thread; the conftest thread-local
    in-memory engine is invisible to that thread.
    """
    import crud
    from storage import resolve_relative_path

    engine, SessionLocal = _create_delete_failure_engine()
    session_factory = SessionLocal
    try:
        # Seed on the same engine the endpoint will use (same StaticPool
        # connection), commit so the row survives any rollback.
        seed = session_factory()
        try:
            project = Project(title="Delete Failure Project")
            seed.add(project)
            seed.commit()
            story = Story(project_id=project.id, title="Delete Failure Story")
            seed.add(story)
            seed.commit()
            scene = Scene(
                story_id=story.id,
                scene_number=1,
                order_index=1,
                title="Scene 1",
            )
            seed.add(scene)
            seed.commit()
            # Capture IDs on a live session before closing it (avoid
            # DetachedInstanceError once the session is closed).
            project_id = project.id
            scene_id = scene.id
        finally:
            seed.close()

        from storage import save_file, build_relative_path, ASSET_VIDEO

        rel_path = build_relative_path(
            project_id=project_id,
            asset_type=ASSET_VIDEO,
            asset_id=scene_id,
            version=1,
            extension=".mp4",
        )
        save_file(_mp4_bytes(), rel_path)

        video = session_factory()
        try:
            created = create_scene_video_upload(
                db=video,
                scene_id=scene_id,
                file_path=rel_path,
                is_primary=False,
            )
            video.commit()
            video_id = created.id
            video.refresh(created)
        finally:
            video.close()

        resolved = resolve_relative_path(rel_path)
        assert resolved.is_file()

        # Isolate the client to this dedicated engine/session factory so the
        # endpoint's rollback cannot affect the seeded (committed) row.
        def _override_get_db():
            db = session_factory()
            try:
                yield db
            finally:
                db.close()

        main.app.dependency_overrides[database.get_db] = _override_get_db

        original_delete = crud.delete_scene_video

        def failing_delete(db, video_id):
            # Mark the row for deletion (pending DELETE, no commit) then
            # raise to simulate a failure before commit.
            row = original_delete(db, video_id)
            assert row is True, "expected row to be marked for deletion"
            raise RuntimeError("simulated DB deletion failure after delete")

        monkeypatch.setattr(crud, "delete_scene_video", failing_delete)

        test_client = TestClient(main.app)
        try:
            del_resp = test_client.delete(f"/api/scene-videos/{video_id}")
            assert del_resp.status_code == 500, del_resp.text
            assert "restored" in del_resp.json()["detail"].lower()

            # File restored to original location
            assert resolved.is_file()

            # Quarantine copy is gone (restoration moved it back)
            quarantine_dir = resolved.parent / ".quarantine"
            quarantine_files = list(quarantine_dir.glob(f"video_{video_id}_*"))
            assert len(quarantine_files) == 0, f"expected no quarantine files, got {quarantine_files}"

            # Database record still exists, verified via an INDEPENDENT session
            # on the same engine (this must not depend on the rolled-back session).
            verify_session = session_factory()
            try:
                assert verify_session.get(SceneVideo, video_id) is not None
            finally:
                verify_session.close()
        finally:
            test_client.close()
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_delete_db_record_already_gone_returns_404(monkeypatch):
    """DB row already deleted: file quarantined then restored, return 404.

    Simulates ``crud.delete_scene_video`` returning ``False`` after the
    endpoint has already moved the file to quarantine. The endpoint must:

    - Roll back the DB transaction.
    - Restore the quarantined file to its original path.
    - Return HTTP 404 (record no longer exists).
    - Leave no quarantine copy behind.
    - Leave no database record incorrectly deleted.

    Uses a dedicated ``StaticPool`` in-memory engine because the TestClient
    runs the endpoint on a worker thread; the conftest thread-local
    in-memory engine is invisible to that thread.
    """
    import crud
    from storage import resolve_relative_path

    engine, SessionLocal = _create_delete_failure_engine()
    session_factory = SessionLocal
    try:
        # Seed project, story, scene on the engine the endpoint will use,
        # committing so the row survives any rollback.
        seed = session_factory()
        try:
            project = Project(title="Already Gone Project")
            seed.add(project)
            seed.commit()
            story = Story(project_id=project.id, title="Already Gone Story")
            seed.add(story)
            seed.commit()
            scene = Scene(
                story_id=story.id,
                scene_number=1,
                order_index=1,
                title="Scene 1",
            )
            seed.add(scene)
            seed.commit()
            # Capture IDs on a live session before closing it (avoid
            # DetachedInstanceError once the session is closed).
            project_id = project.id
            scene_id = scene.id
        finally:
            seed.close()

        from storage import save_file, build_relative_path, ASSET_VIDEO

        rel_path = build_relative_path(
            project_id=project_id,
            asset_type=ASSET_VIDEO,
            asset_id=scene_id,
            version=1,
            extension=".mp4",
        )
        save_file(_mp4_bytes(), rel_path)

        video = session_factory()
        try:
            created = create_scene_video_upload(
                db=video,
                scene_id=scene_id,
                file_path=rel_path,
                is_primary=False,
            )
            video.commit()
            video_id = created.id
        finally:
            video.close()

        resolved = resolve_relative_path(rel_path)
        assert resolved.is_file()

        def _override_get_db():
            db = session_factory()
            try:
                yield db
            finally:
                db.close()

        main.app.dependency_overrides[database.get_db] = _override_get_db

        # Simulate the row already being gone: delete_scene_video returns
        # False without actually removing anything.
        monkeypatch.setattr(crud, "delete_scene_video", lambda db, video_id: False)

        test_client = TestClient(main.app)
        try:
            del_resp = test_client.delete(f"/api/scene-videos/{video_id}")
            assert del_resp.status_code == 404, del_resp.text
            assert "not found" in del_resp.json()["detail"].lower()

            # Original file restored to its original path
            assert resolved.is_file()

            # No quarantine copy remains
            quarantine_dir = resolved.parent / ".quarantine"
            quarantine_files = list(quarantine_dir.glob(f"video_{video_id}_*"))
            assert len(quarantine_files) == 0, f"expected no quarantine files, got {quarantine_files}"

            # Database record still exists, verified via an INDEPENDENT session
            # on the same engine (not dependent on the rolled-back session).
            verify_session = session_factory()
            try:
                assert verify_session.get(SceneVideo, video_id) is not None
            finally:
                verify_session.close()
        finally:
            test_client.close()
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_delete_db_failure_restoration_fails(monkeypatch):
    """DB deletion failure + restoration failure.

    Simulates a failure AFTER the row has been marked for deletion (pending
    DELETE, no commit), then a failure restoring the quarantined file. The
    endpoint must leave both the DB record and the quarantined file intact
    and return a recovery error.

    Uses a dedicated ``StaticPool`` in-memory engine so the endpoint's
    worker thread shares the same database as the test (see
    ``_create_delete_failure_engine``).
    """
    import os

    import crud
    from storage import resolve_relative_path

    engine, SessionLocal = _create_delete_failure_engine()
    session_factory = SessionLocal
    try:
        seed = session_factory()
        try:
            project = Project(title="Restore Failure Project")
            seed.add(project)
            seed.commit()
            story = Story(project_id=project.id, title="Restore Failure Story")
            seed.add(story)
            seed.commit()
            scene = Scene(
                story_id=story.id,
                scene_number=1,
                order_index=1,
                title="Scene 1",
            )
            seed.add(scene)
            seed.commit()
            # Capture IDs on a live session before closing it (avoid
            # DetachedInstanceError once the session is closed).
            project_id = project.id
            scene_id = scene.id
        finally:
            seed.close()

        from storage import save_file, build_relative_path, ASSET_VIDEO

        rel_path = build_relative_path(
            project_id=project_id,
            asset_type=ASSET_VIDEO,
            asset_id=scene_id,
            version=1,
            extension=".mp4",
        )
        save_file(_mp4_bytes(), rel_path)

        video = session_factory()
        try:
            created = create_scene_video_upload(
                db=video,
                scene_id=scene_id,
                file_path=rel_path,
                is_primary=False,
            )
            video.commit()
            video_id = created.id
        finally:
            video.close()

        resolved = resolve_relative_path(rel_path)
        assert resolved.is_file()

        def _override_get_db():
            db = session_factory()
            try:
                yield db
            finally:
                db.close()

        main.app.dependency_overrides[database.get_db] = _override_get_db

        original_delete = crud.delete_scene_video

        def failing_delete(db, video_id):
            # Mark the row for deletion (pending DELETE, no commit) then
            # raise to simulate a failure before commit.
            row = original_delete(db, video_id)
            assert row is True, "expected row to be marked for deletion"
            raise RuntimeError("simulated DB deletion failure after delete")

        monkeypatch.setattr(crud, "delete_scene_video", failing_delete)

        # Make os.rename fail ONLY during restoration (second call), not quarantine.
        # First call (quarantine) succeeds; second call (restore) fails.
        call_count = [0]
        original_rename = os.rename

        def failing_rename(src, dst):
            call_count[0] += 1
            if call_count[0] == 1:
                # Quarantine move succeeds
                return original_rename(src, dst)
            # Restoration fails
            raise OSError("simulated restoration failure")

        monkeypatch.setattr(os, "rename", failing_rename)

        test_client = TestClient(main.app)
        try:
            del_resp = test_client.delete(f"/api/scene-videos/{video_id}")
            assert del_resp.status_code == 500, del_resp.text
            assert "manual recovery" in del_resp.json()["detail"].lower()

            # Quarantine file preserved (restoration failed)
            quarantine_dir = resolved.parent / ".quarantine"
            quarantine_files = list(quarantine_dir.glob(f"video_{video_id}_*"))
            assert len(quarantine_files) >= 1, f"expected quarantine files, got {quarantine_files}"

            # Database record still exists, verified via an INDEPENDENT session
            # on the same engine (not dependent on the rolled-back session).
            verify_session = session_factory()
            try:
                assert verify_session.get(SceneVideo, video_id) is not None
            finally:
                verify_session.close()
        finally:
            test_client.close()
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


# ---------------------------------------------------------------------------
# HTTP Range unsatisfiable test
# ---------------------------------------------------------------------------


def test_serve_video_unsatisfiable_range_returns_416(client: TestClient, scene_id: int):
    """A Range request that cannot be satisfied returns HTTP 416."""
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]

    # Request a range beyond the file size
    range_resp = client.get(
        f"/api/scene-videos/{video_id}/file",
        headers={"Range": "bytes=9999-10000"},
    )
    assert range_resp.status_code == 416, range_resp.text


# ---------------------------------------------------------------------------
# Quarantine cleanup failure after successful DB deletion
# ---------------------------------------------------------------------------


def test_delete_quarantine_cleanup_failure_logs_warning(
    client: TestClient, scene_id: int, monkeypatch, caplog
):
    """Quarantine cleanup failure after successful DB deletion:
    - Logs a warning with video_id, quarantine path, and exception details.
    - Keeps the quarantined file.
    - Returns success (204) because DB deletion already succeeded.
    """
    resp = client.post(
        f"/api/scenes/{scene_id}/videos/upload",
        files={"file": ("video.mp4", _mp4_bytes(), "video/mp4")},
    )
    assert resp.status_code == 201
    video_id = resp.json()["id"]
    file_path = resp.json()["file_path"]

    from storage import resolve_relative_path

    resolved = resolve_relative_path(file_path)
    assert resolved.is_file()

    # Make quarantine_path.unlink() raise OSError
    import pathlib

    original_unlink = pathlib.Path.unlink

    def failing_unlink(self, *args, **kwargs):
        if str(self).startswith(str(resolved.parent / ".quarantine")):
            raise OSError("simulated quarantine cleanup failure")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "unlink", failing_unlink)

    import logging

    caplog.set_level(logging.WARNING, logger="video.endpoint")

    del_resp = client.delete(f"/api/scene-videos/{video_id}")
    assert del_resp.status_code == 204, del_resp.text

    # Warning logged with video_id, quarantine path, and error details
    warning_messages = [r.getMessage() for r in caplog.records if r.name == "video.endpoint" or "video.endpoint" in r.name]
    assert any("quarantine cleanup failed" in msg for msg in warning_messages), warning_messages
    assert any(str(video_id) in msg for msg in warning_messages), warning_messages

    # Quarantine file preserved
    quarantine_dir = resolved.parent / ".quarantine"
    quarantine_files = list(quarantine_dir.glob(f"video_{video_id}_*"))
    assert len(quarantine_files) >= 1

    monkeypatch.undo()
