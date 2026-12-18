"""SQLAlchemy models for Roblox AI Reels Studio."""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    func,
    ForeignKey,
    UniqueConstraint,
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

    __table_args__ = (
        UniqueConstraint("story_id", "scene_number", name="uq_story_scene_number"),
        UniqueConstraint("story_id", "order_index", name="uq_story_order_index"),
    )