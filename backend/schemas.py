"""Pydantic schemas for project, story, and scene validation and API contracts."""

from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field


class ProjectBase(BaseModel):
    """Shared fields between create/update/response schemas."""

    title: str = Field(..., min_length=1, max_length=255, description="Project title")
    description: Optional[str] = Field(
        None, max_length=2000, description="Project description"
    )
    status: str = Field(
        default="planning",
        description="Project status: planning, draft, in_progress, completed",
    )
    duration: int = Field(default=0, ge=0, description="Project duration in seconds")


class ProjectCreate(ProjectBase):
    """Schema for creating a new project."""


class ProjectUpdate(BaseModel):
    """Schema for updating an existing project. All fields are optional."""

    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    status: Optional[str] = Field(None, description="planning | draft | in_progress | completed")
    duration: Optional[int] = Field(None, ge=0, description="Duration in seconds")


class ProjectResponse(ProjectBase):
    """Schema returned to the client for a single project."""

    id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProjectListResponse(BaseModel):
    """Schema for paginated project listing."""

    projects: list[ProjectResponse]
    total: int


# ---------------------------------------------------------------------------
# Story schemas
# ---------------------------------------------------------------------------


class StoryBase(BaseModel):
    """Shared fields between story create/update/response schemas."""

    title: str = Field(..., min_length=1, max_length=255, description="Story title")
    hook: Optional[str] = Field(None, description="One-sentence story hook")
    theme: Optional[str] = Field(None, max_length=100, description="Story theme/tone")
    language: str = Field(
        default="en",
        description="Primary dialogue language: en | fil | mixed",
    )
    status: str = Field(
        default="draft",
        description="Story status: draft | generating | completed | failed",
    )
    estimated_duration_seconds: int = Field(
        default=60, ge=0, description="Target story duration in seconds"
    )


class StoryCreate(StoryBase):
    """Schema for creating a new story linked to a project."""

    project_id: int = Field(..., description="ID of the parent project")


class StoryUpdate(BaseModel):
    """Schema for updating an existing story. All fields are optional."""

    title: Optional[str] = Field(None, min_length=1, max_length=255)
    hook: Optional[str] = None
    theme: Optional[str] = Field(None, max_length=100)
    language: Optional[str] = Field(None, description="en | fil | mixed")
    status: Optional[str] = Field(
        None, description="draft | generating | completed | failed"
    )
    estimated_duration_seconds: Optional[int] = Field(None, ge=0)


class StoryResponse(StoryBase):
    """Schema returned to the client for a single story, including its scenes."""

    id: int
    project_id: int
    scenes: List["SceneResponse"] = []
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StoryListResponse(BaseModel):
    """Schema for paginated story listing."""

    stories: List[StoryResponse]
    total: int


# ---------------------------------------------------------------------------
# Scene schemas
# ---------------------------------------------------------------------------


class SceneBase(BaseModel):
    """Shared fields between scene create/update/response schemas."""

    scene_number: int = Field(..., ge=1, le=8, description="1-based scene number")
    order_index: int = Field(..., ge=0, description="Authoritative sort key")
    title: str = Field(..., min_length=1, max_length=255, description="Scene title")
    description: Optional[str] = Field(None, description="Scene summary")
    dialogue_en: Optional[List[str]] = Field(
        None, description="English dialogue lines"
    )
    dialogue_filipino: Optional[List[str]] = Field(
        None, description="Filipino dialogue lines"
    )
    duration_seconds: Optional[int] = Field(None, ge=0, description="Scene duration in seconds")
    visual_prompt: Optional[str] = Field(None, description="Prompt for video/image generation")
    audio_cues: Optional[str] = Field(None, description="Cues for voice generation")
    status: str = Field(default="pending", description="Scene status: pending | completed")


class SceneCreate(SceneBase):
    """Schema for creating a new scene linked to a story."""

    story_id: int = Field(..., description="ID of the parent story")


class SceneUpdate(BaseModel):
    """Schema for updating an existing scene. All fields are optional."""

    scene_number: Optional[int] = Field(None, ge=1, le=8)
    order_index: Optional[int] = Field(None, ge=0)
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    dialogue_en: Optional[List[str]] = None
    dialogue_filipino: Optional[List[str]] = None
    duration_seconds: Optional[int] = Field(None, ge=0)
    visual_prompt: Optional[str] = None
    audio_cues: Optional[str] = None
    status: Optional[str] = Field(None, description="pending | completed")


class SceneResponse(SceneBase):
    """Schema returned to the client for a single scene."""

    id: int
    story_id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SceneListResponse(BaseModel):
    """Schema for paginated scene listing."""

    scenes: List[SceneResponse]
    total: int


# ---------------------------------------------------------------------------
# Scene reorder request schema
# ---------------------------------------------------------------------------


class SceneReorderRequest(BaseModel):
    """Schema for reordering scenes within a story."""

    story_id: int = Field(..., description="ID of the parent story")
    scene_ids: List[int] = Field(..., description="Scene IDs in desired order")


class StorySaveRequest(BaseModel):
    """Schema for saving a user-reviewed generated story and its scenes.

    Reuses ``SceneBase`` for scene data (no ``story_id`` needed at request time
    since the story is created first and its ID is then assigned to each scene).
    """

    project_id: int = Field(..., description="ID of the parent project")
    title: str = Field(..., min_length=1, max_length=255, description="Story title")
    hook: Optional[str] = Field(None, description="One-sentence story hook")
    theme: Optional[str] = Field(None, max_length=100, description="Story theme/tone")
    language: str = Field(
        default="en",
        description="Primary dialogue language: en | fil | mixed",
    )
    status: str = Field(
        default="draft",
        description="Story status: draft | generating | completed | failed",
    )
    estimated_duration_seconds: int = Field(
        default=60,
        ge=0,
        description="Target story duration in seconds",
    )
    scenes: List[SceneBase] = Field(
        default=[],
        description="Scenes to save with the story",
    )


# Resolve forward reference for StoryResponse.scenes
StoryResponse.model_rebuild()