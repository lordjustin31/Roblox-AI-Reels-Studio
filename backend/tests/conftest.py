"""Pytest configuration enforcing complete test isolation.

CRITICAL: ``main.py`` calls ``database.init_db()`` at module level (line 62),
which writes to the hardcoded ``backend/reels_studio.db``. Any test module that
imports ``main`` (directly or transitively) would mutate the recovered database.

This conftest prevents that by patching ``database.engine`` and
``database.SessionLocal`` to an in-memory SQLite database, and patching
``config.settings.asset_storage_root`` to a temporary directory, BEFORE any
application module is imported. Patches are applied at module scope so they take
effect before pytest collects or imports test modules.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Generator

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

# ---------------------------------------------------------------------------
# 1. Create isolated in-memory engine and session factory BEFORE any app import
# ---------------------------------------------------------------------------

_TEST_ENGINE = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})


@event.listens_for(_TEST_ENGINE, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


_TEST_SESSION_LOCAL = sessionmaker(autocommit=False, autoflush=False, bind=_TEST_ENGINE)

# ---------------------------------------------------------------------------
# 2. Create isolated temporary asset storage root
# ---------------------------------------------------------------------------

_TEST_ASSET_ROOT = Path(tempfile.mkdtemp(prefix="reels_studio_test_"))


def _cleanup_temp_asset_root() -> None:
    shutil.rmtree(_TEST_ASSET_ROOT, ignore_errors=True)


# ---------------------------------------------------------------------------
# 3. Patch database module BEFORE importing main or models
# ---------------------------------------------------------------------------

import database  # noqa: E402  (must patch before app imports)

# Replace the module-level engine and SessionLocal so every subsequent import
# (including main.py's module-level database.init_db() call) uses the in-memory
# database instead of the recovered reels_studio.db.
database.engine = _TEST_ENGINE
database.SessionLocal = _TEST_SESSION_LOCAL

# ---------------------------------------------------------------------------
# 4. Patch config settings BEFORE importing main
# ---------------------------------------------------------------------------

import config  # noqa: E402

config.settings.asset_storage_root = _TEST_ASSET_ROOT.resolve()

# Patch image settings to force mock provider and prevent live API calls.
# This is a module-level patch; individual tests may override via monkeypatch.
import ai.image_config  # noqa: E402
ai.image_config.image_settings.provider = "mock"
ai.image_config.image_settings.openai_api_key = ""

# ---------------------------------------------------------------------------
# 5. Pytest fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session", autouse=True)
def _cleanup_temp_dir() -> Generator[None, None, None]:
    """Remove the temporary asset root after the session ends."""
    yield
    _cleanup_temp_asset_root()


@pytest.fixture
def db_session() -> Generator:
    """Yield a SQLAlchemy session bound to the isolated in-memory database.

    Each test gets a fresh session; tables are created once per session via
    the autouse fixture below. Rolls back after each test to keep state clean.
    """
    connection = _TEST_ENGINE.connect()
    transaction = connection.begin()
    session = _TEST_SESSION_LOCAL(bind=connection)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture(scope="session", autouse=True)
def _create_all_tables() -> None:
    """Create all tables in the isolated in-memory database once per session.

    Importing models registers them with Base.metadata. create_all then adds
    the scene_keyframes table (and all others) additively.
    """
    import models  # noqa: F401  (registers tables)

    database.Base.metadata.create_all(bind=_TEST_ENGINE)


@pytest.fixture
def client(db_session) -> Generator:
    """Yield a FastAPI TestClient bound to the isolated database.

    The TestClient is created after patching so main.py's module-level
    database.init_db() already ran against the in-memory database.
    """
    from fastapi.testclient import TestClient

    import main  # noqa: E402  (import AFTER patching; uses in-memory DB)

    # Override the get_db dependency to use our test session
    def _override_get_db():
        yield db_session

    main.app.dependency_overrides[database.get_db] = _override_get_db

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()


@pytest.fixture
def upload_image_bytes() -> bytes:
    """Return valid PNG image bytes for upload tests."""
    import io

    from PIL import Image

    img = Image.new("RGB", (100, 100), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def invalid_file_bytes() -> bytes:
    """Return non-image bytes for rejection tests."""
    return b"this is not an image file"


@pytest.fixture
def scene_id(db_session) -> int:
    """Create a project, story, and scene and return the scene ID."""
    from models import Project, Story, Scene

    project = Project(title="Test Project")
    db_session.add(project)
    db_session.commit()

    story = Story(project_id=project.id, title="Test Story")
    db_session.add(story)
    db_session.commit()

    scene = Scene(
        story_id=story.id,
        scene_number=1,
        order_index=1,
        title="Scene 1",
    )
    db_session.add(scene)
    db_session.commit()
    db_session.refresh(scene)

    return scene.id
