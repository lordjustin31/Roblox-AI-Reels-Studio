"""Standalone API tests for Milestone 05B: Character, Environment & references.

Uses an isolated in-memory SQLite database (StaticPool, FK enforcement) and a
FastAPI dependency override. The real reels_studio.db is never touched.
"""
import os
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

import database
from database import Base, SessionLocal
import main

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


def make_client(eng):
    def override_get_db():
        db = SessionLocal(bind=eng)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = override_get_db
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


# --- A. Character endpoints -------------------------------------------------


def test_character_crud():
    print("\n--- Character CRUD ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Char Proj")
        other_pid = new_project(client, "Other Proj")

        resp = client.post("/api/characters", json={
            "project_id": pid, "name": "Hero", "description": "Brave",
            "visual_description": "blue cape", "status": "active",
        })
        check("Character create 201", resp.status_code == 201, resp.text)
        cid = resp.json()["id"]
        check("Character fields", resp.json()["name"] == "Hero"
              and resp.json()["project_id"] == pid
              and resp.json()["references"] == [])

        check("List characters 200", client.get("/api/characters").status_code == 200)
        check("Filter project+status", client.get("/api/characters", params={
            "project_id": pid, "status": "active"}).json()["total"] == 1)
        check("Filter other project", client.get("/api/characters", params={
            "project_id": other_pid}).json()["total"] == 0)
        check("Get character 200", client.get(f"/api/characters/{cid}").status_code == 200)

        resp = client.put(f"/api/characters/{cid}", json={"name": "Hero 2", "status": "archived"})
        check("Update character 200", resp.status_code == 200
              and resp.json()["name"] == "Hero 2"
              and resp.json()["status"] == "archived", resp.text)
        check("Delete character 204", client.delete(f"/api/characters/{cid}").status_code == 204)
        check("Deleted character 404", client.get(f"/api/characters/{cid}").status_code == 404)
    finally:
        clear_override()
        eng.dispose()


def test_character_validation():
    print("\n--- Character validation & missing IDs ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Valid")
        check("Invalid status 422", client.post("/api/characters", json={
            "project_id": pid, "name": "X", "status": "bogus"}).status_code == 422)
        check("Empty name 422", client.post("/api/characters", json={
            "project_id": pid, "name": ""}).status_code == 422)
        check("Missing project_id 422", client.post("/api/characters", json={
            "name": "X"}).status_code == 422)
        check("Nonexistent project 409", client.post("/api/characters", json={
            "project_id": 999999, "name": "X"}).status_code == 409)
        check("Get missing 404", client.get("/api/characters/999999").status_code == 404)
        check("Put missing 404", client.put("/api/characters/999999", json={
            "name": "X"}).status_code == 404)
        check("Delete missing 404", client.delete("/api/characters/999999").status_code == 404)
    finally:
        clear_override()
        eng.dispose()


# --- B. Environment endpoints ----------------------------------------------


def test_environment_crud():
    print("\n--- Environment CRUD ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Env Proj")
        other_pid = new_project(client, "Env Other")

        resp = client.post("/api/environments", json={
            "project_id": pid, "name": "Forest", "description": "Dense",
            "visual_description": "green", "status": "active",
        })
        check("Environment create 201", resp.status_code == 201, resp.text)
        eid = resp.json()["id"]
        check("Environment fields", resp.json()["name"] == "Forest"
              and resp.json()["references"] == [])

        check("List environments 200", client.get("/api/environments").status_code == 200)
        check("Filter project+status", client.get("/api/environments", params={
            "project_id": pid, "status": "active"}).json()["total"] == 1)
        check("Filter other project", client.get("/api/environments", params={
            "project_id": other_pid}).json()["total"] == 0)
        check("Get environment 200", client.get(f"/api/environments/{eid}").status_code == 200)

        resp = client.put(f"/api/environments/{eid}", json={
            "name": "Forest Renamed", "status": "archived",
        })
        check("Update environment 200", resp.status_code == 200
              and resp.json()["name"] == "Forest Renamed"
              and resp.json()["status"] == "archived", resp.text)
        check("Delete environment 204", client.delete(f"/api/environments/{eid}").status_code == 204)
        check("Deleted environment 404", client.get(f"/api/environments/{eid}").status_code == 404)
    finally:
        clear_override()
        eng.dispose()


def test_environment_validation():
    print("\n--- Environment validation & missing IDs ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "EnvValid")
        check("Invalid status 422", client.post("/api/environments", json={
            "project_id": pid, "name": "X", "status": "bogus"}).status_code == 422)
        check("Empty name 422", client.post("/api/environments", json={
            "project_id": pid, "name": ""}).status_code == 422)
        check("Missing project_id 422", client.post("/api/environments", json={
            "name": "X"}).status_code == 422)
        check("Nonexistent project 409", client.post("/api/environments", json={
            "project_id": 999999, "name": "X"}).status_code == 409)
        check("Get missing 404", client.get("/api/environments/999999").status_code == 404)
        check("Put missing 404", client.put("/api/environments/999999", json={
            "name": "X"}).status_code == 404)
        check("Delete missing 404", client.delete("/api/environments/999999").status_code == 404)
    finally:
        clear_override()
        eng.dispose()


# --- C. Character Reference endpoints --------------------------------------


def test_character_reference_crud():
    print("\n--- CharRef: create/list/update/delete ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Ref Proj")
        cid = new_character(client, pid, "RefChar")

        resp = client.post(f"/api/characters/{cid}/references", json={
            "version": 2, "file_path": "chars/h/v2.png", "is_primary": False,
        })
        check("CharRef create v2 201", resp.status_code == 201, resp.text)
        r2 = resp.json()["id"]

        resp = client.post(f"/api/characters/{cid}/references", json={
            "version": 1, "file_path": "chars/h/v1.png", "is_primary": True,
        })
        check("CharRef create v1 primary 201", resp.status_code == 201, resp.text)
        r1 = resp.json()["id"]
        check("CharRef primary set", resp.json()["is_primary"] is True)

        resp = client.get(f"/api/characters/{cid}/references")
        check("CharRef list 200", resp.status_code == 200, resp.text)
        versions = [r["version"] for r in resp.json()]
        check("CharRef list ordered by version", versions == [1, 2], str(versions))

        resp = client.put(f"/api/character-references/{r2}", json={
            "file_path": "chars/h/v2b.png",
        })
        check("CharRef update file_path 200", resp.status_code == 200
              and resp.json()["file_path"] == "chars/h/v2b.png", resp.text)

        resp = client.delete(f"/api/character-references/{r2}")
        check("CharRef delete 204", resp.status_code == 204, resp.text)
        resp = client.get(f"/api/characters/{cid}/references")
        check("CharRef deleted gone", [r["id"] for r in resp.json()] == [r1], resp.text)
    finally:
        clear_override()
        eng.dispose()


def test_character_reference_primary_switch():
    print("\n--- CharRef: promote to primary clears previous ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Switch Proj")
        cid = new_character(client, pid, "SwitchChar")
        client.post(f"/api/characters/{cid}/references",
                    json={"version": 1, "file_path": "a.png", "is_primary": True})
        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 2, "file_path": "b.png"})
        r2 = resp.json()["id"]

        resp = client.put(f"/api/character-references/{r2}", json={"is_primary": True})
        check("CharRef promote 200", resp.status_code == 200
              and resp.json()["is_primary"] is True, resp.text)

        refs = client.get(f"/api/characters/{cid}/references").json()
        primaries = [r for r in refs if r["is_primary"]]
        check("Exactly one primary after switch", len(primaries) == 1, str(refs))
        check("New primary is v2", primaries[0]["version"] == 2, str(primaries))
        check("Old primary cleared", all(r["is_primary"] is False
              for r in refs if r["version"] == 1), str(refs))

        # Setting is_primary=False on the primary does not create a new primary
        resp = client.put(f"/api/character-references/{r2}", json={"is_primary": False})
        check("CharRef demote 200", resp.status_code == 200
              and resp.json()["is_primary"] is False, resp.text)
        refs = client.get(f"/api/characters/{cid}/references").json()
        check("No primary after demote", all(r["is_primary"] is False for r in refs), str(refs))
    finally:
        clear_override()
        eng.dispose()


def test_character_reference_edge_cases():
    print("\n--- CharRef: validation, duplicates, missing parent, cascade ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "Edge Proj")
        cid = new_character(client, pid, "EdgeChar")

        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 1, "file_path": "v1.png"})
        check("CharRef v1 created", resp.status_code == 201, resp.text)

        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 1, "file_path": "v1dup.png"})
        check("CharRef duplicate version 409", resp.status_code == 409, resp.text)

        resp = client.post("/api/characters/999999/references",
                           json={"version": 1, "file_path": "x.png"})
        check("CharRef missing parent 404", resp.status_code == 404, resp.text)
        check("CharRef list missing parent 404",
              client.get("/api/characters/999999/references").status_code == 404)

        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 0, "file_path": "x.png"})
        check("CharRef invalid version 422", resp.status_code == 422, resp.text)
        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 3, "file_path": ""})
        check("CharRef empty file_path 422", resp.status_code == 422, resp.text)
        resp = client.post(f"/api/characters/{cid}/references",
                           json={"version": 3, "file_path": "  "})
        check("CharRef whitespace file_path 422", resp.status_code == 422, resp.text)

        for bad in ["/abs/path.png", "C:\\win\\path.png", "a\\b.png", "../escape.png"]:
            resp = client.post(f"/api/characters/{cid}/references",
                               json={"version": 9, "file_path": bad})
            check(f"CharRef bad path {bad!r} 422", resp.status_code == 422, resp.text)

        resp = client.put("/api/character-references/999999", json={"file_path": "z.png"})
        check("CharRef update missing 404", resp.status_code == 404, resp.text)
        resp = client.delete("/api/character-references/999999")
        check("CharRef delete missing 404", resp.status_code == 404, resp.text)

        # Cascade: deleting the character removes its references
        resp = client.delete(f"/api/characters/{cid}")
        check("CharRef cascade parent delete 204", resp.status_code == 204, resp.text)
    finally:
        clear_override()
        eng.dispose()


# --- D. Environment Reference endpoints ------------------------------------


def _create_env_ref(client, eid, version=1, file_path="ref.png", is_primary=False):
    return client.post(f"/api/environments/{eid}/references", json={
        "version": version, "file_path": file_path, "is_primary": is_primary,
    })


def _env_ref_url(rid):
    return f"/api/environment-references/{rid}"


def test_environment_reference_crud():
    print("\n--- EnvRef: create/list/update/delete ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "EnvRef Proj")
        eid = new_environment(client, pid, "Castle")

        resp = _create_env_ref(client, eid, version=2,
                               file_path="envs/castle/v2.png", is_primary=False)
        check("EnvRef create v2 201", resp.status_code == 201, resp.text)
        body = resp.json()
        r2 = body["id"]
        check("EnvRef create id present", isinstance(body["id"], int))
        check("EnvRef create version", body["version"] == 2)
        check("EnvRef create file_path", body["file_path"] == "envs/castle/v2.png")
        check("EnvRef create is_primary false", body["is_primary"] is False)
        check("EnvRef create has timestamps",
              "created_at" in body and "updated_at" in body)

        resp = _create_env_ref(client, eid, version=1,
                               file_path="envs/castle/v1.png", is_primary=True)
        check("EnvRef create primary 201", resp.status_code == 201, resp.text)
        check("EnvRef create primary flag", resp.json()["is_primary"] is True)
        r1 = resp.json()["id"]

        resp = client.get(f"/api/environments/{eid}/references")
        check("EnvRef list 200", resp.status_code == 200, resp.text)
        versions = [r["version"] for r in resp.json()]
        check("EnvRef list ordered by version", versions == [1, 2], str(versions))

        resp = client.put(_env_ref_url(r2), json={"file_path": "envs/castle/v2b.png"})
        check("EnvRef update file_path 200", resp.status_code == 200
              and resp.json()["file_path"] == "envs/castle/v2b.png", resp.text)

        resp = client.delete(_env_ref_url(r2))
        check("EnvRef delete 204", resp.status_code == 204, resp.text)
        resp = client.get(f"/api/environments/{eid}/references")
        check("EnvRef deleted gone", [r["id"] for r in resp.json()] == [r1], resp.text)
    finally:
        clear_override()
        eng.dispose()


def test_environment_reference_primary_switch():
    print("\n--- EnvRef: promote to primary clears previous ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "EnvSwitch Proj")
        eid = new_environment(client, pid, "SwitchEnv")
        _create_env_ref(client, eid, version=1, file_path="a.png", is_primary=True)
        resp = _create_env_ref(client, eid, version=2, file_path="b.png")
        r2 = resp.json()["id"]

        resp = client.put(_env_ref_url(r2), json={"is_primary": True})
        check("EnvRef promote 200", resp.status_code == 200
              and resp.json()["is_primary"] is True, resp.text)

        refs = client.get(f"/api/environments/{eid}/references").json()
        primaries = [r for r in refs if r["is_primary"]]
        check("Exactly one primary after switch", len(primaries) == 1, str(refs))
        check("New primary is v2", primaries[0]["version"] == 2, str(primaries))
        check("Old primary cleared", all(r["is_primary"] is False
              for r in refs if r["version"] == 1), str(refs))

        resp = client.put(_env_ref_url(r2), json={"is_primary": False})
        check("EnvRef demote 200", resp.status_code == 200
              and resp.json()["is_primary"] is False, resp.text)
        refs = client.get(f"/api/environments/{eid}/references").json()
        check("No primary after demote", all(r["is_primary"] is False for r in refs), str(refs))
    finally:
        clear_override()
        eng.dispose()


def test_environment_reference_edge_cases():
    print("\n--- EnvRef: validation, duplicates, missing parent, cascade ---")
    eng = make_engine()
    client = make_client(eng)
    try:
        pid = new_project(client, "EnvEdge Proj")
        eid = new_environment(client, pid, "EdgeEnv")

        resp = _create_env_ref(client, eid, version=1, file_path="v1.png")
        check("EnvRef v1 created", resp.status_code == 201, resp.text)

        resp = _create_env_ref(client, eid, version=1, file_path="v1dup.png")
        check("EnvRef duplicate version 409", resp.status_code == 409, resp.text)

        eid2 = new_environment(client, pid, "DupEnv2")
        resp = _create_env_ref(client, eid2, version=1, file_path="other.png")
        check("EnvRef same version other env 201", resp.status_code == 201, resp.text)

        resp = _create_env_ref(client, 999999, version=1, file_path="x.png")
        check("EnvRef missing parent 404", resp.status_code == 404, resp.text)
        check("EnvRef list missing parent 404",
              client.get("/api/environments/999999/references").status_code == 404)

        resp = _create_env_ref(client, eid, version=0, file_path="x.png")
        check("EnvRef invalid version 422", resp.status_code == 422, resp.text)
        resp = _create_env_ref(client, eid, version=3, file_path="")
        check("EnvRef empty file_path 422", resp.status_code == 422, resp.text)
        resp = _create_env_ref(client, eid, version=3, file_path="   ")
        check("EnvRef whitespace file_path 422", resp.status_code == 422, resp.text)

        for bad in ["/abs/path.png", "C:\\win\\path.png", "a\\b.png", "../escape.png"]:
            resp = _create_env_ref(client, eid, version=9, file_path=bad)
            check(f"EnvRef bad path {bad!r} 422", resp.status_code == 422, resp.text)

        resp = client.put(_env_ref_url(999999), json={"file_path": "x.png"})
        check("EnvRef update missing 404", resp.status_code == 404, resp.text)
        resp = client.delete(_env_ref_url(999999))
        check("EnvRef delete missing 404", resp.status_code == 404, resp.text)

        # Failed writes must not corrupt primary state
        refs = client.get(f"/api/environments/{eid}/references").json()
        check("EnvRef state consistent after failures",
              all(r["version"] != 9 for r in refs), str(refs))

        # Cascade: deleting the environment removes its references
        resp = client.delete(f"/api/environments/{eid}")
        check("EnvRef cascade parent delete 204", resp.status_code == 204, resp.text)
    finally:
        clear_override()
        eng.dispose()


if __name__ == "__main__":
    import traceback

    tests = [
        test_character_crud,
        test_character_validation,
        test_environment_crud,
        test_environment_validation,
        test_character_reference_crud,
        test_character_reference_primary_switch,
        test_character_reference_edge_cases,
        test_environment_reference_crud,
        test_environment_reference_primary_switch,
        test_environment_reference_edge_cases,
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
