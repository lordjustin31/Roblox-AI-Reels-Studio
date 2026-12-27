"""SQLite database configuration for Roblox AI Reels Studio.

The SQLite database file is stored inside the backend project directory
(backend/reels_studio.db) using a relative path so it works across machines
without hardcoding absolute paths.
"""

import os
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

# Database file lives in the backend directory, relative to this file.
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))

# Allow overriding the database path via the DATABASE_PATH environment variable.
# This is useful for isolated integration testing without touching the real database.
# When unset, defaults to the existing backend/reels_studio.db file.
_db_path = os.environ.get("DATABASE_PATH")
if _db_path:
    DATABASE_PATH = os.path.abspath(_db_path)
else:
    DATABASE_PATH = os.path.join(BACKEND_DIR, "reels_studio.db")

# Use URL.create() for Windows-safe SQLite URL construction. This avoids
# issues with backslashes and drive letters that can occur with plain string
# interpolation (e.g. "C:\Users\...\reels_studio.db").
DATABASE_URL = URL.create(drivername="sqlite", database=DATABASE_PATH)

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},  # Needed for SQLite + FastAPI
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Enable SQLite foreign-key enforcement on every connection. SQLite does not
# enforce foreign keys by default; this pragma must be set per connection.
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()

Base = declarative_base()


def init_db():
    """Create missing tables and the composite-key index idempotently.

    ``Base.metadata.create_all`` creates tables that do not yet exist, but it
    does not reliably add indexes/constraints to *existing* tables. The
    ``uq_stories_id_project_id`` unique constraint is required as the parent
    key for the composite foreign keys in StoryCharacter/StoryEnvironment, so
    we ensure it exists on a pre-existing ``stories`` table before creating
    the association tables. Re-running this function is safe and has no effect
    when the schema is already up to date.
    """
    inspector = inspect(engine)
    table_names = inspector.get_table_names()
    if "stories" in table_names:
        existing_indexes = {
            index["name"] for index in inspector.get_indexes("stories")
        }
        existing_constraints = {
            constr["name"]
            for constr in inspector.get_unique_constraints("stories")
        }
        if (
            "uq_stories_id_project_id" not in existing_indexes
            and "uq_stories_id_project_id" not in existing_constraints
        ):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_stories_id_project_id "
                        "ON stories (id, project_id)"
                    )
                )

    if "scenes" in table_names:
        existing_indexes = {
            index["name"] for index in inspector.get_indexes("scenes")
        }
        existing_constraints = {
            constr["name"]
            for constr in inspector.get_unique_constraints("scenes")
        }
        if (
            "uq_scenes_id_story_id" not in existing_indexes
            and "uq_scenes_id_story_id" not in existing_constraints
        ):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_scenes_id_story_id "
                        "ON scenes (id, story_id)"
                    )
                )

    # Importing models registers them with Base.metadata; create_all then adds
    # any missing tables (and their indexes/constraints) additively.
    try:
        from . import models  # noqa: F401  (registers tables)
    except ImportError:
        import models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def get_db():
    """Yield a SQLAlchemy session and ensure it is closed after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()