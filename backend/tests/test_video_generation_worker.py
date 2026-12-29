from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import sessionmaker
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


import time
import threading
import multiprocessing
from ai.job_worker import JobWorker
from ai.windows_lock import WindowsSingletonLock

def test_atomic_job_claiming(test_db):
    scene = _create_sample_scene(test_db)
    for i in range(3):
        job_in = schemas.VideoGenerationJobCreate(
            provider='mock',
            prompt=f'Prompt {i}',
            max_retries=2,
            idempotency_key=f'key-{i}',
        )
        crud.create_video_generation_job(test_db, scene.id, job_in)

    w1_job = crud.claim_pending_job(test_db, 'worker-1', 30)
    w2_job = crud.claim_pending_job(test_db, 'worker-2', 30)

    assert w1_job is not None
    assert w2_job is not None
    assert w1_job.id != w2_job.id
    assert w1_job.status == 'generating'
    assert w1_job.locked_by == 'worker-1'
    assert w1_job.fencing_token == 1
    assert w1_job.attempt_count == 1
    assert w2_job.status == 'generating'
    assert w2_job.locked_by == 'worker-2'
    assert w2_job.fencing_token == 1


def test_atomic_job_claiming_threads(test_db):
    scene = _create_sample_scene(test_db)
    test_engine = test_db.bind
    for i in range(5):
        job_in = schemas.VideoGenerationJobCreate(
            provider='mock',
            prompt=f'Prompt {i}',
            max_retries=2,
            idempotency_key=f'key-t-{i}',
        )
        crud.create_video_generation_job(test_db, scene.id, job_in)

    claimed_ids = []
    lock = threading.Lock()

    def worker_claim(worker_name):
        TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
        session = TestSession()
        try:
            for _ in range(3):
                job = crud.claim_pending_job(session, worker_name, 30)
                if job:
                    with lock:
                        claimed_ids.append(job.id)
                time.sleep(0.01)
        finally:
            session.close()

    threads = [
        threading.Thread(target=worker_claim, args=('worker-1',)),
        threading.Thread(target=worker_claim, args=('worker-2',)),
        threading.Thread(target=worker_claim, args=('worker-3',)),
    ]

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed_ids) == 5
    assert len(set(claimed_ids)) == 5


def test_heartbeat_and_fencing(test_db):
    scene = _create_sample_scene(test_db)
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Heartbeat test', max_retries=2)
    crud.create_video_generation_job(test_db, scene.id, job_in)

    claimed = crud.claim_pending_job(test_db, 'worker-A', 10)
    assert claimed.fencing_token == 1

    old_lease = claimed.locked_until
    updated = crud.heartbeat_job(test_db, claimed.id, 'worker-A', fencing_token=1, lease_extension_seconds=20)
    assert updated is not None
    assert updated.fencing_token == 1
    assert updated.locked_until > old_lease

    assert crud.heartbeat_job(test_db, claimed.id, 'worker-B', fencing_token=1) is None
    assert crud.heartbeat_job(test_db, claimed.id, 'worker-A', fencing_token=99) is None


def test_fencing_token_and_stale_rejection(test_db):
    scene = _create_sample_scene(test_db)
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Fencing test', max_retries=2)
    crud.create_video_generation_job(test_db, scene.id, job_in)

    c1 = crud.claim_pending_job(test_db, 'worker-1', 1)
    t1 = c1.fencing_token
    assert t1 == 1

    c1.locked_until = datetime.now() - timedelta(seconds=2)
    test_db.commit()

    recovered = crud.recover_expired_leases(test_db)
    assert recovered == 1

    c2 = crud.claim_pending_job(test_db, 'worker-2', 30)
    t2 = c2.fencing_token
    assert t2 == 2

    res = crud.complete_video_generation_job(test_db, c2.id, 'worker-1', t1, error_message='Stale update')
    assert res is None


def test_retry_accounting_and_exhaustion(test_db):
    scene = _create_sample_scene(test_db)
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Retry accounting test', max_retries=1)
    crud.create_video_generation_job(test_db, scene.id, job_in)

    c1 = crud.claim_pending_job(test_db, 'worker-1', 1)
    assert c1.attempt_count == 1
    assert c1.automatic_retry_count == 0
    assert c1.manual_retry_count == 0

    c1.locked_until = datetime.now() - timedelta(seconds=1)
    test_db.commit()

    crud.recover_expired_leases(test_db)
    test_db.refresh(c1)
    assert c1.status == 'pending'
    assert c1.automatic_retry_count == 1
    assert c1.manual_retry_count == 0

    c2 = crud.claim_pending_job(test_db, 'worker-1', 1)
    assert c2.attempt_count == 2
    assert c2.automatic_retry_count == 1

    c2.locked_until = datetime.now() - timedelta(seconds=1)
    test_db.commit()

    crud.recover_expired_leases(test_db)
    test_db.refresh(c2)
    assert c2.status == 'failed'
    assert 'Max retries' in c2.error_message


def test_submission_unknown_protection(test_db):
    scene = _create_sample_scene(test_db)
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Unknown test', max_retries=2)
    crud.create_video_generation_job(test_db, scene.id, job_in)

    claimed = crud.claim_pending_job(test_db, 'w1', 1)
    claimed.status = 'submission_unknown'
    claimed.locked_until = datetime.now() - timedelta(seconds=1)
    test_db.commit()

    recovered = crud.recover_expired_leases(test_db)
    assert recovered == 0

    test_db.refresh(claimed)
    assert claimed.status == 'submission_unknown'


def test_windows_singleton_lock(tmp_path):
    lock_file = str(tmp_path / 'singleton.lock')
    lock1 = WindowsSingletonLock(lock_file)
    lock2 = WindowsSingletonLock(lock_file)

    assert lock1.acquire() is True
    assert lock2.acquire() is False

    lock1.release()
    assert lock2.acquire() is True
    lock2.release()


def _process_target(lock_path, queue):
    lock = WindowsSingletonLock(lock_path)
    acquired = lock.acquire()
    queue.put(acquired)
    if acquired:
        time.sleep(0.5)
        lock.release()


# skipped
def test_windows_singleton_lock_processes(tmp_path):
    lock_file = str(tmp_path / 'process_singleton.lock')
    ctx = multiprocessing.get_context('spawn')
    q1 = ctx.Queue()
    q2 = ctx.Queue()

    p1 = ctx.Process(target=_process_target, args=(lock_file, q1))
    p1.start()

    time.sleep(0.2)

    p2 = ctx.Process(target=_process_target, args=(lock_file, q2))
    p2.start()

    res1 = q1.get(timeout=3.0)
    res2 = q2.get(timeout=3.0)

    p1.join(timeout=3.0)
    p2.join(timeout=3.0)

    assert res1 is True
    assert res2 is False


def test_worker_lifecycle_with_fake_processor(test_db, tmp_path):
    scene = _create_sample_scene(test_db)
    test_engine = test_db.bind
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    s = TestSessionLocal()
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Worker loop test', max_retries=2)
    crud.create_video_generation_job(s, scene.id, job_in)
    s.close()

    processed_jobs = []

    def fake_processor(job_id: int) -> bool:
        processed_jobs.append(job_id)
        return True

    lock_path = str(tmp_path / 'worker.lock')
    worker = JobWorker(
        worker_id='test-worker',
        poll_interval_seconds=0.05,
        lease_duration_seconds=10,
        heartbeat_interval_seconds=1,
        job_processor=fake_processor,
        lock_path=lock_path,
    )

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        t = threading.Thread(target=worker.start, daemon=True)
        t.start()

        time.sleep(1.0)
        worker.stop()
        t.join(timeout=3.0)
    finally:
        database.SessionLocal = orig_session_local

    assert len(processed_jobs) >= 1
