"""Standalone API tests for Milestone 05C Task 3A: reference image upload endpoints.

Uses an isolated in-memory SQLite database (StaticPool, FK enforcement), a
FastAPI dependency override, and a temporary storage directory. The real
reels_studio.db and backend/uploads are never touched.
"""
import io
import os
import sys
import tempfile
from pathlib import Path
from typing import List
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool
from PIL import Image

import database
from database import Base, SessionLocal
import main
import storage
import config

passed: List[str] = []
failed: List[tuple] = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append((name, detail))
        print(f"  FAIL: {name}  {detail}")


def make_engine():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=eng)
    return eng


def make_client(eng, storage_root):
    def override_get_db():
        db = SessionLocal(bind=eng)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = override_get_db
    # Redirect storage root to a temp dir for this client.
    config.settings.asset_storage_root = Path(storage_root).resolve()
    return TestClient(main.app)


def clear_override():
    main.app.dependency_overrides.pop(database.get_db, None)


def new_project(client, title="Proj"):
    resp = client.post("/api/projects", json={"title": title})
    check(f"Project '{title}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def new_character(client, pid, name="Char"):
    resp = client.post("/api/characters", json={"project_id": pid, "name": name})
    check(f"Character '{name}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def new_environment(client, pid, name="Env"):
    resp = client.post("/api/environments", json={"project_id": pid, "name": name})
    check(f"Environment '{name}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def make_png_bytes(color=(255, 0, 0), size=(8, 8)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_jpeg_bytes(color=(0, 255, 0), size=(8, 8)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def make_webp_bytes(color=(0, 0, 255), size=(8, 8)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def upload(client, url, data: bytes, filename="ref.png", content_type="image/png"):
    return client.post(
        url,
        files={"file": (filename, io.BytesIO(data), content_type)},
    )



# --- A. Happy-path uploads ----------------------------------------------------


def test_character_upload_png():
    print("\n--- CharUpload: PNG happy path ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "CharUp Proj")
            cid = new_character(client, pid, "UpChar")
            png = make_png_bytes()
            resp = upload(client, f"/api/characters/{cid}/references/upload", png)
            check("CharUpload PNG 201", resp.status_code == 201, resp.text)
            body = resp.json()
            check("CharUpload version 1", body["version"] == 1, str(body))
            check("CharUpload is_primary false", body["is_primary"] is False)
            check("CharUpload file_path relative",
                  body["file_path"].startswith(f"project_{pid}/characters/character_{cid}/"),
                  body["file_path"])
            saved = Path(tmp) / body["file_path"]
            check("CharUpload file exists on disk", saved.is_file())
            check("CharUpload file bytes match", saved.read_bytes() == png)

            resp2 = upload(client, f"/api/characters/{cid}/references/upload",
                           make_png_bytes(color=(1, 2, 3)))
            check("CharUpload second 201", resp2.status_code == 201, resp2.text)
            check("CharUpload version increments", resp2.json()["version"] == 2,
                  str(resp2.json()))
        finally:
            clear_override()
            eng.dispose()


def test_environment_upload_jpeg_webp():
    print("\n--- EnvUpload: JPEG and WebP ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "EnvUp Proj")
            eid = new_environment(client, pid, "UpEnv")
            resp = upload(client, f"/api/environments/{eid}/references/upload",
                          make_jpeg_bytes(), filename="a.jpg", content_type="image/jpeg")
            check("EnvUpload JPEG 201", resp.status_code == 201, resp.text)
            check("EnvUpload JPEG ext .jpg",
                  resp.json()["file_path"].endswith(".jpg"), resp.json()["file_path"])

            resp2 = upload(client, f"/api/environments/{eid}/references/upload",
                           make_webp_bytes(), filename="b.webp", content_type="image/webp")
            check("EnvUpload WebP 201", resp2.status_code == 201, resp2.text)
            check("EnvUpload WebP ext .webp",
                  resp2.json()["file_path"].endswith(".webp"), resp2.json()["file_path"])
            check("EnvUpload versions 1,2",
                  resp.json()["version"] == 1 and resp2.json()["version"] == 2)
        finally:
            clear_override()
            eng.dispose()


# --- B. Validation & limits ---------------------------------------------------


def test_upload_rejects_invalid():
    print("\n--- Upload: invalid inputs ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Bad Proj")
            cid = new_character(client, pid, "BadChar")
            eid = new_environment(client, pid, "BadEnv")

            # Not an image at all
            resp = upload(client, f"/api/characters/{cid}/references/upload",
                          b"this is not an image", filename="x.png")
            check("CharUpload non-image 400", resp.status_code == 400, resp.text)

            # Wrong extension but valid PNG bytes (.txt filename) -> storage detects PNG anyway
            # (extension comes from detected format, not filename)
            resp = upload(client, f"/api/characters/{cid}/references/upload",
                          make_png_bytes(), filename="x.txt", content_type="text/plain")
            check("CharUpload txt filename still 201 (content sniffed)",
                  resp.status_code == 201, resp.text)

            # Missing parent -> 404
            resp = upload(client, "/api/characters/999999/references/upload",
                          make_png_bytes())
            check("CharUpload missing parent 404", resp.status_code == 404, resp.text)
            resp = upload(client, "/api/environments/999999/references/upload",
                          make_png_bytes())
            check("EnvUpload missing parent 404", resp.status_code == 404, resp.text)

            # Empty file
            resp = client.post(f"/api/characters/{cid}/references/upload",
                               files={"file": ("e.png", io.BytesIO(b""), "image/png")})
            check("CharUpload empty 400/422", resp.status_code in (400, 422), resp.text)

            # Oversized file -> 413 (patch max_upload_bytes small)
            orig = config.settings.max_upload_bytes
            config.settings.max_upload_bytes = 100
            try:
                big = make_png_bytes(size=(64, 64))  # >100 bytes
                resp = upload(client, f"/api/characters/{cid}/references/upload", big)
                check("CharUpload oversized 413", resp.status_code == 413, resp.text)
            finally:
                config.settings.max_upload_bytes = orig
        finally:
            clear_override()
            eng.dispose()


def test_upload_does_not_accept_client_version_or_path():
    print("\n--- Upload: ignores client-supplied version/path ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Spoof Proj")
            cid = new_character(client, pid, "SpoofChar")
            # Pre-create a reference at version 5 via JSON endpoint
            client.post(f"/api/characters/{cid}/references",
                        json={"version": 5, "file_path": "manual/v5.png"})
            # Upload should assign next version = 6, not use any client value
            resp = client.post(
                f"/api/characters/{cid}/references/upload",
                files={"file": ("x.png", io.BytesIO(make_png_bytes()), "image/png")},
                data={"version": 1, "file_path": "evil/path.png", "is_primary": "true"},
            )
            check("Spoof upload 201", resp.status_code == 201, resp.text)
            body = resp.json()
            check("Spoof version server-assigned 6", body["version"] == 6, str(body))
            check("Spoof is_primary false", body["is_primary"] is False)
            check("Spoof path is server-generated",
                  "evil" not in body["file_path"] and body["file_path"].startswith("project_"),
                  body["file_path"])
        finally:
            clear_override()
            eng.dispose()


# --- C. Rollback / cleanup on DB failure -------------------------------------


def test_upload_db_failure_cleans_file():
    print("\n--- Upload: DB failure deletes created file ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Rollback Proj")
            cid = new_character(client, pid, "RollbackChar")

            # Force a DB failure inside create_character_reference by patching
            # crud.create_character_reference to raise after file save.
            orig = main.crud.create_character_reference

            def boom(*a, **k):
                raise RuntimeError("simulated DB failure")

            main.crud.create_character_reference = boom
            try:
                # raise_server_exceptions=False so the RuntimeError becomes a 500
                # response instead of propagating out of the test client.
                no_raise = TestClient(main.app, raise_server_exceptions=False)
                resp = upload(no_raise, f"/api/characters/{cid}/references/upload",
                              make_png_bytes())
            finally:
                main.crud.create_character_reference = orig

            check("Rollback upload 500", resp.status_code == 500, resp.text)
            # No reference rows should exist
            refs = client.get(f"/api/characters/{cid}/references").json()
            check("Rollback no reference rows", refs == [], str(refs))
            # No files should remain under storage root
            leftovers = list(Path(tmp).rglob("*"))
            files_left = [p for p in leftovers if p.is_file()]
            check("Rollback no orphan files", files_left == [], str(files_left))
        finally:
            clear_override()
            eng.dispose()


def test_upload_integrity_error_returns_409_and_cleans():
    print("\n--- Upload: IntegrityError -> 409 + cleanup ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Conflict Proj")
            cid = new_character(client, pid, "ConflictChar")

            # Insert a reference directly at version 1 so the server's
            # next-version (1) collides -> IntegrityError -> 409.
            from database import SessionLocal as SL
            import models, schemas
            db = SL(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=1,
                file_path="preexisting/v1.png", is_primary=False))
            db.commit()
            db.close()

            # Monkeypatch _next_reference_version to force collision at v1
            orig_next = main._next_reference_version
            main._next_reference_version = lambda db, model, pid_: 1
            try:
                resp = upload(client, f"/api/characters/{cid}/references/upload",
                              make_png_bytes())
            finally:
                main._next_reference_version = orig_next

            check("Conflict upload 409", resp.status_code == 409, resp.text)
            files_left = [p for p in Path(tmp).rglob("*") if p.is_file()]
            check("Conflict no orphan files", files_left == [], str(files_left))
        finally:
            clear_override()
            eng.dispose()





# --- D. JSON endpoints unchanged ----------------------------------------------


def test_json_reference_endpoints_unchanged():
    print("\n--- JSON reference endpoints still work ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Json Proj")
            cid = new_character(client, pid, "JsonChar")
            eid = new_environment(client, pid, "JsonEnv")

            resp = client.post(f"/api/characters/{cid}/references",
                               json={"version": 1, "file_path": "manual/c1.png"})
            check("CharRef JSON create 201", resp.status_code == 201, resp.text)
            resp = client.post(f"/api/environments/{eid}/references",
                               json={"version": 1, "file_path": "manual/e1.png"})
            check("EnvRef JSON create 201", resp.status_code == 201, resp.text)
            check("CharRef JSON list 200",
                  client.get(f"/api/characters/{cid}/references").status_code == 200)
            check("EnvRef JSON list 200",
                  client.get(f"/api/environments/{eid}/references").status_code == 200)
        finally:
            clear_override()
            eng.dispose()


if __name__ == "__main__":
    import traceback

    tests = [
        test_character_upload_png,
        test_environment_upload_jpeg_webp,
        test_upload_rejects_invalid,
        test_upload_does_not_accept_client_version_or_path,
        test_upload_db_failure_cleans_file,
        test_upload_integrity_error_returns_409_and_cleans,
        test_json_reference_endpoints_unchanged,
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
