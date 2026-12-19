"""Standalone API tests for Milestone 05C Task 3B: reference image file serving endpoints.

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


def upload(client, url, data: bytes, filename="ref.png", content_type="image/png"):
    return client.post(
        url,
        files={"file": (filename, io.BytesIO(data), content_type)},
    )


# --- A. Happy-path file serving -------------------------------------------------


def test_character_file_serving_happy_path():
    print("\n--- CharFile: happy path ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "CharFile Proj")
            cid = new_character(client, pid, "CharFileChar")
            png = make_png_bytes()
            resp = upload(client, f"/api/characters/{cid}/references/upload", png)
            check("CharFile upload 201", resp.status_code == 201, resp.text)
            ref = resp.json()
            rid = ref["id"]

            resp = client.get(f"/api/character-references/{rid}/file")
            check("CharFile GET 200", resp.status_code == 200, resp.text)
            check("CharFile content-type png",
                  resp.headers.get("content-type", "").startswith("image/png"),
                  resp.headers.get("content-type"))
            check("CharFile bytes match", resp.content == png)

            # Second version also servable
            png2 = make_png_bytes(color=(1, 2, 3))
            resp2 = upload(client, f"/api/characters/{cid}/references/upload", png2)
            rid2 = resp2.json()["id"]
            resp3 = client.get(f"/api/character-references/{rid2}/file")
            check("CharFile v2 GET 200", resp3.status_code == 200)
            check("CharFile v2 bytes match", resp3.content == png2)
        finally:
            clear_override()
            eng.dispose()


def test_environment_file_serving_happy_path():
    print("\n--- EnvFile: happy path ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "EnvFile Proj")
            eid = new_environment(client, pid, "EnvFileEnv")
            png = make_png_bytes()
            resp = upload(client, f"/api/environments/{eid}/references/upload", png)
            check("EnvFile upload 201", resp.status_code == 201, resp.text)
            rid = resp.json()["id"]

            resp = client.get(f"/api/environment-references/{rid}/file")
            check("EnvFile GET 200", resp.status_code == 200, resp.text)
            check("EnvFile content-type png",
                  resp.headers.get("content-type", "").startswith("image/png"),
                  resp.headers.get("content-type"))
            check("EnvFile bytes match", resp.content == png)
        finally:
            clear_override()
            eng.dispose()


# --- B. 404 for missing reference or file --------------------------------------


def test_character_file_404_missing_reference():
    print("\n--- CharFile: missing reference 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "404 Proj")
            cid = new_character(client, pid, "404Char")
            resp = client.get("/api/character-references/999999/file")
            check("CharFile 404 for non-existent id", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()


def test_environment_file_404_missing_reference():
    print("\n--- EnvFile: missing reference 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "404 Proj")
            eid = new_environment(client, pid, "404Env")
            resp = client.get("/api/environment-references/999999/file")
            check("EnvFile 404 for non-existent id", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()

# --- C. 404 for missing file on disk -------------------------------------------


def test_character_file_404_missing_on_disk():
    print("\n--- CharFile: missing file on disk 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "NoDisk Proj")
            cid = new_character(client, pid, "NoDiskChar")
            resp = client.post(
                f"/api/characters/{cid}/references",
                json={"version": 1, "file_path": "project_1/characters/character_1/v1_missing.png"},
            )
            check("CharRef JSON create for missing file 201", resp.status_code == 201, resp.text)
            rid = resp.json()["id"]
            resp = client.get(f"/api/character-references/{rid}/file")
            check("CharFile 404 for missing disk file", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()


def test_environment_file_404_missing_on_disk():
    print("\n--- EnvFile: missing file on disk 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "NoDisk Proj")
            eid = new_environment(client, pid, "NoDiskEnv")
            resp = client.post(
                f"/api/environments/{eid}/references",
                json={"version": 1, "file_path": "project_1/environments/environment_1/v1_missing.png"},
            )
            check("EnvRef JSON create for missing file 201", resp.status_code == 201, resp.text)
            rid = resp.json()["id"]
            resp = client.get(f"/api/environment-references/{rid}/file")
            check("EnvFile 404 for missing disk file", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()


# --- D. Path safety / traversal returns 404 ------------------------------------


def test_character_file_404_unsafe_path():
    print("\n--- CharFile: unsafe file_path 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Unsafe Proj")
            cid = new_character(client, pid, "UnsafeChar")
            # Insert a row with a traversal file_path directly via DB
            from database import SessionLocal as SL
            import models
            db = SL(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=1,
                file_path="../../etc/passwd", is_primary=False))
            db.commit()
            rid = db.query(models.CharacterReference).first().id
            db.close()
            resp = client.get(f"/api/character-references/{rid}/file")
            check("CharFile 404 for traversal path", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()


def test_character_file_404_unsupported_extension():
    print("\n--- CharFile: unsupported extension 404 ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Ext Proj")
            cid = new_character(client, pid, "ExtChar")
            # Create a real file with .txt extension inside the storage root
            rel = "project_1/characters/character_1/v1_abc.txt"
            dest = Path(tmp) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"not an image")
            resp = client.post(
                f"/api/characters/{cid}/references",
                json={"version": 1, "file_path": rel},
            )
            check("CharRef JSON create with .txt file_path 201", resp.status_code == 201, resp.text)
            rid = resp.json()["id"]
            resp = client.get(f"/api/character-references/{rid}/file")
            check("CharFile 404 for unsupported extension", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()



if __name__ == "__main__":
    import traceback

    tests = [
        test_character_file_serving_happy_path,
        test_environment_file_serving_happy_path,
        test_character_file_404_missing_reference,
        test_environment_file_404_missing_reference,
        test_character_file_404_missing_on_disk,
        test_environment_file_404_missing_on_disk,
        test_character_file_404_unsafe_path,
        test_character_file_404_unsupported_extension,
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
