"""Pydantic schemas for project validation and API contracts."""

from datetime import datetime
from typing import Optional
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