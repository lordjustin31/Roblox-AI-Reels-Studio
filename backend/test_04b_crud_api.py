"""Standalone verification tests for Milestone 04B: Story and Scene CRUD API endpoints."""

import os
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import database
from database import Base, engine
from models import Project, Story, Scene
from schemas import (
    ProjectCreate, StoryCreate, StoryUpdate,
    SceneCreate, SceneUpdate, SceneReorderRequest,
)
import crud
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
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return engine


def make_project(db, title="Proj", **kwargs):
    p = Project(title=title, **kwargs)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def make_story(db, project, title="Story A", **kwargs):
    s = Story(project_id=project.id, title=title, **kwargs)
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def make_scene(db, story, scene_number=1, order_index=0, title="Scene 1", **kwargs):
    s = Scene(
        story_id=story.id,
        scene_number=scene_number,
        order_index=order_index,
        title=title,
        **kwargs,
    )
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


# ---------------------------------------------------------------------------
# CRUD tests
# ---------------------------------------------------------------------------

def test_crud_story_create_read_update_delete():
    print("\n--- CRUD: Story create/read/update/delete ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)

        story = crud.create_story(db, StoryCreate(
            project_id=project.id,
            title="The Lost Robux",
            hook="A new player learns friendship.",
            theme="friendship",
            language="en",
            status="draft",
            estimated_duration_seconds=60,
        ))
        check("Story created with id", story.id is not None)
        check("Story title set", story.title == "The Lost Robux")

        fetched = crud.get_story(db, story.id)
        check("Story read by id", fetched is not None and fetched.id == story.id)
        check("Story FK correct", fetched.project_id == project.id)

        stories = crud.get_stories(db)
        check("Story list count", len(stories) == 1)

        count = crud.count_stories(db)
        check("Story count", count == 1)

        updated = crud.update_story(db, story.id, StoryUpdate(title="Renamed Story"))
        check("Story updated title", updated is not None and updated.title == "Renamed Story")

        fetched2 = crud.get_story(db, story.id)
        check("Story update persisted", fetched2.title == "Renamed Story")

        ok = crud.delete_story(db, story.id)
        check("Story deleted returns True", ok is True)
        check("Story gone after delete", crud.get_story(db, story.id) is None)

        ok2 = crud.delete_story(db, 999999)
        check("Delete missing story returns False", ok2 is False)


def test_crud_story_create_invalid_project_raises():
    print("\n--- CRUD: Story create with invalid project raises IntegrityError ---")
    eng = make_engine()
    with Session(eng) as db:
        try:
            crud.create_story(db, StoryCreate(project_id=999999, title="Orphan"))
            check("Invalid project rejected", False, "Expected IntegrityError")
        except IntegrityError:
            check("Invalid project rejected", True)
        db.rollback()
        check("Session still usable after rollback", crud.get_stories(db) == [])


def test_crud_scene_create_read_update_delete():
    print("\n--- CRUD: Scene create/read/update/delete ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        scene = crud.create_scene(db, SceneCreate(
            story_id=story.id,
            scene_number=1,
            order_index=0,
            title="Opening Scene",
            dialogue_en=["Hi there."],
            duration_seconds=10,
        ))
        check("Scene created with id", scene.id is not None)
        check("Scene title set", scene.title == "Opening Scene")

        fetched = crud.get_scene(db, scene.id)
        check("Scene read by id", fetched is not None and fetched.id == scene.id)
        check("Scene FK correct", fetched.story_id == story.id)

        scenes = crud.get_scenes(db, story_id=story.id)
        check("Scene list for story", len(scenes) == 1)

        count = crud.count_scenes(db, story_id=story.id)
        check("Scene count for story", count == 1)

        updated = crud.update_scene(db, scene.id, SceneUpdate(title="Renamed Scene"))
        check("Scene updated title", updated is not None and updated.title == "Renamed Scene")

        fetched2 = crud.get_scene(db, scene.id)
        check("Scene update persisted", fetched2.title == "Renamed Scene")

        ok = crud.delete_scene(db, scene.id)
        check("Scene deleted returns True", ok is True)
        check("Scene gone after delete", crud.get_scene(db, scene.id) is None)

        ok2 = crud.delete_scene(db, 999999)
        check("Delete missing scene returns False", ok2 is False)


def test_crud_scene_create_invalid_story_raises():
    print("\n--- CRUD: Scene create with invalid story raises IntegrityError ---")
    eng = make_engine()
    with Session(eng) as db:
        try:
            crud.create_scene(db, SceneCreate(
                story_id=999999, scene_number=1, order_index=0, title="Orphan"
            ))
            check("Invalid story rejected", False, "Expected IntegrityError")
        except IntegrityError:
            check("Invalid story rejected", True)
        db.rollback()
        check("Session still usable after rollback", crud.get_scenes(db) == [])


def test_crud_scene_unique_constraints():
    print("\n--- CRUD: Scene unique constraints (scene_number, order_index) ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="First"
        ))

        try:
            crud.create_scene(db, SceneCreate(
                story_id=story.id, scene_number=1, order_index=5, title="Dup Number"
            ))
            check("Duplicate scene_number rejected", False, "Expected IntegrityError")
        except IntegrityError:
            check("Duplicate scene_number rejected", True)
        db.rollback()
        try:
            crud.create_scene(db, SceneCreate(
                story_id=story.id, scene_number=3, order_index=0, title="Dup Index"
            ))
            check("Duplicate order_index rejected", False, "Expected IntegrityError")
        except IntegrityError:
            check("Duplicate order_index rejected", True)
        db.rollback()

        story2 = make_story(db, project, title="Story B")
        s_reuse = crud.create_scene(db, SceneCreate(
            story_id=story2.id, scene_number=1, order_index=0, title="Reused"
        ))
        check("Different story reuses scene_number/order_index", s_reuse.id is not None)


def test_crud_story_pagination():
    print("\n--- CRUD: Story pagination ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        for i in range(5):
            make_story(db, project, title=f"Story {i}")

        page1 = crud.get_stories(db, skip=0, limit=2)
        check("Page 1 size", len(page1) == 2)
        check("Page 1 first title", page1[0].title == "Story 0")

        page2 = crud.get_stories(db, skip=2, limit=2)
        check("Page 2 size", len(page2) == 2)
        check("Page 2 titles", [s.title for s in page2] == ["Story 2", "Story 3"])

        page3 = crud.get_stories(db, skip=4, limit=2)
        check("Page 3 size", len(page3) == 1)

        total = crud.count_stories(db)
        check("Total count", total == 5)


def test_crud_story_filter_by_project():
    print("\n--- CRUD: Story filter by project_id ---")
    eng = make_engine()
    with Session(eng) as db:
        p1 = make_project(db, title="P1")
        p2 = make_project(db, title="P2")
        make_story(db, p1, title="S1")
        make_story(db, p1, title="S2")
        make_story(db, p2, title="S3")

        s_p1 = crud.get_stories(db, project_id=p1.id)
        check("Project P1 has 2 stories", len(s_p1) == 2)

        s_p2 = crud.get_stories(db, project_id=p2.id)
        check("Project P2 has 1 story", len(s_p2) == 1)

        c_p1 = crud.count_stories(db, project_id=p1.id)
        check("Count P1", c_p1 == 2)


def test_crud_scene_pagination_and_ordering():
    print("\n--- CRUD: Scene pagination and ordering by order_index ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=3, order_index=2, title="Third"
        ))
        crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="First"
        ))
        crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=2, order_index=1, title="Second"
        ))

        scenes = crud.get_scenes(db, story_id=story.id)
        check("Scenes ordered by order_index",
              [s.title for s in scenes] == ["First", "Second", "Third"])
        check("scene_number matches 1-based",
              [s.scene_number for s in scenes] == [1, 2, 3])

        page = crud.get_scenes(db, story_id=story.id, skip=1, limit=1)
        check("Pagination returns correct scene", page[0].title == "Second")


# ---------------------------------------------------------------------------
# Reorder tests
# ---------------------------------------------------------------------------

def test_reorder_scenes_basic():
    print("\n--- Reorder: Basic reorder ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))
        s2 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=2, order_index=1, title="B"
        ))
        s3 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=3, order_index=2, title="C"
        ))

        result = crud.reorder_scenes(db, story_id=story.id, scene_ids=[s3.id, s2.id, s1.id])
        check("Reorder returns 3 scenes", len(result) == 3)
        check("Reorder returns reversed order",
              [s.id for s in result] == [s3.id, s2.id, s1.id])
        check("order_index 0-based",
              [s.order_index for s in result] == [0, 1, 2])
        check("scene_number 1-based",
              [s.scene_number for s in result] == [1, 2, 3])

        persisted = crud.get_scenes(db, story_id=story.id)
        check("Persisted order_index", [s.order_index for s in persisted] == [0, 1, 2])
        check("Persisted scene_number", [s.scene_number for s in persisted] == [1, 2, 3])


def test_reorder_scenes_non_sequential_existing():
    print("\n--- Reorder: Non-sequential existing order_index values ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))
        s2 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=2, order_index=5, title="B"
        ))
        s3 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=3, order_index=10, title="C"
        ))

        result = crud.reorder_scenes(db, story_id=story.id, scene_ids=[s3.id, s2.id, s1.id])
        check("Reordered IDs", [s.id for s in result] == [s3.id, s2.id, s1.id])
        check("order_index 0-based", [s.order_index for s in result] == [0, 1, 2])
        check("scene_number 1-based", [s.scene_number for s in result] == [1, 2, 3])

        all_scenes = crud.get_scenes(db, story_id=story.id)
        orders = [s.order_index for s in all_scenes]
        check("No duplicate order_index", len(orders) == len(set(orders)))


def test_reorder_scenes_negative_existing():
    print("\n--- Reorder: Negative existing order_index values ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        from models import Scene as _Scene
        s1 = db.add(_Scene(story_id=story.id, scene_number=1, order_index=-3, title="A")) or None
        db.flush()
        s1 = db.query(_Scene).filter_by(story_id=story.id, scene_number=1).first()
        s2 = db.add(_Scene(story_id=story.id, scene_number=2, order_index=-1, title="B")) or None
        db.flush()
        s2 = db.query(_Scene).filter_by(story_id=story.id, scene_number=2).first()
        s3 = db.add(_Scene(story_id=story.id, scene_number=3, order_index=0, title="C")) or None
        db.flush()
        s3 = db.query(_Scene).filter_by(story_id=story.id, scene_number=3).first()
        db.commit()

        result = crud.reorder_scenes(db, story_id=story.id, scene_ids=[s2.id, s3.id, s1.id])
        check("Reordered IDs with negatives", [s.id for s in result] == [s2.id, s3.id, s1.id])
        check("order_index 0-based", [s.order_index for s in result] == [0, 1, 2])
        check("scene_number 1-based", [s.scene_number for s in result] == [1, 2, 3])


def test_reorder_scenes_duplicate_ids_rejected():
    print("\n--- Reorder: Duplicate scene IDs rejected ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)
        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))

        try:
            crud.reorder_scenes(db, story_id=story.id, scene_ids=[s1.id, s1.id])
            check("Duplicate IDs rejected", False, "Expected ValueError")
        except ValueError:
            check("Duplicate IDs rejected", True)
        db.rollback()


def test_reorder_scenes_unknown_id_rejected():
    print("\n--- Reorder: Unknown scene ID rejected ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)
        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))

        try:
            crud.reorder_scenes(db, story_id=story.id, scene_ids=[s1.id, 999999])
            check("Unknown ID rejected", False, "Expected ValueError")
        except ValueError:
            check("Unknown ID rejected", True)
        db.rollback()


def test_reorder_scenes_missing_id_rejected():
    print("\n--- Reorder: Missing scene ID rejected ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)
        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))
        s2 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=2, order_index=1, title="B"
        ))

        try:
            crud.reorder_scenes(db, story_id=story.id, scene_ids=[s1.id])
            check("Missing ID rejected", False, "Expected ValueError")
        except ValueError:
            check("Missing ID rejected", True)
        db.rollback()


def test_reorder_scenes_empty_list_with_scenes_rejected():
    print("\n--- Reorder: Empty list when scenes exist rejected ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)
        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))

        try:
            crud.reorder_scenes(db, story_id=story.id, scene_ids=[])
            check("Empty list with scenes rejected", False, "Expected ValueError")
        except ValueError:
            check("Empty list with scenes rejected", True)
        db.rollback()


def test_reorder_scenes_empty_list_no_scenes_permitted():
    print("\n--- Reorder: Empty list with no scenes permitted ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        result = crud.reorder_scenes(db, story_id=story.id, scene_ids=[])
        check("Empty list returns empty list", result == [])


def test_reorder_scenes_wrong_story_rejected():
    print("\n--- Reorder: Scene IDs belonging to another story rejected ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        s1 = make_story(db, project, title="Story 1")
        s2 = make_story(db, project, title="Story 2")
        scene_a = crud.create_scene(db, SceneCreate(
            story_id=s1.id, scene_number=1, order_index=0, title="A"
        ))
        scene_b = crud.create_scene(db, SceneCreate(
            story_id=s2.id, scene_number=1, order_index=0, title="B"
        ))

        try:
            crud.reorder_scenes(db, story_id=s1.id, scene_ids=[scene_a.id, scene_b.id])
            check("Cross-story ID rejected", False, "Expected ValueError")
        except ValueError:
            check("Cross-story ID rejected", True)
        db.rollback()


def test_reorder_transaction_rollback_on_failure():
    print("\n--- Reorder: Transaction rollback preserves state ---")
    eng = make_engine()
    with Session(eng) as db:
        project = make_project(db)
        story = make_story(db, project)

        s1 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=1, order_index=0, title="A"
        ))
        s2 = crud.create_scene(db, SceneCreate(
            story_id=story.id, scene_number=2, order_index=1, title="B"
        ))

        original_orders = [s.order_index for s in crud.get_scenes(db, story_id=story.id)]

        try:
            crud.reorder_scenes(db, story_id=story.id, scene_ids=[s1.id])
            check("Invalid reorder raised", False, "Expected ValueError")
        except ValueError:
            check("Invalid reorder raised", True)
        db.rollback()

        after = crud.get_scenes(db, story_id=story.id)
        check("Orders unchanged after rollback",
              [s.order_index for s in after] == original_orders)
        check("Scene count unchanged", len(after) == 2)


# ---------------------------------------------------------------------------
# API endpoint tests (via TestClient)
# ---------------------------------------------------------------------------

def make_client(eng):
    """Create a TestClient with database.engine overridden to use the test engine."""
    database.engine = eng
    Base.metadata.create_all(bind=eng)
    client = TestClient(main.app)
    # Override the get_db dependency to use our test engine
    def override_get_db():
        db = SessionLocal(bind=eng)
        try:
            yield db
        finally:
            db.close()
    main.app.dependency_overrides[database.get_db] = override_get_db
    return client


# Need to import SessionLocal and get_db from database for the override
from database import SessionLocal, get_db


def test_api_story_crud():
    print("\n--- API: Story CRUD via TestClient ---")
    eng = make_engine()
    client = make_client(eng)

    proj_resp = client.post("/api/projects/", json={"title": "Proj Alpha"})
    check("Project created", proj_resp.status_code == 201, proj_resp.text)
    project_id = proj_resp.json()["id"]

    # Create story
    resp = client.post("/api/stories/", json={
        "project_id": project_id,
        "title": "API Story",
        "hook": "A hook here",
        "theme": "adventure",
        "language": "en",
        "status": "draft",
        "estimated_duration_seconds": 90,
    })
    check("Story created via API", resp.status_code == 201, resp.text)
    story_id = resp.json()["id"]
    check("Story title via API", resp.json()["title"] == "API Story")

    # Read story
    resp = client.get(f"/api/stories/{story_id}")
    check("Story read via API", resp.status_code == 200 and resp.json()["id"] == story_id)

    # List stories
    resp = client.get(f"/api/stories?project_id={project_id}")
    check("Stories list via API", resp.status_code == 200 and len(resp.json()["stories"]) == 1)

    # Update story
    resp = client.put(f"/api/stories/{story_id}", json={"title": "Updated API Story"})
    check("Story updated via API", resp.status_code == 200 and resp.json()["title"] == "Updated API Story")

    # Delete story
    resp = client.delete(f"/api/stories/{story_id}")
    check("Story deleted via API", resp.status_code == 204)

    # Confirm deleted
    resp = client.get(f"/api/stories/{story_id}")
    check("Story gone after delete", resp.status_code == 404)


def test_api_story_invalid_project():
    print("\n--- API: Story with invalid project rejected ---")
    eng = make_engine()
    client = make_client(eng)

    resp = client.post("/api/stories/", json={
        "project_id": 999999,
        "title": "Orphan",
    })
    check("Invalid project rejected via API", resp.status_code in (400, 409, 422), resp.text)


def test_api_scene_crud():
    print("\n--- API: Scene CRUD via TestClient ---")
    eng = make_engine()
    client = make_client(eng)

    proj_resp = client.post("/api/projects/", json={"title": "Proj Scene"})
    project_id = proj_resp.json()["id"]

    story_resp = client.post("/api/stories/", json={
        "project_id": project_id,
        "title": "Story for Scenes",
    })
    story_id = story_resp.json()["id"]

    resp = client.post("/api/scenes/", json={
        "story_id": story_id,
        "scene_number": 1,
        "order_index": 0,
        "title": "Scene One",
        "dialogue_en": ["Hello."],
        "duration_seconds": 15,
    })
    check("Scene created via API", resp.status_code == 201, resp.text)
    scene_id = resp.json()["id"]

    resp = client.get(f"/api/scenes/{scene_id}")
    check("Scene read via API", resp.status_code == 200 and resp.json()["id"] == scene_id)

    resp = client.put(f"/api/scenes/{scene_id}", json={"title": "Scene One Updated"})
    check("Scene updated via API", resp.status_code == 200 and resp.json()["title"] == "Scene One Updated")

    resp = client.delete(f"/api/scenes/{scene_id}")
    check("Scene deleted via API", resp.status_code == 204)

    resp = client.get(f"/api/scenes/{scene_id}")
    check("Scene gone after delete", resp.status_code == 404)


def test_api_reorder_scenes():
    print("\n--- API: Reorder scenes via TestClient ---")
    eng = make_engine()
    client = make_client(eng)

    proj_resp = client.post("/api/projects/", json={"title": "Proj Reorder"})
    project_id = proj_resp.json()["id"]

    story_resp = client.post("/api/stories/", json={
        "project_id": project_id,
        "title": "Story Reorder",
    })
    story_id = story_resp.json()["id"]

    ids = []
    for i in range(3):
        r = client.post("/api/scenes/", json={
            "story_id": story_id,
            "scene_number": i + 1,
            "order_index": i,
            "title": f"Scene {i+1}",
        })
        ids.append(r.json()["id"])

    resp = client.post("/api/scenes/reorder", json={"story_id": story_id, "scene_ids": [ids[2], ids[0], ids[1]]})
    check("Reorder via API", resp.status_code == 200, resp.text)
    check("Reorder returns new order",
          [s["id"] for s in resp.json()] == [ids[2], ids[0], ids[1]])
    check("Reorder order_index 0-based",
          [s["order_index"] for s in resp.json()] == [0, 1, 2])

    # Confirm persistence
    resp = client.get(f"/api/scenes?story_id={story_id}")
    orders = [s["order_index"] for s in resp.json()["scenes"]]
    check("Reorder persisted", orders == [0, 1, 2])
    check("Reorder scene_number 1-based",
          [s["scene_number"] for s in resp.json()["scenes"]] == [1, 2, 3])


# ---------------------------------------------------------------------------
# Test runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import traceback

    print("=" * 60)
    print("Milestone 04B: Story & Scene CRUD API - Verification Tests")
    print("=" * 60)

    tests = [
        test_crud_story_create_read_update_delete,
        test_crud_story_create_invalid_project_raises,
        test_crud_scene_create_read_update_delete,
        test_crud_scene_create_invalid_story_raises,
        test_crud_scene_unique_constraints,
        test_crud_story_pagination,
        test_crud_story_filter_by_project,
        test_crud_scene_pagination_and_ordering,
        test_reorder_scenes_basic,
        test_reorder_scenes_non_sequential_existing,
        test_reorder_scenes_negative_existing,
        test_reorder_scenes_duplicate_ids_rejected,
        test_reorder_scenes_unknown_id_rejected,
        test_reorder_scenes_missing_id_rejected,
        test_reorder_scenes_empty_list_with_scenes_rejected,
        test_reorder_scenes_empty_list_no_scenes_permitted,
        test_reorder_scenes_wrong_story_rejected,
        test_reorder_transaction_rollback_on_failure,
        test_api_story_crud,
        test_api_story_invalid_project,
        test_api_scene_crud,
        test_api_reorder_scenes,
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
