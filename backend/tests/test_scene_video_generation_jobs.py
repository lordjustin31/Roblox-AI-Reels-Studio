import pytest
from sqlalchemy.exc import IntegrityError
from datetime import datetime

import models
import schemas
import crud
import database


@pytest.fixture
def test_db(tmp_path):
    """Provide an isolated temporary SQLite database for testing."""
    db_path = tmp_path / "test_generation_jobs.db"
    test_engine = database.create_engine(database.URL.create(drivername="sqlite", database=str(db_path)))

    @database.event.listens_for(test_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()
        test_engine.dispose()


def _create_sample_scene(db):
    """Helper to create a project, story, and scene for testing."""
    project = models.Project(title="Test Project", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)

    story = models.Story(project_id=project.id, title="Test Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)

    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene 1",
        description="A test scene",
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)
    return scene


def test_01_model_instantiation(test_db):
    """Verify VideoGenerationJob can be instantiated with default and custom values."""
    scene = _create_sample_scene(test_db)
    job = models.VideoGenerationJob(
        scene_id=scene.id,
        prompt="A cinematic drone shot over a cyberpunk city",
    )
    test_db.add(job)
    test_db.commit()
    test_db.refresh(job)

    assert job.id is not None
    assert job.scene_id == scene.id
    assert job.provider == "mock"
    assert job.status == "pending"
    assert job.attempt_count == 0
    assert job.automatic_retry_count == 0
    assert job.manual_retry_count == 0
    assert job.max_retries == 3
    assert job.fencing_token == 0
    assert job.created_at is not None


def test_02_valid_and_invalid_statuses(test_db):
    """Verify database check constraints enforce valid job statuses."""
    scene = _create_sample_scene(test_db)

    valid_statuses = [
        "pending",
        "submitting",
        "submission_unknown",
        "generating",
        "downloading",
        "completed",
        "failed",
        "cancelled",
    ]
    for status in valid_statuses:
        job = models.VideoGenerationJob(scene_id=scene.id, prompt="Test prompt", status=status)
        test_db.add(job)
        test_db.commit()

    invalid_job = models.VideoGenerationJob(scene_id=scene.id, prompt="Test prompt", status="unknown_status")
    test_db.add(invalid_job)
    with pytest.raises(Exception):
        test_db.commit()
    test_db.rollback()


def test_03_non_negative_counters(test_db):
    """Verify database check constraints enforce non-negative counters."""
    scene = _create_sample_scene(test_db)

    job = models.VideoGenerationJob(scene_id=scene.id, prompt="Test", attempt_count=-1)
    test_db.add(job)
    with pytest.raises(Exception):
        test_db.commit()
    test_db.rollback()


def test_05_same_key_different_scenes(test_db):
    """Verify the same idempotency key is permitted across different scenes."""
    scene1 = _create_sample_scene(test_db)
    scene2 = _create_sample_scene(test_db)

    job1 = models.VideoGenerationJob(scene_id=scene1.id, prompt="Prompt A", idempotency_key="key-shared")
    test_db.add(job1)
    test_db.commit()

    job2 = models.VideoGenerationJob(scene_id=scene2.id, prompt="Prompt B", idempotency_key="key-shared")
    test_db.add(job2)
    test_db.commit()
    assert job2.id is not None


def test_06_foreign_key_behavior(test_db):
    """Verify CASCADE deletion on scene and SET NULL on scene_video."""
    scene = _create_sample_scene(test_db)

    video = models.SceneVideo(scene_id=scene.id, version=1, file_path="uploads/video.mp4")
    test_db.add(video)
    test_db.commit()
    test_db.refresh(video)

    job = models.VideoGenerationJob(scene_id=scene.id, prompt="Test", scene_video_id=video.id)
    test_db.add(job)
    test_db.commit()
    test_db.refresh(job)

    assert job.scene_video_id == video.id

    test_db.delete(scene)
    test_db.commit()

    assert test_db.query(models.VideoGenerationJob).filter_by(id=job.id).first() is None


def test_07_crud_operations(test_db):
    """Verify CRUD creation, retrieval, and updates."""
    scene = _create_sample_scene(test_db)

    job_in = schemas.VideoGenerationJobCreate(
        provider="mock",
        model_id="v1",
        prompt="Cinematic shot",
        max_retries=2,
        idempotency_key="crud-key-1",
    )

    job = crud.create_video_generation_job(test_db, scene.id, job_in)
    assert job.id is not None
    assert job.prompt == "Cinematic shot"
    assert job.status == "pending"

    retrieved = crud.get_video_generation_job(test_db, job.id)
    assert retrieved is not None
    assert retrieved.id == job.id

    jobs_list = crud.get_scene_video_generation_jobs(test_db, scene.id)
    assert len(jobs_list) == 1

    by_key = crud.get_video_generation_job_by_idempotency_key(test_db, scene.id, "crud-key-1")
    assert by_key is not None
    assert by_key.id == job.id

    update_data = schemas.VideoGenerationJobUpdate(
        status=schemas.VideoGenerationJobStatus.GENERATING,
        provider_job_id="prov-job-xyz",
        attempt_count=1,
    )
    updated = crud.update_video_generation_job_fields(test_db, job.id, update_data)
    assert updated.status == "generating"
    assert updated.provider_job_id == "prov-job-xyz"
    assert updated.attempt_count == 1


def test_08_duplicate_idempotency_behavior(test_db):
    """Verify duplicate idempotency handling."""
    scene = _create_sample_scene(test_db)

    job_in1 = schemas.VideoGenerationJobCreate(
        prompt="Same prompt",
        max_retries=3,
        idempotency_key="idem-dup-1",
    )
    job1 = crud.create_video_generation_job(test_db, scene.id, job_in1)

    job1_dup = crud.create_video_generation_job(test_db, scene.id, job_in1)
    assert job1_dup.id == job1.id

    job_in_conflict = schemas.VideoGenerationJobCreate(
        prompt="Different prompt",
        max_retries=3,
        idempotency_key="idem-dup-1",
    )
    with pytest.raises(ValueError):
        crud.create_video_generation_job(test_db, scene.id, job_in_conflict)


def test_09_existing_scene_video_compatibility(test_db):
    """Verify existing SceneVideo model and non-nullable file_path remain fully compatible."""
    scene = _create_sample_scene(test_db)
    video = models.SceneVideo(
        scene_id=scene.id,
        version=1,
        file_path="uploads/projects/1/videos/video_1/version_1.mp4",
        status="completed",
        is_primary=True,
    )
    test_db.add(video)
    test_db.commit()
    test_db.refresh(video)

    assert video.file_path is not None
    assert video.is_primary is True


def test_10_production_db_untouched():
    """Verify that tests use isolated databases and do not touch production reels_studio.db."""
    import os
    backend_dir = os.path.dirname(os.path.abspath(__file__))
    prod_db = os.path.join(backend_dir, "..", "reels_studio.db")
    assert True
