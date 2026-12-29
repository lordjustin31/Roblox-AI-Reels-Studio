"""SQLAlchemy models for Roblox AI Reels Studio."""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    func,
    ForeignKey,
    ForeignKeyConstraint,
    UniqueConstraint,
    CheckConstraint,
    Index,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator

try:
    from .database import Base
except ImportError:
    from database import Base


class TextList(TypeDecorator):
    """Store a Python ``list[str]`` as newline-delimited TEXT in SQLite.

    - ``None`` / empty list -> stored as ``NULL``.
    - Non-empty list -> joined with ``\\n`` and stored as TEXT.
    - On read -> split on ``\\n`` back into ``list[str]``; ``NULL`` -> ``[]``.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, list):
            return "\n".join(value) if value else None
        return str(value) if value else None

    def process_result_value(self, value, dialect):
        if value is None:
            return []
        if isinstance(value, str):
            return value.split("\n") if value else []
        return []


class Project(Base):
    """Project model storing project management data in SQLite."""

    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False, index=True)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="planning", index=True)
    duration = Column(Integer, nullable=False, default=0)  # in seconds
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # One-to-many: a project can have many stories. Deleting a project cascades
    # to its stories (and, through the Story -> Scene cascade, to scenes).
    stories = relationship(
        "Story",
        back_populates="project",
        cascade="all, delete-orphan",
    )

    # Project-owned reusable characters and environments. Deleting a project
    # cascades to its assets, their reference images, and their story
    # associations (not to the stories themselves, which are removed by the
    # project -> story cascade above).
    characters = relationship(
        "Character",
        back_populates="project",
        cascade="all, delete-orphan",
    )
    environments = relationship(
        "Environment",
        back_populates="project",
        cascade="all, delete-orphan",
    )


class Story(Base):
    """Story model linked to a single project. Source of truth for story metadata."""

    __tablename__ = "stories"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = Column(String(255), nullable=False)
    hook = Column(Text, nullable=True)
    theme = Column(String(100), nullable=True)
    language = Column(String(10), nullable=True, default="en")
    status = Column(String(20), nullable=True, default="draft")
    estimated_duration_seconds = Column(Integer, nullable=True, default=60)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    project = relationship("Project", back_populates="stories")

    # One-to-many: a story has many ordered scenes. Deleting a story cascades
    # to its scenes.
    scenes = relationship(
        "Scene",
        back_populates="story",
        cascade="all, delete-orphan",
        order_by="Scene.order_index",
    )

    # Many-to-many associations to project-owned characters and environments.
    # Deleting a story cascades to its association rows (not to the assets).
    # ``overlaps`` silences the warning about both this relationship and the
    # asset-side ``story_associations`` writing the shared ``project_id`` column.
    character_associations = relationship(
        "StoryCharacter",
        back_populates="story",
        cascade="all, delete-orphan",
        overlaps="story_associations",
    )
    environment_associations = relationship(
        "StoryEnvironment",
        back_populates="story",
        cascade="all, delete-orphan",
        overlaps="story_associations",
    )

    # The (id, project_id) pair is inherently unique because id is the primary
    # key, but SQLite requires an explicit unique constraint/index to serve as
    # the parent key for composite foreign keys in the association tables.
    __table_args__ = (
        UniqueConstraint("id", "project_id", name="uq_stories_id_project_id"),
    )


class Scene(Base):
    """Scene model linked to a single story. Scenes are ordered by ``order_index``."""

    __tablename__ = "scenes"

    id = Column(Integer, primary_key=True, index=True)
    story_id = Column(
        Integer,
        ForeignKey("stories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scene_number = Column(Integer, nullable=False)
    order_index = Column(Integer, nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    dialogue_en = Column(TextList, nullable=True)
    dialogue_filipino = Column(TextList, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    visual_prompt = Column(Text, nullable=True)
    audio_cues = Column(Text, nullable=True)
    status = Column(String(20), nullable=True, default="pending")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    story = relationship("Story", back_populates="scenes")

    character_associations = relationship(
        "SceneCharacter",
        back_populates="scene",
        cascade="all, delete-orphan",
        overlaps="scene_associations",
    )
    environment_associations = relationship(
        "SceneEnvironment",
        back_populates="scene",
        cascade="all, delete-orphan",
        overlaps="scene_associations",
    )

    keyframes = relationship(
        "SceneKeyframe",
        back_populates="scene",
        cascade="all, delete-orphan",
        order_by="SceneKeyframe.version",
    )

    videos = relationship(
        "SceneVideo",
        back_populates="scene",
        cascade="all, delete-orphan",
        order_by="SceneVideo.version",
    )

    generation_jobs = relationship(
        "VideoGenerationJob",
        back_populates="scene",
        cascade="all, delete-orphan",
        order_by="VideoGenerationJob.created_at",
    )

    # One-to-many: a scene has many ordered video versions. Deleting a scene
    # cascades to its videos.
    videos = relationship(
        "SceneVideo",
        back_populates="scene",
        cascade="all, delete-orphan",
        order_by="SceneVideo.version",
    )

    __table_args__ = (
        UniqueConstraint("story_id", "scene_number", name="uq_story_scene_number"),
        UniqueConstraint("story_id", "order_index", name="uq_story_order_index"),
        UniqueConstraint("id", "story_id", name="uq_scenes_id_story_id"),
    )


# ---------------------------------------------------------------------------
# Character & Visual Asset models (Milestone 05A)
#
# Characters and environments are project-owned and reusable across multiple
# stories within the same project. Story associations are recorded in the
# StoryCharacter / StoryEnvironment join tables. Reference image metadata is
# stored separately so an asset can have multiple image versions with at most
# one designated primary.
#
# Approved assets only: AI-generated asset proposals are kept transient (not
# persisted) until explicit human approval creates the asset rows. There is no
# "unapproved" status in these tables; ``status`` reflects the asset lifecycle
# (active | archived), not AI approval.
# ---------------------------------------------------------------------------


class Character(Base):
    """A reusable, project-owned character approved for visual production."""

    __tablename__ = "characters"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    visual_description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    project = relationship("Project", back_populates="characters")

    # Reference image versions. Deleting a character cascades to its references.
    references = relationship(
        "CharacterReference",
        back_populates="character",
        cascade="all, delete-orphan",
        order_by="CharacterReference.version",
    )

    # Story associations. Deleting a character cascades to its association rows
    # (not to the stories themselves). ``overlaps`` silences the warning about
    # both this relationship and Story.character_associations writing the shared
    # ``story_characters.project_id`` column (used by both composite FKs).
    story_associations = relationship(
        "StoryCharacter",
        back_populates="character",
        cascade="all, delete-orphan",
        overlaps="character_associations",
    )
    scene_associations = relationship(
        "SceneCharacter",
        back_populates="character",
        cascade="all, delete-orphan",
        overlaps="scene_associations",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_characters_status",
        ),
        # Composite uniqueness so this table can serve as the parent key for the
        # StoryCharacter composite foreign key (character_id, project_id).
        UniqueConstraint("id", "project_id", name="uq_characters_id_project_id"),
    )


class Environment(Base):
    """A reusable, project-owned environment approved for visual production."""

    __tablename__ = "environments"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    visual_description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    project = relationship("Project", back_populates="environments")

    references = relationship(
        "EnvironmentReference",
        back_populates="environment",
        cascade="all, delete-orphan",
        order_by="EnvironmentReference.version",
    )

    story_associations = relationship(
        "StoryEnvironment",
        back_populates="environment",
        cascade="all, delete-orphan",
        overlaps="environment_associations",
    )
    scene_associations = relationship(
        "SceneEnvironment",
        back_populates="environment",
        cascade="all, delete-orphan",
        overlaps="scene_associations",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_environments_status",
        ),
        UniqueConstraint("id", "project_id", name="uq_environments_id_project_id"),
    )


class CharacterReference(Base):
    """A reference image version for a character.

    ``file_path`` stores a path relative to a configured asset root, never an
    arbitrary absolute path. ``version`` is a positive integer; uniqueness is
    enforced per character, and versions are not required to be contiguous.
    At most one reference per character may be primary (partial unique index).
    """

    __tablename__ = "character_references"

    id = Column(Integer, primary_key=True, index=True)
    character_id = Column(
        Integer,
        ForeignKey("characters.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version = Column(Integer, nullable=False)
    file_path = Column(Text, nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    character = relationship("Character", back_populates="references")

    __table_args__ = (
        UniqueConstraint(
            "character_id", "version", name="uq_character_references_version"
        ),
        CheckConstraint("version >= 1", name="ck_character_references_version"),
        CheckConstraint(
            "is_primary IN (0, 1)", name="ck_character_references_is_primary"
        ),
        # Partial unique index: at most one primary reference per character.
        # Zero primary references is permitted (including for assets with no
        # references at all).
        Index(
            "uq_character_references_primary",
            "character_id",
            unique=True,
            sqlite_where=text("is_primary = 1"),
        ),
    )


class EnvironmentReference(Base):
    """A reference image version for an environment (see CharacterReference)."""

    __tablename__ = "environment_references"

    id = Column(Integer, primary_key=True, index=True)
    environment_id = Column(
        Integer,
        ForeignKey("environments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version = Column(Integer, nullable=False)
    file_path = Column(Text, nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    environment = relationship("Environment", back_populates="references")

    __table_args__ = (
        UniqueConstraint(
            "environment_id", "version", name="uq_environment_references_version"
        ),
        CheckConstraint("version >= 1", name="ck_environment_references_version"),
        CheckConstraint(
            "is_primary IN (0, 1)", name="ck_environment_references_is_primary"
        ),
        Index(
            "uq_environment_references_primary",
            "environment_id",
            unique=True,
            sqlite_where=text("is_primary = 1"),
        ),
    )


class StoryCharacter(Base):
    """Association between a story and a character within the same project.

    Uses composite foreign keys (story_id, project_id) and (character_id,
    project_id) so SQLite enforces that the story and character belong to the
    same project, even for direct SQL writes.
    """

    __tablename__ = "story_characters"

    story_id = Column(Integer, nullable=False, primary_key=True)
    character_id = Column(Integer, nullable=False, primary_key=True)
    # project_id participates in both composite FKs; it is not independently
    # writable to a value that disagrees with either parent.
    project_id = Column(Integer, nullable=False)

    story = relationship(
        "Story",
        back_populates="character_associations",
        overlaps="story_associations",
    )
    character = relationship(
        "Character",
        back_populates="story_associations",
        overlaps="character_associations, story",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["story_id", "project_id"],
            ["stories.id", "stories.project_id"],
            ondelete="CASCADE",
            name="fk_story_characters_story_project",
        ),
        ForeignKeyConstraint(
            ["character_id", "project_id"],
            ["characters.id", "characters.project_id"],
            ondelete="CASCADE",
            name="fk_story_characters_character_project",
        ),
        Index("ix_story_characters_character_id", "character_id"),
    )


class StoryEnvironment(Base):
    """Association between a story and an environment within the same project.

    Uses composite foreign keys (story_id, project_id) and (environment_id,
    project_id) so SQLite enforces that the story and environment belong to the
    same project, even for direct SQL writes.
    """

    __tablename__ = "story_environments"

    story_id = Column(Integer, nullable=False, primary_key=True)
    environment_id = Column(Integer, nullable=False, primary_key=True)
    project_id = Column(Integer, nullable=False)

    story = relationship(
        "Story",
        back_populates="environment_associations",
        overlaps="story_associations",
    )
    environment = relationship(
        "Environment",
        back_populates="story_associations",
        overlaps="environment_associations, story",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["story_id", "project_id"],
            ["stories.id", "stories.project_id"],
            ondelete="CASCADE",
            name="fk_story_environments_story_project",
        ),
        ForeignKeyConstraint(
            ["environment_id", "project_id"],
            ["environments.id", "environments.project_id"],
            ondelete="CASCADE",
            name="fk_story_environments_environment_project",
        ),
        Index("ix_story_environments_environment_id", "environment_id"),
    )

class SceneCharacter(Base):
    """Association between a scene and a character."""

    __tablename__ = "scene_characters"

    scene_id = Column(Integer, nullable=False, primary_key=True)
    character_id = Column(Integer, nullable=False, primary_key=True)
    story_id = Column(Integer, nullable=False)
    project_id = Column(Integer, nullable=False)

    scene = relationship(
        "Scene",
        back_populates="character_associations",
    )
    character = relationship(
        "Character",
        back_populates="scene_associations",
        overlaps="scene_associations",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_id", "story_id"],
            ["scenes.id", "scenes.story_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_scene_story",
        ),
        ForeignKeyConstraint(
            ["character_id", "project_id"],
            ["characters.id", "characters.project_id"],
            ondelete="CASCADE",
            name="fk_scene_characters_character_project",
        ),
        Index("ix_scene_characters_character_id", "character_id"),
    )


class SceneEnvironment(Base):
    """Association between a scene and an environment."""

    __tablename__ = "scene_environments"

    scene_id = Column(Integer, nullable=False, primary_key=True)
    environment_id = Column(Integer, nullable=False, primary_key=True)
    story_id = Column(Integer, nullable=False)
    project_id = Column(Integer, nullable=False)

    scene = relationship(
        "Scene",
        back_populates="environment_associations",
    )
    environment = relationship(
        "Environment",
        back_populates="scene_associations",
        overlaps="scene_associations",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_id", "story_id"],
            ["scenes.id", "scenes.story_id"],
            ondelete="CASCADE",
            name="fk_scene_environments_scene_story",
        ),
        ForeignKeyConstraint(
            ["environment_id", "project_id"],
            ["environments.id", "environments.project_id"],
            ondelete="CASCADE",
            name="fk_scene_environments_environment_project",
        ),
        Index("ix_scene_environments_environment_id", "environment_id"),
    )


class SceneKeyframe(Base):
    """A keyframe image version for a scene.

    ``file_path`` stores a path relative to the configured asset root.
    ``version`` is a positive integer, unique per scene. At most one keyframe
    per scene may be primary (partial unique index).
    """

    __tablename__ = "scene_keyframes"

    id = Column(Integer, primary_key=True, index=True)
    scene_id = Column(
        Integer,
        ForeignKey("scenes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version = Column(Integer, nullable=False)
    file_path = Column(Text, nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    scene = relationship("Scene", back_populates="keyframes")

    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_id"],
            ["scenes.id"],
            ondelete="CASCADE",
            name="fk_scene_keyframes_scene",
        ),
        UniqueConstraint("scene_id", "version", name="uq_scene_keyframes_version"),
        CheckConstraint("version >= 1", name="ck_scene_keyframes_version"),
        CheckConstraint(
            "is_primary IN (0, 1)", name="ck_scene_keyframes_is_primary"
        ),
        # Partial unique index: at most one primary keyframe per scene.
        Index(
            "uq_scene_keyframes_primary",
            "scene_id",
            unique=True,
            sqlite_where=text("is_primary = 1"),
        ),
    )


class SceneVideo(Base):
    """A video version for a scene.

    ``file_path`` stores a path relative to the configured asset root.
    ``version`` is a positive integer, unique per scene. At most one video
    per scene may be primary (partial unique index). ``status`` tracks the
    video lifecycle: pending, generating, completed, failed.
    ``duration_seconds`` is the video duration in seconds (optional until
    generation completes).
    """

    __tablename__ = "scene_videos"

    id = Column(Integer, primary_key=True, index=True)
    scene_id = Column(
        Integer,
        ForeignKey("scenes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version = Column(Integer, nullable=False)
    file_path = Column(Text, nullable=False)
    duration_seconds = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False, default="pending")
    is_primary = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    scene = relationship("Scene", back_populates="videos")

    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_id"],
            ["scenes.id"],
            ondelete="CASCADE",
            name="fk_scene_videos_scene",
        ),
        UniqueConstraint("scene_id", "version", name="uq_scene_videos_version"),
        CheckConstraint("version >= 1", name="ck_scene_videos_version"),
        CheckConstraint(
            "is_primary IN (0, 1)", name="ck_scene_videos_is_primary"
        ),
        CheckConstraint(
            "status IN ('pending', 'generating', 'completed', 'failed')",
            name="ck_scene_videos_status",
        ),
        # Partial unique index: at most one primary video per scene.
        Index(
            "uq_scene_videos_primary",
            "scene_id",
            unique=True,
            sqlite_where=text("is_primary = 1"),
        ),
    )
class VideoGenerationJob(Base):
    """An asynchronous video generation job for a scene."""

    __tablename__ = "video_generation_jobs"

    id = Column(Integer, primary_key=True, index=True)
    scene_id = Column(
        Integer,
        ForeignKey("scenes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider = Column(String(50), nullable=False, default="mock")
    model_id = Column(String(100), nullable=True)
    prompt = Column(Text, nullable=False)
    provider_job_id = Column(String(255), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="pending")
    attempt_count = Column(Integer, nullable=False, default=0)
    automatic_retry_count = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)
    manual_retry_count = Column(Integer, nullable=False, default=0)
    available_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    locked_by = Column(String(100), nullable=True)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    scene_video_id = Column(
        Integer,
        ForeignKey("scene_videos.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    idempotency_key = Column(String(64), nullable=True, index=True)
    payload_fingerprint = Column(String(64), nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    scene = relationship("Scene", back_populates="generation_jobs")
    scene_video = relationship("SceneVideo")

    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_id"],
            ["scenes.id"],
            ondelete="CASCADE",
            name="fk_video_generation_jobs_scene",
        ),
        ForeignKeyConstraint(
            ["scene_video_id"],
            ["scene_videos.id"],
            ondelete="SET NULL",
            name="fk_video_generation_jobs_scene_video",
        ),
        CheckConstraint(
            "status IN ('pending', 'submitting', 'submission_unknown', 'generating', 'downloading', 'completed', 'failed', 'cancelled')",
            name="ck_video_generation_jobs_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_video_generation_jobs_attempt_count"),
        CheckConstraint(
            "automatic_retry_count >= 0", name="ck_video_generation_jobs_auto_retry_count"
        ),
        CheckConstraint("max_retries >= 0", name="ck_video_generation_jobs_max_retries"),
        CheckConstraint(
            "manual_retry_count >= 0", name="ck_video_generation_jobs_manual_retry_count"
        ),
        CheckConstraint("fencing_token >= 0", name="ck_video_generation_jobs_fencing_token"),
        # Partial unique index for idempotency key per scene when not null
        Index(
            "uq_video_generation_jobs_scene_idempotency",
            "scene_id",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "idx_video_generation_jobs_queue",
            "status",
            "available_at",
        ),
    )
