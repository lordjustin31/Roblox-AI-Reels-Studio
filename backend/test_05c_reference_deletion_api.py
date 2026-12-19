"""Standalone API tests for Milestone 05C Task 4: reference deletion endpoints.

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
import models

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


def file_exists(storage_root, file_path):
    return (Path(storage_root) / file_path).is_file()


def db_ref_exists(eng, model, rid):
    db = SessionLocal(bind=eng)
    try:
        return db.query(model).filter(model.id == rid).first() is not None
    finally:
        db.close()



# --- A. Happy-path deletion -------------------------------------------------


def test_character_delete_removes_record_and_file():
    print("\n--- CharDel: removes record and file ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "CharDel Proj")
            cid = new_character(client, pid, "CharDelChar")
            png = make_png_bytes()
            resp = upload(client, f"/api/characters/{cid}/references/upload", png)
            check("CharDel upload 201", resp.status_code == 201, resp.text)
            ref = resp.json()
            rid = ref["id"]
            fp = ref["file_path"]
            check("CharDel file exists before", file_exists(tmp, fp))

            resp = client.delete(f"/api/character-references/{rid}")
            check("CharDel DELETE 204", resp.status_code == 204, resp.text)
            check("CharDel record gone", not db_ref_exists(eng, models.CharacterReference, rid))
            check("CharDel file gone", not file_exists(tmp, fp))

            resp = client.get(f"/api/character-references/{rid}/file")
            check("CharDel file endpoint 404", resp.status_code == 404)
        finally:
            clear_override()
            eng.dispose()


def test_environment_delete_removes_record_and_file():
    print("\n--- EnvDel: removes record and file ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "EnvDel Proj")
            eid = new_environment(client, pid, "EnvDelEnv")
            png = make_png_bytes()
            resp = upload(client, f"/api/environments/{eid}/references/upload", png)
            check("EnvDel upload 201", resp.status_code == 201, resp.text)
            ref = resp.json()
            rid = ref["id"]
            fp = ref["file_path"]
            check("EnvDel file exists before", file_exists(tmp, fp))

            resp = client.delete(f"/api/environment-references/{rid}")
            check("EnvDel DELETE 204", resp.status_code == 204, resp.text)
            check("EnvDel record gone", not db_ref_exists(eng, models.EnvironmentReference, rid))
            check("EnvDel file gone", not file_exists(tmp, fp))
        finally:
            clear_override()
            eng.dispose()


# --- B. Other versions preserved -------------------------------------------


def test_delete_preserves_other_versions():
    print("\n--- CharDel: other versions preserved ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "MultiVer Proj")
            cid = new_character(client, pid, "MultiVerChar")
            png1 = make_png_bytes(color=(255, 0, 0))
            png2 = make_png_bytes(color=(0, 255, 0))
            r1 = upload(client, f"/api/characters/{cid}/references/upload", png1).json()
            r2 = upload(client, f"/api/characters/{cid}/references/upload", png2).json()
            rid1, fp1 = r1["id"], r1["file_path"]
            rid2, fp2 = r2["id"], r2["file_path"]

            resp = client.delete(f"/api/character-references/{rid1}")
            check("MultiVer DELETE v1 204", resp.status_code == 204, resp.text)
            check("MultiVer v1 file gone", not file_exists(tmp, fp1))
            check("MultiVer v2 record kept", db_ref_exists(eng, models.CharacterReference, rid2))
            check("MultiVer v2 file kept", file_exists(tmp, fp2))

            resp = client.get(f"/api/character-references/{rid2}/file")
            check("MultiVer v2 still served", resp.status_code == 200)
            check("MultiVer v2 bytes intact", resp.content == png2)
        finally:
            clear_override()
            eng.dispose()


# --- C. 404 for missing reference ------------------------------------------


def test_delete_404_missing_reference():
    print("\n--- Del404: missing reference ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            resp = client.delete("/api/character-references/999999")
            check("CharDel 404 missing id", resp.status_code == 404, resp.text)
            resp = client.delete("/api/environment-references/999999")
            check("EnvDel 404 missing id", resp.status_code == 404, resp.text)
        finally:
            clear_override()
            eng.dispose()


# --- D. Metadata-only reference (path with no file on disk) ----------------


def test_delete_metadata_only_reference():
    print("\n--- MetaDel: file_path with no file on disk ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "MetaDel Proj")
            cid = new_character(client, pid, "MetaDelChar")
            resp = client.post(
                f"/api/characters/{cid}/references",
                json={"version": 1, "file_path": "project_1/characters/character_1/v1_ghost.png"},
            )
            check("MetaDel create 201", resp.status_code == 201, resp.text)
            rid = resp.json()["id"]

            resp = client.delete(f"/api/character-references/{rid}")
            check("MetaDel DELETE 204 despite missing file", resp.status_code == 204, resp.text)
            check("MetaDel record gone", not db_ref_exists(eng, models.CharacterReference, rid))
        finally:
            clear_override()
            eng.dispose()



# --- E. Unsafe stored path: record deleted, outside file untouched ---------


def test_delete_unsafe_path_does_not_delete_outside_file():
    print("\n--- UnsafeDel: traversal path cannot delete outside root ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        with tempfile.TemporaryDirectory() as outside:
            client = make_client(eng, tmp)
            try:
                pid = new_project(client, "UnsafeDel Proj")
                cid = new_character(client, pid, "UnsafeDelChar")
                # Real file OUTSIDE the storage root
                outside_file = Path(outside) / "secret.png"
                outside_file.write_bytes(make_png_bytes())

                # Craft a traversal file_path that would escape the storage root.
                # Use enough ../ to guarantee escape regardless of tmp depth.
                rel = "../" * 10 + "secret.png"
                db = SessionLocal(bind=eng)
                db.add(models.CharacterReference(
                    character_id=cid, version=1,
                    file_path=rel, is_primary=False))
                db.commit()
                rid = db.query(models.CharacterReference).first().id
                db.close()

                resp = client.delete(f"/api/character-references/{rid}")
                check("UnsafeDel DELETE 204 (record removed)", resp.status_code == 204, resp.text)
                check("UnsafeDel record gone", not db_ref_exists(eng, models.CharacterReference, rid))
                check("UnsafeDel outside file preserved", outside_file.is_file())
            finally:
                clear_override()
                eng.dispose()


def test_delete_absolute_path_does_not_delete_outside_file():
    print("\n--- AbsDel: absolute path cannot delete outside root ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        with tempfile.TemporaryDirectory() as outside:
            client = make_client(eng, tmp)
            try:
                pid = new_project(client, "AbsDel Proj")
                cid = new_character(client, pid, "AbsDelChar")
                outside_file = Path(outside) / "abs_secret.png"
                outside_file.write_bytes(make_png_bytes())

                db = SessionLocal(bind=eng)
                db.add(models.CharacterReference(
                    character_id=cid, version=1,
                    file_path=str(outside_file), is_primary=False))
                db.commit()
                rid = db.query(models.CharacterReference).first().id
                db.close()

                resp = client.delete(f"/api/character-references/{rid}")
                check("AbsDel DELETE 204 (record removed)", resp.status_code == 204, resp.text)
                check("AbsDel outside file preserved", outside_file.is_file())
            finally:
                clear_override()
                eng.dispose()



# --- F. Filesystem deletion failure keeps the DB record --------------------


def test_delete_filesystem_failure_preserves_record():
    print("\n--- FsFail: unlink error preserves DB record ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "FsFail Proj")
            cid = new_character(client, pid, "FsFailChar")
            png = make_png_bytes()
            resp = upload(client, f"/api/characters/{cid}/references/upload", png)
            ref = resp.json()
            rid, fp = ref["id"], ref["file_path"]

            # Force storage.delete_file to raise OSError after resolution.
            orig_delete = storage.delete_file
            def boom(relative_path):
                raise OSError("simulated unlink failure")
            storage.delete_file = boom
            try:
                resp = client.delete(f"/api/character-references/{rid}")
            finally:
                storage.delete_file = orig_delete

            check("FsFail DELETE 500", resp.status_code == 500, resp.text)
            check("FsFail record preserved", db_ref_exists(eng, models.CharacterReference, rid))
            check("FsFail file still present", file_exists(tmp, fp))

            # Retry with working delete_file succeeds (self-healing path).
            resp = client.delete(f"/api/character-references/{rid}")
            check("FsFail retry DELETE 204", resp.status_code == 204, resp.text)
            check("FsFail record gone after retry", not db_ref_exists(eng, models.CharacterReference, rid))
            check("FsFail file gone after retry", not file_exists(tmp, fp))
        finally:
            clear_override()
            eng.dispose()


# --- G. DB failure after file deletion -------------------------------------


def test_delete_db_failure_after_file_removal():
    print("\n--- DbFail: DB error after file removed ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "DbFail Proj")
            cid = new_character(client, pid, "DbFailChar")
            png = make_png_bytes()
            resp = upload(client, f"/api/characters/{cid}/references/upload", png)
            ref = resp.json()
            rid, fp = ref["id"], ref["file_path"]

            # Force crud.delete_character_reference to raise IntegrityError.
            orig_delete = __import__("crud").delete_character_reference
            def boom(*a, **k):
                raise __import__("sqlalchemy").exc.IntegrityError("stmt", {}, Exception("boom"))
            import crud
            crud.delete_character_reference = boom
            try:
                resp = client.delete(f"/api/character-references/{rid}")
            finally:
                crud.delete_character_reference = orig_delete

            check("DbFail DELETE 409", resp.status_code == 409, resp.text)
            # File already removed; record still exists pointing at missing file.
            check("DbFail file removed", not file_exists(tmp, fp))
            check("DbFail record still present", db_ref_exists(eng, models.CharacterReference, rid))
            # File endpoint 404s for the now-missing file (documented limitation).
            resp = client.get(f"/api/character-references/{rid}/file")
            check("DbFail file endpoint 404", resp.status_code == 404)
        finally:
            clear_override()
            eng.dispose()



# --- H. Upload and file-serving still work after deletions -----------------


def test_upload_and_serving_unaffected_by_delete():
    print("\n--- Compat: upload/serve unaffected ---")
    eng = make_engine()
    with tempfile.TemporaryDirectory() as tmp:
        client = make_client(eng, tmp)
        try:
            pid = new_project(client, "Compat Proj")
            cid = new_character(client, pid, "CompatChar")
            eid = new_environment(client, pid, "CompatEnv")

            # Upload char ref, delete it, then upload+serve a new one.
            png_a = make_png_bytes(color=(9, 9, 9))
            png_b = make_png_bytes(color=(8, 8, 8))
            ra = upload(client, f"/api/characters/{cid}/references/upload", png_a).json()
            client.delete(f"/api/character-references/{ra['id']}")
            rb = upload(client, f"/api/characters/{cid}/references/upload", png_b)
            check("Compat char re-upload 201", rb.status_code == 201, rb.text)
            rid_b = rb.json()["id"]
            resp = client.get(f"/api/character-references/{rid_b}/file")
            check("Compat char file served", resp.status_code == 200 and resp.content == png_b)

            # Same for environment.
            re_ = upload(client, f"/api/environments/{eid}/references/upload", png_a).json()
            client.delete(f"/api/environment-references/{re_['id']}")
            re2 = upload(client, f"/api/environments/{eid}/references/upload", png_b)
            check("Compat env re-upload 201", re2.status_code == 201, re2.text)
            resp = client.get(f"/api/environment-references/{re2.json()['id']}/file")
            check("Compat env file served", resp.status_code == 200 and resp.content == png_b)
        finally:
            clear_override()
            eng.dispose()


if __name__ == "__main__":
    import traceback

    tests = [
        test_character_delete_removes_record_and_file,
        test_environment_delete_removes_record_and_file,
        test_delete_preserves_other_versions,
        test_delete_404_missing_reference,
        test_delete_metadata_only_reference,
        test_delete_unsafe_path_does_not_delete_outside_file,
        test_delete_absolute_path_does_not_delete_outside_file,
        test_delete_filesystem_failure_preserves_record,
        test_delete_db_failure_after_file_removal,
        test_upload_and_serving_unaffected_by_delete,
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
