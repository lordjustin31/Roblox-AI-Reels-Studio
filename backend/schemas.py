"""Pydantic schemas for project, story, and scene validation and API contracts."""

from enum import Enum
from datetime import datetime
from typing import Optional, List, Literal
from pydantic import BaseModel, Field, field_validator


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


# ---------------------------------------------------------------------------
# Character & Visual Asset schemas (Milestone 05B)
#
# Characters and environments are project-owned, reusable visual assets. They
# share an identical field shape (name, description, visual_description,
# status) and each can have multiple reference-image versions with at most one
# designated primary. Reference ``file_path`` values are stored as paths
# relative to a future configured asset root; they are validated as relative,
# traversal-free paths here and never resolved or accessed on disk (actual
# asset storage is a future milestone).
# ---------------------------------------------------------------------------


def _validate_relative_file_path(value: str) -> str:
    """Validate that ``file_path`` is a relative, traversal-free path.

    Rejects empty/whitespace, absolute paths (POSIX leading ``/``), Windows
    drive paths (e.g. ``C:``), backslashes, and any ``..`` path segment. Does
    not touch the filesystem. Returns the stripped value on success.

    Shared by the character and environment reference create/update schemas.
    """
    if value is None or not isinstance(value, str):
        raise ValueError("file_path is required")

    stripped = value.strip()
    if not stripped:
        raise ValueError("file_path must not be empty or whitespace")

    # Reject backslashes anywhere (enforces a single POSIX-style separator and
    # blocks Windows-style absolute paths like C:\\...).
    if "\\" in stripped:
        raise ValueError("file_path must not contain backslashes; use '/' as the separator")

    # Reject Windows drive-letter roots, e.g. "C:/..." or "C:\..." (the
    # backslash case is already caught above; this catches "C:/").
    if len(stripped) >= 2 and stripped[1] == ":" and stripped[0].isalpha():
        raise ValueError("file_path must be a relative path, not a Windows drive path")

    # Reject POSIX absolute paths.
    if stripped.startswith("/"):
        raise ValueError("file_path must be a relative path, not an absolute path")

    segments = stripped.split("/")
    # Reject any traversal segment. Splitting on "/" and checking for an exact
    # ".." segment is the robust form: it rejects "../x" and "x/../y" while
    # permitting a legitimate directory literally named with dots only when it
    # is the whole segment.
    if ".." in segments:
        raise ValueError("file_path must not contain '..' path traversal segments")

    return stripped


# Shared status type for both asset kinds: the model CHECK constraint allows
# only 'active' | 'archived'. Using Literal surfaces a 422 before hitting the
# database, which is friendlier than the 500 a CHECK violation would produce.
AssetStatus = Literal["active", "archived"]


# --- Character ------------------------------------------------------------


class CharacterBase(BaseModel):
    """Shared fields between character create/update/response schemas."""

    name: str = Field(..., min_length=1, max_length=255, description="Character name")
    description: Optional[str] = Field(
        None, max_length=2000, description="Character description"
    )
    visual_description: Optional[str] = Field(
        None, max_length=2000, description="Visual description for image generation"
    )
    status: AssetStatus = Field(
        default="active",
        description="Asset lifecycle status: active | archived",
    )


class CharacterCreate(CharacterBase):
    """Schema for creating a new character linked to a project."""

    project_id: int = Field(..., description="ID of the parent project")


class CharacterUpdate(BaseModel):
    """Schema for updating an existing character. All fields are optional."""

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    visual_description: Optional[str] = Field(None, max_length=2000)
    status: Optional[AssetStatus] = Field(
        None, description="active | archived"
    )


class CharacterReferenceResponse(BaseModel):
    """Schema returned to the client for a single character reference image."""

    id: int
    version: int
    file_path: str
    is_primary: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CharacterResponse(CharacterBase):
    """Schema returned to the client for a single character, including its
    reference images ordered by version."""

    id: int
    project_id: int
    references: List[CharacterReferenceResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CharacterListResponse(BaseModel):
    """Schema for paginated character listing."""

    characters: List[CharacterResponse]
    total: int


class CharacterReferenceCreate(BaseModel):
    """Schema for creating a new reference image version for a character.

    ``version`` must be a positive integer (>= 1) and unique per character
    (enforced at the DB layer). ``file_path`` is a relative, traversal-free
    path under a future configured asset root; it is validated here and never
    resolved on disk.
    """

    version: int = Field(..., ge=1, description="Positive integer version (>= 1)")
    file_path: str = Field(..., min_length=1, description="Relative path to the reference image")
    is_primary: bool = Field(default=False, description="Whether this is the primary reference")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: str) -> str:
        return _validate_relative_file_path(v)


class CharacterReferenceUpdate(BaseModel):
    """Schema for updating an existing character reference. All fields are
    optional. Setting ``is_primary`` to True is handled transactionally by the
    CRUD layer to preserve the at-most-one-primary invariant."""

    file_path: Optional[str] = Field(None, min_length=1)
    is_primary: Optional[bool] = None

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _validate_relative_file_path(v)


# --- Environment ----------------------------------------------------------


class EnvironmentBase(BaseModel):
    """Shared fields between environment create/update/response schemas."""

    name: str = Field(..., min_length=1, max_length=255, description="Environment name")
    description: Optional[str] = Field(
        None, max_length=2000, description="Environment description"
    )
    visual_description: Optional[str] = Field(
        None, max_length=2000, description="Visual description for image generation"
    )
    status: AssetStatus = Field(
        default="active",
        description="Asset lifecycle status: active | archived",
    )


class EnvironmentCreate(EnvironmentBase):
    """Schema for creating a new environment linked to a project."""

    project_id: int = Field(..., description="ID of the parent project")


class EnvironmentUpdate(BaseModel):
    """Schema for updating an existing environment. All fields are optional."""

    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    visual_description: Optional[str] = Field(None, max_length=2000)
    status: Optional[AssetStatus] = Field(
        None, description="active | archived"
    )


class EnvironmentReferenceResponse(BaseModel):
    """Schema returned to the client for a single environment reference image."""

    id: int
    version: int
    file_path: str
    is_primary: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class EnvironmentResponse(EnvironmentBase):
    """Schema returned to the client for a single environment, including its
    reference images ordered by version."""

    id: int
    project_id: int
    references: List[EnvironmentReferenceResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class EnvironmentListResponse(BaseModel):
    """Schema for paginated environment listing."""

    environments: List[EnvironmentResponse]
    total: int


class EnvironmentReferenceCreate(BaseModel):
    """Schema for creating a new reference image version for an environment
    (see CharacterReferenceCreate)."""

    version: int = Field(..., ge=1, description="Positive integer version (>= 1)")
    file_path: str = Field(..., min_length=1, description="Relative path to the reference image")
    is_primary: bool = Field(default=False, description="Whether this is the primary reference")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: str) -> str:
        return _validate_relative_file_path(v)


class EnvironmentReferenceUpdate(BaseModel):
    """Schema for updating an existing environment reference. All fields are
    optional (see CharacterReferenceUpdate)."""

    file_path: Optional[str] = Field(None, min_length=1)
    is_primary: Optional[bool] = None

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _validate_relative_file_path(v)


# --- Story–Asset Associations (Milestone 05D) --------------------------------
#
# A story may be associated with multiple project-owned characters and
# environments. Associations are many-to-many join rows; removing an
# association never deletes the underlying asset.


class StoryCharacterLink(BaseModel):
    """Request body for associating a character with a story."""

    character_id: int = Field(..., description="ID of the character to associate")


class StoryEnvironmentLink(BaseModel):
    """Request body for associating an environment with a story."""

    environment_id: int = Field(..., description="ID of the environment to associate")


class StoryAssetAssociationResponse(BaseModel):
    """Response returned after creating (or finding) a story–asset association.

    ``created`` is True when a new join row was inserted, False when the
    association already existed (idempotent re-association).
    """

    story_id: int
    project_id: int
    created: bool


# ---------------------------------------------------------------------------
# Batch Asset Approval Schemas (Milestone 05D-3)
# ---------------------------------------------------------------------------

class ApprovedCharacterProposal(BaseModel):
    """A user-approved character proposal ready for asset creation.

    Users may edit name, description, and visual_description before submission.
    Unexpected fields, including project_id, scene_ids, existing asset IDs,
    duplicate flags, and status, are rejected.
    """

    model_config = {"extra": "forbid"}

    name: str = Field(..., min_length=1, max_length=255, description="Character name")
    description: Optional[str] = Field(None, max_length=2000, description="Character description")
    visual_description: Optional[str] = Field(
        None, max_length=2000, description="Visual description for image generation"
    )

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty after trimming")
        return v


class ApprovedEnvironmentProposal(BaseModel):
    """A user-approved environment proposal ready for asset creation.

    Users may edit name, description, and visual_description before submission.
    Unexpected fields, including project_id, scene_ids, existing asset IDs,
    duplicate flags, and status, are rejected.
    """

    model_config = {"extra": "forbid"}

    name: str = Field(..., min_length=1, max_length=255, description="Environment name")
    description: Optional[str] = Field(None, max_length=2000, description="Environment description")
    visual_description: Optional[str] = Field(
        None, max_length=2000, description="Visual description for image generation"
    )

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty after trimming")
        return v


class AssetApprovalRequest(BaseModel):
    """Request body for batch approval of extracted asset proposals.

    The story ID comes from the endpoint path, not this body. The backend
    derives project_id from that story and rejects duplicate names within
    each asset list. Unexpected fields are rejected.
    """

    model_config = {"extra": "forbid"}

    characters: List[ApprovedCharacterProposal] = Field(
        default_factory=list,
        max_length=50,
        description="Approved character proposals to create or reuse",
    )
    environments: List[ApprovedEnvironmentProposal] = Field(
        default_factory=list,
        max_length=50,
        description="Approved environment proposals to create or reuse",
    )

    @field_validator("characters", "environments")
    @classmethod
    def _check_duplicates(cls, v: List) -> List:
        """Reject duplicate names within the same list."""
        names = [item.name.strip().lower() for item in v]
        if len(names) != len(set(names)):
            raise ValueError("duplicate asset names are not allowed in the same batch")
        return v


class ApprovedAssetResult(BaseModel):
    """Result for a single approved asset (created or reused)."""

    id: int = Field(..., description="ID of the created or reused asset")
    name: str = Field(..., description="Asset name")
    created: bool = Field(..., description="True if newly created, False if reused")


class AssetApprovalResponse(BaseModel):
    """Response returned after processing a batch approval request.

    Includes lists of created and reused assets for both characters and
    environments, allowing the client to distinguish new from existing assets.
    """

    story_id: int
    project_id: int
    characters: List[ApprovedAssetResult] = Field(default_factory=list)
    environments: List[ApprovedAssetResult] = Field(default_factory=list)
    created_count: int = Field(..., description="Total number of newly created assets")
    reused_count: int = Field(..., description="Total number of reused existing assets")


# Resolve forward reference for StoryResponse.scenes
StoryResponse.model_rebuild()


# ---------------------------------------------------------------------------
# Scene Asset Casting Schemas (Milestone 05E-2B)
# ---------------------------------------------------------------------------

class SceneCharacterLink(BaseModel):
    """Request body for assigning a character to a scene."""
    character_id: int = Field(..., description="ID of the character to assign")

class SceneEnvironmentLink(BaseModel):
    """Request body for assigning an environment to a scene."""
    environment_id: int = Field(..., description="ID of the environment to assign")

class SceneAssetAssociationResponse(BaseModel):
    """Response returned after assigning (or confirming) a scene-asset association."""
    scene_id: int
    story_id: int
    project_id: int
    created: bool


# ---------------------------------------------------------------------------
# Scene Keyframe Schemas (Milestone 05F-1)
# ---------------------------------------------------------------------------

class SceneKeyframeResponse(BaseModel):
    """Schema returned to the client for a single scene keyframe."""
    id: int
    scene_id: int
    version: int
    file_path: str
    is_primary: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SceneKeyframeListResponse(BaseModel):
    """Schema for listing keyframes belonging to a scene."""
    keyframes: List[SceneKeyframeResponse]
    total: int


class SceneKeyframeCreate(BaseModel):
    """Input schema for creating a new keyframe version for a scene.

    ``version`` must be a positive integer (>= 1) and unique per scene.
    ``file_path`` is a relative, traversal-free path under the asset root;
    it is validated here and never resolved on disk. ``is_primary`` defaults
    to False; promoting to primary is handled transactionally by the CRUD
    layer.
    """

    version: int = Field(..., ge=1, description="Positive integer version (>= 1)")
    file_path: str = Field(..., min_length=1, description="Relative path to the keyframe image")
    is_primary: bool = Field(default=False, description="Whether this is the primary keyframe")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: str) -> str:
        return _validate_relative_file_path(v)


class SceneKeyframeUpdate(BaseModel):
    """Schema for updating an existing keyframe. All fields are optional.

    Setting ``is_primary`` to True is handled transactionally by the CRUD
    layer to preserve the at-most-one-primary invariant per scene.
    """

    version: Optional[int] = Field(None, ge=1)
    file_path: Optional[str] = Field(None, min_length=1)
    is_primary: Optional[bool] = None

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _validate_relative_file_path(v)


# ---------------------------------------------------------------------------
# Scene Keyframe Generation Schemas (Milestone 05F-3A)
# ---------------------------------------------------------------------------

class SceneKeyframeGenerateRequest(BaseModel):
    """Request body for generating a scene keyframe via image AI.

    ``prompt_override`` optionally replaces the auto-built scene prompt.
    ``use_reference_images`` controls whether character/environment reference
    images are included as input to the provider.
    """

    prompt_override: Optional[str] = Field(
        None, max_length=4000,
        description="Override the auto-generated scene prompt",
    )
    use_reference_images: bool = Field(
        default=True,
        description="Include character/environment reference images if available",
    )
    size: str = Field(
        default="1024x1536",
        description="Image size: 1024x1024, 1024x1536, or 1536x1024",
    )

    @field_validator("size")
    @classmethod
    def _validate_size(cls, v: str) -> str:
        allowed = {"1024x1024", "1024x1536", "1536x1024"}
        if v not in allowed:
            raise ValueError(f"size must be one of {sorted(allowed)}")
        return v


class SceneKeyframeGenerateResponse(BaseModel):
    """Response returned after generating a scene keyframe."""

    keyframe: SceneKeyframeResponse
    prompt_used: str
    provider: str


class SceneKeyframeGenerateListResponse(BaseModel):
    """Placeholder for future batch generation response."""

    keyframes: List[SceneKeyframeResponse]
    total: int


# Shared status type for scene videos: the model CHECK constraint allows only
# 'pending' | 'generating' | 'completed' | 'failed'. Using Literal surfaces a
# 422 before hitting the database, which is friendlier than the 500 a CHECK
# violation would produce.
VideoStatus = Literal["pending", "generating", "completed", "failed"]


# ---------------------------------------------------------------------------
# Scene Video Schemas (Milestone 05F-4A)
# ---------------------------------------------------------------------------

class SceneVideoCreate(BaseModel):
    """Schema for creating a new video version for a scene.

    ``version`` must be a positive integer (>= 1) and unique per scene.
    ``file_path`` is a relative, traversal-free path under the asset root;
    it is validated here and never resolved on disk. ``is_primary`` defaults
    to False; promoting to primary is handled transactionally by the CRUD
    layer.
    """

    version: int = Field(..., ge=1, description="Positive integer version (>= 1)")
    file_path: str = Field(..., min_length=1, description="Relative path to the video")
    duration_seconds: Optional[int] = Field(None, ge=0, description="Video duration in seconds")
    status: VideoStatus = Field(default="pending", description="Video lifecycle status")
    is_primary: bool = Field(default=False, description="Whether this is the primary video")

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: str) -> str:
        return _validate_relative_file_path(v)


class SceneVideoUpdate(BaseModel):
    """Schema for updating an existing video. All fields are optional.

    Setting ``is_primary`` to True is handled transactionally by the CRUD
    layer to preserve the at-most-one-primary invariant per scene.
    """

    version: Optional[int] = Field(None, ge=1)
    file_path: Optional[str] = Field(None, min_length=1)
    duration_seconds: Optional[int] = Field(None, ge=0)
    status: Optional[VideoStatus] = None
    is_primary: Optional[bool] = None

    @field_validator("file_path")
    @classmethod
    def _validate_file_path(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _validate_relative_file_path(v)


class SceneVideoResponse(BaseModel):
    """Schema returned to the client for a single scene video."""

    id: int
    scene_id: int
    version: int
    file_path: str
    duration_seconds: Optional[int] = None
    status: str
    is_primary: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SceneVideoListResponse(BaseModel):
    """Schema for listing videos belonging to a scene."""

    videos: List[SceneVideoResponse]
    total: int
# ---------------------------------------------------------------------------
# Video Generation Job Schemas (Milestone 05F-4D-A)
# ---------------------------------------------------------------------------


class VideoGenerationJobStatus(str, Enum):
    PENDING = "pending"
    SUBMITTING = "submitting"
    SUBMISSION_UNKNOWN = "submission_unknown"
    GENERATING = "generating"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class VideoGenerationJobBase(BaseModel):
    provider: str = Field(default="mock", min_length=1, max_length=50)
    model_id: Optional[str] = Field(None, max_length=100)
    prompt: str = Field(..., min_length=1, description="Generation prompt")
    max_retries: int = Field(default=3, ge=0, description="Maximum automatic retries")
    idempotency_key: Optional[str] = Field(None, max_length=64, description="Optional idempotency key")


class VideoGenerationJobCreate(VideoGenerationJobBase):
    """Schema for creating a new video generation job."""
    pass


class VideoGenerationJobUpdate(BaseModel):
    """Schema for updating permitted job fields."""
    status: Optional[VideoGenerationJobStatus] = None
    provider_job_id: Optional[str] = Field(None, max_length=255)
    attempt_count: Optional[int] = Field(None, ge=0)
    automatic_retry_count: Optional[int] = Field(None, ge=0)
    manual_retry_count: Optional[int] = Field(None, ge=0)
    available_at: Optional[datetime] = None
    error_message: Optional[str] = None
    scene_video_id: Optional[int] = None


class VideoGenerationJobResponse(BaseModel):
    """Schema returned to the client for a single video generation job."""
    id: int
    scene_id: int
    provider: str
    model_id: Optional[str]
    prompt: str
    provider_job_id: Optional[str]
    status: VideoGenerationJobStatus
    attempt_count: int
    automatic_retry_count: int
    max_retries: int
    manual_retry_count: int
    available_at: datetime
    fencing_token: int
    error_message: Optional[str]
    scene_video_id: Optional[int]
    idempotency_key: Optional[str]
    payload_fingerprint: Optional[str]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class VideoGenerationJobListResponse(BaseModel):
    """Schema for paginated video generation job listing."""
    jobs: List[VideoGenerationJobResponse] = Field(default_factory=list)
    total: int
