from fastapi import FastAPI, Depends, HTTPException, status
from sqlalchemy.orm import Session

try:
    from . import models, schemas, crud, database
except ImportError:
    import models, schemas, crud, database

# Create database tables on startup
models.Base.metadata.create_all(bind=database.engine)

app = FastAPI(
    title="Roblox AI Reels Studio",
    description="AI-powered Roblox storytelling video production platform",
    version="0.1.0"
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