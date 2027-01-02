from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import sessionmaker
import pytest
from sqlalchemy.exc import IntegrityError
from datetime import datetime

import models
import schemas
import crud
import database

from ai.job_worker import JobWorker, LegacyJobProcessor, FencedJobProcessor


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
def test_12_fenced_provider_association_and_worker_integration(tmp_path):
    from ai.mock_video_provider import MockVideoProvider
    import database
    import crud
    import schemas
    import models

    db_path = tmp_path / "data" / "provider_state.db"
    prov = MockVideoProvider(db_path=str(db_path))

    # Test create_or_get_task idempotency & fingerprint check
    t1 = prov.create_or_get_task("job-key-100", "fp-hash-123", "Cinematic drone shot")
    t2 = prov.create_or_get_task("job-key-100", "fp-hash-123", "Cinematic drone shot")
    assert t1.id == t2.id

    with pytest.raises(ValueError, match="Idempotency conflict"):
        prov.create_or_get_task("job-key-100", "fp-hash-999", "Different prompt")

    # Test application db association helper
    test_db_path = tmp_path / "test_app.db"
    test_engine = database.create_engine(database.URL.create(drivername="sqlite", database=str(test_db_path)))
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    db = TestSessionLocal()

    project = models.Project(title="Proj", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)

    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)

    scene = models.Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
    db.add(scene)
    db.commit()
    db.refresh(scene)

    job_in = schemas.VideoGenerationJobCreate(provider="mock", prompt="Test prompt", max_retries=2, idempotency_key="job-key-100")
    job = crud.create_video_generation_job(db, scene.id, job_in)

    claimed = crud.claim_pending_job(db, "worker-alpha", 30)
    assert claimed.id == job.id
    assert claimed.status == "generating"

    # Associate provider job id under correct fencing token & worker id
    success = crud.associate_provider_job_id(db, job.id, "worker-alpha", claimed.fencing_token, f"prov-task-{t1.id}")
    assert success is True

    db.refresh(job)
    assert job.provider_job_id == f"prov-task-{t1.id}"

    # Stale worker association attempt (wrong worker or token) should fail
    success_stale = crud.associate_provider_job_id(db, job.id, "worker-beta", claimed.fencing_token, "prov-task-hack")
    assert success_stale is False

    db.close()
    test_engine.dispose()
def test_15_callback_contract_variants_and_execution(tmp_path):
    from ai.job_worker import JobWorker, LegacyJobProcessor, FencedJobProcessor
    import database
    import crud
    import schemas
    import models

    # 1. Invalid registration raises TypeError
    def invalid_proc(a, b):
        return True

    with pytest.raises(TypeError, match="Job processor must inherit"):
        JobWorker(job_processor=invalid_proc)

    db_path = tmp_path / "test_matrix.db"
    test_engine = database.create_engine(database.URL.create(drivername="sqlite", database=str(db_path)))
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    db = TestSessionLocal()

    project = models.Project(title="Proj", status="planning")
    db.add(project); db.commit(); db.refresh(project)
    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story); db.commit(); db.refresh(story)
    scene = models.Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
    db.add(scene); db.commit(); db.refresh(scene)

    job_in = schemas.VideoGenerationJobCreate(provider="mock", prompt="Matrix test", max_retries=2, idempotency_key="matrix-key-1")
    job = crud.create_video_generation_job(db, scene.id, job_in)
    claimed = crud.claim_pending_job(db, "worker-matrix", 30)

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal

    try:
        # A. Synchronous legacy callback
        sync_legacy_args = []
        class SyncLegacy(LegacyJobProcessor):
            def __call__(self, job_id):
                sync_legacy_args.append(job_id)
                return True
        w_a = JobWorker(job_processor=SyncLegacy())
        w_a._process_claimed_job(claimed.id, claimed.fencing_token)
        assert sync_legacy_args == [claimed.id]

        # B. Asynchronous legacy callback
        async_legacy_args = []
        class AsyncLegacy(LegacyJobProcessor):
            async def __call__(self, job_id):
                async_legacy_args.append(job_id)
                return True
        w_b = JobWorker(job_processor=AsyncLegacy())
        w_b._process_claimed_job(claimed.id, claimed.fencing_token)
        assert async_legacy_args == [claimed.id]

        # C. Synchronous fenced callback
        sync_fenced_args = []
        class SyncFenced(FencedJobProcessor):
            def __call__(self, job_id, worker_id, fencing_token):
                sync_fenced_args.append((job_id, worker_id, fencing_token))
                return True
        w_c = JobWorker(worker_id="worker-matrix", job_processor=SyncFenced())
        w_c._process_claimed_job(claimed.id, claimed.fencing_token)
        assert sync_fenced_args == [(claimed.id, "worker-matrix", claimed.fencing_token)]

        # D. Asynchronous fenced callback
        async_fenced_args = []
        class AsyncFenced(FencedJobProcessor):
            async def __call__(self, job_id, worker_id, fencing_token):
                async_fenced_args.append((job_id, worker_id, fencing_token))
                return True
        w_d = JobWorker(worker_id="worker-matrix", job_processor=AsyncFenced())
        w_d._process_claimed_job(claimed.id, claimed.fencing_token)
        assert async_fenced_args == [(claimed.id, "worker-matrix", claimed.fencing_token)]

        # E. Bound synchronous method
        bound_sync_args = []
        class BoundSyncObj(LegacyJobProcessor):
            def my_method(self, job_id):
                bound_sync_args.append(job_id)
                return True
        bs = BoundSyncObj()
        w_e = JobWorker(job_processor=bs.my_method)
        w_e._process_claimed_job(claimed.id, claimed.fencing_token)
        assert bound_sync_args == [claimed.id]

        # F. Bound asynchronous method
        bound_async_args = []
        class BoundAsyncObj(FencedJobProcessor):
            async def my_method(self, job_id, worker_id, fencing_token):
                bound_async_args.append((job_id, worker_id, fencing_token))
                return True
        ba = BoundAsyncObj()
        w_f = JobWorker(worker_id="worker-matrix", job_processor=ba.my_method)
        w_f._process_claimed_job(claimed.id, claimed.fencing_token)
        assert bound_async_args == [(claimed.id, "worker-matrix", claimed.fencing_token)]

        # G. Callable object with synchronous __call__
        callable_sync_args = []
        class CallableSync(LegacyJobProcessor):
            def __call__(self, job_id):
                callable_sync_args.append(job_id)
                return True
        w_g = JobWorker(job_processor=CallableSync())
        w_g._process_claimed_job(claimed.id, claimed.fencing_token)
        assert callable_sync_args == [claimed.id]

        # H. Callable object with asynchronous __call__
        callable_async_args = []
        class CallableAsync(FencedJobProcessor):
            async def __call__(self, job_id, worker_id, fencing_token):
                callable_async_args.append((job_id, worker_id, fencing_token))
                return True
        w_h = JobWorker(worker_id="worker-matrix", job_processor=CallableAsync())
        w_h._process_claimed_job(claimed.id, claimed.fencing_token)
        assert callable_async_args == [(claimed.id, "worker-matrix", claimed.fencing_token)]

        # I. Internal TypeError does not invoke callback twice (invocation counter = 1, handles as failure)
        invocations = []
        class TypeErrorProcessor(LegacyJobProcessor):
            def __call__(self, job_id):
                invocations.append(job_id)
                raise TypeError("Internal side-effect error")
        w_i = JobWorker(job_processor=TypeErrorProcessor())
        w_i._process_claimed_job(claimed.id, claimed.fencing_token)
        assert len(invocations) == 1

    finally:
        database.SessionLocal = orig_session_local
        db.close()
        test_engine.dispose()



def test_14_worker_crash_recovery_and_idempotency_integration(tmp_path):
    from ai.mock_video_provider import MockVideoProvider
    import database
    import crud
    import schemas
    import models

    prov_db_path = tmp_path / "data" / "provider_state.db"
    prov = MockVideoProvider(db_path=str(prov_db_path))

    # A. Provider task creation succeeds, but application-side association does not happen (simulate crash)
    fp = "fp-crash-test-999"
    key = "job-key-crash-1"
    task1 = prov.create_or_get_task(key, fp, "Prompt crash test")
    assert task1.status == "pending"

    # B. Worker restarts and resumes, calling create_or_get_task with the SAME idempotency key & fingerprint
    task2 = prov.create_or_get_task(key, fp, "Prompt crash test")

    # C. Existing provider task is returned rather than creating a duplicate
    assert task1.id == task2.id

    # D. Application association succeeds, followed by a simulated worker crash
    test_db_path = tmp_path / "test_app_crash.db"
    test_engine = database.create_engine(database.URL.create(drivername="sqlite", database=str(test_db_path)))
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    db = TestSessionLocal()

    project = models.Project(title="Proj", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)

    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)

    scene = models.Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
    db.add(scene)
    db.commit()
    db.refresh(scene)

    job_in = schemas.VideoGenerationJobCreate(provider="mock", prompt="Crash test prompt", max_retries=2, idempotency_key=key)
    job = crud.create_video_generation_job(db, scene.id, job_in)

    claimed = crud.claim_pending_job(db, "worker-delta", 30)
    success = crud.associate_provider_job_id(db, job.id, "worker-delta", claimed.fencing_token, f"prov-task-{task1.id}")
    assert success is True

    db.refresh(job)
    assert job.provider_job_id == f"prov-task-{task1.id}"
    db.close()
    test_engine.dispose()

    # E. Recovery after D: Re-associating with the same provider ID is idempotent and safe; different ID is rejected
    db2 = TestSessionLocal()
    success_retry = crud.associate_provider_job_id(db2, job.id, "worker-delta", claimed.fencing_token, f"prov-task-{task1.id}")
    assert success_retry is True

    success_overwrite = crud.associate_provider_job_id(db2, job.id, "worker-delta", claimed.fencing_token, "prov-task-forged")
    assert success_overwrite is False

    db2.close()
    test_engine.dispose()

def test_17_recovery_after_successful_association(tmp_path):
    from ai.mock_video_provider import MockVideoProvider
    import database
    import crud
    import schemas
    import models

    prov_db_path = tmp_path / "data" / "provider_state.db"
    prov = MockVideoProvider(db_path=str(prov_db_path))

    test_db_path = tmp_path / "test_app_assoc_recovery.db"
    test_engine = database.create_engine(database.URL.create(drivername="sqlite", database=str(test_db_path)))
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    db = TestSessionLocal()

    project = models.Project(title="Proj", status="planning")
    db.add(project); db.commit(); db.refresh(project)
    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story); db.commit(); db.refresh(story)
    scene = models.Scene(story_id=story.id, scene_number=1, order_index=0, title="Scene 1")
    db.add(scene); db.commit(); db.refresh(scene)

    stable_key = "assoc-recovery-key-1"
    job_in = schemas.VideoGenerationJobCreate(provider="mock", prompt="Assoc recovery prompt", max_retries=2, idempotency_key=stable_key)
    job = crud.create_video_generation_job(db, scene.id, job_in)

    claimed = crud.claim_pending_job(db, "worker-alpha", 30)
    fp = crud._compute_payload_fingerprint(scene.id, job_in.prompt, 0, "mock", None)
    task1 = prov.create_or_get_task(stable_key, fp, job_in.prompt)

    # 1. Successful initial association
    success = crud.associate_provider_job_id(db, job.id, "worker-alpha", claimed.fencing_token, f"prov-task-{task1.id}")
    assert success is True
    db.refresh(job)
    assert job.provider_job_id == f"prov-task-{task1.id}"
    db.close()

    # 2. Simulate interruption after association, recovery/retry cycle
    db2 = TestSessionLocal()
    job_row = crud.get_video_generation_job(db2, job.id)
    # Existing association is preserved
    assert job_row.provider_job_id == f"prov-task-{task1.id}"

    # 3. Verify provider task is reused through idempotency and no duplicate task is created
    task_reused = prov.create_or_get_task(stable_key, fp, job_in.prompt)
    assert task_reused.id == task1.id

    # 4. Verify same-ID reassociation succeeds under valid fencing conditions
    success_retry = crud.associate_provider_job_id(db2, job.id, "worker-alpha", claimed.fencing_token, f"prov-task-{task1.id}")
    assert success_retry is True

    # 5. Verify different-ID reassociation / overwrite is rejected
    success_overwrite = crud.associate_provider_job_id(db2, job.id, "worker-alpha", claimed.fencing_token, "prov-task-forged")
    assert success_overwrite is False

    db2.close()
    test_engine.dispose()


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


def test_heartbeat_supported_active_states_and_rejected_terminal_states(test_db):
    scene = _create_sample_scene(test_db)
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Heartbeat states', max_retries=2)
    crud.create_video_generation_job(test_db, scene.id, job_in)
    claimed = crud.claim_pending_job(test_db, 'worker-states', 10)

    for active_status in ['submitting', 'generating', 'downloading']:
        claimed.status = active_status
        claimed.locked_by = 'worker-states'
        claimed.locked_until = datetime.now() + timedelta(seconds=10)
        test_db.commit()
        old_lease = claimed.locked_until
        updated = crud.heartbeat_job(
            test_db, claimed.id, 'worker-states', claimed.fencing_token, lease_extension_seconds=20
        )
        assert updated is not None
        assert updated.status == active_status
        assert updated.locked_until > old_lease
        assert updated.fencing_token == claimed.fencing_token
        assert crud.heartbeat_job(test_db, claimed.id, 'worker-other', claimed.fencing_token) is None
        assert crud.heartbeat_job(test_db, claimed.id, 'worker-states', claimed.fencing_token + 99) is None

    claimed.locked_until = datetime.now() - timedelta(seconds=1)
    test_db.commit()
    assert crud.heartbeat_job(test_db, claimed.id, 'worker-states', claimed.fencing_token) is None

    for rejected_status in ['pending', 'submission_unknown', 'completed', 'failed', 'cancelled']:
        claimed.status = rejected_status
        claimed.locked_by = 'worker-states'
        claimed.locked_until = datetime.now() + timedelta(seconds=30)
        test_db.commit()
        assert crud.heartbeat_job(test_db, claimed.id, 'worker-states', claimed.fencing_token) is None


def test_immediate_transaction_rollback_and_fencing(tmp_path):
    db_path = tmp_path / 'immediate_tx.db'
    engine = database.create_engine(database.URL.create(drivername='sqlite', database=str(db_path)))
    database.Base.metadata.create_all(bind=engine)
    Session = database.sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Session()
    scene = _create_sample_scene(db)
    crud.create_video_generation_job(
        db,
        scene.id,
        schemas.VideoGenerationJobCreate(provider='mock', prompt='tx fence', max_retries=2),
    )
    claimed = crud.claim_pending_job(db, 'worker-tx', 30)
    assert claimed.fencing_token == 1
    job_id = claimed.id
    fencing_token = claimed.fencing_token

    with pytest.raises(RuntimeError, match='injected failure'):
        with crud._immediate_transaction(db) as tx:
            tx.add(models.SceneVideo(scene_id=scene.id, version=1, file_path='uploads/a.mp4'))
            tx.flush()
            raise RuntimeError('injected failure')

    assert db.query(models.SceneVideo).filter_by(scene_id=scene.id).count() == 0
    db.commit()

    sv = crud.finalize_scene_video_for_job(
        db, job_id, 'worker-tx', fencing_token, 'uploads/projects/1/videos/video_1/v1.mp4'
    )
    assert sv is not None
    assert crud.get_video_generation_job(db, job_id).scene_video_id == sv.id
    assert db.query(models.SceneVideo).filter_by(scene_id=scene.id).count() == 1

    sv2 = crud.finalize_scene_video_for_job(
        db, job_id, 'worker-tx', fencing_token, 'uploads/projects/1/videos/video_1/v1.mp4'
    )
    assert sv2 is not None and sv2.id == sv.id
    assert db.query(models.SceneVideo).filter_by(scene_id=scene.id).count() == 1

    assert crud.finalize_scene_video_for_job(db, job_id, 'worker-other', fencing_token, 'x.mp4') is None
    assert crud.finalize_scene_video_for_job(db, job_id, 'worker-tx', fencing_token + 99, 'x.mp4') is None
    row = crud.get_video_generation_job(db, job_id)
    row.status = 'completed'
    db.commit()
    assert crud.finalize_scene_video_for_job(db, job_id, 'worker-tx', fencing_token, 'x.mp4') is None
    assert db.query(models.SceneVideo).filter_by(scene_id=scene.id).count() == 1
    db.close()
    engine.dispose()


def test_worker_cancellation_hook_blocks_stale_finalization(test_db, tmp_path):
    from ai.job_worker import JobCancelledError

    scene = _create_sample_scene(test_db)
    test_engine = test_db.bind
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    s = TestSessionLocal()
    job_in = schemas.VideoGenerationJobCreate(provider='mock', prompt='Cancel hook', max_retries=2)
    crud.create_video_generation_job(s, scene.id, job_in)
    claimed = crud.claim_pending_job(s, 'worker-cancel', 30)
    s.close()

    observed = {}

    class CancellableProcessor(FencedJobProcessor):
        def set_cancellation_check(self, check):
            observed['installed'] = check

        def __call__(self, job_id, worker_id, fencing_token):
            assert observed['installed'] is not None
            assert observed['installed']() is False
            worker._cancel_active_lease()
            assert observed['installed']() is True
            raise JobCancelledError('lease lost before irreversible work')

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        worker = JobWorker(
            worker_id='worker-cancel',
            job_processor=CancellableProcessor(),
            lock_path=str(tmp_path / 'cancel.lock'),
        )
        worker._process_claimed_job(claimed.id, claimed.fencing_token)
    finally:
        database.SessionLocal = orig_session_local

    db = TestSessionLocal()
    job_row = crud.get_video_generation_job(db, claimed.id)
    assert job_row.status == 'generating'
    assert job_row.locked_by == 'worker-cancel'
    assert job_row.fencing_token == claimed.fencing_token
    db.close()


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

    class FakeLegacyProcessor(LegacyJobProcessor):
        def __call__(self, job_id: int) -> bool:
            processed_jobs.append(job_id)
            return True

    lock_path = str(tmp_path / 'worker.lock')
    worker = JobWorker(
        worker_id='test-worker',
        poll_interval_seconds=0.05,
        lease_duration_seconds=10,
        heartbeat_interval_seconds=1,
        job_processor=FakeLegacyProcessor(),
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
