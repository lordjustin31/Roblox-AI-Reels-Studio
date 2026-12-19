"""Standalone verification tests for Milestone 05A: Character & Visual Asset DB Architecture.

Run with:  python test_05a_models.py   (from the backend directory, using the project venv)

Covers:
- Model instantiation, defaults, timestamps, relationships.
- Reference image version uniqueness and primary-reference enforcement (zero or one).
- Story associations, including cross-project rejection via composite foreign keys.
- Cascade behavior at both ORM and raw-SQL levels.
- Primary-reference switching.
- Compatibility: initializing a populated old-schema database copy preserves
  existing Project/Story/Scene data and is idempotent on re-run.
"""

import os
import shutil
import sys
import tempfile
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base, init_db
from models import (
    Project,
    Story,
    Scene,
    Character,
    Environment,
    CharacterReference,
    EnvironmentReference,
    StoryCharacter,
    StoryEnvironment,
)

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
    """In-memory SQLite with foreign keys enabled and all tables created."""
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def make_character(db, project, name="Hero", **kwargs):
    c = Character(project_id=project.id, name=name, **kwargs)
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def make_environment(db, project, name="Forest", **kwargs):
    e = Environment(project_id=project.id, name=name, **kwargs)
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


def make_character_ref(db, character, version=1, file_path="chars/hero/v1.png", is_primary=False):
    r = CharacterReference(
        character_id=character.id,
        version=version,
        file_path=file_path,
        is_primary=is_primary,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def make_environment_ref(db, environment, version=1, file_path="envs/forest/v1.png", is_primary=False):
    r = EnvironmentReference(
        environment_id=environment.id,
        version=version,
        file_path=file_path,
        is_primary=is_primary,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_01_model_instantiation():
    print("\n--- Test 01: Model instantiation & defaults ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project, name="Knight", visual_description="silver armor")
        env = make_environment(db, project, name="Castle", visual_description="stone walls")

        check("Character instantiates", char.id is not None)
        check("Character default status active", char.status == "active")
        check("Character has created_at", char.created_at is not None)
        check("Character has updated_at", char.updated_at is not None)
        check("Environment instantiates", env.id is not None)
        check("Environment default status active", env.status == "active")
        check("Environment has created_at", env.created_at is not None)

        ref = make_character_ref(db, char, version=1, is_primary=True)
        check("CharacterReference instantiates", ref.id is not None)
        check("CharacterReference is_primary true", ref.is_primary is True)
        check("CharacterReference has created_at", ref.created_at is not None)

        env_ref = make_environment_ref(db, env, version=1, is_primary=False)
        check("EnvironmentReference instantiates", env_ref.id is not None)
        check("EnvironmentReference is_primary false", env_ref.is_primary is False)


def test_02_relationships():
    print("\n--- Test 02: Relationships ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        env = make_environment(db, project)
        story = make_story(db, project)
        make_character_ref(db, char, version=1)
        make_character_ref(db, char, version=2)

        db.refresh(project)
        check("Project.characters relationship", len(project.characters) == 1)
        check("Project.environments relationship", len(project.environments) == 1)

        db.refresh(char)
        versions = [r.version for r in char.references]
        check("Character.references ordered", versions == [1, 2])

        assoc = StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id)
        db.add(assoc)
        db.commit()
        db.refresh(story)
        check("Story.character_associations", len(story.character_associations) == 1)
        db.refresh(char)
        check("Character.story_associations", len(char.story_associations) == 1)


def test_03_reference_version_uniqueness():
    print("\n--- Test 03: Reference version uniqueness ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        make_character_ref(db, char, version=1)
        try:
            make_character_ref(db, char, version=1)
            check("Duplicate character ref version rejected", False, "no error raised")
        except IntegrityError:
            check("Duplicate character ref version rejected", True)
            db.rollback()

        try:
            r = CharacterReference(character_id=char.id, version=0, file_path="x.png")
            db.add(r)
            db.commit()
            check("Version >= 1 enforced", False, "no error raised")
        except IntegrityError:
            check("Version >= 1 enforced", True)
            db.rollback()


def test_04_primary_reference_enforcement():
    print("\n--- Test 04: Primary reference (zero or one) ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)

        make_character_ref(db, char, version=1, is_primary=False)
        make_character_ref(db, char, version=2, is_primary=False)
        check("Zero primary references allowed", True)

        make_character_ref(db, char, version=3, is_primary=True)
        check("One primary reference allowed", True)

        try:
            make_character_ref(db, char, version=4, is_primary=True)
            check("Second primary reference rejected", False, "no error raised")
        except IntegrityError:
            check("Second primary reference rejected", True)
            db.rollback()

        env = make_environment(db, project)
        make_environment_ref(db, env, version=1, is_primary=True)
        try:
            make_environment_ref(db, env, version=2, is_primary=True)
            check("Second env primary reference rejected", False, "no error raised")
        except IntegrityError:
            check("Second env primary reference rejected", True)
            db.rollback()


def test_05_primary_reference_switching():
    print("\n--- Test 05: Primary reference switching ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        r1 = make_character_ref(db, char, version=1, is_primary=True)
        r2 = make_character_ref(db, char, version=2, is_primary=False)

        r1.is_primary = False
        db.commit()
        db.flush()
        r2.is_primary = True
        db.commit()

        db.refresh(r1)
        db.refresh(r2)
        check("Old primary cleared", r1.is_primary is False)
        check("New primary set", r2.is_primary is True)

        r1.is_primary = True
        try:
            db.commit()
            check("Switch leaves no two primaries", False, "no error raised")
        except IntegrityError:
            check("Switch leaves no two primaries", True)
            db.rollback()


def test_06_same_project_association():
    print("\n--- Test 06: Same-project association allowed ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        env = make_environment(db, project)
        story = make_story(db, project)

        assoc_c = StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id)
        assoc_e = StoryEnvironment(story_id=story.id, environment_id=env.id, project_id=project.id)
        db.add_all([assoc_c, assoc_e])
        db.commit()
        check("Same-project character assoc allowed", assoc_c.story_id == story.id)
        check("Same-project environment assoc allowed", assoc_e.story_id == story.id)


def test_07_cross_project_association_rejected():
    print("\n--- Test 07: Cross-project association rejected ---")
    engine = make_engine()
    with Session(engine) as db:
        p1 = make_project(db, title="P1")
        p2 = make_project(db, title="P2")
        char_p1 = make_character(db, p1, name="A")
        story_p2 = make_story(db, p2, title="S2")

        try:
            assoc = StoryCharacter(
                story_id=story_p2.id,
                character_id=char_p1.id,
                project_id=p2.id,
            )
            db.add(assoc)
            db.commit()
            check("Cross-project assoc rejected (char)", False, "no error raised")
        except IntegrityError:
            check("Cross-project assoc rejected (char)", True)
            db.rollback()

        try:
            assoc = StoryCharacter(
                story_id=story_p2.id,
                character_id=char_p1.id,
                project_id=p1.id,
            )
            db.add(assoc)
            db.commit()
            check("Cross-project assoc rejected (story)", False, "no error raised")
        except IntegrityError:
            check("Cross-project assoc rejected (story)", True)
            db.rollback()

        char_p2 = make_character(db, p2, name="B")
        assoc1 = StoryCharacter(story_id=story_p2.id, character_id=char_p2.id, project_id=p2.id)
        db.add(assoc1)
        db.commit()
        try:
            assoc2 = StoryCharacter(
                story_id=story_p2.id,
                character_id=char_p2.id,
                project_id=p2.id,
            )
            db.add(assoc2)
            db.commit()
            check("Duplicate association rejected", False, "no error raised")
        except IntegrityError:
            check("Duplicate association rejected", True)
            db.rollback()


def test_08_cascade_delete_asset():
    print("\n--- Test 08: Cascade delete (asset -> references, associations) ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        env = make_environment(db, project)
        story = make_story(db, project)
        make_character_ref(db, char, version=1)
        make_character_ref(db, char, version=2, is_primary=True)
        assoc = StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id)
        db.add(assoc)
        db.commit()

        char_id = char.id
        db.delete(char)
        db.commit()

        refs = db.query(CharacterReference).filter_by(character_id=char_id).all()
        assocs = db.query(StoryCharacter).filter_by(character_id=char_id).all()
        check("Character delete cascades references", refs == [])
        check("Character delete cascades associations", assocs == [])
        check("Story survives asset delete", db.query(Story).filter_by(id=story.id).first() is not None)


def test_09_cascade_delete_story():
    print("\n--- Test 09: Cascade delete (story -> associations, not assets) ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        story = make_story(db, project)
        assoc = StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id)
        db.add(assoc)
        db.commit()

        story_id = story.id
        db.delete(story)
        db.commit()

        assocs = db.query(StoryCharacter).filter_by(story_id=story_id).all()
        check("Story delete cascades associations", assocs == [])
        check("Asset survives story delete", db.query(Character).filter_by(id=char.id).first() is not None)


def test_10_cascade_delete_project():
    print("\n--- Test 10: Cascade delete (project -> stories, assets, refs, assocs) ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        env = make_environment(db, project)
        story = make_story(db, project)
        make_character_ref(db, char, version=1, is_primary=True)
        make_environment_ref(db, env, version=1, is_primary=True)
        db.add(StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id))
        db.add(StoryEnvironment(story_id=story.id, environment_id=env.id, project_id=project.id))
        db.commit()

        pid = project.id
        char_id, env_id, story_id = char.id, env.id, story.id
        db.delete(project)
        db.commit()

        check("Project delete cascades characters", db.query(Character).filter_by(id=char_id).first() is None)
        check("Project delete cascades environments", db.query(Environment).filter_by(id=env_id).first() is None)
        check("Project delete cascades stories", db.query(Story).filter_by(id=story_id).first() is None)
        check("Project delete cascades char refs", db.query(CharacterReference).filter_by(character_id=char_id).all() == [])
        check("Project delete cascades env refs", db.query(EnvironmentReference).filter_by(environment_id=env_id).all() == [])
        check("Project delete cascades char assocs", db.query(StoryCharacter).filter_by(story_id=story_id).all() == [])
        check("Project delete cascades env assocs", db.query(StoryEnvironment).filter_by(story_id=story_id).all() == [])


def test_11_raw_sql_cascade():
    print("\n--- Test 11: Database-level cascade (raw SQL DELETE) ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        story = make_story(db, project)
        make_character_ref(db, char, version=1, is_primary=True)
        db.add(StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id))
        db.commit()
        char_id = char.id

        db.execute(text("DELETE FROM characters WHERE id = :cid"), {"cid": char_id})
        db.commit()

        check("Raw SQL delete cascades char refs", db.query(CharacterReference).filter_by(character_id=char_id).all() == [])
        check("Raw SQL delete cascades char assocs", db.query(StoryCharacter).filter_by(character_id=char_id).all() == [])


def test_12_raw_sql_cross_project_rejected():
    print("\n--- Test 12: Database-level cross-project rejection (raw SQL) ---")
    engine = make_engine()
    with Session(engine) as db:
        p1 = make_project(db, title="P1")
        p2 = make_project(db, title="P2")
        char_p1 = make_character(db, p1, name="A")
        story_p2 = make_story(db, p2, title="S2")
        db.commit()

        try:
            db.execute(
                text(
                    "INSERT INTO story_characters (story_id, character_id, project_id) "
                    "VALUES (:sid, :cid, :pid)"
                ),
                {"sid": story_p2.id, "cid": char_p1.id, "pid": p2.id},
            )
            db.commit()
            check("Raw SQL cross-project rejected", False, "no error raised")
        except IntegrityError:
            check("Raw SQL cross-project rejected", True)
            db.rollback()


def test_13_foreign_key_check_clean():
    print("\n--- Test 13: PRAGMA foreign_key_check is clean ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        story = make_story(db, project)
        make_character_ref(db, char, version=1, is_primary=True)
        db.add(StoryCharacter(story_id=story.id, character_id=char.id, project_id=project.id))
        db.commit()

        result = db.execute(text("PRAGMA foreign_key_check")).fetchall()
        check("foreign_key_check empty", result == [], str(result))


def test_14_reuse_asset_across_stories():
    print("\n--- Test 14: One asset reused across multiple stories in same project ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        s1 = make_story(db, project, title="S1")
        s2 = make_story(db, project, title="S2")
        db.add(StoryCharacter(story_id=s1.id, character_id=char.id, project_id=project.id))
        db.add(StoryCharacter(story_id=s2.id, character_id=char.id, project_id=project.id))
        db.commit()

        db.refresh(char)
        check("Asset reused across stories", len(char.story_associations) == 2)


def test_15_status_check_constraint():
    print("\n--- Test 15: Asset status check constraint ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        c1 = make_character(db, project, name="C1")
        c1.status = "archived"
        db.commit()
        check("archived status allowed", True)

        try:
            c2 = Character(project_id=project.id, name="C2", status="bogus")
            db.add(c2)
            db.commit()
            check("Invalid status rejected", False, "no error raised")
        except IntegrityError:
            check("Invalid status rejected", True)
            db.rollback()


def test_16_compatibility_populated_old_db():
    print("\n--- Test 16: Compatibility — populate old schema, then init_db ---")
    tmpdir = tempfile.mkdtemp(prefix="reels_05a_test_")
    db_path = os.path.join(tmpdir, "compat.db")
    try:
        # 1) Build a GENUINE pre-05A SQLite schema by hand. We must NOT use
        #    ``Base.metadata.tables["stories"].create(...)`` because that
        #    metadata is the *current* model metadata, which already carries the
        #    05A ``uq_stories_id_project_id`` unique constraint. Using it would
        #    silently pre-create the very index this test is meant to verify
        #    ``init_db`` adds. The DDL below reproduces the pre-05A schema
        #    (projects / stories / scenes) WITHOUT that composite unique index
        #    and WITHOUT any of the six new 05A tables.
        old_engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(old_engine, "connect")
        def _fk(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        # Pre-05A DDL: only the three original tables, with their original
        # columns, foreign keys, and unique constraints. Notably ABSENT is the
        # 05A ``uq_stories_id_project_id`` unique constraint on ``stories``.
        with old_engine.begin() as conn:
            conn.execute(text(
                """
                CREATE TABLE projects (
                    id INTEGER NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    description TEXT,
                    status VARCHAR(50) NOT NULL DEFAULT 'planning',
                    duration INTEGER NOT NULL DEFAULT 0,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (id)
                )
                """
            ))
            conn.execute(text(
                """
                CREATE TABLE stories (
                    id INTEGER NOT NULL,
                    project_id INTEGER NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    hook TEXT,
                    theme VARCHAR(100),
                    language VARCHAR(10),
                    status VARCHAR(20),
                    estimated_duration_seconds INTEGER,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (id),
                    FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE CASCADE
                )
                """
            ))
            conn.execute(text(
                """
                CREATE TABLE scenes (
                    id INTEGER NOT NULL,
                    story_id INTEGER NOT NULL,
                    scene_number INTEGER NOT NULL,
                    order_index INTEGER NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    description TEXT,
                    dialogue_en TEXT,
                    dialogue_filipino TEXT,
                    duration_seconds INTEGER,
                    visual_prompt TEXT,
                    audio_cues TEXT,
                    status VARCHAR(20),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (id),
                    FOREIGN KEY (story_id) REFERENCES stories (id) ON DELETE CASCADE,
                    UNIQUE (story_id, scene_number),
                    UNIQUE (story_id, order_index)
                )
                """
            ))
            # Explicit indexes mirroring the original ``index=True`` columns so
            # the upgraded schema is faithful to a real pre-05A database.
            conn.execute(text("CREATE INDEX ix_projects_title ON projects (title)"))
            conn.execute(text("CREATE INDEX ix_projects_status ON projects (status)"))
            conn.execute(text("CREATE INDEX ix_stories_project_id ON stories (project_id)"))
            conn.execute(text("CREATE INDEX ix_scenes_story_id ON scenes (story_id)"))

        # Sanity: the old schema must NOT carry the 05A composite index yet, and
        # must contain only the three original tables. This proves the test is
        # actually exercising the upgrade path rather than relying on current
        # model metadata to pre-create the constraint.
        pre_inspector = inspect(old_engine)
        pre_idx = {i["name"] for i in pre_inspector.get_indexes("stories")}
        pre_uq = {c["name"] for c in pre_inspector.get_unique_constraints("stories")}
        check(
            "stories composite index absent before init_db",
            "uq_stories_id_project_id" not in pre_idx
            and "uq_stories_id_project_id" not in pre_uq,
            f"pre indexes={pre_idx}, pre constraints={pre_uq}",
        )
        check(
            "old schema has only 3 tables",
            set(pre_inspector.get_table_names()) == {"projects", "stories", "scenes"},
            str(pre_inspector.get_table_names()),
        )

        # 2) Insert existing Project / Story / Scene rows into the old schema.
        with Session(old_engine) as db:
            p = Project(title="Old Project", description="pre-05a")
            db.add(p)
            db.commit()
            db.refresh(p)
            s = Story(project_id=p.id, title="Old Story")
            db.add(s)
            db.commit()
            db.refresh(s)
            sc = Scene(
                story_id=s.id,
                scene_number=1,
                order_index=0,
                title="Old Scene",
            )
            db.add(sc)
            db.commit()
            old_project_id, old_story_id, old_scene_id = p.id, s.id, sc.id

        old_engine.dispose()

        # 3) Run init_db against a fresh engine bound to the same file.
        import database as _database

        new_engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(new_engine, "connect")
        def _fk2(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        saved_engine = _database.engine
        _database.engine = new_engine
        try:
            _database.init_db()
        finally:
            _database.engine = saved_engine

        # 4) Verify existing data is unchanged and new tables exist.
        with Session(new_engine) as db:
            p = db.query(Project).filter_by(id=old_project_id).first()
            s = db.query(Story).filter_by(id=old_story_id).first()
            sc = db.query(Scene).filter_by(id=old_scene_id).first()
            check("Old project preserved", p is not None and p.title == "Old Project")
            check("Old story preserved", s is not None and s.title == "Old Story")
            check("Old scene preserved", sc is not None and sc.title == "Old Scene")

        inspector = inspect(new_engine)
        names = set(inspector.get_table_names())
        for t in [
            "characters",
            "environments",
            "character_references",
            "environment_references",
            "story_characters",
            "story_environments",
        ]:
            check(f"New table {t} created", t in names)

        idx_names = {i["name"] for i in inspector.get_indexes("stories")}
        uq_names = {c["name"] for c in inspector.get_unique_constraints("stories")}
        check(
            "stories composite index exists",
            "uq_stories_id_project_id" in idx_names or "uq_stories_id_project_id" in uq_names,
        )

        # 5) Re-run init_db; must be idempotent.
        _database.engine = new_engine
        try:
            _database.init_db()
        finally:
            _database.engine = saved_engine
        with Session(new_engine) as db:
            check(
                "init_db idempotent preserves data",
                db.query(Project).filter_by(id=old_project_id).first() is not None,
            )

        # 6) foreign_key_check clean after upgrade.
        with Session(new_engine) as db:
            result = db.execute(text("PRAGMA foreign_key_check")).fetchall()
            check("foreign_key_check clean after upgrade", result == [], str(result))

        new_engine.dispose()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_17_association_via_relationship_objects():
    print("\n--- Test 17: Association via ORM relationship objects ---")
    engine = make_engine()
    with Session(engine) as db:
        project = make_project(db)
        char = make_character(db, project)
        story = make_story(db, project)

        assoc = StoryCharacter(story=story, character=char, project_id=project.id)
        db.add(assoc)
        db.commit()
        db.refresh(assoc)
        check("ORM relationship assoc created", assoc.project_id == project.id)
        check("ORM relationship assoc story_id", assoc.story_id == story.id)
        check("ORM relationship assoc character_id", assoc.character_id == char.id)


if __name__ == "__main__":
    print("=" * 70)
    print("Milestone 05A: Character & Visual Asset DB Architecture Tests")
    print("=" * 70)
    test_01_model_instantiation()
    test_02_relationships()
    test_03_reference_version_uniqueness()
    test_04_primary_reference_enforcement()
    test_05_primary_reference_switching()
    test_06_same_project_association()
    test_07_cross_project_association_rejected()
    test_08_cascade_delete_asset()
    test_09_cascade_delete_story()
    test_10_cascade_delete_project()
    test_11_raw_sql_cascade()
    test_12_raw_sql_cross_project_rejected()
    test_13_foreign_key_check_clean()
    test_14_reuse_asset_across_stories()
    test_15_status_check_constraint()
    test_16_compatibility_populated_old_db()
    test_17_association_via_relationship_objects()

    print("\n" + "=" * 70)
    print(f"PASSED: {len(passed)}")
    print(f"FAILED: {len(failed)}")
    if failed:
        print("\nFailures:")
        for name, detail in failed:
            print(f"  - {name}: {detail}")
        sys.exit(1)
    print("ALL TESTS PASSED")
    sys.exit(0)
