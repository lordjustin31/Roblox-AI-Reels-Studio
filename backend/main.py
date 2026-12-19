from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from typing import Optional, List

try:
    from . import models, schemas, crud, database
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
except ImportError:
    import models, schemas, crud, database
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