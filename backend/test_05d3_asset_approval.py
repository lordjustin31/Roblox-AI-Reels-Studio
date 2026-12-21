"""Standalone API tests for Milestone 05D-3: Asset Approval Endpoint.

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


def approve(client, story_id, payload):
    return client.post(
        f"/api/stories/{story_id}/assets/approve", json=payload
    )

def test_empty_request_is_200_noop():
    print("\n--- Test: empty approval request ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)

    resp = approve(client, sid, {"characters": [], "environments": []})
    check("empty approval returns 200", resp.status_code == 200, resp.text)
    data = resp.json()
    check("empty response story_id", data["story_id"] == sid, resp.text)
    check(
        "empty response project_id derived from story",
        data["project_id"] == pid,
        resp.text,
    )
    check("empty created_count", data["created_count"] == 0, resp.text)
    check("empty reused_count", data["reused_count"] == 0, resp.text)
    check("empty character results", data["characters"] == [], resp.text)
    check("empty environment results", data["environments"] == [], resp.text)


def test_creates_new_assets_and_associations_returns_201():
    print("\n--- Test: create new assets and associations ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)

    resp = approve(
        client,
        sid,
        {
            "characters": [
                {
                    "name": " Nova ",
                    "description": "Brave hero",
                    "visual_description": "Blue armor",
                }
            ],
            "environments": [
                {
                    "name": " Neon City ",
                    "description": "Bright city",
                    "visual_description": "Glowing towers",
                }
            ],
        },
    )
    check("new assets approval returns 201", resp.status_code == 201, resp.text)
    data = resp.json()
    check("created_count is 2", data["created_count"] == 2, resp.text)
    check("reused_count is 0", data["reused_count"] == 0, resp.text)
    check("one character result", len(data["characters"]) == 1, resp.text)
    check(
        "character result created=True",
        data["characters"][0]["created"] is True,
        resp.text,
    )
    check(
        "character result name trimmed",
        data["characters"][0]["name"] == "Nova",
        resp.text,
    )
    check(
        "one environment result", len(data["environments"]) == 1, resp.text
    )
    check(
        "environment result created=True",
        data["environments"][0]["created"] is True,
        resp.text,
    )
    check(
        "story characters association exists",
        len(client.get(f"/api/stories/{sid}/characters").json()) == 1,
        "missing story character association",
    )
    check(
        "story environments association exists",
        len(client.get(f"/api/stories/{sid}/environments").json()) == 1,
        "missing story environment association",
    )

def test_reuses_existing_assets_without_overwriting_returns_200():
    print("\n--- Test: reuse existing assets without overwriting ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    cid = new_character(client, pid, "Hero")
    eid = new_environment(client, pid, "Forest")

    resp = approve(
        client,
        sid,
        {
            "characters": [
                {
                    "name": "  hero  ",
                    "description": "Replacement character description",
                    "visual_description": "Replacement character visual",
                }
            ],
            "environments": [
                {
                    "name": "FOREST",
                    "description": "Replacement environment description",
                    "visual_description": "Replacement environment visual",
                }
            ],
        },
    )
    check("reuse approval returns 200", resp.status_code == 200, resp.text)
    data = resp.json()
    check("reused_count is 2", data["reused_count"] == 2, resp.text)
    check("created_count is 0", data["created_count"] == 0, resp.text)
    check(
        "reused character id matches existing",
        data["characters"][0]["id"] == cid,
        resp.text,
    )
    check(
        "reused character created=False",
        data["characters"][0]["created"] is False,
        resp.text,
    )
    check(
        "reused environment id matches existing",
        data["environments"][0]["id"] == eid,
        resp.text,
    )
    character = client.get(f"/api/characters/{cid}").json()
    environment = client.get(f"/api/environments/{eid}").json()
    check(
        "existing character description preserved",
        character.get("description") is None,
        str(character),
    )
    check(
        "existing environment description preserved",
        environment.get("description") is None,
        str(environment),
    )


def test_repeated_approval_does_not_duplicate_associations():
    print("\n--- Test: repeated approval is idempotent for associations ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)

    payload = {
        "characters": [{"name": "Hero"}],
        "environments": [{"name": "Forest"}],
    }
    first = approve(client, sid, payload)
    second = approve(client, sid, payload)
    check("first approval returns 201", first.status_code == 201, first.text)
    check("second approval returns 200", second.status_code == 200, second.text)
    check("second reused_count is 2", second.json()["reused_count"] == 2, second.text)
    check(
        "one character association after repeat",
        len(client.get(f"/api/stories/{sid}/characters").json()) == 1,
        "duplicate character association",
    )
    check(
        "one environment association after repeat",
        len(client.get(f"/api/stories/{sid}/environments").json()) == 1,
        "duplicate environment association",
    )

def test_missing_story_returns_404():
    print("\n--- Test: missing story returns 404 ---")
    eng = make_engine()
    client = make_client(eng)

    resp = approve(
        client,
        99999,
        {"characters": [{"name": "Hero"}], "environments": []},
    )
    check("missing story returns 404", resp.status_code == 404, resp.text)


def test_duplicate_names_within_batch_return_422():
    print("\n--- Test: duplicate names within batch return 422 ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)

    resp = approve(
        client,
        sid,
        {
            "characters": [{"name": "Hero"}, {"name": " hero "}],
            "environments": [],
        },
    )
    check("duplicate character names return 422", resp.status_code == 422, resp.text)

    resp = approve(
        client,
        sid,
        {
            "characters": [],
            "environments": [{"name": "Forest"}, {"name": " forest "}],
        },
    )
    check("duplicate environment names return 422", resp.status_code == 422, resp.text)


def test_archived_assets_are_not_reused():
    print("\n--- Test: archived assets are not reused ---")
    eng = make_engine()
    client = make_client(eng)
    pid = new_project(client)
    sid = new_story(client, pid)
    archived_cid = new_character(client, pid, "ArchivedHero")
    archived_eid = new_environment(client, pid, "ArchivedForest")

    client.put(f"/api/characters/{archived_cid}", json={"status": "archived"})
    client.put(f"/api/environments/{archived_eid}", json={"status": "archived"})

    resp = approve(
        client,
        sid,
        {
            "characters": [{"name": "ArchivedHero"}],
            "environments": [{"name": "ArchivedForest"}],
        },
    )
    check("archived names are recreated", resp.status_code == 201, resp.text)
    data = resp.json()
    check("archived character created", data["characters"][0]["created"] is True, resp.text)
    check(
        "archived character id differs",
        data["characters"][0]["id"] != archived_cid,
        resp.text,
    )
    check("archived environment created", data["environments"][0]["created"] is True, resp.text)
    check(
        "archived environment id differs",
        data["environments"][0]["id"] != archived_eid,
        resp.text,
    )



def test_pagination_reuses_asset_beyond_first_page():
    print("\n--- Test: asset beyond first page is reused ---")
    eng = make_engine()
    client = make_client(eng)
    project_id = new_project(client, "PageProj")
    story_id = new_story(client, project_id, "PageStory")

    # Seed 105 characters so the target lands on the second page (page_size=100)
    target_id = None
    for i in range(105):
        name = f"Char{i:03d}"
        if i == 104:
            resp = client.post(
                "/api/characters",
                json={
                    "project_id": project_id,
                    "name": "DeepTarget",
                    "description": "original-desc",
                    "visual_description": "original-vis",
                },
            )
        else:
            resp = client.post(
                "/api/characters",
                json={"project_id": project_id, "name": name},
            )
        check(f"seed char {i}", resp.status_code == 201, resp.text)
        if i == 104:
            target_id = resp.json()["id"]

    resp = approve(client, story_id, {
        "characters": [{
            "name": "  deeptarget  ",
            "description": "new-desc",
            "visual_description": "new-vis",
        }],
        "environments": [],
    })
    check("paged reuse returns 200", resp.status_code == 200, resp.text)
    data = resp.json()
    check("paged reuse created=False", data["characters"][0]["created"] is False, resp.text)
    check("paged reuse id matches", data["characters"][0]["id"] == target_id, resp.text)
    check("paged reuse_count=1", data["reused_count"] == 1, resp.text)
    check("paged created_count=0", data["created_count"] == 0, resp.text)

    # Verify no duplicate asset was created
    listing = client.get("/api/characters", params={"project_id": project_id, "limit": 1000})
    chars = listing.json()["characters"]
    matches = [c for c in chars if c["name"].strip().lower() == "deeptarget"]
    check("exactly one deeptarget asset", len(matches) == 1, str(len(matches)))
    check("deeptarget id unchanged", matches[0]["id"] == target_id, str(matches[0]["id"]))
    check("deeptarget desc preserved", matches[0]["description"] == "original-desc", str(matches[0]))


def test_cross_project_isolation():
    print("\n--- Test: cross-project isolation ---")
    eng = make_engine()
    client = make_client(eng)
    proj_a = new_project(client, "ProjA")
    proj_b = new_project(client, "ProjB")
    story_a = new_story(client, proj_a, "StoryA")

    # Same asset name in both projects
    resp_a = client.post(
        "/api/characters",
        json={"project_id": proj_a, "name": "SharedHero", "description": "projA-desc"},
    )
    check("projA char created", resp_a.status_code == 201, resp_a.text)
    char_a_id = resp_a.json()["id"]
    resp_b = client.post(
        "/api/characters",
        json={"project_id": proj_b, "name": "SharedHero", "description": "projB-desc"},
    )
    check("projB char created", resp_b.status_code == 201, resp_b.text)
    char_b_id = resp_b.json()["id"]
    check("different ids across projects", char_a_id != char_b_id, f"{char_a_id} vs {char_b_id}")

    # Approve on story in proj_a: must reuse proj_a's asset, never proj_b's
    resp = approve(client, story_a, {
        "characters": [{"name": "SharedHero"}],
        "environments": [],
    })
    check("cross-project returns 200", resp.status_code == 200, resp.text)
    data = resp.json()
    check("reuses own-project asset", data["characters"][0]["id"] == char_a_id, resp.text)
    check("created=False", data["characters"][0]["created"] is False, resp.text)
    check("project_id is proj_a", data["project_id"] == proj_a, resp.text)

    # Verify association exists only for story_a and proj_a's character
    chars = client.get(f"/api/stories/{story_a}/characters").json()
    check("story_a has one char assoc", len(chars) == 1, str(chars))
    check("assoc points to proj_a char", chars[0]["id"] == char_a_id, str(chars[0]))



def test_transaction_rollback_on_commit_failure():
    print("\n--- Test: transaction rollback on commit failure ---")
    from unittest.mock import patch
    from sqlalchemy.exc import IntegrityError

    eng = make_engine()

    # Capture the exact session instance used by the endpoint
    captured_sessions = []

    def override_get_db():
        db = SessionLocal(bind=eng)
        captured_sessions.append(db)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = override_get_db
    client = TestClient(main.app)

    project_id = new_project(client, "RollbackProj")
    story_id = new_story(client, project_id, "RollbackStory")

    payload = {
        "characters": [{"name": "RollbackHero", "description": "should-rollback"}],
        "environments": [{"name": "RollbackForest", "description": "should-rollback"}],
    }

    # Patch commit on the session class instance that the endpoint will use.
    # We patch Session.commit bound method via the instance after it's created.
    # Approach: wrap SessionLocal to return a session whose commit raises once.
    real_session_local = SessionLocal

    class FailingSession:
        """Proxy that delegates everything but makes commit() raise once."""
        _fail_next = True

        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def commit(self):
            if FailingSession._fail_next:
                FailingSession._fail_next = False
                # Build a real IntegrityError without touching the DB
                raise IntegrityError(
                    "INSERT INTO characters ...",
                    params={},
                    orig=Exception("forced rollback test"),
                )
            return self._inner.commit()

    def failing_session_local(bind=None):
        return FailingSession(real_session_local(bind=bind))

    # Patch SessionLocal only inside the override used by this test
    def override_get_db_failing():
        db = failing_session_local(bind=eng)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = override_get_db_failing

    resp = approve(client, story_id, payload)
    check("rollback returns 409", resp.status_code == 409, resp.text)

    # Restore normal override for verification queries
    main.app.dependency_overrides[database.get_db] = override_get_db

    # Verify no partial writes remain
    chars = client.get("/api/characters", params={"project_id": project_id, "limit": 1000}).json()["characters"]
    envs = client.get("/api/environments", params={"project_id": project_id, "limit": 1000}).json()["environments"]
    check("no character created after rollback", len(chars) == 0, str(chars))
    check("no environment created after rollback", len(envs) == 0, str(envs))

    story_chars = client.get(f"/api/stories/{story_id}/characters").json()
    story_envs = client.get(f"/api/stories/{story_id}/environments").json()
    check("no character associations after rollback", len(story_chars) == 0, str(story_chars))
    check("no environment associations after rollback", len(story_envs) == 0, str(story_envs))


def test_unexpected_fields_rejected():
    print("\n--- Test: unexpected JSON fields rejected ---")
    eng = make_engine()
    client = make_client(eng)
    project_id = new_project(client, "FieldProj")
    story_id = new_story(client, project_id, "FieldStory")

    # Unexpected root field: project_id
    resp = approve(client, story_id, {
        "project_id": 999,
        "characters": [{"name": "Hero"}],
        "environments": [],
    })
    check("root project_id rejected with 422", resp.status_code == 422, resp.text)

    # Unexpected nested field on character proposal
    resp = approve(client, story_id, {
        "characters": [{"name": "Hero", "existing_asset_id": 42}],
        "environments": [],
    })
    check("nested existing_asset_id rejected with 422", resp.status_code == 422, resp.text)

    # Unexpected nested field on environment proposal
    resp = approve(client, story_id, {
        "characters": [],
        "environments": [{"name": "Forest", "status": "archived"}],
    })
    check("nested status rejected with 422", resp.status_code == 422, resp.text)


if __name__ == "__main__":
    test_empty_request_is_200_noop()
    test_creates_new_assets_and_associations_returns_201()
    test_reuses_existing_assets_without_overwriting_returns_200()
    test_repeated_approval_does_not_duplicate_associations()
    test_missing_story_returns_404()
    test_duplicate_names_within_batch_return_422()
    test_archived_assets_are_not_reused()
    test_pagination_reuses_asset_beyond_first_page()
    test_cross_project_isolation()
    test_transaction_rollback_on_commit_failure()
    test_unexpected_fields_rejected()
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)

