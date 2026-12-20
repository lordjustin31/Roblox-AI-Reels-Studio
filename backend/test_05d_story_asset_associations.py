"""Standalone API tests for Milestone 05D: Story–Asset Association API.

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


def new_project(client, title="Proj"):
    resp = client.post("/api/projects", json={"title": title})
    check(f"Project '{title}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def new_story(client, project_id, title="Story"):
    resp = client.post(
        "/api/stories", json={"project_id": project_id, "title": title}
    )
    check(f"Story '{title}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def new_character(client, project_id, name="Hero"):
    resp = client.post(
        "/api/characters", json={"project_id": project_id, "name": name}
    )
    check(f"Character '{name}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def new_environment(client, project_id, name="Forest"):
    resp = client.post(
        "/api/environments", json={"project_id": project_id, "name": name}
    )
    check(f"Environment '{name}' created", resp.status_code == 201, resp.text)
    return resp.json()["id"]


def test_character_association_lifecycle():
    print("\n--- Test: character association lifecycle ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    cid = new_character(client, pid)

    resp = client.post(
        f"/api/stories/{sid}/characters", json={"character_id": cid}
    )
    check("associate character returns 201", resp.status_code == 201, resp.text)
    check("associate character created=True", resp.json().get("created") is True, resp.text)
    check("association project matches", resp.json().get("project_id") == pid, resp.text)

    resp = client.get(f"/api/stories/{sid}/characters")
    check("list story characters returns 200", resp.status_code == 200, resp.text)


def test_missing_story_or_asset():
    print("\n--- Test: missing story or asset ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    cid = new_character(client, pid)
    eid = new_environment(client, pid)

    check("assoc char missing story 404", client.post("/api/stories/99999/characters", json={"character_id": cid}).status_code == 404)
    check("assoc char missing asset 404", client.post(f"/api/stories/{sid}/characters", json={"character_id": 99999}).status_code == 404)
    check("assoc env missing story 404", client.post("/api/stories/99999/environments", json={"environment_id": eid}).status_code == 404)
    check("assoc env missing asset 404", client.post(f"/api/stories/{sid}/environments", json={"environment_id": 99999}).status_code == 404)
    check("list chars missing story 404", client.get("/api/stories/99999/characters").status_code == 404)
    check("list envs missing story 404", client.get("/api/stories/99999/environments").status_code == 404)
    check("delete missing story 404", client.delete("/api/stories/99999/characters/1").status_code == 404)
    check("delete missing assoc 404", client.delete(f"/api/stories/{sid}/characters/99999").status_code == 404)


def test_cross_project_rejection():
    print("\n--- Test: cross-project association rejection ---")
    eng = make_engine()
    client = make_client(eng)
    pid1 = new_project(client, "Proj1")
    pid2 = new_project(client, "Proj2")
    sid = new_story(client, pid1)
    cid = new_character(client, pid2, "OtherChar")
    eid = new_environment(client, pid2, "OtherEnv")

    resp = client.post(f"/api/stories/{sid}/characters", json={"character_id": cid})
    check("cross-project char 409", resp.status_code == 409, resp.text)
    check("cross-project char detail", "same project" in resp.text, resp.text)

    resp = client.post(f"/api/stories/{sid}/environments", json={"environment_id": eid})
    check("cross-project env 409", resp.status_code == 409, resp.text)
    check("cross-project env detail", "same project" in resp.text, resp.text)


def test_duplicate_association():
    print("\n--- Test: duplicate association handling ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    cid = new_character(client, pid)
    eid = new_environment(client, pid)

    client.post(f"/api/stories/{sid}/characters", json={"character_id": cid})
    resp = client.post(f"/api/stories/{sid}/characters", json={"character_id": cid})
    check("duplicate char association 200", resp.status_code == 200, resp.text)
    check("duplicate char created=False", resp.json().get("created") is False, resp.text)
    check("only one char association", len(client.get(f"/api/stories/{sid}/characters").json()) == 1)

    client.post(f"/api/stories/{sid}/environments", json={"environment_id": eid})
    resp = client.post(f"/api/stories/{sid}/environments", json={"environment_id": eid})
    check("duplicate env association 200", resp.status_code == 200, resp.text)
    check("duplicate env created=False", resp.json().get("created") is False, resp.text)
    check("only one env association", len(client.get(f"/api/stories/{sid}/environments").json()) == 1)

    resp = client.delete(f"/api/stories/{sid}/characters/{cid}")
    check("remove char association returns 204", resp.status_code == 204, resp.text)
    check("list chars empty after removal", client.get(f"/api/stories/{sid}/characters").json() == [], "still associated")
    resp = client.get(f"/api/characters/{cid}")
    check("underlying character preserved", resp.status_code == 200, resp.text)



def test_environment_association_lifecycle():
    print("\n--- Test: environment association lifecycle ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    eid = new_environment(client, pid)

    resp = client.post(
        f"/api/stories/{sid}/environments", json={"environment_id": eid}
    )
    check("associate environment returns 201", resp.status_code == 201, resp.text)
    check("associate environment created=True", resp.json().get("created") is True, resp.text)

    resp = client.get(f"/api/stories/{sid}/environments")
    check("list story environments returns 200", resp.status_code == 200, resp.text)
    check("list story environments contains env", [e["id"] for e in resp.json()] == [eid], resp.text)

    resp = client.delete(f"/api/stories/{sid}/environments/{eid}")
    check("remove environment association returns 204", resp.status_code == 204, resp.text)
    check("list story environments empty after removal", client.get(f"/api/stories/{sid}/environments").json() == [], "still associated")

    resp = client.get(f"/api/environments/{eid}")
    check("underlying environment preserved", resp.status_code == 200, resp.text)



if __name__ == "__main__":
    test_character_association_lifecycle()
    test_environment_association_lifecycle()
    test_missing_story_or_asset()
    test_cross_project_rejection()
    test_duplicate_association()
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)

