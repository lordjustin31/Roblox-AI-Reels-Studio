from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, status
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
    from .ai.exceptions import AIConfigurationError
except ImportError:
    import models, schemas, crud, database
    from ai import (
        init_ai_client,
        shutdown_ai_client,
        get_ai_client,
    )
    from ai.exceptions import AIConfigurationError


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