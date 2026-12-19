"""CRUD operations for Project management in SQLite."""

from typing import List, Optional
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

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


# ---------------------------------------------------------------------------
# Story CRUD operations
# ---------------------------------------------------------------------------


def get_story(db: Session, story_id: int) -> Optional[models.Story]:
    """Retrieve a single story by its ID."""
    return db.query(models.Story).filter(models.Story.id == story_id).first()


def get_stories(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
) -> List[models.Story]:
    """Retrieve stories with optional pagination and project filtering.

    When ``project_id`` is provided, only stories belonging to that project are
    returned. Results are ordered by story ID for stable pagination.
    """
    query = db.query(models.Story)
    if project_id is not None:
        query = query.filter(models.Story.project_id == project_id)
    return query.order_by(models.Story.id).offset(skip).limit(limit).all()


def count_stories(db: Session, project_id: Optional[int] = None) -> int:
    """Return the count of stories, optionally filtered by project_id."""
    query = db.query(models.Story)
    if project_id is not None:
        query = query.filter(models.Story.project_id == project_id)
    return query.count()


def create_story(db: Session, story: schemas.StoryCreate) -> models.Story:
    """Create a new story linked to a project.

    Raises IntegrityError if the parent project does not exist.
    """
    db_story = models.Story(
        project_id=story.project_id,
        title=story.title,
        hook=story.hook,
        theme=story.theme,
        language=story.language,
        status=story.status,
        estimated_duration_seconds=story.estimated_duration_seconds,
    )
    db.add(db_story)
    db.commit()
    db.refresh(db_story)
    return db_story

# ---------------------------------------------------------------------------
# Scene CRUD operations
# ---------------------------------------------------------------------------


def get_scene(db: Session, scene_id: int) -> Optional[models.Scene]:
    """Retrieve a single scene by its ID."""
    return db.query(models.Scene).filter(models.Scene.id == scene_id).first()


def get_scenes(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    story_id: Optional[int] = None,
) -> List[models.Scene]:
    """Retrieve scenes with optional pagination and story filtering.

    When ``story_id`` is provided, only scenes belonging to that story are
    returned. Results are ordered by ``order_index`` for deterministic output.
    """
    query = db.query(models.Scene)
    if story_id is not None:
        query = query.filter(models.Scene.story_id == story_id)
    return query.order_by(models.Scene.order_index).offset(skip).limit(limit).all()


def count_scenes(db: Session, story_id: Optional[int] = None) -> int:
    """Return the count of scenes, optionally filtered by story_id."""
    query = db.query(models.Scene)
    if story_id is not None:
        query = query.filter(models.Scene.story_id == story_id)
    return query.count()


def create_scene(db: Session, scene: schemas.SceneCreate) -> models.Scene:
    """Create a new scene linked to a story.

    Raises IntegrityError if the parent story does not exist, or if
    ``scene_number`` / ``order_index`` violates the unique constraints.
    """
    db_scene = models.Scene(
        story_id=scene.story_id,
        scene_number=scene.scene_number,
        order_index=scene.order_index,
        title=scene.title,
        description=scene.description,
        dialogue_en=scene.dialogue_en,
        dialogue_filipino=scene.dialogue_filipino,
        duration_seconds=scene.duration_seconds,
        visual_prompt=scene.visual_prompt,
        audio_cues=scene.audio_cues,
        status=scene.status,
    )
    db.add(db_scene)
    db.commit()
    db.refresh(db_scene)
    return db_scene


def update_scene(
    db: Session,
    scene_id: int,
    scene_update: schemas.SceneUpdate,
) -> Optional[models.Scene]:
    """Update an existing scene by ID. Only provided fields are modified.

    Returns None if the scene is not found.
    """
    db_scene = get_scene(db, scene_id)
    if not db_scene:
        return None

    update_data = scene_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_scene, field, value)

    db.commit()
    db.refresh(db_scene)
    return db_scene


def delete_scene(db: Session, scene_id: int) -> bool:
    """Delete a scene by ID. Returns True if deleted, False if not found."""
    db_scene = get_scene(db, scene_id)
    if not db_scene:
        return False

    db.delete(db_scene)
    db.commit()
    return True


def reorder_scenes(
    db: Session,
    story_id: int,
    scene_ids: List[int],
) -> List[models.Scene]:
    """Reorder scenes within a story by assigning new sequential positions.

    The operation runs in a single transaction:

    1. All scenes belonging to ``story_id`` are loaded.
    2. ``scene_ids`` is validated: no duplicates, every ID exists, every ID
       belongs to the specified story, and the set matches exactly (no missing,
       no extra) unless both lists are empty.
    3. Temporary unique ``order_index`` values below the current minimum are
       assigned to break existing unique constraints, then flushed.
    4. Final sequential values are assigned: ``order_index`` (0-based) and
       ``scene_number`` (1-based) matching the requested order.
    5. Scenes are returned in their final order.

    Raises ValueError for validation failures.
    Raises IntegrityError for database constraint violations (rolled back).
    """
    # Load all scenes for the story, ordered by current order_index.
    existing_scenes = (
        db.query(models.Scene)
        .filter(models.Scene.story_id == story_id)
        .order_by(models.Scene.order_index)
        .all()
    )
    existing_ids = {s.id for s in existing_scenes}
    scene_by_id = {s.id: s for s in existing_scenes}

    # --- Validation ---
    # Reject duplicate IDs in the request.
    if len(scene_ids) != len(set(scene_ids)):
        raise ValueError("Duplicate scene IDs in reorder request")

    # Reject IDs that do not belong to the specified story.
    unknown_ids = [sid for sid in scene_ids if sid not in scene_by_id]
    if unknown_ids:
        raise ValueError(
            f"Scene IDs not found in story {story_id}: {unknown_ids}"
        )

    # Reject incomplete scene lists (missing scenes).
    missing_ids = list(existing_ids - set(scene_ids))
    if missing_ids:
        raise ValueError(
            f"Missing scene IDs for story {story_id}: {missing_ids}"
        )

    # Reject empty list when the story contains scenes.
    if not scene_ids and existing_ids:
        raise ValueError(
            f"Story {story_id} has {len(existing_ids)} scenes; empty reorder list not allowed"
        )

    # Permit empty list when the story has no scenes.
    if not scene_ids and not existing_ids:
        return []

    # --- Transactional reorder ---
    try:
        # Determine the minimum existing order_index to place temp values below it.
        min_order = min(s.order_index for s in existing_scenes)

        # Pass 1: assign unique temporary order_index AND scene_number values
        # below the minimum to avoid unique constraint violations during the swap.
        # Use negative offsets so temp values are guaranteed unique and below min.
        for offset, scene in enumerate(existing_scenes):
            scene.order_index = min_order - 1 - offset
            scene.scene_number = -1 - offset  # temp negative scene_number

        db.flush()

        # Pass 2: assign final sequential values in the requested order.
        for position, scene_id in enumerate(scene_ids):
            scene = scene_by_id[scene_id]
            scene.order_index = position
            scene.scene_number = position + 1

        db.commit()

    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    # Return scenes in their final order (by new order_index).
    return (
        db.query(models.Scene)
        .filter(models.Scene.story_id == story_id)
        .order_by(models.Scene.order_index)
        .all()
    )
def update_story(
    db: Session,
    story_id: int,
    story_update: schemas.StoryUpdate,
) -> Optional[models.Story]:
    """Update an existing story by ID. Only provided fields are modified.

    Returns None if the story is not found.
    """
    db_story = get_story(db, story_id)
    if not db_story:
        return None

    update_data = story_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_story, field, value)

    db.commit()
    db.refresh(db_story)
    return db_story


def delete_story(db: Session, story_id: int) -> bool:
    """Delete a story by ID. Returns True if deleted, False if not found.

    Associated scenes are cascade-deleted via the relationship cascade.
    """
    db_story = get_story(db, story_id)
    if not db_story:
        return False

    db.delete(db_story)
    db.commit()
    return True


def save_generated_story(
    db: Session,
    project_id: int,
    story_data: schemas.StorySaveRequest,
) -> models.Story:
    """Save a user-reviewed generated story and all its scenes in one transaction.

    Validates that the referenced project exists (raises HTTPException 404 if not).
    Creates the Story record first, then creates each Scene linked to the new story.
    If any database operation fails, the entire transaction is rolled back.

    Args:
        db: SQLAlchemy session.
        project_id: ID of the parent project (validated for existence).
        story_data: Validated story + scene data from the request.

    Returns:
        The created Story with its scenes loaded.

    Raises:
        HTTPException(404): If the project does not exist.
        HTTPException(500): If any database operation fails (transaction rolled back).
    """
    # Validate that the project exists.
    db_project = get_project(db, project_id)
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project with id {project_id} not found",
        )

    try:
        # Create the Story record.
        db_story = models.Story(
            project_id=project_id,
            title=story_data.title,
            hook=story_data.hook,
            theme=story_data.theme,
            language=story_data.language,
            status=story_data.status,
            estimated_duration_seconds=story_data.estimated_duration_seconds,
        )
        db.add(db_story)
        db.flush()  # Get the story ID without committing yet.

        # Create each Scene linked to the new story.
        for scene_in in story_data.scenes:
            db_scene = models.Scene(
                story_id=db_story.id,
                scene_number=scene_in.scene_number,
                order_index=scene_in.order_index,
                title=scene_in.title,
                description=scene_in.description,
                dialogue_en=scene_in.dialogue_en,
                dialogue_filipino=scene_in.dialogue_filipino,
                duration_seconds=scene_in.duration_seconds,
                visual_prompt=scene_in.visual_prompt,
                audio_cues=scene_in.audio_cues,
                status=scene_in.status,
            )
            db.add(db_scene)

        db.commit()
        db.refresh(db_story)
        return db_story

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Story could not be saved due to a constraint violation",
        )
    except HTTPException:
        # Re-raise HTTPExceptions (e.g. 404) without rolling back again.
        raise
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save story due to a database error",
        )
