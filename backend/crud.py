"""CRUD operations for Project management in SQLite."""

from typing import List, Optional
from sqlalchemy.orm import Session

try:
    from . import models, schemas
except ImportError:
    import models, schemas


def get_project(db: Session, project_id: int) -> Optional[models.Project]:
    """Retrieve a single project by its ID."""
    return db.query(models.Project).filter(models.Project.id == project_id).first()


def get_projects(
    db: Session, skip: int = 0, limit: int = 100
) -> List[models.Project]:
    """Retrieve a list of projects with optional pagination."""
    return db.query(models.Project).offset(skip).limit(limit).all()


def create_project(db: Session, project: schemas.ProjectCreate) -> models.Project:
    """Create a new project in the database."""
    db_project = models.Project(
        title=project.title,
        description=project.description,
        status=project.status,
        duration=project.duration,
    )
    db.add(db_project)
    db.commit()
    db.refresh(db_project)
    return db_project


def update_project(
    db: Session, project_id: int, project_update: schemas.ProjectUpdate
) -> Optional[models.Project]:
    """Update an existing project by ID. Only provided fields are modified."""
    db_project = get_project(db, project_id)
    if not db_project:
        return None

    update_data = project_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_project, field, value)

    db.commit()
    db.refresh(db_project)
    return db_project


def delete_project(db: Session, project_id: int) -> bool:
    """Delete a project by ID. Returns True if deleted, False if not found."""
    db_project = get_project(db, project_id)
    if not db_project:
        return False

    db.delete(db_project)
    db.commit()
    return True