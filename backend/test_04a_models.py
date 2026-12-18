"""Standalone verification tests for Milestone 04A: Database Models and Schemas.

Run with:  python test_04a_models.py   (from the backend directory, using the project venv)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from database import Base
from models import Project, Story, Scene, TextList
from schemas import (
    ProjectCreate, ProjectUpdate, ProjectResponse,
    StoryCreate, StoryUpdate, StoryResponse,
    SceneCreate, SceneUpdate, SceneResponse,
)


def make_engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    # SQLite does not enforce foreign keys by default; enable per-connection.
    # Register BEFORE create_all so the listener fires on the first connection.
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return engine


passed = []
failed = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append((name, detail))
        print(f"  FAIL: {name}  {detail}")


def test_01_model_instantiation():
    print("\n--- Test 01: Model instantiation ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="My Reel", description="A test project", status="planning", duration=0)
        db.add(project)
        db.commit()
        db.refresh(project)
        check("Project instantiates", project.id is not None)
        check("Project defaults", project.status == "planning" and project.duration == 0)

        story = Story(
            project_id=project.id,
            title="The Lost Robux",
            hook="A new player learns friendship > currency.",
            theme="friendship",
            language="en",
            status="draft",
            estimated_duration_seconds=60,
        )
        db.add(story)
        db.commit()
        db.refresh(story)
        check("Story instantiates", story.id is not None)
        check("Story FK to project", story.project_id == project.id)
        check("Story defaults", story.status == "draft" and story.estimated_duration_seconds == 60)

        scene = Scene(
            story_id=story.id,
            scene_number=1,
            order_index=0,
            title="The First Day",
            description="Alex joins the server.",
            dialogue_en=["Wow, this place is huge!", "Where do I start?"],
            dialogue_filipino=["Wow, ang laki ng lugar na to!", "Saan ako magstart?"],
            duration_seconds=10,
            visual_prompt="Roblox spawn plaza, bright colors",
            audio_cues=None,
            status="pending",
        )
        db.add(scene)
        db.commit()
        db.refresh(scene)
        check("Scene instantiates", scene.id is not None)
        check("Scene FK to story", scene.story_id == story.id)
        check("Scene defaults", scene.status == "pending")


def test_02_relationship_loading():
    print("\n--- Test 02: Story and Scene relationship loading ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="Proj")
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="Story A")
        db.add(story)
        db.commit()
        db.refresh(story)

        s1 = Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
        s2 = Scene(story_id=story.id, scene_number=2, order_index=1, title="Scene 2")
        db.add_all([s1, s2])
        db.commit()

        db.expire_all()
        proj = db.query(Project).filter(Project.id == project.id).first()
        check("Project.stories relationship loads", len(proj.stories) == 1)
        check("Project.stories[0] is Story", isinstance(proj.stories[0], Story))

        story_loaded = db.query(Story).filter(Story.id == story.id).first()
        check("Story.scenes relationship loads", len(story_loaded.scenes) == 2)
        check("Scenes ordered by order_index", story_loaded.scenes[0].order_index == 0 and story_loaded.scenes[1].order_index == 1)
        check("Scene.story back-populates", story_loaded.scenes[0].story.id == story.id)


def test_03_story_deletion_cascades_to_scenes():
    print("\n--- Test 03: Story deletion cascades to Scenes ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="Proj")
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="Story A")
        db.add(story)
        db.commit()
        db.refresh(story)

        s1 = Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
        s2 = Scene(story_id=story.id, scene_number=2, order_index=1, title="Scene 2")
        db.add_all([s1, s2])
        db.commit()

        db.delete(story)
        db.commit()

        remaining_scenes = db.query(Scene).filter(Scene.story_id == story.id).all()
        check("Scenes deleted when story deleted", len(remaining_scenes) == 0)


def test_04_project_deletion_cascades_to_stories_and_scenes():
    print("\n--- Test 04: Project deletion cascades to Stories and Scenes ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="Proj")
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="Story A")
        db.add(story)
        db.commit()
        db.refresh(story)

        scene = Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
        db.add(scene)
        db.commit()

        db.delete(project)
        db.commit()

        remaining_stories = db.query(Story).filter(Story.project_id == project.id).all()
        remaining_scenes = db.query(Scene).filter(Scene.story_id == story.id).all()
        check("Stories deleted when project deleted", len(remaining_stories) == 0)
        check("Scenes deleted when project deleted", len(remaining_scenes) == 0)


def test_05_sqlite_foreign_key_enforcement():
    print("\n--- Test 05: SQLite foreign-key enforcement ---")
    engine = make_engine()
    with Session(engine) as db:
        try:
            bad_story = Story(project_id=999999, title="Orphan Story")
            db.add(bad_story)
            db.commit()
            check("Story with invalid project_id rejected", False, "Expected IntegrityError")
        except Exception as e:
            check("Story with invalid project_id rejected", True, str(e)[:80])
        db.rollback()

        try:
            bad_scene = Scene(story_id=999999, scene_number=1, order_index=0, title="Orphan Scene")
            db.add(bad_scene)
            db.commit()
            check("Scene with invalid story_id rejected", False, "Expected IntegrityError")
        except Exception as e:
            check("Scene with invalid story_id rejected", True, str(e)[:80])
        db.rollback()


def test_06_unique_constraint_violations():
    print("\n--- Test 06: Unique constraint violations ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="Proj")
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="Story A")
        db.add(story)
        db.commit()
        db.refresh(story)

        s1 = Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
        db.add(s1)
        db.commit()

        try:
            dup_num = Scene(story_id=story.id, scene_number=1, order_index=5, title="Dup Number")
            db.add(dup_num)
            db.commit()
            check("Duplicate scene_number rejected", False, "Expected IntegrityError")
        except Exception as e:
            check("Duplicate scene_number rejected", True, str(e)[:80])
        db.rollback()

        try:
            dup_idx = Scene(story_id=story.id, scene_number=3, order_index=0, title="Dup Index")
            db.add(dup_idx)
            db.commit()
            check("Duplicate order_index rejected", False, "Expected IntegrityError")
        except Exception as e:
            check("Duplicate order_index rejected", True, str(e)[:80])
        db.rollback()

        story2 = Story(project_id=project.id, title="Story B")
        db.add(story2)
        db.commit()
        db.refresh(story2)
        s_reuse = Scene(story_id=story2.id, scene_number=1, order_index=0, title="Reused Number")
        db.add(s_reuse)
        db.commit()
        check("Different story can reuse scene_number", True)
        check("Different story can reuse order_index", True)


def test_07_dialogue_serialization():
    print("\n--- Test 07: Dialogue serialization and deserialization ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="Proj")
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="Story A")
        db.add(story)
        db.commit()
        db.refresh(story)

        scene = Scene(
            story_id=story.id,
            scene_number=1,
            order_index=0,
            title="Scene 1",
            dialogue_en=["Line one", "Line two"],
            dialogue_filipino=["Linya isa", "Linya dalawa"],
        )
        db.add(scene)
        db.commit()
        db.refresh(scene)

        check("dialogue_en round-trip list", scene.dialogue_en == ["Line one", "Line two"])
        check("dialogue_filipino round-trip list", scene.dialogue_filipino == ["Linya isa", "Linya dalawa"])

        scene2 = Scene(
            story_id=story.id,
            scene_number=2,
            order_index=1,
            title="Scene 2",
            dialogue_en=None,
            dialogue_filipino=None,
        )
        db.add(scene2)
        db.commit()
        db.refresh(scene2)
        check("None dialogue_en -> []", scene2.dialogue_en == [])
        check("None dialogue_filipino -> []", scene2.dialogue_filipino == [])

        scene3 = Scene(
            story_id=story.id,
            scene_number=3,
            order_index=2,
            title="Scene 3",
            dialogue_en=[],
            dialogue_filipino=[],
        )
        db.add(scene3)
        db.commit()
        db.refresh(scene3)
        check("Empty list dialogue_en -> []", scene3.dialogue_en == [])
        check("Empty list dialogue_filipino -> []", scene3.dialogue_filipino == [])

        scene4 = Scene(
            story_id=story.id,
            scene_number=4,
            order_index=3,
            title="Scene 4",
            dialogue_en=["Solo line"],
        )
        db.add(scene4)
        db.commit()
        db.refresh(scene4)
        check("Single line dialogue_en -> ['Solo line']", scene4.dialogue_en == ["Solo line"])


def test_08_existing_project_regression():
    print("\n--- Test 08: Existing Project Management regression checks ---")
    engine = make_engine()
    with Session(engine) as db:
        proj_in = ProjectCreate(title="Regression Proj", description="desc", status="draft", duration=120)
        db_proj = Project(
            title=proj_in.title,
            description=proj_in.description,
            status=proj_in.status,
            duration=proj_in.duration,
        )
        db.add(db_proj)
        db.commit()
        db.refresh(db_proj)
        check("Project create persists", db_proj.id is not None)

        fetched = db.query(Project).filter(Project.id == db_proj.id).first()
        check("Project read returns same title", fetched.title == "Regression Proj")
        check("Project read returns same duration", fetched.duration == 120)

        fetched.status = "in_progress"
        db.commit()
        db.refresh(fetched)
        check("Project update persists status", fetched.status == "in_progress")

        all_projs = db.query(Project).all()
        check("Project list includes created", len(all_projs) >= 1)

        resp = ProjectResponse.model_validate(fetched, from_attributes=True)
        check("ProjectResponse schema validates", resp.title == "Regression Proj")

        db.delete(fetched)
        db.commit()
        check("Project delete removes row", db.query(Project).filter(Project.id == db_proj.id).first() is None)


def test_schema_round_trips():
    print("\n--- Bonus: Pydantic schema round-trips ---")
    engine = make_engine()
    with Session(engine) as db:
        project = Project(title="S", status="draft", duration=0)
        db.add(project)
        db.commit()
        db.refresh(project)

        story = Story(project_id=project.id, title="S", language="en", status="draft")
        db.add(story)
        db.commit()
        db.refresh(story)

        scene = Scene(
            story_id=story.id,
            scene_number=1,
            order_index=0,
            title="Sc",
            dialogue_en=["Hi"],
            dialogue_filipino=["Kumusta"],
            duration_seconds=5,
        )
        db.add(scene)
        db.commit()
        db.refresh(scene)

        sc_in = SceneCreate(
            story_id=story.id,
            scene_number=1,
            order_index=0,
            title="Sc",
            dialogue_en=["Hi"],
            dialogue_filipino=["Kumusta"],
        )
        check("SceneCreate validates", sc_in.story_id == story.id)

        su_in = SceneUpdate(title="Renamed")
        check("SceneUpdate partial validates", su_in.title == "Renamed")

        st_in = StoryCreate(project_id=project.id, title="New Story")
        check("StoryCreate validates", st_in.project_id == project.id)

        db.expire_all()
        story_loaded = db.query(Story).filter(Story.id == story.id).first()
        sr = StoryResponse.model_validate(story_loaded, from_attributes=True)
        check("StoryResponse includes scenes", len(sr.scenes) == 1)
        check("StoryResponse scene dialogue_en", sr.scenes[0].dialogue_en == ["Hi"])


if __name__ == "__main__":
    test_01_model_instantiation()
    test_02_relationship_loading()
    test_03_story_deletion_cascades_to_scenes()
    test_04_project_deletion_cascades_to_stories_and_scenes()
    test_05_sqlite_foreign_key_enforcement()
    test_06_unique_constraint_violations()
    test_07_dialogue_serialization()
    test_08_existing_project_regression()
    test_schema_round_trips()

    print("\n" + "=" * 60)
    print(f"RESULTS: {len(passed)} passed, {len(failed)} failed")
    if failed:
        print("Failures:")
        for name, detail in failed:
            print(f"  - {name}: {detail}")
        sys.exit(1)
    else:
        print("All tests passed.")
        sys.exit(0)
