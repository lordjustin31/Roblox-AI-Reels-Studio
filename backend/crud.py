"""CRUD operations for Project management in SQLite."""

import hashlib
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


# ---------------------------------------------------------------------------
# Scene Keyframe CRUD (Milestone 05F-1)
# ---------------------------------------------------------------------------

def get_scene_keyframe(db: Session, keyframe_id: int) -> Optional[models.SceneKeyframe]:
    """Retrieve a single keyframe by its ID."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.id == keyframe_id)
        .first()
    )


def get_scene_keyframes(
    db: Session,
    scene_id: int,
    skip: int = 0,
    limit: int = 100,
) -> List[models.SceneKeyframe]:
    """List a scene's keyframes ordered by version."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .order_by(models.SceneKeyframe.version)
        .offset(skip)
        .limit(limit)
        .all()
    )


def count_scene_keyframes(db: Session, scene_id: int) -> int:
    """Return the count of keyframes for a scene."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .count()
    )


def create_scene_keyframe_upload(
    db: Session,
    scene_id: int,
    file_path: str,
    is_primary: bool = False,
) -> models.SceneKeyframe:
    """Create a new keyframe version for a scene.

    Raises IntegrityError if the scene does not exist or a constraint fails.
    When ``is_primary`` is True, clears the previous primary and flushes first.
    """
    try:
        if is_primary:
            current = (
                db.query(models.SceneKeyframe)
                .filter(
                    models.SceneKeyframe.scene_id == scene_id,
                    models.SceneKeyframe.is_primary.is_(True),
                )
                .first()
            )
            if current is not None:
                current.is_primary = False
                db.flush()

        db_keyframe = models.SceneKeyframe(
            scene_id=scene_id,
            version=_next_keyframe_version(db, scene_id),
            file_path=file_path,
            is_primary=is_primary,
        )
        db.add(db_keyframe)
        db.commit()
        db.refresh(db_keyframe)
        return db_keyframe
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def set_primary_scene_keyframe(
    db: Session, keyframe_id: int
) -> Optional[models.SceneKeyframe]:
    """Set a keyframe as primary for its scene, demoting any previous primary.

    Returns None if the keyframe is not found.
    """
    keyframe = get_scene_keyframe(db, keyframe_id)
    if not keyframe:
        return None

    try:
        if not keyframe.is_primary:
            current = (
                db.query(models.SceneKeyframe)
                .filter(
                    models.SceneKeyframe.scene_id == keyframe.scene_id,
                    models.SceneKeyframe.is_primary.is_(True),
                )
                .first()
            )
            if current is not None:
                current.is_primary = False
                db.flush()

            keyframe.is_primary = True

        db.commit()
        db.refresh(keyframe)
        return keyframe
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def delete_scene_keyframe(db: Session, keyframe_id: int) -> bool:
    """Delete a keyframe by ID. Returns True if deleted, False if missing.

    Only the database row is removed; the caller is responsible for deleting
    the associated image file from storage.
    """
    db_keyframe = get_scene_keyframe(db, keyframe_id)
    if not db_keyframe:
        return False

    db.delete(db_keyframe)
    db.commit()
    return True


def _next_keyframe_version(db: Session, scene_id: int) -> int:
    """Return the next positive version for a scene's keyframes (server-side)."""
    max_version = (
        db.query(models.SceneKeyframe.version)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .order_by(models.SceneKeyframe.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1


# ---------------------------------------------------------------------------
# Scene Video CRUD (Milestone 05F-4A)
#
# Scene videos follow the same pattern as scene keyframes: auto-incremented
# versions per scene, at most one primary per scene enforced via a partial
# unique index, and cascade delete on scene deletion. The partial unique
# index is enforced immediately on flush, so a primary switch must clear the
# previous primary and flush before the new primary is set.
# ---------------------------------------------------------------------------


def get_scene_video(db: Session, video_id: int) -> Optional[models.SceneVideo]:
    """Retrieve a single video by its ID."""
    return (
        db.query(models.SceneVideo)
        .filter(models.SceneVideo.id == video_id)
        .first()
    )


def get_scene_videos(
    db: Session,
    scene_id: int,
    skip: int = 0,
    limit: int = 100,
) -> List[models.SceneVideo]:
    """List a scene's videos ordered by version."""
    return (
        db.query(models.SceneVideo)
        .filter(models.SceneVideo.scene_id == scene_id)
        .order_by(models.SceneVideo.version)
        .offset(skip)
        .limit(limit)
        .all()
    )


def count_scene_videos(db: Session, scene_id: int) -> int:
    """Return the count of videos for a scene."""
    return (
        db.query(models.SceneVideo)
        .filter(models.SceneVideo.scene_id == scene_id)
        .count()
    )


def _clear_scene_primary(db: Session, scene_id: int) -> None:
    """Clear the current primary video for a scene, if any, and flush.

    Must be flushed before a different video is marked primary so the
    partial unique index is never violated, even briefly.
    """
    current = (
        db.query(models.SceneVideo)
        .filter(
            models.SceneVideo.scene_id == scene_id,
            models.SceneVideo.is_primary.is_(True),
        )
        .first()
    )
    if current is not None:
        current.is_primary = False
        db.flush()


def _immediate_transaction(db: Session):
    """Context manager owning one explicit SQLite BEGIN IMMEDIATE transaction.

    A dedicated Connection is acquired from the caller's bound engine and
    ``BEGIN IMMEDIATE`` is issued as the first physical statement before any
    ORM query.  An ORM Session bound to that Connection uses
    ``join_transaction_mode="control_fully"`` so that ORM flushes participate
    in that exact SQLite transaction while the Connection owner holds explicit
    commit/rollback authority.  The caller's Session is not used for database
    I/O inside this block; on successful commit its identity map is expired
    so subsequent reads observe the committed state.
    """
    from contextlib import contextmanager
    from sqlalchemy.orm import Session as OrmSession

    @contextmanager
    def _manager():
        if db.bind is None:
            raise RuntimeError("BEGIN IMMEDIATE requires a Session bound to an Engine.")
        # The caller may have an implicit autobegin transaction from earlier
        # reads.  Finalize must not nest BEGIN IMMEDIATE inside that logical
        # transaction.  Roll back only unflushed caller state (no writes are
        # expected before this call) so the dedicated connection starts clean.
        if db.dirty or db.new or db.deleted:
            raise RuntimeError(
                "BEGIN IMMEDIATE cannot discard pending caller changes; "
                "commit or rollback them first."
            )
        if db.in_transaction():
            db.rollback()
        connection = db.bind.connect()
        transaction_started = False
        inner = OrmSession(
            bind=connection,
            autocommit=False,
            autoflush=False,
            join_transaction_mode="control_fully",
        )
        try:
            # First physical statement on the fresh DBAPI connection.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction_started = True
            yield inner
            inner.flush()
            # The connection owner commits the exact physical transaction.
            connection.commit()
        except BaseException:
            if transaction_started and connection.in_transaction():
                connection.rollback()
            raise
        finally:
            inner.close()
            connection.close()
            if not transaction_started:
                db.expire_all()
            else:
                # Caller's Session had its logical transaction rolled back;
                # expire its identity map so later reads reload committed state
                # while keeping caller-owned instances attached to the Session.
                db.expire_all()

    return _manager()


def finalize_scene_video_for_job(
    db: Session,
    job_id: int,
    worker_id: str,
    fencing_token: int,
    file_path: str,
    before_commit=None,
) -> Optional[models.SceneVideo]:
    """Transactionally create (or reuse) a SceneVideo for a generation job.

    Uses a dedicated SQLite BEGIN IMMEDIATE transaction so version allocation,
    SceneVideo creation, and job linkage are serialized and atomic.  Validates
    ownership, fencing, active status, and an unexpired lease; returns the
    existing linked SceneVideo idempotently when already finalized.

    ``before_commit`` is called inside the same transaction with the active
    session after fencing validation and must return the exact relative path
    to store in ``SceneVideo.file_path``.  Returning ``None`` aborts
    finalization without committing.
    """
    from datetime import datetime

    def _finalize_in_tx(tx: Session) -> Optional[models.SceneVideo]:
        job = tx.query(models.VideoGenerationJob).filter_by(id=job_id).first()
        if not job:
            return None
        now = datetime.now()
        if (
            job.locked_by != worker_id
            or job.fencing_token != fencing_token
            or job.status != "generating"
            or not job.locked_until
            or job.locked_until <= now
        ):
            return None

        # Idempotent: existing valid linkage
        if job.scene_video_id is not None:
            existing = tx.query(models.SceneVideo).filter_by(id=job.scene_video_id).first()
            if existing is not None and existing.scene_id == job.scene_id:
                return models.SceneVideo(
                    id=existing.id,
                    scene_id=existing.scene_id,
                    version=existing.version,
                    file_path=existing.file_path,
                    is_primary=existing.is_primary,
                )
            raise ValueError("Existing SceneVideo linkage is inconsistent.")

        # Allocate version safely inside the serialized write transaction
        max_version = (
            tx.query(models.SceneVideo.version)
            .filter(models.SceneVideo.scene_id == job.scene_id)
            .order_by(models.SceneVideo.version.desc())
            .first()
        )
        next_version = (max_version[0] if max_version else 0) + 1

        if before_commit is not None:
            commit_file_path = before_commit(tx, next_version)
            if commit_file_path is None:
                return None
            resolved_file_path = commit_file_path
        else:
            resolved_file_path = file_path

        scene_video = models.SceneVideo(
            scene_id=job.scene_id,
            version=next_version,
            file_path=resolved_file_path,
            is_primary=False,
        )
        tx.add(scene_video)
        tx.flush()

        job.scene_video_id = scene_video.id
        job.updated_at = now
        # Return a detached value snapshot; _immediate_transaction owns commit.
        return models.SceneVideo(
            id=scene_video.id,
            scene_id=scene_video.scene_id,
            version=scene_video.version,
            file_path=scene_video.file_path,
            is_primary=scene_video.is_primary,
        )

    with _immediate_transaction(db) as tx:
        return _finalize_in_tx(tx)


def create_scene_video_upload(
    db: Session,
    scene_id: int,
    file_path: str,
    is_primary: bool = False,
) -> models.SceneVideo:
    """Create a new video version for a scene.

    Raises IntegrityError if the scene does not exist or a constraint fails.
    When ``is_primary`` is True, clears the previous primary and flushes first.
    """
    try:
        if is_primary:
            current = (
                db.query(models.SceneVideo)
                .filter(
                    models.SceneVideo.scene_id == scene_id,
                    models.SceneVideo.is_primary.is_(True),
                )
                .first()
            )
            if current is not None:
                current.is_primary = False
                db.flush()

        db_video = models.SceneVideo(
            scene_id=scene_id,
            version=_next_video_version(db, scene_id),
            file_path=file_path,
            is_primary=is_primary,
        )
        db.add(db_video)
        db.commit()
        db.refresh(db_video)
        return db_video
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def set_primary_scene_video(
    db: Session, video_id: int
) -> Optional[models.SceneVideo]:
    """Set a video as primary for its scene, demoting any previous primary.

    Returns None if the video is not found.
    """
    video = get_scene_video(db, video_id)
    if not video:
        return None

    try:
        if not video.is_primary:
            current = (
                db.query(models.SceneVideo)
                .filter(
                    models.SceneVideo.scene_id == video.scene_id,
                    models.SceneVideo.is_primary.is_(True),
                )
                .first()
            )
            if current is not None:
                current.is_primary = False
                db.flush()

            video.is_primary = True

        db.commit()
        db.refresh(video)
        return video
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def delete_scene_video(db: Session, video_id: int) -> bool:
    """Delete a video by ID. Returns True if deleted, False if missing.

    Only the database row is removed; the caller is responsible for deleting
    the associated video file from storage.

    This function marks the row for deletion but does NOT commit. The caller
    is responsible for managing the transaction (commit or rollback) so that
    a failed file operation can roll back the database deletion.
    """
    db_video = get_scene_video(db, video_id)
    if not db_video:
        return False

    db.delete(db_video)
    return True


def _next_video_version(db: Session, scene_id: int) -> int:
    """Return the next positive version for a scene's videos (server-side)."""
    max_version = (
        db.query(models.SceneVideo.version)
        .filter(models.SceneVideo.scene_id == scene_id)
        .order_by(models.SceneVideo.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1
# ---------------------------------------------------------------------------
# Character & Environment CRUD (Milestone 05B)
#
# Characters and environments are project-owned visual assets. Each may have
# multiple reference-image versions with at most one primary. The partial
# unique index (``is_primary = 1``) is enforced immediately on flush, so a
# primary switch must clear the previous primary and flush before the new
# primary is set. That clear-then-set is one transaction; failure rolls back.
# ---------------------------------------------------------------------------


def get_character(db: Session, character_id: int) -> Optional[models.Character]:
    """Retrieve a single character by its ID."""
    return db.query(models.Character).filter(models.Character.id == character_id).first()


def get_characters(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
) -> List[models.Character]:
    """Retrieve characters with optional pagination, project, and status filters.

    Results are ordered by character ID for stable pagination.
    """
    query = db.query(models.Character)
    if project_id is not None:
        query = query.filter(models.Character.project_id == project_id)
    if status is not None:
        query = query.filter(models.Character.status == status)
    return query.order_by(models.Character.id).offset(skip).limit(limit).all()


def count_characters(
    db: Session,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
) -> int:
    """Return the count of characters, optionally filtered by project and status."""
    query = db.query(models.Character)
    if project_id is not None:
        query = query.filter(models.Character.project_id == project_id)
    if status is not None:
        query = query.filter(models.Character.status == status)
    return query.count()


def create_character(db: Session, character: schemas.CharacterCreate) -> models.Character:
    """Create a new character linked to a project.

    Raises IntegrityError if the parent project does not exist or a check
    constraint is violated.
    """
    db_character = models.Character(
        project_id=character.project_id,
        name=character.name,
        description=character.description,
        visual_description=character.visual_description,
        status=character.status,
    )
    db.add(db_character)
    db.commit()
    db.refresh(db_character)
    return db_character


def update_character(
    db: Session,
    character_id: int,
    character_update: schemas.CharacterUpdate,
) -> Optional[models.Character]:
    """Update an existing character by ID. Only provided fields are modified.

    Returns None if the character is not found.
    """
    db_character = get_character(db, character_id)
    if not db_character:
        return None

    update_data = character_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_character, field, value)

    db.commit()
    db.refresh(db_character)
    return db_character


def delete_character(db: Session, character_id: int) -> bool:
    """Delete a character by ID. Returns True if deleted, False if not found.

    References and story associations cascade via the relationship cascade.
    """
    db_character = get_character(db, character_id)
    if not db_character:
        return False

    db.delete(db_character)
    db.commit()
    return True


def get_character_reference(
    db: Session, reference_id: int
) -> Optional[models.CharacterReference]:
    """Retrieve a single character reference by its ID."""
    return (
        db.query(models.CharacterReference)
        .filter(models.CharacterReference.id == reference_id)
        .first()
    )


def get_character_references(
    db: Session,
    character_id: int,
    skip: int = 0,
    limit: int = 100,
) -> List[models.CharacterReference]:
    """List a character's references ordered by version."""
    return (
        db.query(models.CharacterReference)
        .filter(models.CharacterReference.character_id == character_id)
        .order_by(models.CharacterReference.version)
        .offset(skip)
        .limit(limit)
        .all()
    )


def _clear_character_primary(db: Session, character_id: int) -> None:
    """Clear the current primary reference for a character, if any, and flush.

    Must be flushed before a different reference is marked primary so the
    partial unique index is never violated, even briefly.
    """
    current = (
        db.query(models.CharacterReference)
        .filter(
            models.CharacterReference.character_id == character_id,
            models.CharacterReference.is_primary.is_(True),
        )
        .first()
    )
    if current is not None:
        current.is_primary = False
        db.flush()


def create_character_reference(
    db: Session,
    character_id: int,
    reference: schemas.CharacterReferenceCreate,
) -> models.CharacterReference:
    """Create a reference version for a character.

    When ``is_primary`` is True, the previous primary is cleared and flushed
    first, then the new row is inserted, all in one transaction.

    Raises IntegrityError if the parent character is missing, the version is
    already used, or a check constraint fails. The session is rolled back.
    """
    try:
        if reference.is_primary:
            _clear_character_primary(db, character_id)

        db_reference = models.CharacterReference(
            character_id=character_id,
            version=reference.version,
            file_path=reference.file_path,
            is_primary=reference.is_primary,
        )
        db.add(db_reference)
        db.commit()
        db.refresh(db_reference)
        return db_reference
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def update_character_reference(
    db: Session,
    reference_id: int,
    reference_update: schemas.CharacterReferenceUpdate,
) -> Optional[models.CharacterReference]:
    """Update a character reference. Only provided fields are modified.

    Promoting a non-primary reference clears the previous primary and flushes
    before the target is set. A reference that is already primary is left
    unchanged. Returns None if the reference is not found. Constraint failures
    roll the session back and re-raise IntegrityError.
    """
    db_reference = get_character_reference(db, reference_id)
    if not db_reference:
        return None

    update_data = reference_update.model_dump(exclude_unset=True)
    promoting = update_data.get("is_primary") is True and not db_reference.is_primary

    try:
        if promoting:
            _clear_character_primary(db, db_reference.character_id)

        for field, value in update_data.items():
            setattr(db_reference, field, value)

        db.commit()
        db.refresh(db_reference)
        return db_reference
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def delete_character_reference(db: Session, reference_id: int) -> bool:
    """Delete a character reference. Returns True if deleted, False if missing."""
    db_reference = get_character_reference(db, reference_id)
    if not db_reference:
        return False

    db.delete(db_reference)
    db.commit()
    return True

# ---------------------------------------------------------------------------
# Environment CRUD
# ---------------------------------------------------------------------------


def get_environment(db: Session, environment_id: int) -> Optional[models.Environment]:
    """Retrieve a single environment by its ID."""
    return (
        db.query(models.Environment)
        .filter(models.Environment.id == environment_id)
        .first()
    )


def get_environments(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
) -> List[models.Environment]:
    """Retrieve environments with optional pagination, project, and status filters.

    Results are ordered by environment ID for stable pagination.
    """
    query = db.query(models.Environment)
    if project_id is not None:
        query = query.filter(models.Environment.project_id == project_id)
    if status is not None:
        query = query.filter(models.Environment.status == status)
    return query.order_by(models.Environment.id).offset(skip).limit(limit).all()


def count_environments(
    db: Session,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
) -> int:
    """Return the count of environments, optionally filtered by project and status."""
    query = db.query(models.Environment)
    if project_id is not None:
        query = query.filter(models.Environment.project_id == project_id)
    if status is not None:
        query = query.filter(models.Environment.status == status)
    return query.count()


def create_environment(
    db: Session, environment: schemas.EnvironmentCreate
) -> models.Environment:
    """Create a new environment linked to a project.

    Raises IntegrityError if the parent project does not exist or a check
    constraint is violated.
    """
    db_environment = models.Environment(
        project_id=environment.project_id,
        name=environment.name,
        description=environment.description,
        visual_description=environment.visual_description,
        status=environment.status,
    )
    db.add(db_environment)
    db.commit()
    db.refresh(db_environment)
    return db_environment


def update_environment(
    db: Session,
    environment_id: int,
    environment_update: schemas.EnvironmentUpdate,
) -> Optional[models.Environment]:
    """Update an existing environment by ID. Only provided fields are modified.

    Returns None if the environment is not found.
    """
    db_environment = get_environment(db, environment_id)
    if not db_environment:
        return None

    update_data = environment_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_environment, field, value)

    db.commit()
    db.refresh(db_environment)
    return db_environment


def delete_environment(db: Session, environment_id: int) -> bool:
    """Delete an environment by ID. Returns True if deleted, False if not found.

    References and story associations cascade via the relationship cascade.
    """
    db_environment = get_environment(db, environment_id)
    if not db_environment:
        return False

    db.delete(db_environment)
    db.commit()
    return True

def get_environment_reference(
    db: Session, reference_id: int
) -> Optional[models.EnvironmentReference]:
    """Retrieve a single environment reference by its ID."""
    return (
        db.query(models.EnvironmentReference)
        .filter(models.EnvironmentReference.id == reference_id)
        .first()
    )


def get_environment_references(
    db: Session,
    environment_id: int,
    skip: int = 0,
    limit: int = 100,
) -> List[models.EnvironmentReference]:
    """List an environment's references ordered by version."""
    return (
        db.query(models.EnvironmentReference)
        .filter(models.EnvironmentReference.environment_id == environment_id)
        .order_by(models.EnvironmentReference.version)
        .offset(skip)
        .limit(limit)
        .all()
    )


def _clear_environment_primary(db: Session, environment_id: int) -> None:
    """Clear the current primary reference for an environment, if any, and flush.

    See ``_clear_character_primary``.
    """
    current = (
        db.query(models.EnvironmentReference)
        .filter(
            models.EnvironmentReference.environment_id == environment_id,
            models.EnvironmentReference.is_primary.is_(True),
        )
        .first()
    )
    if current is not None:
        current.is_primary = False
        db.flush()


def create_environment_reference(
    db: Session,
    environment_id: int,
    reference: schemas.EnvironmentReferenceCreate,
) -> models.EnvironmentReference:
    """Create a reference version for an environment.

    See ``create_character_reference`` for the primary-swap transaction.
    """
    try:
        if reference.is_primary:
            _clear_environment_primary(db, environment_id)

        db_reference = models.EnvironmentReference(
            environment_id=environment_id,
            version=reference.version,
            file_path=reference.file_path,
            is_primary=reference.is_primary,
        )
        db.add(db_reference)
        db.commit()
        db.refresh(db_reference)
        return db_reference
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def update_environment_reference(
    db: Session,
    reference_id: int,
    reference_update: schemas.EnvironmentReferenceUpdate,
) -> Optional[models.EnvironmentReference]:
    """Update an environment reference. See ``update_character_reference``."""
    db_reference = get_environment_reference(db, reference_id)
    if not db_reference:
        return None

    update_data = reference_update.model_dump(exclude_unset=True)
    promoting = update_data.get("is_primary") is True and not db_reference.is_primary

    try:
        if promoting:
            _clear_environment_primary(db, db_reference.environment_id)

        for field, value in update_data.items():
            setattr(db_reference, field, value)

        db.commit()
        db.refresh(db_reference)
        return db_reference
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def delete_environment_reference(db: Session, reference_id: int) -> bool:
    """Delete an environment reference. Returns True if deleted, False if missing."""
    db_reference = get_environment_reference(db, reference_id)
    if not db_reference:
        return False

    db.delete(db_reference)
    db.commit()
    return True


# ---------------------------------------------------------------------------
# Story–Asset Associations (Milestone 05D)
# ---------------------------------------------------------------------------
#
# Associations are many-to-many join rows (story_characters / story_environments).
# Removing an association deletes ONLY the join row; the underlying asset is
# never deleted here. Both story and asset must exist and belong to the same
# project. Duplicate associations are idempotent: the existing row is returned.


class StoryAssetAssociationError(Exception):
    """Raised when a story–asset association cannot be created.

    ``code`` is one of: ``story_not_found``, ``asset_not_found``,
    ``cross_project``.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def associate_character_to_story(
    db: Session, story_id: int, character_id: int
) -> tuple:
    """Associate a character with a story.

    Returns ``(association, created)`` where ``created`` is False when the
    association already existed. Raises ``StoryAssetAssociationError`` when the
    story or character is missing, or they belong to different projects.
    """
    story = get_story(db, story_id)
    if not story:
        raise StoryAssetAssociationError(
            "story_not_found", f"Story with id {story_id} not found"
        )
    character = get_character(db, character_id)
    if not character:
        raise StoryAssetAssociationError(
            "asset_not_found", f"Character with id {character_id} not found"
        )
    if character.project_id != story.project_id:
        raise StoryAssetAssociationError(
            "cross_project",
            "Character and story must belong to the same project",
        )

    existing = (
        db.query(models.StoryCharacter)
        .filter(
            models.StoryCharacter.story_id == story_id,
            models.StoryCharacter.character_id == character_id,
        )
        .first()
    )
    if existing:
        return existing, False

    association = models.StoryCharacter(
        story_id=story_id,
        character_id=character_id,
        project_id=story.project_id,
    )
    db.add(association)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # A concurrent insert won the unique constraint race; return that row.
        raced = (
            db.query(models.StoryCharacter)
            .filter(
                models.StoryCharacter.story_id == story_id,
                models.StoryCharacter.character_id == character_id,
            )
            .first()
        )
        if raced:
            return raced, False
        raise
    db.refresh(association)
    return association, True


def associate_environment_to_story(
    db: Session, story_id: int, environment_id: int
) -> tuple:
    """Associate an environment with a story. See associate_character_to_story."""
    story = get_story(db, story_id)
    if not story:
        raise StoryAssetAssociationError(
            "story_not_found", f"Story with id {story_id} not found"
        )
    environment = get_environment(db, environment_id)
    if not environment:
        raise StoryAssetAssociationError(
            "asset_not_found", f"Environment with id {environment_id} not found"
        )
    if environment.project_id != story.project_id:
        raise StoryAssetAssociationError(
            "cross_project",
            "Environment and story must belong to the same project",
        )

    existing = (
        db.query(models.StoryEnvironment)
        .filter(
            models.StoryEnvironment.story_id == story_id,
            models.StoryEnvironment.environment_id == environment_id,
        )
        .first()
    )
    if existing:
        return existing, False

    association = models.StoryEnvironment(
        story_id=story_id,
        environment_id=environment_id,
        project_id=story.project_id,
    )
    db.add(association)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raced = (
            db.query(models.StoryEnvironment)
            .filter(
                models.StoryEnvironment.story_id == story_id,
                models.StoryEnvironment.environment_id == environment_id,
            )
            .first()
        )
        if raced:
            return raced, False
        raise
    db.refresh(association)
    return association, True




def get_scene_characters(db: Session, scene_id: int):
    """Return characters assigned to a scene, or empty list if scene missing."""
    scene = get_scene(db, scene_id)
    if not scene:
        return []
    return (
        db.query(models.Character)
        .join(
            models.SceneCharacter,
            models.SceneCharacter.character_id == models.Character.id,
        )
        .filter(models.SceneCharacter.scene_id == scene_id)
        .order_by(models.Character.id)
        .all()
    )


def get_story_characters(db: Session, story_id: int):
    """Return characters associated with a story, or None if the story is
    missing."""
    story = get_story(db, story_id)
    if not story:
        return None
    return (
        db.query(models.Character)
        .join(
            models.StoryCharacter,
            models.StoryCharacter.character_id == models.Character.id,
        )
        .filter(models.StoryCharacter.story_id == story_id)
        .order_by(models.Character.id)
        .all()
    )
    if not story:
        return None
    return (
        db.query(models.Character)
        .join(
            models.StoryCharacter,
            models.StoryCharacter.character_id == models.Character.id,
        )
        .filter(models.StoryCharacter.story_id == story_id)
        .order_by(models.Character.id)
        .all()
    )


def get_story_environments(db: Session, story_id: int):
    """Return environments associated with a story, or None if the story is
    missing."""
    story = get_story(db, story_id)
    if not story:
        return None
    return (
        db.query(models.Environment)
        .join(
            models.StoryEnvironment,
            models.StoryEnvironment.environment_id == models.Environment.id,
        )
        .filter(models.StoryEnvironment.story_id == story_id)
        .order_by(models.Environment.id)
        .all()
    )


def remove_character_association(
    db: Session, story_id: int, character_id: int
) -> str:
    """Remove a story–character association without touching the character.

    Also cleans up any scene-level assignments for this character across scenes belonging to this story.
    Returns ``removed``, ``association_not_found``, or ``story_not_found``.
    """
    story = get_story(db, story_id)
    if not story:
        return "story_not_found"
    association = (
        db.query(models.StoryCharacter)
        .filter(
            models.StoryCharacter.story_id == story_id,
            models.StoryCharacter.character_id == character_id,
        )
        .first()
    )
    if not association:
        return "association_not_found"

    scene_ids = [s.id for s in story.scenes]
    if scene_ids:
        db.query(models.SceneCharacter).filter(
            models.SceneCharacter.scene_id.in_(scene_ids),
            models.SceneCharacter.character_id == character_id,
        ).delete(synchronize_session=False)

    db.delete(association)
    db.commit()
    return "removed"


def remove_environment_association(
    db: Session, story_id: int, environment_id: int
) -> str:
    """Remove a story–environment association without touching the environment.
    See remove_character_association."""
    story = get_story(db, story_id)
    if not story:
        return "story_not_found"
    association = (
        db.query(models.StoryEnvironment)
        .filter(
            models.StoryEnvironment.story_id == story_id,
            models.StoryEnvironment.environment_id == environment_id,
        )
        .first()
    )
    if not association:
        return "association_not_found"

    scene_ids = [s.id for s in story.scenes]
    if scene_ids:
        db.query(models.SceneEnvironment).filter(
            models.SceneEnvironment.scene_id.in_(scene_ids),
            models.SceneEnvironment.environment_id == environment_id,
        ).delete(synchronize_session=False)

    db.delete(association)
    db.commit()
    return "removed"


def approve_asset_proposals(
    db: Session,
    story_id: int,
    approval: schemas.AssetApprovalRequest,
) -> dict:
    """Persist approved character and environment proposals for one story.

    Project ownership is always derived from the story. Existing active assets
    in the same project are reused by trimmed, case-insensitive exact name
    match; their stored details are never modified. New assets and all story
    associations are committed together in one transaction.
    """
    story = get_story(db, story_id)
    if not story:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Story with id {story_id} not found",
        )

    project_id = story.project_id
    character_results: List[dict] = []
    environment_results: List[dict] = []
    created_count = 0
    reused_count = 0

    def _normalized_names(proposals) -> List[str]:
        names = [proposal.name.strip().lower() for proposal in proposals]
        if len(names) != len(set(names)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="duplicate asset names are not allowed in the same batch",
            )
        return names

    def _fetch_all_pages(fetch_fn, project_id: int, page_size: int = 100) -> List:
        """Fetch all records using offset/limit pagination."""
        all_records = []
        skip = 0
        while True:
            page = fetch_fn(
                db,
                skip=skip,
                limit=page_size,
                project_id=project_id,
                status="active",
            )
            if not page:
                break
            all_records.extend(page)
            if len(page) < page_size:
                break
            skip += page_size
        return all_records

    def _build_results(proposals, asset_kind: str) -> List[dict]:
        return [
            {
                "id": None,
                "name": proposal.name,
                "created": True,
                "asset_type": asset_kind,
                "description": proposal.description,
                "visual_description": proposal.visual_description,
            }
            for proposal in proposals
        ]

    def _process_asset(
        proposals,
        assets,
        association_model,
        asset_id_field: str,
        asset_kind: str,
        results: List[dict],
        names: List[str],
    ) -> None:
        nonlocal created_count, reused_count

        matches = {}
        for asset in assets:
            key = asset.name.strip().lower()
            if key not in matches:
                matches[key] = asset

        for proposal, name in zip(proposals, names):
            asset = matches.get(name)
            if asset is None:
                asset = models.Character(
                    project_id=project_id,
                    name=proposal.name,
                    description=proposal.description,
                    visual_description=proposal.visual_description,
                    status="active",
                ) if asset_kind == "character" else models.Environment(
                    project_id=project_id,
                    name=proposal.name,
                    description=proposal.description,
                    visual_description=proposal.visual_description,
                    status="active",
                )
                db.add(asset)
                db.flush()
                created_count += 1
                created = True
            else:
                reused_count += 1
                created = False

            association_filters = {
                "story_id": story_id,
                asset_id_field: asset.id,
            }
            association = (
                db.query(association_model)
                .filter_by(**association_filters)
                .first()
            )
            if association is None:
                db.add(
                    association_model(
                        story_id=story_id,
                        project_id=project_id,
                        **{asset_id_field: asset.id},
                    )
                )

            result = next(
                item for item in results
                if item["name"].strip().lower() == name and item["id"] is None
            )
            result["id"] = asset.id
            result["created"] = created

    try:
        character_names = _normalized_names(approval.characters)
        environment_names = _normalized_names(approval.environments)

        character_results = _build_results(approval.characters, "character")
        environment_results = _build_results(approval.environments, "environment")

        existing_characters = _fetch_all_pages(get_characters, project_id)
        existing_environments = _fetch_all_pages(get_environments, project_id)

        _process_asset(
            approval.characters,
            existing_characters,
            models.StoryCharacter,
            "character_id",
            "character",
            character_results,
            character_names,
        )
        _process_asset(
            approval.environments,
            existing_environments,
            models.StoryEnvironment,
            "environment_id",
            "environment",
            environment_results,
            environment_names,
        )

        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assets could not be approved due to a constraint violation",
        )
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return {
        "story_id": story_id,
        "project_id": project_id,
        "characters": character_results,
        "environments": environment_results,
        "created_count": created_count,
        "reused_count": reused_count,
    }


# ---------------------------------------------------------------------------
# Scene Asset Casting CRUD Operations (Milestone 05E-2B)
# ---------------------------------------------------------------------------

def get_scene_characters(db: Session, scene_id: int):
    """Return characters assigned to a scene, or None if the scene is not found."""
    scene = get_scene(db, scene_id)
    if not scene:
        return None
    return (
        db.query(models.Character)
        .join(
            models.SceneCharacter,
            models.SceneCharacter.character_id == models.Character.id,
        )
        .filter(models.SceneCharacter.scene_id == scene_id)
        .all()
    )

def get_scene_environments(db: Session, scene_id: int):
    """Return environments assigned to a scene, or None if the scene is not found."""
    scene = get_scene(db, scene_id)
    if not scene:
        return None
    return (
        db.query(models.Environment)
        .join(
            models.SceneEnvironment,
            models.SceneEnvironment.environment_id == models.Environment.id,
        )
        .filter(models.SceneEnvironment.scene_id == scene_id)
        .all()
    )

def assign_character_to_scene(
    db: Session, scene_id: int, character_id: int
) -> tuple:
    """Assign a character to a scene.

    Validates that:
    1. The scene exists.
    2. The character exists.
    3. The character belongs to the same project as the scene's parent story.
    4. The character is already linked to the parent story through StoryCharacter.

    Returns `(association, created)`. Raises StoryAssetAssociationError on failure.
    """
    scene = get_scene(db, scene_id)
    if not scene:
        raise StoryAssetAssociationError(
            "scene_not_found", f"Scene with id {scene_id} not found"
        )
    character = get_character(db, character_id)
    if not character:
        raise StoryAssetAssociationError(
            "asset_not_found", f"Character with id {character_id} not found"
        )
    story = get_story(db, scene.story_id)
    if character.project_id != story.project_id:
        raise StoryAssetAssociationError(
            "cross_project",
            "Character and scene's project must match",
        )
    # Check story-level linkage
    story_link = (
        db.query(models.StoryCharacter)
        .filter(
            models.StoryCharacter.story_id == scene.story_id,
            models.StoryCharacter.character_id == character_id,
        )
        .first()
    )
    if not story_link:
        raise StoryAssetAssociationError(
            "not_linked",
            "Character must be linked to the parent story before assignment to a scene",
        )

    existing = (
        db.query(models.SceneCharacter)
        .filter(
            models.SceneCharacter.scene_id == scene_id,
            models.SceneCharacter.character_id == character_id,
        )
        .first()
    )
    if existing:
        return existing, False

    association = models.SceneCharacter(
        scene_id=scene_id,
        character_id=character_id,
        story_id=scene.story_id,
        project_id=story.project_id,
    )
    db.add(association)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_concurrent = (
            db.query(models.SceneCharacter)
            .filter(
                models.SceneCharacter.scene_id == scene_id,
                models.SceneCharacter.character_id == character_id,
            )
            .first()
        )
        if existing_concurrent:
            return existing_concurrent, False
        raise

    db.refresh(association)
    return association, True

def assign_environment_to_scene(
    db: Session, scene_id: int, environment_id: int
) -> tuple:
    """Assign an environment to a scene. See assign_character_to_scene."""
    scene = get_scene(db, scene_id)
    if not scene:
        raise StoryAssetAssociationError(
            "scene_not_found", f"Scene with id {scene_id} not found"
        )
    environment = get_environment(db, environment_id)
    if not environment:
        raise StoryAssetAssociationError(
            "asset_not_found", f"Environment with id {environment_id} not found"
        )
    story = get_story(db, scene.story_id)
    if environment.project_id != story.project_id:
        raise StoryAssetAssociationError(
            "cross_project",
            "Environment and scene's project must match",
        )
    story_link = (
        db.query(models.StoryEnvironment)
        .filter(
            models.StoryEnvironment.story_id == scene.story_id,
            models.StoryEnvironment.environment_id == environment_id,
        )
        .first()
    )
    if not story_link:
        raise StoryAssetAssociationError(
            "not_linked",
            "Environment must be linked to the parent story before assignment to a scene",
        )

    existing = (
        db.query(models.SceneEnvironment)
        .filter(
            models.SceneEnvironment.scene_id == scene_id,
            models.SceneEnvironment.environment_id == environment_id,
        )
        .first()
    )
    if existing:
        return existing, False

    association = models.SceneEnvironment(
        scene_id=scene_id,
        environment_id=environment_id,
        story_id=scene.story_id,
        project_id=story.project_id,
    )
    db.add(association)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_concurrent = (
            db.query(models.SceneEnvironment)
            .filter(
                models.SceneEnvironment.scene_id == scene_id,
                models.SceneEnvironment.environment_id == environment_id,
            )
            .first()
        )
        if existing_concurrent:
            return existing_concurrent, False
        raise

    db.refresh(association)
    return association, True

def remove_character_from_scene(
    db: Session, scene_id: int, character_id: int
) -> str:
    """Remove character assignment from a scene.

    Returns `removed`, `association_not_found`, or `scene_not_found`.
    """
    scene = get_scene(db, scene_id)
    if not scene:
        return "scene_not_found"
    association = (
        db.query(models.SceneCharacter)
        .filter(
            models.SceneCharacter.scene_id == scene_id,
            models.SceneCharacter.character_id == character_id,
        )
        .first()
    )
    if not association:
        return "association_not_found"
    db.delete(association)
    db.commit()
    return "removed"

def remove_environment_from_scene(
    db: Session, scene_id: int, environment_id: int
) -> str:
    """Remove environment assignment from a scene.

    Returns `removed`, `association_not_found`, or `scene_not_found`.
    """
    scene = get_scene(db, scene_id)
    if not scene:
        return "scene_not_found"
    association = (
        db.query(models.SceneEnvironment)
        .filter(
            models.SceneEnvironment.scene_id == scene_id,
            models.SceneEnvironment.environment_id == environment_id,
        )
        .first()
    )
    if not association:
        return "association_not_found"
    db.delete(association)
    db.commit()
    return "removed"


# ---------------------------------------------------------------------------
# Scene Keyframe CRUD (Milestone 05F-1)
# ---------------------------------------------------------------------------
# A SceneKeyframe is an image version for a scene. Each scene may have
# multiple keyframes with unique version numbers, and at most one primary
# keyframe per scene (enforced by a partial unique index).


def get_scene_keyframe(db, keyframe_id: int):
    """Retrieve a single scene keyframe by its ID."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.id == keyframe_id)
        .first()
    )


def get_scene_keyframes(db, scene_id: int, skip: int = 0, limit: int = 100):
    """List keyframes belonging to a scene, ordered by version."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .order_by(models.SceneKeyframe.version)
        .offset(skip)
        .limit(limit)
        .all()
    )


def count_scene_keyframes(db, scene_id: int) -> int:
    """Return the count of keyframes for a scene."""
    return (
        db.query(models.SceneKeyframe)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .count()
    )


def _next_keyframe_version(db, scene_id: int) -> int:
    """Return the next positive version for a scene's keyframes (server-side)."""
    max_version = (
        db.query(models.SceneKeyframe.version)
        .filter(models.SceneKeyframe.scene_id == scene_id)
        .order_by(models.SceneKeyframe.version.desc())
        .first()
    )
    return (max_version[0] if max_version else 0) + 1


def _clear_scene_primary(db, scene_id: int) -> None:
    """Clear the current primary keyframe for a scene, if any, and flush.

    Must be flushed before a different keyframe is marked primary so the
    partial unique index is never violated, even briefly.
    """
    current = (
        db.query(models.SceneKeyframe)
        .filter(
            models.SceneKeyframe.scene_id == scene_id,
            models.SceneKeyframe.is_primary.is_(True),
        )
        .first()
    )
    if current is not None:
        current.is_primary = False
        db.flush()


def create_scene_keyframe(
    db,
    scene_id: int,
    keyframe: schemas.SceneKeyframeCreate,
) -> models.SceneKeyframe:
    """Create a new keyframe version for a scene.

    When ``is_primary`` is True, the previous primary is cleared and flushed
    first, then the new row is inserted, all in one transaction.

    Raises IntegrityError if the parent scene is missing, the version already
    exists, or a check constraint fails. The session is rolled back.
    """
    try:
        if keyframe.is_primary:
            _clear_scene_primary(db, scene_id)

        db_keyframe = models.SceneKeyframe(
            scene_id=scene_id,
            version=keyframe.version,
            file_path=keyframe.file_path,
            is_primary=keyframe.is_primary,
        )
        db.add(db_keyframe)
        db.commit()
        db.refresh(db_keyframe)
        return db_keyframe
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def create_scene_keyframe_upload(
    db,
    scene_id: int,
    file_path: str,
    is_primary: bool = False,
) -> models.SceneKeyframe:
    """Create a keyframe with a server-assigned version for an uploaded image.

    The version is assigned server-side as the next positive integer.
    """
    version = _next_keyframe_version(db, scene_id)
    return create_scene_keyframe(
        db=db,
        scene_id=scene_id,
        keyframe=schemas.SceneKeyframeCreate(
            version=version, file_path=file_path, is_primary=is_primary
        ),
    )


def update_scene_keyframe(
    db,
    keyframe_id: int,
    keyframe_update: schemas.SceneKeyframeUpdate,
) -> Optional[models.SceneKeyframe]:
    """Update a scene keyframe. Only provided fields are modified.

    Promoting a non-primary keyframe clears the previous primary and flushes
    before the target is set. Returns None if the keyframe is not found.
    """
    db_keyframe = get_scene_keyframe(db, keyframe_id)
    if not db_keyframe:
        return None

    update_data = keyframe_update.model_dump(exclude_unset=True)
    promoting = update_data.get("is_primary") is True and not db_keyframe.is_primary

    try:
        if promoting:
            _clear_scene_primary(db, db_keyframe.scene_id)

        for field, value in update_data.items():
            setattr(db_keyframe, field, value)

        db.commit()
        db.refresh(db_keyframe)
        return db_keyframe
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def set_primary_scene_keyframe(
    db,
    keyframe_id: int,
) -> Optional[models.SceneKeyframe]:
    """Set a keyframe as primary for its scene.

    The previous primary (if any) is cleared and flushed first so the
    partial unique index is never violated. Returns None if not found.
    """
    db_keyframe = get_scene_keyframe(db, keyframe_id)
    if not db_keyframe:
        return None

    if db_keyframe.is_primary:
        return db_keyframe

    try:
        _clear_scene_primary(db, db_keyframe.scene_id)
        db_keyframe.is_primary = True
        db.commit()
        db.refresh(db_keyframe)
        return db_keyframe
    except IntegrityError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def delete_scene_keyframe(db, keyframe_id: int) -> bool:
    """Delete a scene keyframe by ID. Returns True if deleted, False if missing."""
    db_keyframe = get_scene_keyframe(db, keyframe_id)
    if not db_keyframe:
        return False

    db.delete(db_keyframe)
    db.commit()
    return True
# ---------------------------------------------------------------------------
# Video Generation Job CRUD (Milestone 05F-4D-A)
# ---------------------------------------------------------------------------


def _compute_payload_fingerprint(
    scene_id: int,
    prompt: str,
    duration_seconds: Optional[int] = None,
    provider: str = "mock",
    model_id: Optional[str] = None,
) -> str:
    """Compute a deterministic, canonical SHA-256 fingerprint of the generation payload.

    Includes scene_id, prompt, duration_seconds, provider, and model_id.
    Extensible for future keyframe identifiers.
    """
    clean_prompt = (prompt or "").strip()
    clean_provider = (provider or "mock").strip().lower()
    clean_model = (model_id or "").strip()
    dur = int(duration_seconds) if duration_seconds is not None else 0

    # Deterministic canonical serialization format
    canonical_str = f"scene_id:{scene_id}|provider:{clean_provider}|model_id:{clean_model}|duration:{dur}|prompt:{clean_prompt}"
    return hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()


def get_video_generation_job(db: Session, job_id: int) -> Optional[models.VideoGenerationJob]:
    """Retrieve a single video generation job by its ID."""
    return (
        db.query(models.VideoGenerationJob)
        .filter(models.VideoGenerationJob.id == job_id)
        .first()
    )


def get_scene_video_generation_jobs(
    db: Session, scene_id: int, skip: int = 0, limit: int = 100
) -> List[models.VideoGenerationJob]:
    """List video generation jobs for a scene, ordered by creation time descending."""
    return (
        db.query(models.VideoGenerationJob)
        .filter(models.VideoGenerationJob.scene_id == scene_id)
        .order_by(models.VideoGenerationJob.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def get_video_generation_job_by_idempotency_key(
    db: Session, scene_id: int, idempotency_key: str
) -> Optional[models.VideoGenerationJob]:
    """Retrieve a video generation job by scene ID and idempotency key."""
    if not idempotency_key:
        return None
    return (
        db.query(models.VideoGenerationJob)
        .filter(
            models.VideoGenerationJob.scene_id == scene_id,
            models.VideoGenerationJob.idempotency_key == idempotency_key,
        )
        .first()
    )


def create_video_generation_job(
    db: Session,
    scene_id: int,
    job_in: schemas.VideoGenerationJobCreate,
    duration_seconds: Optional[int] = None,
) -> models.VideoGenerationJob:
    """Create a new video generation job for a scene.

    Safely handles duplicate idempotency keys by rolling back the transaction
    and returning the existing record if the payload fingerprint matches,
    or raising ValueError/HTTP conflict if the payload differs.
    """
    fingerprint = _compute_payload_fingerprint(
        scene_id=scene_id,
        prompt=job_in.prompt,
        duration_seconds=duration_seconds,
        provider=job_in.provider,
        model_id=job_in.model_id,
    )

    if job_in.idempotency_key:
        existing = get_video_generation_job_by_idempotency_key(
            db, scene_id, job_in.idempotency_key
        )
        if existing is not None:
            if existing.payload_fingerprint == fingerprint:
                return existing
            raise ValueError("Idempotency key reused with a conflicting payload")

    db_job = models.VideoGenerationJob(
        scene_id=scene_id,
        provider=job_in.provider,
        model_id=job_in.model_id,
        prompt=job_in.prompt,
        max_retries=job_in.max_retries,
        idempotency_key=job_in.idempotency_key,
        payload_fingerprint=fingerprint,
        status="pending",
        attempt_count=0,
        automatic_retry_count=0,
        manual_retry_count=0,
        fencing_token=0,
    )

    try:
        db.add(db_job)
        db.commit()
        db.refresh(db_job)
        return db_job
    except IntegrityError as exc:
        db.rollback()
        if job_in.idempotency_key:
            existing = get_video_generation_job_by_idempotency_key(
                db, scene_id, job_in.idempotency_key
            )
            if existing is not None:
                if existing.payload_fingerprint == fingerprint:
                    return existing
                raise ValueError("Idempotency key reused with a conflicting payload") from exc
        raise


def update_video_generation_job_fields(
    db: Session,
    job_id: int,
    job_update: schemas.VideoGenerationJobUpdate,
) -> Optional[models.VideoGenerationJob]:
    """Update permitted mutable fields on a video generation job.

    Protects immutable identifiers, worker ownership, and fencing tokens.
    Validates that a linked SceneVideo belongs to the same scene as the job.
    """
    db_job = get_video_generation_job(db, job_id)
    if not db_job:
        return None

    update_data = job_update.model_dump(exclude_unset=True)

    # Validate scene_video_id ownership if provided
    if "scene_video_id" in update_data and update_data["scene_video_id"] is not None:
        video_id = update_data["scene_video_id"]
        video = db.query(models.SceneVideo).filter(models.SceneVideo.id == video_id).first()
        if not video or video.scene_id != db_job.scene_id:
            raise ValueError("Linked SceneVideo must exist and belong to the same scene")

    # Allowed mutable fields explicit whitelist
    allowed_fields = {
        "status",
        "provider_job_id",
        "attempt_count",
        "automatic_retry_count",
        "manual_retry_count",
        "available_at",
        "error_message",
        "scene_video_id",
    }

    for field, value in update_data.items():
        if field in allowed_fields:
            setattr(db_job, field, value)

    try:
        db.commit()
        db.refresh(db_job)
        return db_job
    except IntegrityError:
        db.rollback()
        raise

# ---------------------------------------------------------------------------
# Worker Queue CRUD Functions (Milestone 05F-4D-B)
# ---------------------------------------------------------------------------


def claim_pending_job(
    db: Session, worker_id: str, lease_duration_seconds: int = 30
) -> Optional[models.VideoGenerationJob]:
    """Atomically claim one eligible pending job using a short BEGIN IMMEDIATE transaction.

    Increments attempt_count and fencing_token by 1, sets status='generating',
    records locked_by and available_at, and sets locked_until.
    """
    from sqlalchemy import text
    from datetime import datetime, timezone, timedelta

    db.execute(text("BEGIN IMMEDIATE"))

    job = (
        db.query(models.VideoGenerationJob)
        .filter(models.VideoGenerationJob.status == "pending")
        .order_by(models.VideoGenerationJob.available_at.asc(), models.VideoGenerationJob.created_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )

    if not job:
        db.commit()
        return None

    now = datetime.now()
    job.status = "generating"
    job.locked_by = worker_id
    job.fencing_token += 1
    job.attempt_count += 1
    job.available_at = now
    job.locked_until = now + timedelta(seconds=lease_duration_seconds)
    job.updated_at = now

    db.commit()
    db.refresh(job)
    return job


def heartbeat_job(
    db: Session, job_id: int, worker_id: str, fencing_token: int, lease_extension_seconds: int = 30
) -> Optional[models.VideoGenerationJob]:
    """Extend lease for an actively leased job with strict ownership and fencing validation.

    Supports every active processing state that requires a lease:
    submitting, generating, and downloading. Does NOT increment fencing_token.
    Validates job_id, locked_by, fencing_token, active status, and unexpired lease.
    Terminal states (completed, failed, cancelled) and non-leased states
    (pending, submission_unknown) are rejected.
    """
    from datetime import datetime, timedelta

    ACTIVE_LEASED_STATUSES = {"submitting", "generating", "downloading"}

    db_job = get_video_generation_job(db, job_id)
    if not db_job:
        return None

    now = datetime.now()
    if (
        db_job.status not in ACTIVE_LEASED_STATUSES
        or db_job.locked_by != worker_id
        or db_job.fencing_token != fencing_token
        or not db_job.locked_until
        or db_job.locked_until <= now
    ):
        return None

    db_job.available_at = now
    db_job.locked_until = now + timedelta(seconds=lease_extension_seconds)
    db_job.updated_at = now

    db.commit()
    db.refresh(db_job)
    return db_job


def complete_video_generation_job(
    db: Session,
    job_id: int,
    worker_id: str,
    fencing_token: int,
    scene_video_id: Optional[int] = None,
    error_message: Optional[str] = None,
) -> Optional[models.VideoGenerationJob]:
    """Finalize a job as completed or failed with strict fencing token and ownership validation."""
    from datetime import datetime, timezone

    db_job = get_video_generation_job(db, job_id)
    if not db_job:
        return None

    now = datetime.now()
    if (
        db_job.locked_by != worker_id
        or db_job.fencing_token != fencing_token
    ):
        return None

    if scene_video_id is not None:
        video = db.query(models.SceneVideo).filter(models.SceneVideo.id == scene_video_id).first()
        if not video or video.scene_id != db_job.scene_id:
            raise ValueError("Linked SceneVideo must exist and belong to the same scene")
        db_job.scene_video_id = scene_video_id

    if error_message:
        db_job.status = "failed"
        db_job.error_message = error_message
    else:
        linked_video_id = scene_video_id if scene_video_id is not None else db_job.scene_video_id
        if linked_video_id is None:
            raise ValueError("Cannot complete a video generation job without a linked SceneVideo")
        video = db.query(models.SceneVideo).filter(models.SceneVideo.id == linked_video_id).first()
        if not video or video.scene_id != db_job.scene_id:
            raise ValueError("Linked SceneVideo must exist and belong to the same scene")
        db_job.scene_video_id = linked_video_id
        db_job.status = "completed"

    db_job.locked_by = None
    db_job.locked_until = None
    db_job.updated_at = now

    db.commit()
    db.refresh(db_job)
    return db_job


def fail_video_generation_job(
    db: Session,
    job_id: int,
    worker_id: str,
    fencing_token: int,
    error_message: str,
) -> Optional[models.VideoGenerationJob]:
    """Convenience wrapper to fail a job with ownership checks."""
    return complete_video_generation_job(
        db, job_id, worker_id, fencing_token, error_message=error_message
    )


def recover_expired_leases(db: Session) -> int:
    """Sweep for expired generating jobs and handle lease recovery or retry exhaustion.

    - submission_unknown jobs are NEVER auto-resubmitted; left for manual review.
    - If automatic_retry_count < max_retries, increments automatic_retry_count and returns to 'pending'.
    - If automatic_retry_count >= max_retries, transitions to 'failed'.
    Returns the count of recovered/failed jobs.
    """
    from datetime import datetime, timezone
    from sqlalchemy import text

    db.execute(text("BEGIN IMMEDIATE"))
    now = datetime.now()

    expired_jobs = (
        db.query(models.VideoGenerationJob)
        .filter(
            models.VideoGenerationJob.status == "generating",
            models.VideoGenerationJob.locked_until.isnot(None),
            models.VideoGenerationJob.locked_until <= now,
        )
        .all()
    )

    recovered_count = 0
    for job in expired_jobs:
        if job.status == "submission_unknown":
            continue

        if job.automatic_retry_count < job.max_retries:
            job.automatic_retry_count += 1
            job.status = "pending"
            job.locked_by = None
            job.locked_until = None
            # job.available_at = None
            job.error_message = f"Lease expired while generating (auto retry {job.automatic_retry_count}/{job.max_retries})"
            job.updated_at = now
        else:
            job.status = "failed"
            job.locked_by = None
            job.locked_until = None
            # job.available_at = None
            job.error_message = f"Max retries ({job.max_retries}) exceeded due to lease expiration"
            job.updated_at = now
        recovered_count += 1

    db.commit()
    return recovered_count
def associate_provider_job_id(
    db: Session,
    job_id: int,
    worker_id: str,
    fencing_token: int,
    provider_job_id: str,
) -> bool:
    """Atomically associate a provider job ID with an active generation job under strict fencing control."""
    from datetime import datetime
    now = datetime.now()

    try:
        stmt = (
            models.VideoGenerationJob.__table__.update()
            .where(
                models.VideoGenerationJob.id == job_id,
                models.VideoGenerationJob.locked_by == worker_id,
                models.VideoGenerationJob.fencing_token == fencing_token,
                models.VideoGenerationJob.status == "generating",
                models.VideoGenerationJob.locked_until > now,
                (models.VideoGenerationJob.provider_job_id.is_(None)) | (models.VideoGenerationJob.provider_job_id == provider_job_id)
            )
            .values(provider_job_id=provider_job_id, updated_at=now)
        )
        result = db.execute(stmt)
        db.commit()
        return result.rowcount > 0
    except Exception:
        db.rollback()
        raise
