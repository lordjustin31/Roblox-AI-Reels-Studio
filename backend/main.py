from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Query, status, UploadFile, File, Form, Response
from fastapi.responses import JSONResponse, FileResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from typing import Optional, List
import io
import logging
import os
import uuid

try:
    from . import models, schemas, crud, database, storage, storage_audit, config
    from .ai import (
        init_ai_client,
        shutdown_ai_client,
        get_ai_client,
    )
    from .ai.exceptions import AIConfigurationError, AIError
    from .ai.story_generator import (
        StoryGenerationRequest,
        StoryGenerationResponse,
        generate_story,
    )
    from .ai.asset_extractor import (
        AssetExtractionRequest,
        AssetExtractionResponse,
        extract_assets,
    )
    from .ai.image_config import image_settings
    from .ai.image_provider import get_image_provider, ImageProviderError
    from .ai.prompt_builder import build_scene_keyframe_prompt, collect_reference_images
except ImportError:
    import models, schemas, crud, database, storage, storage_audit, config
    from ai import (
        init_ai_client,
        shutdown_ai_client,
        get_ai_client,
    )
    from ai.exceptions import AIConfigurationError, AIError
    from ai.story_generator import (
        StoryGenerationRequest,
        StoryGenerationResponse,
        generate_story,
    )
    from ai.asset_extractor import (
        AssetExtractionRequest,
        AssetExtractionResponse,
        extract_assets,
    )
    from ai.image_config import image_settings
    from ai.image_provider import get_image_provider, ImageProviderError
    from ai.prompt_builder import build_scene_keyframe_prompt, collect_reference_images


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: initialize AI client on startup, close on shutdown.

    Missing AI_API_KEY does not prevent startup; existing APIs continue working.
    """
    init_ai_client()
    yield
    await shutdown_ai_client()


# Initialize database tables and indexes on startup.
# Uses init_db() so the composite-key index for association tables is created
# idempotently even on a pre-existing stories table.
database.init_db()

app = FastAPI(
    title="Roblox AI Reels Studio",
    description="AI-powered Roblox storytelling video production platform",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/")
def root():
    return {
        "message": "Roblox AI Reels Studio API is running!",
        "status": "online"
    }


# ---------------------------------------------------------------------------
# Global AI error handler
# ---------------------------------------------------------------------------
import logging as _logging

_ai_logger = _logging.getLogger("ai.endpoint")
_video_logger = _logging.getLogger("video.endpoint")


@app.exception_handler(AIError)
async def ai_error_handler(request, exc: AIError):
    """Convert AI layer exceptions into FastAPI HTTP responses.

    Maps each AIError subclass's status_code to an HTTP status. The message
    is a sanitized user-facing string -- no credentials, headers, or raw
    provider details are leaked.
    """
    _ai_logger.warning(
        "AI exception handler: exc_type=%s status_code=%d stage=endpoint",
        type(exc).__name__,
        exc.status_code,
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message},
    )


@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "application": "Roblox AI Reels Studio"
    }


@app.get("/api/ai/health")
async def ai_health_check():
    """Return AI provider health status.

    Never exposes API keys or raw upstream error responses.
    Existing application APIs continue working regardless of AI configuration.
    """
    try:
        client = get_ai_client()
    except AIConfigurationError as exc:
        return {
            "status": "unconfigured",
            "provider": "omniroute",
            "detail": exc.message,
        }
    health = await client.health_check()
    return {
        "status": health.status,
        "provider": health.provider,
        "detail": health.detail,
    }


@app.post(
    "/api/ai/generate-story",
    response_model=StoryGenerationResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate a story from a premise",
    description=(
        "Generates a structured story with scenes from a user premise using "
        "the OmniRoute AI provider. No database records are created; project "
        "association is handled by the separate save endpoint. No project_id "
        "is required for generation."
    ),
    response_description="The generated story with its scenes.",
)
async def generate_story_endpoint(
    request: StoryGenerationRequest,
) -> StoryGenerationResponse:
    """Generate a story with scenes from a premise.

    - **premise**: User's story premise (1-2000 characters).
    - **language**: Dialogue language: en | fil | mixed (default: en).
    - **target_duration_seconds**: Target total duration (30-300 seconds, default: 60).
    - **scene_count**: Number of scenes to generate (5-8, default: 6).

    Returns the validated story title, hook, theme, language, estimated
    duration, and scene list. Generation failures map to HTTP errors based on
    the underlying AI exception type.
    """
    return await generate_story(request)


@app.post(
    "/api/ai/extract-assets",
    response_model=AssetExtractionResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract reusable assets from a story",
    description=(
        "Analyzes a story's scenes using the OmniRoute AI provider to identify "
        "reusable characters and environments. Returns transient proposals "
        "with backend-computed duplicate detection and scene ID filtering. "
        "No database records are created."
    ),
    response_description="Validated asset proposals with duplicate detection results.",
)
async def extract_assets_endpoint(
    request: AssetExtractionRequest,
    db: Session = Depends(database.get_db),
) -> AssetExtractionResponse:
    """Extract character and environment proposals from a story.

    - **story_id**: ID of the story to analyze (required).

    Returns validated proposals with backend-computed fields:
    - ``is_duplicate``: whether the asset name matches an existing project asset.
    - ``existing_asset_id``: ID of the matching existing asset, if any.
    - ``existing_asset_name``: Name of the matching existing asset, if any.
    - ``scene_ids``: filtered to only include valid scene IDs from this story.

    Invalid or foreign scene IDs are silently dropped. Empty scene_ids lists
    are allowed. Stories with no scenes return empty scene_ids arrays.

    Raises HTTP 404 if the story does not exist. AI errors map to HTTP errors
    based on the underlying AI exception type.
    """
    try:
        return await extract_assets(request, db)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


# ---------------------------------------------------------------------------
# Project Management Endpoints (under /api/projects)
# ---------------------------------------------------------------------------

@app.post(
    "/api/projects",
    response_model=schemas.ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new project",
)
def create_project_endpoint(
    project: schemas.ProjectCreate,
    db: Session = Depends(database.get_db),
):
    """Create a new project.

    - **title**: Project title (1-255 characters)
    - **description**: Optional project description (max 2000 characters)
    - **status**: One of planning, draft, in_progress, completed (default: planning)
    - **duration**: Project duration in seconds (default: 0)
    """
    return crud.create_project(db=db, project=project)


@app.get(
    "/api/projects",
    response_model=schemas.ProjectListResponse,
    summary="List all projects",
)
def list_projects_endpoint(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of projects.

    - **skip**: Number of records to skip (default: 0)
    - **limit**: Maximum number of records to return (default: 100, max: 1000)
    """
    if limit > 1000:
        limit = 1000
    projects = crud.get_projects(db=db, skip=skip, limit=limit)
    total = db.query(models.Project).count()
    return {"projects": projects, "total": total}


@app.get(
    "/api/projects/{project_id}",
    response_model=schemas.ProjectResponse,
    summary="Get a project by ID",
)
def get_project_endpoint(
    project_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve a single project by its ID.

    - **project_id**: The unique identifier of the project
    """
    db_project = crud.get_project(db=db, project_id=project_id)
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with id {project_id} not found",
        )
    return db_project


@app.put(
    "/api/projects/{project_id}",
    response_model=schemas.ProjectResponse,
    summary="Update a project by ID",
)
def update_project_endpoint(
    project_id: int,
    project_update: schemas.ProjectUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an existing project. Only provided fields are modified.

    - **project_id**: The unique identifier of the project
    - **title**, **description**, **status**, **duration**: Optional fields to update
    """
    db_project = crud.update_project(
        db=db, project_id=project_id, project_update=project_update
    )
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with id {project_id} not found",
        )
    return db_project


@app.delete(
    "/api/projects/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a project by ID",
)
def delete_project_endpoint(
    project_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a project by its ID.

    - **project_id**: The unique identifier of the project to delete
    """
    success = crud.delete_project(db=db, project_id=project_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with id {project_id} not found",
        )
    return None


# ---------------------------------------------------------------------------
# Story Management Endpoints (under /api/stories)
# ---------------------------------------------------------------------------


@app.post(
    "/api/stories",
    response_model=schemas.StoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new story",
)
def create_story_endpoint(
    story: schemas.StoryCreate,
    db: Session = Depends(database.get_db),
):
    """Create a new story linked to a project.

    - **project_id**: ID of the parent project
    - **title**: Story title (1-255 characters)
    - **hook**: Optional one-sentence story hook
    - **theme**: Optional story theme/tone (max 100 characters)
    - **language**: Primary dialogue language (default: en)
    - **status**: Story status (default: draft)
    - **estimated_duration_seconds**: Target story duration in seconds
    """
    try:
        return crud.create_story(db=db, story=story)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Parent project not found or story could not be created",
        )


@app.post(
    "/api/stories/save-generated",
    response_model=schemas.StoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save a reviewed generated story with its scenes",
    description=(
        "Saves a user-reviewed generated story and all its scenes into SQLite. "
        "Validates that the referenced project exists, then persists the story "
        "and scenes in a single transaction (rollback on any failure). "
        "Does NOT call the AI provider."
    ),
    response_description="The saved story with its scenes and database IDs.",
)
def save_generated_story_endpoint(
    request: schemas.StorySaveRequest,
    db: Session = Depends(database.get_db),
):
    """Save a reviewed story and its scenes linked to a project.

    - **project_id**: ID of the parent project (must exist, else 404)
    - **title**: Story title (1-255 characters)
    - **hook**, **theme**, **language**, **status**, **estimated_duration_seconds**: Story metadata
    - **scenes**: Ordered list of scenes (scene_number 1-8, order_index >= 0)

    Returns the created Story with its Scenes and database IDs. On any database
    failure the entire transaction is rolled back, so no partial story is persisted.
    """
    return crud.save_generated_story(
        db=db,
        project_id=request.project_id,
        story_data=request,
    )


@app.get(
    "/api/stories",
    response_model=schemas.StoryListResponse,
    summary="List stories",
)
def list_stories_endpoint(
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of stories.

    - **skip**: Number of records to skip (default: 0)
    - **limit**: Maximum number of records to return (default: 100)
    - **project_id**: Optional filter by parent project ID
    """
    if limit > 1000:
        limit = 1000
    stories = crud.get_stories(db=db, skip=skip, limit=limit, project_id=project_id)
    total = crud.count_stories(db=db, project_id=project_id)
    return {"stories": stories, "total": total}


@app.get(
    "/api/stories/{story_id}",
    response_model=schemas.StoryResponse,
    summary="Get a story by ID",
)
def get_story_endpoint(
    story_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve a single story by its ID, including its scenes.

    - **story_id**: The unique identifier of the story
    """
    db_story = crud.get_story(db=db, story_id=story_id)
    if not db_story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    return db_story


@app.put(
    "/api/stories/{story_id}",
    response_model=schemas.StoryResponse,
    summary="Update a story by ID",
)
def update_story_endpoint(
    story_id: int,
    story_update: schemas.StoryUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an existing story. Only provided fields are modified.

    - **story_id**: The unique identifier of the story
    - **title**, **hook**, **theme**, **language**, **status**, **estimated_duration_seconds**: Optional fields to update
    """
    try:
        db_story = crud.update_story(
            db=db, story_id=story_id, story_update=story_update
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Story could not be updated due to a constraint violation",
        )
    if not db_story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    return db_story


@app.delete(
    "/api/stories/{story_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a story by ID",
)
def delete_story_endpoint(
    story_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a story by its ID. Associated scenes are cascade-deleted.

    - **story_id**: The unique identifier of the story to delete
    """
    try:
        success = crud.delete_story(db=db, story_id=story_id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Story could not be deleted due to a constraint violation",
        )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    return None


@app.post(
    "/api/scenes",
    response_model=schemas.SceneResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new scene",
)
def create_scene_endpoint(
    scene: schemas.SceneCreate,
    db: Session = Depends(database.get_db),
):
    """Create a new scene linked to a story."""
    try:
        return crud.create_scene(db=db, scene=scene)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Parent story not found or scene_number/order_index already exists",
        )


@app.get(
    "/api/scenes",
    response_model=schemas.SceneListResponse,
    summary="List scenes",
)
def list_scenes_endpoint(
    skip: int = 0,
    limit: int = 100,
    story_id: Optional[int] = None,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of scenes ordered by order_index."""
    if limit > 1000:
        limit = 1000
    scenes = crud.get_scenes(db=db, skip=skip, limit=limit, story_id=story_id)
    total = crud.count_scenes(db=db, story_id=story_id)
    return {"scenes": scenes, "total": total}


@app.get(
    "/api/scenes/{scene_id}",
    response_model=schemas.SceneResponse,
    summary="Get a scene by ID",
)
def get_scene_endpoint(
    scene_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve a single scene by its ID."""
    db_scene = crud.get_scene(db=db, scene_id=scene_id)
    if not db_scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    return db_scene


@app.put(
    "/api/scenes/{scene_id}",
    response_model=schemas.SceneResponse,
    summary="Update a scene by ID",
)
def update_scene_endpoint(
    scene_id: int,
    scene_update: schemas.SceneUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an existing scene. Only provided fields are modified."""
    try:
        db_scene = crud.update_scene(
            db=db, scene_id=scene_id, scene_update=scene_update
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Scene could not be updated due to a constraint violation",
        )
    if not db_scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    return db_scene


@app.delete(
    "/api/scenes/{scene_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a scene by ID",
)
def delete_scene_endpoint(
    scene_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a scene by its ID."""
    try:
        success = crud.delete_scene(db=db, scene_id=scene_id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Scene could not be deleted due to a constraint violation",
        )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    return None


@app.post(
    "/api/scenes/reorder",
    response_model=List[schemas.SceneResponse],
    status_code=status.HTTP_200_OK,
    summary="Reorder scenes within a story",
)
def reorder_scenes_endpoint(
    reorder_request: schemas.SceneReorderRequest,
    db: Session = Depends(database.get_db),
):
    """Reorder scenes within a story by assigning new sequential positions."""
    try:
        story = crud.get_story(db=db, story_id=reorder_request.story_id)
        if not story:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Story with id {reorder_request.story_id} not found",
            )
        return crud.reorder_scenes(
            db=db,
            story_id=reorder_request.story_id,
            scene_ids=reorder_request.scene_ids,
        )
    except ValueError as ve:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(ve),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Scene reorder failed due to a constraint violation",
        )



# ---------------------------------------------------------------------------
# Character Management Endpoints (under /api/characters)
# ---------------------------------------------------------------------------


@app.post(
    "/api/characters",
    response_model=schemas.CharacterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new character",
)
def create_character_endpoint(
    character: schemas.CharacterCreate,
    db: Session = Depends(database.get_db),
):
    """Create a new character linked to a project.

    - **project_id**: ID of the parent project (must exist, else 409)
    - **name**: Character name (1-255 characters)
    - **description**: Optional character description
    - **visual_description**: Optional visual description for image generation
    - **status**: active | archived (default: active)
    """
    try:
        return crud.create_character(db=db, character=character)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Parent project not found or character could not be created",
        )


@app.get(
    "/api/characters",
    response_model=schemas.CharacterListResponse,
    summary="List characters",
)
def list_characters_endpoint(
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
    status_filter: Optional[str] = None,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of characters.

    - **skip**: Number of records to skip (default: 0)
    - **limit**: Maximum number of records to return (default: 100, max: 1000)
    - **project_id**: Optional filter by parent project ID
    - **status**: Optional filter by asset status (active | archived)
    """
    if limit > 1000:
        limit = 1000
    characters = crud.get_characters(
        db=db, skip=skip, limit=limit, project_id=project_id, status=status_filter
    )
    total = crud.count_characters(db=db, project_id=project_id, status=status_filter)
    return {"characters": characters, "total": total}


@app.get(
    "/api/characters/{character_id}",
    response_model=schemas.CharacterResponse,
    summary="Get a character by ID",
)
def get_character_endpoint(
    character_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve a single character by its ID, including its references."""
    db_character = crud.get_character(db=db, character_id=character_id)
    if not db_character:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character with id {character_id} not found",
        )
    return db_character


@app.put(
    "/api/characters/{character_id}",
    response_model=schemas.CharacterResponse,
    summary="Update a character by ID",
)
def update_character_endpoint(
    character_id: int,
    character_update: schemas.CharacterUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an existing character. Only provided fields are modified."""
    try:
        db_character = crud.update_character(
            db=db, character_id=character_id, character_update=character_update
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Character could not be updated due to a constraint violation",
        )
    if not db_character:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character with id {character_id} not found",
        )
    return db_character


@app.delete(
    "/api/characters/{character_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a character by ID",
)
def delete_character_endpoint(
    character_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a character by its ID. References cascade-delete."""
    try:
        success = crud.delete_character(db=db, character_id=character_id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Character could not be deleted due to a constraint violation",
        )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character with id {character_id} not found",
        )


# ---------------------------------------------------------------------------
# Character Reference Endpoints
# ---------------------------------------------------------------------------

_CHUNK_SIZE = 64 * 1024


async def _read_upload_with_limit(upload: UploadFile) -> bytes:
    """Read an UploadFile in chunks, enforcing ``max_upload_bytes``."""
    max_bytes = config.settings.max_upload_bytes
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded file exceeds the maximum allowed size of {max_bytes} bytes",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_video_upload_with_limit(upload: UploadFile) -> bytes:
    """Read an UploadFile in chunks, enforcing ``max_video_upload_bytes``.

    Separate from ``_read_upload_with_limit`` so video uploads can use a
    different (typically larger) size limit than image uploads without
    affecting image behavior.
    """
    max_bytes = config.settings.max_video_upload_bytes
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Uploaded file exceeds the maximum allowed size of {max_bytes} bytes",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _next_reference_version(db: Session, model, parent_id: int) -> int:
    """Return the next positive version for an asset's references (server-side)."""
    parent_column = (
        model.character_id if model is models.CharacterReference else model.environment_id
    )
    max_version = (
        db.query(model.version)
        .filter(parent_column == parent_id)
        .order_by(model.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1


def _store_reference_image(
    *,
    db: Session,
    project_id: int,
    asset_type: str,
    asset_id: int,
    file_bytes: bytes,
):
    """Validate, store, and record an uploaded reference image.

    On any failure after the file is written, rolls back and deletes only the
    exact file created by this request.
    """
    ext, _mime = storage.validate_image_bytes(file_bytes)
    if asset_type == storage.ASSET_CHARACTER:
        model = models.CharacterReference
    else:
        model = models.EnvironmentReference
    version = _next_reference_version(db, model, asset_id)
    relative_path = storage.build_relative_path(
        project_id=project_id,
        asset_type=asset_type,
        asset_id=asset_id,
        version=version,
        extension=ext,
    )
    storage.save_image(file_bytes, relative_path)

    try:
        if asset_type == storage.ASSET_CHARACTER:
            reference = crud.create_character_reference(
                db=db,
                character_id=asset_id,
                reference=schemas.CharacterReferenceCreate(
                    version=version, file_path=relative_path, is_primary=False
                ),
            )
        else:
            reference = crud.create_environment_reference(
                db=db,
                environment_id=asset_id,
                reference=schemas.EnvironmentReferenceCreate(
                    version=version, file_path=relative_path, is_primary=False
                ),
            )
        return reference
    except Exception:
        db.rollback()
        try:
            storage.delete_file(relative_path)
        except Exception as cleanup_exc:  # pragma: no cover - best effort
            logging.getLogger(__name__).warning(
                "Failed to clean up orphaned reference file %s: %s",
                relative_path,
                cleanup_exc,
            )
        raise


def _delete_reference_with_file(db: Session, reference) -> None:
    """Delete a reference's stored file, then its database row.

    Deletion order: file first, then DB row.

    Rationale: if the DB delete fails after the file is gone, the row points at
    a missing file — the file-serving endpoint already returns 404 for missing
    files, and a retried DELETE succeeds because ``delete_file`` returns False
    for an absent file. The reverse order (DB first, file second) would leave
    permanently orphaned files on filesystem failure, which nothing cleans up.

    Limitations: SQLite and the filesystem are not one atomic transaction. A
    crash between the two steps can leave a row pointing at a missing file
    (self-heals on retry) — never an orphaned file with no row.

    Unsafe stored paths (absolute, traversal, escaping the storage root) are
    never followed: file deletion is skipped and only the DB row is removed.
    Missing physical files do not block record deletion.
    """
    file_path = getattr(reference, "file_path", None)
    if file_path:
        try:
            resolved = storage.resolve_relative_path(file_path)
        except storage.InvalidAssetPathError:
            # Stored path is unsafe; never delete outside the storage root.
            # Still remove the DB row so the unsafe path cannot be served.
            resolved = None
        # resolve_relative_path() already resolves symlinks and enforces
        # containment inside the storage root, so `resolved` cannot point
        # outside it. is_file() excludes directories (never recursive delete).
        if resolved is not None and resolved.is_file():
            try:
                storage.delete_file(file_path)
            except OSError as exc:
                # Filesystem failure: keep the DB row so the record still
                # points at the (still-present) file and the client can retry.
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Reference file could not be deleted; record was preserved",
                ) from exc
    crud_delete = (
        crud.delete_character_reference
        if isinstance(reference, models.CharacterReference)
        else crud.delete_environment_reference
    )
    if not crud_delete(db=db, reference_id=reference.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reference not found",
        )


@app.post(
    "/api/characters/{character_id}/references",
    response_model=schemas.CharacterReferenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a character reference",
)
def create_character_reference_endpoint(
    character_id: int,
    reference: schemas.CharacterReferenceCreate,
    db: Session = Depends(database.get_db),
):
    """Create a reference image version for a character.

    - **character_id**: ID of the parent character (must exist)
    - **version**: Positive integer version (>= 1, unique per character)
    - **file_path**: Relative path to the reference image
    - **is_primary**: Whether this is the primary reference (default: False)
    """
    parent = crud.get_character(db=db, character_id=character_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent character with id {character_id} not found",
        )
    try:
        return crud.create_character_reference(
            db=db, character_id=character_id, reference=reference
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be created due to a constraint violation (version may already exist)",
        )


@app.post(
    "/api/characters/{character_id}/references/upload",
    response_model=schemas.CharacterReferenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a character reference image",
)
async def upload_character_reference_endpoint(
    character_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(database.get_db),
):
    """Upload a reference image for a character (multipart/form-data).

    The server assigns the next version; clients cannot supply file paths or
    versions. Only PNG/JPEG/WebP images up to ``max_upload_bytes`` are accepted.
    """
    parent = crud.get_character(db=db, character_id=character_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent character with id {character_id} not found",
        )
    file_bytes = await _read_upload_with_limit(file)
    try:
        return _store_reference_image(
            db=db,
            project_id=parent.project_id,
            asset_type=storage.ASSET_CHARACTER,
            asset_id=character_id,
            file_bytes=file_bytes,
        )
    except storage.InvalidImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be created due to a version conflict",
        )


@app.get(
    "/api/characters/{character_id}/references",
    response_model=List[schemas.CharacterReferenceResponse],
    summary="List character references",
)
def list_character_references_endpoint(
    character_id: int,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of a character's references ordered by version."""
    parent = crud.get_character(db=db, character_id=character_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent character with id {character_id} not found",
        )
    if limit > 1000:
        limit = 1000
    return crud.get_character_references(
        db=db, character_id=character_id, skip=skip, limit=limit
    )


@app.put(
    "/api/character-references/{reference_id}",
    response_model=schemas.CharacterReferenceResponse,
    summary="Update a character reference",
)
def update_character_reference_endpoint(
    reference_id: int,
    reference_update: schemas.CharacterReferenceUpdate,
    db: Session = Depends(database.get_db),
):
    """Update a character reference. Only provided fields are modified."""
    try:
        db_reference = crud.update_character_reference(
            db=db, reference_id=reference_id, reference_update=reference_update
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be updated due to a constraint violation",
        )
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference with id {reference_id} not found",
        )
    return db_reference


@app.delete(
    "/api/character-references/{reference_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a character reference",
)
def delete_character_reference_endpoint(
    reference_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a character reference and its stored image file.

    Returns 404 when the record does not exist. The physical file is removed
    only when its stored path resolves safely inside the asset storage root;
    unsafe paths and missing files never block record deletion.
    """
    db_reference = crud.get_character_reference(db=db, reference_id=reference_id)
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference with id {reference_id} not found",
        )
    try:
        _delete_reference_with_file(db=db, reference=db_reference)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be deleted due to a constraint violation",
        )
    return None


@app.get(
    "/api/character-references/{reference_id}/file",
    summary="Serve a character reference image file",
)
def serve_character_reference_file_endpoint(
    reference_id: int,
    db: Session = Depends(database.get_db),
):
    """Serve the stored image bytes for a character reference.

    The filesystem path is resolved exclusively from the stored ``file_path``
    through ``storage.resolve_relative_path``, which enforces containment
    inside the configured storage root. Unsafe or missing files return 404;
    no absolute server paths are exposed.
    """
    db_reference = crud.get_character_reference(db=db, reference_id=reference_id)
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference with id {reference_id} not found",
        )
    try:
        resolved = storage.resolve_relative_path(db_reference.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference file for id {reference_id} not found",
        )
    if not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference file for id {reference_id} not found",
        )
    try:
        media_type = storage.media_type_for_path(db_reference.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character reference file for id {reference_id} not found",
        )
    return FileResponse(path=str(resolved), media_type=media_type)



# ---------------------------------------------------------------------------
# Environment Management Endpoints (under /api/environments)
# ---------------------------------------------------------------------------


@app.post(
    "/api/environments",
    response_model=schemas.EnvironmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new environment",
)
def create_environment_endpoint(
    environment: schemas.EnvironmentCreate,
    db: Session = Depends(database.get_db),
):
    """Create a new environment linked to a project.

    - **project_id**: ID of the parent project (must exist, else 409)
    - **name**: Environment name (1-255 characters)
    - **description**: Optional environment description
    - **visual_description**: Optional visual description for image generation
    - **status**: active | archived (default: active)
    """
    try:
        return crud.create_environment(db=db, environment=environment)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Parent project not found or environment could not be created",
        )


@app.get(
    "/api/environments",
    response_model=schemas.EnvironmentListResponse,
    summary="List environments",
)
def list_environments_endpoint(
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
    status_filter: Optional[str] = None,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of environments.

    - **skip**: Number of records to skip (default: 0)
    - **limit**: Maximum number of records to return (default: 100, max: 1000)
    - **project_id**: Optional filter by parent project ID
    - **status**: Optional filter by asset status (active | archived)
    """
    if limit > 1000:
        limit = 1000
    environments = crud.get_environments(
        db=db, skip=skip, limit=limit, project_id=project_id, status=status_filter
    )
    total = crud.count_environments(db=db, project_id=project_id, status=status_filter)
    return {"environments": environments, "total": total}


@app.get(
    "/api/environments/{environment_id}",
    response_model=schemas.EnvironmentResponse,
    summary="Get an environment by ID",
)
def get_environment_endpoint(
    environment_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve a single environment by its ID, including its references."""
    db_environment = crud.get_environment(db=db, environment_id=environment_id)
    if not db_environment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment with id {environment_id} not found",
        )
    return db_environment


@app.put(
    "/api/environments/{environment_id}",
    response_model=schemas.EnvironmentResponse,
    summary="Update an environment by ID",
)
def update_environment_endpoint(
    environment_id: int,
    environment_update: schemas.EnvironmentUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an existing environment. Only provided fields are modified."""
    try:
        db_environment = crud.update_environment(
            db=db,
            environment_id=environment_id,
            environment_update=environment_update,
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Environment could not be updated due to a constraint violation",
        )
    if not db_environment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment with id {environment_id} not found",
        )
    return db_environment


@app.delete(
    "/api/environments/{environment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an environment by ID",
)
def delete_environment_endpoint(
    environment_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete an environment by its ID. References cascade-delete."""
    try:
        success = crud.delete_environment(db=db, environment_id=environment_id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Environment could not be deleted due to a constraint violation",
        )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment with id {environment_id} not found",
        )
    return None



# ---------------------------------------------------------------------------
# Environment Reference Endpoints
# ---------------------------------------------------------------------------


@app.post(
    "/api/environments/{environment_id}/references",
    response_model=schemas.EnvironmentReferenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an environment reference",
)
def create_environment_reference_endpoint(
    environment_id: int,
    reference: schemas.EnvironmentReferenceCreate,
    db: Session = Depends(database.get_db),
):
    """Create a reference image version for an environment.

    - **environment_id**: ID of the parent environment (must exist)
    - **version**: Positive integer version (>= 1, unique per environment)
    - **file_path**: Relative path to the reference image
    - **is_primary**: Whether this is the primary reference (default: False)
    """
    parent = crud.get_environment(db=db, environment_id=environment_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent environment with id {environment_id} not found",
        )
    try:
        return crud.create_environment_reference(
            db=db, environment_id=environment_id, reference=reference
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be created due to a constraint violation (version may already exist)",
        )


@app.post(
    "/api/environments/{environment_id}/references/upload",
    response_model=schemas.EnvironmentReferenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload an environment reference image",
)
async def upload_environment_reference_endpoint(
    environment_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(database.get_db),
):
    """Upload a reference image for an environment (multipart/form-data).

    The server assigns the next version; clients cannot supply file paths or
    versions. Only PNG/JPEG/WebP images up to ``max_upload_bytes`` are accepted.
    """
    parent = crud.get_environment(db=db, environment_id=environment_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent environment with id {environment_id} not found",
        )
    file_bytes = await _read_upload_with_limit(file)
    try:
        return _store_reference_image(
            db=db,
            project_id=parent.project_id,
            asset_type=storage.ASSET_ENVIRONMENT,
            asset_id=environment_id,
            file_bytes=file_bytes,
        )
    except storage.InvalidImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be created due to a version conflict",
        )


@app.get(
    "/api/environments/{environment_id}/references",
    response_model=List[schemas.EnvironmentReferenceResponse],
    summary="List environment references",
)
def list_environment_references_endpoint(
    environment_id: int,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(database.get_db),
):
    """Retrieve a paginated list of an environment's references ordered by version."""
    parent = crud.get_environment(db=db, environment_id=environment_id)
    if not parent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Parent environment with id {environment_id} not found",
        )
    if limit > 1000:
        limit = 1000
    return crud.get_environment_references(
        db=db, environment_id=environment_id, skip=skip, limit=limit
    )


@app.put(
    "/api/environment-references/{reference_id}",
    response_model=schemas.EnvironmentReferenceResponse,
    summary="Update an environment reference",
)
def update_environment_reference_endpoint(
    reference_id: int,
    reference_update: schemas.EnvironmentReferenceUpdate,
    db: Session = Depends(database.get_db),
):
    """Update an environment reference. Only provided fields are modified."""
    try:
        db_reference = crud.update_environment_reference(
            db=db, reference_id=reference_id, reference_update=reference_update
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be updated due to a constraint violation",
        )
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference with id {reference_id} not found",
        )
    return db_reference


@app.delete(
    "/api/environment-references/{reference_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an environment reference",
)
def delete_environment_reference_endpoint(
    reference_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete an environment reference and its stored image file.

    Returns 404 when the record does not exist. The physical file is removed
    only when its stored path resolves safely inside the asset storage root;
    unsafe paths and missing files never block record deletion.
    """
    db_reference = crud.get_environment_reference(db=db, reference_id=reference_id)
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference with id {reference_id} not found",
        )
    try:
        _delete_reference_with_file(db=db, reference=db_reference)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reference could not be deleted due to a constraint violation",
        )
    return None


@app.get(
    "/api/environment-references/{reference_id}/file",
    summary="Serve an environment reference image file",
)
def serve_environment_reference_file_endpoint(
    reference_id: int,
    db: Session = Depends(database.get_db),
):
    """Serve the stored image bytes for an environment reference.

    The filesystem path is resolved exclusively from the stored ``file_path``
    through ``storage.resolve_relative_path``, which enforces containment
    inside the configured storage root. Unsafe or missing files return 404;
    no absolute server paths are exposed.
    """
    db_reference = crud.get_environment_reference(db=db, reference_id=reference_id)
    if not db_reference:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference with id {reference_id} not found",
        )
    try:
        resolved = storage.resolve_relative_path(db_reference.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference file for id {reference_id} not found",
        )
    if not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference file for id {reference_id} not found",
        )
    try:
        media_type = storage.media_type_for_path(db_reference.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Environment reference file for id {reference_id} not found",
        )
    return FileResponse(path=str(resolved), media_type=media_type)


# ---------------------------------------------------------------------------
# Storage audit & orphan cleanup (05C Task 5)
#
# ACCESS CONTROL LIMITATION: these endpoints have no authentication or
# network-origin restriction in the application. The application does not
# bind itself to loopback; enforcement depends entirely on how uvicorn/a
# reverse proxy is launched. Do not expose this API on an untrusted network.
# Smallest mitigation: bind the server to 127.0.0.1 (or ::1) and/or block
# these routes at the reverse proxy until an auth layer is added.
# Dry-run is the default; deletion requires dry_run=false explicitly.
# ---------------------------------------------------------------------------


@app.get(
    "/api/storage/audit",
    summary="Audit storage for orphan and missing reference files",
)
def storage_audit_endpoint(
    grace_seconds: float = Query(
        storage_audit.DEFAULT_GRACE_SECONDS,
        gt=0,
        allow_inf_nan=False,
        description="Positive, finite grace period in seconds",
    ),
    db: Session = Depends(database.get_db),
):
    """Read-only scan. Returns validated relative paths and generic codes."""
    result = storage_audit.audit_storage(db, grace_seconds=grace_seconds)

    def finding(f):
        return {"path": storage_audit._safe_path(f.path), "reason": f.reason}

    return {
        "orphans": [
            finding(f) for f in result.orphans if f.kind == "orphan"
        ],
        "skipped": [
            finding(f)
            for f in result.orphans + result.skipped
            if f.kind == "skipped"
        ],
        "missing": [finding(f) for f in result.missing],
        "unknown_files": result.unknown_files,
        "skipped_symlinks": result.skipped_symlinks,
        "scanned_files": result.scanned_files,
        "referenced_paths": result.referenced_paths,
        "errors": result.errors,
        "failed": [finding(f) for f in result.failed],
    }


@app.post(
    "/api/storage/cleanup-orphans",
    summary="Preview or delete orphan reference files",
)
def storage_cleanup_orphans_endpoint(
    dry_run: bool = True,
    grace_seconds: float = Query(
        storage_audit.DEFAULT_GRACE_SECONDS,
        gt=0,
        allow_inf_nan=False,
        description="Positive, finite grace period in seconds",
    ),
    db: Session = Depends(database.get_db),
):
    """Delete orphan files only when ``dry_run=false`` is passed explicitly.

    Every candidate is revalidated against the DB and filesystem immediately
    before unlink. Dry runs report candidates in ``would_delete``; only
    successful unlinks are reported in ``deleted``.
    """
    result = storage_audit.cleanup_orphans(
        db, dry_run=dry_run, grace_seconds=grace_seconds
    )
    return {
        "dry_run": result.dry_run,
        "errors": result.errors,
        "deleted": [storage_audit._safe_path(p) for p in result.deleted],
        "would_delete": [
            storage_audit._safe_path(p) for p in result.would_delete
        ],
        "skipped": [
            {"path": storage_audit._safe_path(f.path), "reason": f.reason}
            for f in result.skipped
        ],
        "failed": [
            {"path": storage_audit._safe_path(f.path), "reason": f.reason}
            for f in result.failed
        ],
        "incomplete_audit": result.incomplete_audit,
        "cleanup_aborted": result.cleanup_aborted,
    }


# ---------------------------------------------------------------------------
# Story–Asset Association Endpoints (Milestone 05D)
# ---------------------------------------------------------------------------


def _association_http_error(exc) -> HTTPException:
    """Map a CRUD association error to an HTTPException."""
    if exc.code == "cross_project":
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.message)


@app.get(
    "/api/stories/{story_id}/characters",
    response_model=List[schemas.CharacterResponse],
    summary="List characters associated with a story",
)
def list_story_characters_endpoint(
    story_id: int,
    db: Session = Depends(database.get_db),
):
    """Return the characters associated with a story.

    - **story_id**: The unique identifier of the story
    """
    characters = crud.get_story_characters(db=db, story_id=story_id)
    if characters is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    return characters


@app.post(
    "/api/stories/{story_id}/characters",
    response_model=schemas.StoryAssetAssociationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Associate a character with a story",
)
def associate_character_to_story_endpoint(
    story_id: int,
    link: schemas.StoryCharacterLink,
    db: Session = Depends(database.get_db),
):
    """Associate an existing character with a story.

    - **story_id**: The unique identifier of the story
    - **character_id**: ID of the character to associate (must exist and belong
      to the same project as the story)

    Returns 201 when a new association is created, 200 when the association
    already exists (idempotent). Returns 404 when the story or character is
    missing, and 409 when they belong to different projects.
    """
    try:
        association, created = crud.associate_character_to_story(
            db=db, story_id=story_id, character_id=link.character_id
        )
    except crud.StoryAssetAssociationError as exc:
        raise _association_http_error(exc)
    status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return JSONResponse(
        status_code=status_code,
        content={
            "story_id": association.story_id,
            "project_id": association.project_id,
            "created": created,
        },
    )


@app.delete(
    "/api/stories/{story_id}/characters/{character_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a character association from a story",
)
def remove_character_association_endpoint(
    story_id: int,
    character_id: int,
    db: Session = Depends(database.get_db),
):
    """Remove the association between a story and a character.

    The character itself is NOT deleted. Returns 404 when the story or the
    association does not exist.
    """
    result = crud.remove_character_association(
        db=db, story_id=story_id, character_id=character_id
    )
    if result == "story_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    if result == "association_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Association between story {story_id} and character "
                f"{character_id} not found"
            ),
        )
    return None


@app.get(
    "/api/stories/{story_id}/environments",
    response_model=List[schemas.EnvironmentResponse],
    summary="List environments associated with a story",
)
def list_story_environments_endpoint(
    story_id: int,
    db: Session = Depends(database.get_db),
):
    """Return the environments associated with a story.

    - **story_id**: The unique identifier of the story
    """
    environments = crud.get_story_environments(db=db, story_id=story_id)
    if environments is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    return environments


@app.post(
    "/api/stories/{story_id}/environments",
    response_model=schemas.StoryAssetAssociationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Associate an environment with a story",
)
def associate_environment_to_story_endpoint(
    story_id: int,
    link: schemas.StoryEnvironmentLink,
    db: Session = Depends(database.get_db),
):
    """Associate an existing environment with a story.

    - **story_id**: The unique identifier of the story
    - **environment_id**: ID of the environment to associate (must exist and
      belong to the same project as the story)

    Returns 201 when a new association is created, 200 when the association
    already exists (idempotent). Returns 404 when the story or environment is
    missing, and 409 when they belong to different projects.
    """
    try:
        association, created = crud.associate_environment_to_story(
            db=db, story_id=story_id, environment_id=link.environment_id
        )
    except crud.StoryAssetAssociationError as exc:
        raise _association_http_error(exc)
    status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return JSONResponse(
        status_code=status_code,
        content={
            "story_id": association.story_id,
            "project_id": association.project_id,
            "created": created,
        },
    )


@app.delete(
    "/api/stories/{story_id}/environments/{environment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an environment association from a story",
)
def remove_environment_association_endpoint(
    story_id: int,
    environment_id: int,
    db: Session = Depends(database.get_db),
):
    """Remove the association between a story and an environment.

    The environment itself is NOT deleted. Returns 404 when the story or the
    association does not exist.
    """
    result = crud.remove_environment_association(
        db=db, story_id=story_id, environment_id=environment_id
    )
    if result == "story_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )
    if result == "association_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Association between story {story_id} and environment "
                f"{environment_id} not found"
            ),
        )
    return None


@app.post(
    "/api/stories/{story_id}/assets/approve",
    response_model=schemas.AssetApprovalResponse,
    summary="Approve and persist extracted asset proposals for a story",
    description=(
        "Processes a batch of approved character and environment proposals "
        "for a story. Existing project assets with matching names are reused; "
        "new assets are created only when no match exists. All assets and "
        "story associations are committed in a single transaction."
    ),
    response_description="The approval result with created and reused asset details.",
)
def approve_story_assets_endpoint(
    story_id: int,
    approval: schemas.AssetApprovalRequest,
    response: Response,
    db: Session = Depends(database.get_db),
):
    """Approve and persist extracted asset proposals for a story.

    - **story_id**: The unique identifier of the story (from path)
    - **approval**: The approved asset proposals to create or reuse

    Returns 201 when at least one new asset was created, 200 when all assets
    were reused or the request contained empty lists. Returns 404 when the
    story does not exist, 409 for database constraint conflicts, and 422 for
    duplicate names within the same proposal list.
    """
    result = crud.approve_asset_proposals(
        db=db, story_id=story_id, approval=approval
    )
    response.status_code = (
        status.HTTP_201_CREATED
        if result["created_count"] > 0
        else status.HTTP_200_OK
    )
    return result


# ---------------------------------------------------------------------------
# Scene Asset Casting Endpoints (Milestone 05E-2B)
# ---------------------------------------------------------------------------

def _scene_association_http_error(exc) -> HTTPException:
    """Map a scene casting CRUD error to an HTTPException."""
    if exc.code == "cross_project":
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    if exc.code == "not_linked":
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.message)


@app.get(
    "/api/scenes/{scene_id}/characters",
    response_model=List[schemas.CharacterResponse],
    summary="List characters assigned to a scene",
)
def list_scene_characters_endpoint(
    scene_id: int,
    db: Session = Depends(database.get_db),
):
    """Return the characters assigned to a scene.

    - **scene_id**: The unique identifier of the scene
    """
    characters = crud.get_scene_characters(db=db, scene_id=scene_id)
    if characters is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    return characters


@app.post(
    "/api/scenes/{scene_id}/characters",
    response_model=schemas.SceneAssetAssociationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a character to a scene",
)
def assign_character_to_scene_endpoint(
    scene_id: int,
    link: schemas.SceneCharacterLink,
    db: Session = Depends(database.get_db),
):
    """Assign an existing approved character to a scene.

    - **scene_id**: The unique identifier of the scene
    - **character_id**: ID of the character to assign (must exist, belong to the
      same project, and already be linked to the parent story)

    Returns 201 when a new assignment is created, 200 when the assignment
    already exists (idempotent). Returns 404 when the scene or character is missing,
    and 409 when cross-project or unlinked.
    """
    try:
        association, created = crud.assign_character_to_scene(
            db=db, scene_id=scene_id, character_id=link.character_id
        )
    except crud.StoryAssetAssociationError as exc:
        raise _scene_association_http_error(exc)
    status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return JSONResponse(
        status_code=status_code,
        content={
            "scene_id": association.scene_id,
            "story_id": association.story_id,
            "project_id": association.project_id,
            "created": created,
        },
    )


@app.delete(
    "/api/scenes/{scene_id}/characters/{character_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a character assignment from a scene",
)
def remove_character_assignment_endpoint(
    scene_id: int,
    character_id: int,
    db: Session = Depends(database.get_db),
):
    """Remove the assignment between a scene and a character.

    The character itself is NOT deleted. Returns 404 when the scene or the
    assignment does not exist.
    """
    result = crud.remove_character_from_scene(
        db=db, scene_id=scene_id, character_id=character_id
    )
    if result == "scene_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    if result == "association_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Assignment between scene {scene_id} and character "
                f"{character_id} not found"
            ),
        )
    return None


@app.get(
    "/api/scenes/{scene_id}/environments",
    response_model=List[schemas.EnvironmentResponse],
    summary="List environments assigned to a scene",
)
def list_scene_environments_endpoint(
    scene_id: int,
    db: Session = Depends(database.get_db),
):
    """Return the environments assigned to a scene.

    - **scene_id**: The unique identifier of the scene
    """
    environments = crud.get_scene_environments(db=db, scene_id=scene_id)
    if environments is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    return environments


@app.post(
    "/api/scenes/{scene_id}/environments",
    response_model=schemas.SceneAssetAssociationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign an environment to a scene",
)
def assign_environment_to_scene_endpoint(
    scene_id: int,
    link: schemas.SceneEnvironmentLink,
    db: Session = Depends(database.get_db),
):
    """Assign an existing approved environment to a scene.

    - **scene_id**: The unique identifier of the scene
    - **environment_id**: ID of the environment to assign (must exist, belong to the
      same project, and already be linked to the parent story)

    Returns 201 when a new assignment is created, 200 when the assignment
    already exists (idempotent). Returns 404 when the scene or environment is missing,
    and 409 when cross-project or unlinked.
    """
    try:
        association, created = crud.assign_environment_to_scene(
            db=db, scene_id=scene_id, environment_id=link.environment_id
        )
    except crud.StoryAssetAssociationError as exc:
        raise _scene_association_http_error(exc)
    status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return JSONResponse(
        status_code=status_code,
        content={
            "scene_id": association.scene_id,
            "story_id": association.story_id,
            "project_id": association.project_id,
            "created": created,
        },
    )


@app.delete(
    "/api/scenes/{scene_id}/environments/{environment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an environment assignment from a scene",
)
def remove_environment_assignment_endpoint(
    scene_id: int,
    environment_id: int,
    db: Session = Depends(database.get_db),
):
    """Remove the assignment between a scene and an environment.

    The environment itself is NOT deleted. Returns 404 when the scene or the
    assignment does not exist.
    """
    result = crud.remove_environment_from_scene(
        db=db, scene_id=scene_id, environment_id=environment_id
    )
    if result == "scene_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    if result == "association_not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Assignment between scene {scene_id} and environment "
                f"{environment_id} not found"
            ),
        )
    return None


# ---------------------------------------------------------------------------
# Scene Keyframe Endpoints (Milestone 05F-1)
# ---------------------------------------------------------------------------

@app.post(
    "/api/scenes/{scene_id}/keyframes/upload",
    response_model=schemas.SceneKeyframeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a keyframe image for a scene",
)
async def upload_scene_keyframe_endpoint(
    scene_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(database.get_db),
):
    """Upload a keyframe image for a scene.

    - **scene_id**: ID of the parent scene (must exist)
    - **file**: Image file (PNG/JPEG/WebP, max ``max_upload_bytes``)

    The server assigns the next version number and stores the image under
    ``backend/uploads/project_{project_id}/keyframes/scene_{scene_id}/``.
    """
    scene = crud.get_scene(db=db, scene_id=scene_id)
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )

    file_bytes = await _read_upload_with_limit(file)
    try:
        ext, _mime = storage.validate_image_bytes(file_bytes)
        project_id = scene.story.project_id if scene.story else 0
        relative_path = storage.build_relative_path(
            project_id=project_id,
            asset_type=storage.ASSET_KEYFRAME,
            asset_id=scene_id,
            version=_next_keyframe_version_for_endpoint(db, scene_id),
            extension=ext,
        )
        storage.save_image(file_bytes, relative_path)

        try:
            keyframe = crud.create_scene_keyframe_upload(
                db=db,
                scene_id=scene_id,
                file_path=relative_path,
                is_primary=False,
            )
            return keyframe
        except Exception:
            db.rollback()
            try:
                storage.delete_file(relative_path)
            except Exception:
                pass
            raise
    except storage.InvalidImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Keyframe could not be created due to a version conflict",
        )


@app.post(
    "/api/scenes/{scene_id}/keyframes/generate",
    response_model=schemas.SceneKeyframeGenerateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a scene keyframe via image AI",
    description=(
        "Builds a scene-grounded prompt from the scene description, assigned "
        "characters, environment, and optional reference images, then generates "
        "a keyframe image using the configured image provider (mock by default). "
        "Reuses the existing keyframe storage, versioning, and primary-selection "
        "logic. The image is stored under project_X/keyframes/scene_Y/. "
        "Manual uploads remain fully supported."
    ),
)
async def generate_scene_keyframe_endpoint(
    scene_id: int,
    request: schemas.SceneKeyframeGenerateRequest,
    db: Session = Depends(database.get_db),
):
    """Generate a scene keyframe via image AI.

    - **scene_id**: ID of the parent scene (must exist)
    - **prompt_override**: Optional custom prompt replacing the auto-built one
    - **use_reference_images**: Whether to include character/environment
      reference images (default: True)
    - **size**: Image size: 1024x1024, 1024x1536, or 1536x1024 (default: 1024x1536)

    Returns the created keyframe record, the prompt used, and the provider name.
    """
    scene = crud.get_scene(db=db, scene_id=scene_id)
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )

    project_id = scene.story.project_id if scene.story else 0

    # Fetch assigned characters and environment for prompt context and references.
    characters = crud.get_scene_characters(db, scene_id=scene_id) or []
    environments = crud.get_story_environments(db, story_id=scene.story_id) if scene.story else []
    environment = environments[0] if environments else None

    # Build prompt
    if request.prompt_override:
        prompt = request.prompt_override
    else:
        prompt = build_scene_keyframe_prompt(
            scene=scene,
            characters=characters,
            environment=environment,
        )

    # Collect reference images if requested
    reference_images: list = []
    if request.use_reference_images:
        try:
            reference_images = collect_reference_images(
                characters=characters, environment=environment
            )
        except Exception:
            # Reference images are best-effort; proceed without them.
            reference_images = []

    # Generate image via configured provider
    try:
        provider = get_image_provider()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Image provider not available: {exc}",
        )

    try:
        if reference_images:
            image_bytes = await provider.edit(
                prompt=prompt, reference_images=reference_images, size=request.size
            )
        else:
            image_bytes = await provider.generate(
                prompt=prompt, size=request.size
            )
    except ImageProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Image generation failed: {exc}",
        )

    # Validate generated image bytes match expected extension
    try:
        ext, _mime = storage.validate_image_bytes(image_bytes)
    except storage.InvalidImageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Generated image is invalid: {exc}",
        )

    # Build storage path and save
    relative_path = storage.build_relative_path(
        project_id=project_id,
        asset_type=storage.ASSET_KEYFRAME,
        asset_id=scene_id,
        version=_next_keyframe_version_for_endpoint(db, scene_id),
        extension=ext,
    )

    try:
        storage.save_image(image_bytes, relative_path)
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        )

    try:
        keyframe = crud.create_scene_keyframe_upload(
            db=db,
            scene_id=scene_id,
            file_path=relative_path,
            is_primary=False,
        )
    except IntegrityError:
        db.rollback()
        try:
            storage.delete_file(relative_path)
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Keyframe could not be created due to a version conflict",
        )

    return schemas.SceneKeyframeGenerateResponse(
        keyframe=keyframe,
        prompt_used=prompt,
        provider=image_settings.provider,
    )


def _next_keyframe_version_for_endpoint(db, scene_id: int) -> int:
    """Return the next positive version for a scene's keyframes."""
    max_version = (
        db.query(models.SceneKeyframe.version)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .order_by(models.SceneKeyframe.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1


@app.get(
    "/api/scenes/{scene_id}/keyframes",
    response_model=schemas.SceneKeyframeListResponse,
    summary="List keyframes belonging to a scene",
)
def list_scene_keyframes_endpoint(
    scene_id: int,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(database.get_db),
):
    """Retrieve keyframes for a scene, ordered by version."""
    scene = crud.get_scene(db=db, scene_id=scene_id)
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    if limit > 1000:
        limit = 1000
    keyframes = crud.get_scene_keyframes(db=db, scene_id=scene_id, skip=skip, limit=limit)
    total = crud.count_scene_keyframes(db=db, scene_id=scene_id)
    return {"keyframes": keyframes, "total": total}


@app.put(
    "/api/scene-keyframes/{keyframe_id}/primary",
    response_model=schemas.SceneKeyframeResponse,
    summary="Set a keyframe as primary for its scene",
)
def set_primary_scene_keyframe_endpoint(
    keyframe_id: int,
    db: Session = Depends(database.get_db),
):
    """Set a keyframe as primary. The previous primary is demoted."""
    keyframe = crud.set_primary_scene_keyframe(db=db, keyframe_id=keyframe_id)
    if not keyframe:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe with id {keyframe_id} not found",
        )
    return keyframe


@app.delete(
    "/api/scene-keyframes/{keyframe_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a scene keyframe and its image file",
)
def delete_scene_keyframe_endpoint(
    keyframe_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a keyframe and remove its stored image file."""
    keyframe = crud.get_scene_keyframe(db=db, keyframe_id=keyframe_id)
    if not keyframe:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe with id {keyframe_id} not found",
        )

    file_path = keyframe.file_path
    success = crud.delete_scene_keyframe(db=db, keyframe_id=keyframe_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe with id {keyframe_id} not found",
        )

    # Clean up the stored file
    if file_path:
        try:
            resolved = storage.resolve_relative_path(file_path)
            if resolved.is_file():
                storage.delete_file(file_path)
        except storage.InvalidAssetPathError:
            pass  # Unsafe path; only the DB row was removed

    return None


@app.get(
    "/api/scene-keyframes/{keyframe_id}/file",
    summary="Serve a scene keyframe image file",
)
def serve_scene_keyframe_file_endpoint(
    keyframe_id: int,
    db: Session = Depends(database.get_db),
):
    """Serve the stored image bytes for a scene keyframe."""
    keyframe = crud.get_scene_keyframe(db=db, keyframe_id=keyframe_id)
    if not keyframe:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe with id {keyframe_id} not found",
        )

    try:
        resolved = storage.resolve_relative_path(keyframe.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe file for id {keyframe_id} not found",
        )

    if not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe file for id {keyframe_id} not found",
        )

    try:
        media_type = storage.media_type_for_path(keyframe.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Keyframe file for id {keyframe_id} not found",
        )

    return FileResponse(path=str(resolved), media_type=media_type)


def _next_video_version_for_endpoint(db: Session, scene_id: int) -> int:
    """Return the next positive version for a scene's videos."""
    max_version = (
        db.query(models.SceneVideo.version)
        .filter(models.SceneVideo.scene_id == scene_id)
        .order_by(models.SceneVideo.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1


# ---------------------------------------------------------------------------
# Scene Video Endpoints (Milestone 05F-4B)
# ---------------------------------------------------------------------------


@app.post(
    "/api/scenes/{scene_id}/videos/upload",
    response_model=schemas.SceneVideoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a video file for a scene",
)
async def upload_scene_video_endpoint(
    scene_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(database.get_db),
):
    """Upload a video file for a scene.

    - **scene_id**: ID of the parent scene (must exist)
    - **file**: Video file (MP4 or WebM, max ``max_video_upload_bytes``)

    The server assigns the next version number and stores the video under
    ``backend/uploads/project_{project_id}/videos/video_{scene_id}/``.
    Only MP4 and WebM are supported; extension and container signature are
    both validated.
    """
    scene = crud.get_scene(db=db, scene_id=scene_id)
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )

    file_bytes = await _read_video_upload_with_limit(file)
    try:
        ext, mime = storage.validate_video_bytes(file_bytes)
        project_id = scene.story.project_id if scene.story else 0
        relative_path = storage.build_relative_path(
            project_id=project_id,
            asset_type=storage.ASSET_VIDEO,
            asset_id=scene_id,
            version=_next_video_version_for_endpoint(db, scene_id),
            extension=ext,
        )
        storage.save_file(file_bytes, relative_path)

        try:
            video = crud.create_scene_video_upload(
                db=db,
                scene_id=scene_id,
                file_path=relative_path,
                is_primary=False,
            )
            return video
        except Exception:
            db.rollback()
            try:
                storage.delete_file(relative_path)
            except Exception:
                pass
            raise
    except storage.InvalidVideoError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except storage.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Video could not be created due to a version conflict",
        )


@app.get(
    "/api/scenes/{scene_id}/videos",
    response_model=schemas.SceneVideoListResponse,
    summary="List videos belonging to a scene",
)
def list_scene_videos_endpoint(
    scene_id: int,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(database.get_db),
):
    """Retrieve videos for a scene, ordered by version."""
    scene = crud.get_scene(db=db, scene_id=scene_id)
    if not scene:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scene with id {scene_id} not found",
        )
    if limit > 1000:
        limit = 1000
    videos = crud.get_scene_videos(db=db, scene_id=scene_id, skip=skip, limit=limit)
    total = crud.count_scene_videos(db=db, scene_id=scene_id)
    return {"videos": videos, "total": total}


@app.get(
    "/api/scene-videos/{video_id}",
    response_model=schemas.SceneVideoResponse,
    summary="Get video metadata by ID",
)
def get_scene_video_endpoint(
    video_id: int,
    db: Session = Depends(database.get_db),
):
    """Retrieve metadata for a single video by ID."""
    video = crud.get_scene_video(db=db, video_id=video_id)
    if not video:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video with id {video_id} not found",
        )
    return video


@app.put(
    "/api/scene-videos/{video_id}/primary",
    response_model=schemas.SceneVideoResponse,
    summary="Set a video as primary for its scene",
)
def set_primary_scene_video_endpoint(
    video_id: int,
    db: Session = Depends(database.get_db),
):
    """Set a video as primary. The previous primary is demoted in the same
    transaction."""
    video = crud.set_primary_scene_video(db=db, video_id=video_id)
    if not video:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video with id {video_id} not found",
        )
    return video


@app.delete(
    "/api/scene-videos/{video_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a video and its stored file",
)
def delete_scene_video_endpoint(
    video_id: int,
    db: Session = Depends(database.get_db),
):
    """Delete a video record and its stored file using a quarantine-based
    strategy.

    The physical file is moved to a quarantine location before the database
    record is deleted. If database deletion fails, the file is restored to its
    original location. If restoration fails, both the record and the quarantined
    file are preserved and an explicit recovery error is returned.

    If the database record exists but its physical file is missing, the
    database record is still deleted (no unrelated filesystem error is
    produced).
    """
    video = crud.get_scene_video(db=db, video_id=video_id)
    if not video:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video with id {video_id} not found",
        )

    file_path = video.file_path
    if file_path:
        try:
            resolved = storage.resolve_relative_path(file_path)
        except storage.InvalidAssetPathError:
            # Unsafe stored path: never delete outside the storage root.
            # Preserve the DB record and return a controlled error.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Video file path is unsafe and cannot be deleted; "
                    "database record was preserved"
                ),
            )

        # Move file to quarantine (same filesystem, atomic rename).
        quarantine_dir = resolved.parent / ".quarantine"
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        unique = uuid.uuid4().hex[:12]
        quarantine_path = quarantine_dir / f"video_{video_id}_{unique}{resolved.suffix}"

        if resolved.is_file():
            try:
                os.rename(str(resolved), str(quarantine_path))
            except OSError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        "Video file could not be quarantined; "
                        "database record was preserved"
                    ),
                ) from exc
        else:
            # Physical file is missing. Mark that no quarantine move occurred
            # so we do not attempt to restore or delete a nonexistent file.
            quarantine_path = None

        try:
            deleted = crud.delete_scene_video(db=db, video_id=video_id)
            if not deleted:
                # The row was already gone (e.g. deleted concurrently). Roll
                # back, restore any quarantined file, and return 404.
                db.rollback()
                if quarantine_path is not None:
                    try:
                        os.rename(str(quarantine_path), str(resolved))
                    except OSError:
                        raise HTTPException(
                            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=(
                                "Video record not found and file restoration "
                                "to the original location also failed. The "
                                "quarantined file is preserved for manual "
                                "recovery."
                            ),
                        )
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Video with id {video_id} not found",
                )
            db.commit()
        except HTTPException:
            raise
        except Exception:
            db.rollback()
            # Restore quarantined file to original location if one exists.
            if quarantine_path is not None:
                try:
                    os.rename(str(quarantine_path), str(resolved))
                except OSError:
                    # Restoration failed: preserve both record and quarantine file.
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail=(
                            "Video database deletion failed and file restoration "
                            "to the original location also failed. The video "
                            "record and its quarantined file are preserved for "
                            "manual recovery."
                        ),
                    )
            # Restoration succeeded (or no file to restore): return a
            # controlled 500 error instead of leaking the raw exception.
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Video database deletion failed; file was restored to its "
                    "original location and the database record was preserved."
                ),
            )

        # Database deletion succeeded: permanently remove quarantined file.
        if quarantine_path is not None and quarantine_path.exists():
            try:
                quarantine_path.unlink()
            except OSError as exc:
                # Keep the quarantined file; do not recreate the DB record.
                # Log the failure but return success since the DB deletion
                # already committed.
                _video_logger.warning(
                    "Video DB deletion succeeded but quarantine cleanup failed: "
                    "video_id=%s quarantine_path=%s error=%s",
                    video_id,
                    str(quarantine_path),
                    exc,
                )

    return None


@app.get(
    "/api/scene-videos/{video_id}/file",
    summary="Serve a scene video file",
)
def serve_scene_video_file_endpoint(
    video_id: int,
    db: Session = Depends(database.get_db),
):
    """Serve the stored video bytes for browser playback.

    Supports HTTP Range requests natively via Starlette FileResponse, enabling
    video seeking in browsers.
    """
    video = crud.get_scene_video(db=db, video_id=video_id)
    if not video:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video with id {video_id} not found",
        )

    try:
        resolved = storage.resolve_relative_path(video.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video file for id {video_id} not found",
        )

    if not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video file for id {video_id} not found",
        )

    try:
        media_type = storage.media_type_for_path(video.file_path)
    except storage.InvalidAssetPathError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video file for id {video_id} not found",
        )

    return FileResponse(path=str(resolved), media_type=media_type)
