"""Tests for the VideoGenerationProcessor pipeline (Milestone 05F-4D-C Task 1C)."""

import hashlib
import shutil
import types
from datetime import datetime, timezone, timedelta

import pytest

import config
import database
import crud
import schemas
import models
from ai.video_generation_processor import VideoGenerationProcessor, MAX_PROVIDER_TASK_ID
from ai.mock_video_provider import (
    MockVideoProvider,
    TrustedFFmpegReceipt,
    ProviderValidationAttestation,
    ProviderTaskModel,
)
from ai.video_validator import VideoDecodeError

FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None


@pytest.fixture(autouse=True)
def _isolated_asset_storage_root(tmp_path, monkeypatch):
    """Give each processor test its own asset storage root to avoid cross-test file collisions."""
    monkeypatch.setattr(
        config.settings, "asset_storage_root", (tmp_path / "assets").resolve()
    )


def _make_artifact(path, valid=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    if valid:
        path.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isomiso2")
    else:
        path.write_bytes(b"\x00\x00\x00\x00corrupt")


def _setup_app_db(tmp_path, db_name, idempotency_key, worker_id="worker-processor-1"):
    app_db = tmp_path / db_name
    test_engine = database.create_engine(
        database.URL.create(drivername="sqlite", database=str(app_db))
    )
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False
    )
    db = TestSessionLocal()
    project = models.Project(title="Proj", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)
    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)
    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene 1",
        duration_seconds=5,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)
    job_in = schemas.VideoGenerationJobCreate(
        provider="mock",
        prompt="Pipeline test",
        max_retries=2,
        idempotency_key=idempotency_key,
    )
    job = crud.create_video_generation_job(db, scene.id, job_in)
    claimed = crud.claim_pending_job(db, worker_id, 30)
    scene_id = scene.id
    job_id = job.id
    claimed_id = claimed.id
    fencing_token = claimed.fencing_token
    db.close()

    class _Ids:
        pass

    scene_ref = _Ids()
    scene_ref.id = scene_id
    job_ref = _Ids()
    job_ref.id = job_id
    claimed_ref = _Ids()
    claimed_ref.id = claimed_id
    claimed_ref.fencing_token = fencing_token
    return TestSessionLocal, test_engine, scene_ref, job_ref, claimed_ref



def _stage_provider_output(provider, artifact_path):
    original_update = MockVideoProvider.update_task_status

    def _stage_output(_self, task_id, new_status, **kwargs):
        updated = original_update(provider, task_id, new_status, **kwargs)
        session = provider.SessionLocal()
        try:
            from ai.mock_video_provider import ProviderTaskModel

            row = session.query(ProviderTaskModel).filter_by(id=task_id).first()
            if row is not None:
                row.result_path = str(artifact_path)
                session.commit()
        finally:
            session.close()
        return updated

    provider.update_task_status = types.MethodType(_stage_output, provider)


def _attesting_ffmpeg_mock(provider):
    """Mock FFmpeg decode but still persist a real provider attestation."""

    def _mock(path, allowed_output_dir=None, task_id=None):
        import uuid

        canonical_path, file_hash = provider.validate_artifact_integrity(
            path, allowed_output_dir
        )
        nonce = uuid.uuid4().hex
        session = provider.SessionLocal()
        try:
            att = ProviderValidationAttestation(
                task_id=task_id if task_id is not None else -1,
                canonical_path=canonical_path,
                sha256=file_hash,
                nonce=nonce,
                consumed=False,
                created_at=datetime.now(timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%S.%fZ"
                ),
            )
            session.add(att)
            session.commit()
        finally:
            session.close()
        return TrustedFFmpegReceipt(
            canonical_path=canonical_path,
            sha256=file_hash,
            returncode=0,
            task_id=task_id if task_id is not None else -1,
            nonce=nonce,
        )

    return _mock


def _tampering_ffmpeg_mock(provider, artifact_path, tampered_bytes=None):
    """Issue a genuine receipt, then replace the source artifact.

    Simulates the source file being swapped between FFmpeg validation and the
    processor's read/storage step.
    """
    base = _attesting_ffmpeg_mock(provider)
    payload = tampered_bytes or b"\x00\x00\x00\x00tampered-after-validation"

    def _mock(path, allowed_output_dir=None, task_id=None):
        receipt = base(path, allowed_output_dir=allowed_output_dir, task_id=task_id)
        with open(path, "wb") as f:
            f.write(payload)
        return receipt

    return _mock

def test_source_file_replaced_after_validation_is_rejected(tmp_path, monkeypatch):
    """Bytes that differ from the FFmpeg receipt are never stored or completed."""
    from pathlib import Path

    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "swap.mp4"
    _make_artifact(artifact, valid=True)
    original = artifact.read_bytes()
    tampered = b"\x00\x00\x00\x00replaced-after-validation"

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_swap.db", "swap-key", worker_id="worker-swap"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(
        provider,
        "validate_video_with_ffmpeg",
        _tampering_ffmpeg_mock(provider, artifact, tampered),
    )

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(
            provider=provider, allowed_output_dir=str(tmp_path)
        )
        success = processor(claimed.id, "worker-swap", claimed.fencing_token)
        assert success is False
    finally:
        database.SessionLocal = orig_session_local

    # Nothing was stored, and the SceneVideo linkage was not created.
    db_verify = TestSessionLocal()
    try:
        j_verify = crud.get_video_generation_job(db_verify, job.id)
        assert j_verify.scene_video_id is None
        assert crud.get_scene_videos(db_verify, scene.id) == []
    finally:
        db_verify.close()

    stored = list(Path(config.settings.asset_storage_root).rglob(f"*job{job.id}.mp4"))
    assert stored == []

    # The provider task was not completed, and the receipt stays unconsumed.
    session = provider.SessionLocal()
    try:
        tasks = session.query(ProviderTaskModel).all()
        assert tasks and all(t.status != "completed" for t in tasks)
        attestations = session.query(ProviderValidationAttestation).all()
        assert attestations and all(a.consumed is False for a in attestations)
        assert attestations[0].sha256 == hashlib.sha256(original).hexdigest()
        assert attestations[0].sha256 != hashlib.sha256(tampered).hexdigest()
    finally:
        session.close()
    test_engine.dispose()


def test_read_verified_bytes_rejects_receipt_mismatch(tmp_path, monkeypatch):
    """_read_verified_bytes raises when the file no longer matches the receipt."""
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "direct.mp4"
    _make_artifact(artifact, valid=True)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
    receipt = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=1
    )
    canonical, data, digest = processor._read_verified_bytes(str(artifact), receipt)
    assert digest == receipt.sha256
    assert hashlib.sha256(data).hexdigest() == receipt.sha256
    assert canonical == receipt.canonical_path

    artifact.write_bytes(b"\x00\x00\x00\x00different-bytes")
    with pytest.raises(ValueError, match="do not match the FFmpeg validation receipt"):
        processor._read_verified_bytes(str(artifact), receipt)


def test_recovery_rejects_provider_output_modified_after_storage(tmp_path, monkeypatch):
    """A provider artifact changed after the SceneVideo was stored must not be accepted."""
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "mod.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_mod.db", "mod-key", worker_id="worker-mod"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        assert processor(claimed.id, "worker-mod", claimed.fencing_token) is True

        db = TestSessionLocal()
        j = crud.get_video_generation_job(db, job.id)
        assert j.scene_video_id is not None
        video = crud.get_scene_videos(db, scene.id)[0]
        stored_path = video.file_path
        fencing = j.fencing_token
        db.close()

        # The provider artifact is replaced after the SceneVideo was stored.
        artifact.write_bytes(b"\x00\x00\x00\x00changed-after-storage")

        j2 = TestSessionLocal()
        j = crud.get_video_generation_job(j2, job.id)
        j.status = "generating"
        j.locked_by = "worker-mod"
        j.locked_until = datetime.now() + timedelta(minutes=5)
        j2.commit()
        j2.close()

        assert processor(claimed.id, "worker-mod", fencing) is False
    finally:
        database.SessionLocal = orig_session_local

    # The stored SceneVideo artifact is unchanged and still points at the original path.
    db_verify = TestSessionLocal()
    try:
        videos = crud.get_scene_videos(db_verify, scene.id)
        assert len(videos) == 1
        assert videos[0].file_path == stored_path
    finally:
        db_verify.close()
    test_engine.dispose()


def test_recovery_rejects_different_provider_output_path(tmp_path, monkeypatch):
    """A provider task pointing at a different artifact must not be accepted."""
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "orig.mp4"
    other = tmp_path / "outputs" / "other.mp4"
    _make_artifact(artifact, valid=True)
    other.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00DIFFERENT")

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_other.db", "other-key", worker_id="worker-other"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        assert processor(claimed.id, "worker-other", claimed.fencing_token) is True

        db = TestSessionLocal()
        j = crud.get_video_generation_job(db, job.id)
        fencing = j.fencing_token
        task_id = int(j.provider_job_id.replace("prov-task-", ""))
        db.close()

        # Repoint the provider task at a different artifact with different bytes.
        session = provider.SessionLocal()
        try:
            row = session.query(ProviderTaskModel).filter_by(id=task_id).first()
            row.result_path = str(other)
            session.commit()
        finally:
            session.close()

        db2 = TestSessionLocal()
        j = crud.get_video_generation_job(db2, job.id)
        j.status = "generating"
        j.locked_by = "worker-other"
        j.locked_until = datetime.now() + timedelta(minutes=5)
        db2.commit()
        db2.close()

        assert processor(claimed.id, "worker-other", fencing) is False
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()

def test_parse_provider_task_id_validation():
    """VideoGenerationProcessor._parse_provider_task_id strictly validates 'prov-task-{positive_int}'."""
    parse = VideoGenerationProcessor._parse_provider_task_id

    # Valid positive integers
    assert parse("prov-task-1") == 1
    assert parse("prov-task-42") == 42
    assert parse("prov-task-999999") == 999999

    # Maximum supported valid ID (SQLite signed 64-bit maximum)
    assert parse(f"prov-task-{MAX_PROVIDER_TASK_ID}") == MAX_PROVIDER_TASK_ID

    # One greater than the supported maximum
    assert parse(f"prov-task-{MAX_PROVIDER_TASK_ID + 1}") is None

    # Extremely long numeric suffix (at least 5,000 digits) - must return None without raising ValueError
    long_numeric = "1" * 5000
    assert parse(f"prov-task-{long_numeric}") is None

    # Unicode digit characters - must be rejected
    assert parse("prov-task-١٢٣") is None
    assert parse("prov-task-²") is None
    assert parse("prov-task-¼") is None
    assert parse("prov-task-१२३") is None

    # Missing prefix
    assert parse("123") is None
    assert parse("task-123") is None
    assert parse("other-1") is None
    assert parse("provtask-1") is None

    # Empty ID
    assert parse("prov-task-") is None

    # Non-numeric ID
    assert parse("prov-task-abc") is None
    assert parse("prov-task-1a") is None
    assert parse("prov-task-xyz123") is None

    # Zero or negative ID
    assert parse("prov-task-0") is None
    assert parse("prov-task--1") is None
    assert parse("prov-task--42") is None

    # Unexpected suffixes / additional characters
    assert parse("prov-task-123extra") is None
    assert parse("prov-task-123.4") is None
    assert parse("prov-task-123/456") is None
    assert parse("prov-task- 1") is None
    assert parse("prov-task-1 ") is None
    assert parse("prov-task-+5") is None

    # None, empty string, non-string
    assert parse(None) is None
    assert parse("") is None
    assert parse(123) is None


def test_conflicting_or_malformed_persisted_provider_id_rejected_by_association_guard(tmp_path, monkeypatch):
    """When a job's persisted provider_job_id conflicts with the newly claimed task or is malformed,
    the association guard rejects the association and the processor safely fails closed."""
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "malformed.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_malformed.db", "malformed-key", worker_id="worker-malformed"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        # Initial run succeeds and links SceneVideo
        assert processor(claimed.id, "worker-malformed", claimed.fencing_token) is True

        db = TestSessionLocal()
        j = crud.get_video_generation_job(db, job.id)
        assert j.scene_video_id is not None
        fencing = j.fencing_token
        db.close()

        malformed_ids = [
            "123",              # missing prefix
            "other-prefix-1",   # wrong prefix
            "prov-task-",       # empty ID
            "prov-task-abc",    # non-numeric
            "prov-task-0",      # zero ID
            "prov-task--5",     # negative ID
            "prov-task-123ext", # extra suffix
            "prov-task-1.0",    # float
            "",                 # empty string
        ]

        for malformed in malformed_ids:
            db_edit = TestSessionLocal()
            j_edit = crud.get_video_generation_job(db_edit, job.id)
            j_edit.status = "generating"
            j_edit.locked_by = "worker-malformed"
            j_edit.locked_until = datetime.now() + timedelta(minutes=5)
            j_edit.provider_job_id = malformed
            db_edit.commit()
            db_edit.close()

            # The association guard rejects the conflicting/malformed ID; processor fails closed
            recovery_result = processor(claimed.id, "worker-malformed", fencing)
            assert recovery_result is False, (
                f"Expected processor to fail closed for conflicting/malformed provider_job_id={malformed!r}"
            )
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()



def test_recovery_completes_provider_task_after_crash_between_finalization_and_provider_completion(tmp_path, monkeypatch):
    """If a crash happens after SceneVideo creation but before provider task completion,
    subsequent recovery safely completes the provider task and preserves SceneVideo."""
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "crash_before_prov.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_crash_prov.db", "crash-prov-key", worker_id="worker-crash-prov"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    real_update_task_status = provider.update_task_status
    fail_completion = {"fail": True}

    def _maybe_fail_update_status(task_id, new_status, **kwargs):
        if new_status == "completed" and fail_completion["fail"]:
            raise RuntimeError("Simulated crash right after SceneVideo commit before provider completion")
        return real_update_task_status(task_id, new_status, **kwargs)

    monkeypatch.setattr(provider, "update_task_status", _maybe_fail_update_status)

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        first_result = processor(claimed.id, "worker-crash-prov", claimed.fencing_token)
        assert first_result is False

        # Verify SceneVideo was already created in DB and job is linked
        db = TestSessionLocal()
        j = crud.get_video_generation_job(db, job.id)
        assert j.scene_video_id is not None
        task_id = int(j.provider_job_id.replace("prov-task-", ""))
        fencing = j.fencing_token

        # Verify provider task is still "generating", not completed
        psess = provider.SessionLocal()
        try:
            ptask = psess.query(ProviderTaskModel).filter_by(id=task_id).first()
            assert ptask.status == "generating"
        finally:
            psess.close()

        # Re-set job to generating with valid lease for recovery retry
        j.status = "generating"
        j.locked_by = "worker-crash-prov"
        j.locked_until = datetime.now() + timedelta(minutes=5)
        db.commit()
        db.close()

        # Allow completion now
        fail_completion["fail"] = False

        # Run recovery
        retry_result = processor(claimed.id, "worker-crash-prov", fencing)
        assert retry_result is True

        # Verify provider task is now completed with consumed attestation
        psess2 = provider.SessionLocal()
        try:
            ptask2 = psess2.query(ProviderTaskModel).filter_by(id=task_id).first()
            assert ptask2.status == "completed"
            consumed_atts = psess2.query(ProviderValidationAttestation).filter_by(task_id=task_id, consumed=True).all()
            assert len(consumed_atts) == 1
            assert consumed_atts[0].consumed is True
        finally:
            psess2.close()

        # Verify SceneVideo is still exactly 1
        db_verify = TestSessionLocal()
        try:
            videos = crud.get_scene_videos(db_verify, scene.id)
            assert len(videos) == 1
            assert videos[0].id == j.scene_video_id
        finally:
            db_verify.close()
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()




def test_video_generation_processor_pipeline_success(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_processor.db", "pipe-key-1"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        success = processor(claimed.id, "worker-processor-1", claimed.fencing_token)
        assert success is True
    finally:
        database.SessionLocal = orig_session_local

    db_verify = TestSessionLocal()
    j_verify = crud.get_video_generation_job(db_verify, job.id)
    assert j_verify.provider_job_id is not None
    assert j_verify.scene_video_id is not None
    videos = crud.get_scene_videos(db_verify, scene.id)
    assert len(videos) == 1
    assert videos[0].id == j_verify.scene_video_id
    db_verify.close()
    test_engine.dispose()


def test_video_generation_processor_invalid_video_rejection(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "bad.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_processor_fail.db", "pipe-key-fail"
    )
    _stage_provider_output(provider, artifact)

    def _mock_ffmpeg_failure(path, allowed_output_dir=None, task_id=None):
        raise VideoDecodeError("Corrupt bitstream")

    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _mock_ffmpeg_failure)

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        success = processor(claimed.id, "worker-processor-1", claimed.fencing_token)
        assert success is False
    finally:
        database.SessionLocal = orig_session_local

    db_verify = TestSessionLocal()
    videos = crud.get_scene_videos(db_verify, scene.id)
    assert len(videos) == 0
    db_verify.close()
    test_engine.dispose()


def test_video_generation_processor_reuse_existing_scene_video(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "retry.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_retry.db", "retry-key", worker_id="worker-processor-retry"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        success = processor(claimed.id, "worker-processor-retry", claimed.fencing_token)
        assert success is True

        db_verify = TestSessionLocal()
        j_verify = crud.get_video_generation_job(db_verify, job.id)
        assert j_verify.scene_video_id is not None
        db_verify.close()

        second_success = processor(claimed.id, "worker-processor-retry", claimed.fencing_token)
        assert second_success is True

        db_verify = TestSessionLocal()
        j_verify = crud.get_video_generation_job(db_verify, job.id)
        videos = crud.get_scene_videos(db_verify, scene.id)
        assert len(videos) == 1
        assert videos[0].id == j_verify.scene_video_id
        db_verify.close()
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()


def test_processor_rejects_fabricated_receipt(tmp_path):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    task = provider.create_or_get_task("fabricate-key", "fp1", "prompt")
    provider.update_task_status(task.id, "generating")

    forged = TrustedFFmpegReceipt(
        canonical_path=str(artifact.resolve()),
        sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
        returncode=0,
        task_id=task.id,
        nonce="forged-nonce",
    )
    with pytest.raises(ValueError, match="No provider attestation"):
        provider.update_task_status(
            task.id,
            "completed",
            result_path=str(artifact),
            allowed_output_dir=str(tmp_path),
            trusted_validation=forged,
        )


def test_processor_rejects_wrong_task_receipt(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    task = provider.create_or_get_task("wrongtask-key", "fp1", "prompt")
    provider.update_task_status(task.id, "generating")
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))
    receipt = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=task.id
    )

    other = provider.create_or_get_task("wrongtask-key-2", "fp2", "prompt2")
    provider.update_task_status(other.id, "generating")
    with pytest.raises(ValueError, match="(does not belong|No provider attestation)"):
        provider.update_task_status(
            other.id,
            "completed",
            result_path=str(artifact),
            allowed_output_dir=str(tmp_path),
            trusted_validation=receipt,
        )


def test_processor_rejects_modified_hash_receipt(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    task = provider.create_or_get_task("modhash-key", "fp1", "prompt")
    provider.update_task_status(task.id, "generating")
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))
    valid = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=task.id
    )
    tampered = TrustedFFmpegReceipt(
        canonical_path=valid.canonical_path,
        sha256="deadbeef" * 8,
        returncode=0,
        task_id=task.id,
        nonce=valid.nonce,
    )
    with pytest.raises(ValueError, match="does not match"):
        provider.update_task_status(
            task.id,
            "completed",
            result_path=str(artifact),
            allowed_output_dir=str(tmp_path),
            trusted_validation=tampered,
        )


def test_processor_rejects_consumed_receipt_reuse(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    task = provider.create_or_get_task("consume-key", "fp1", "prompt")
    provider.update_task_status(task.id, "generating")
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))
    valid = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=task.id
    )
    provider.update_task_status(
        task.id,
        "completed",
        result_path=str(artifact),
        allowed_output_dir=str(tmp_path),
        trusted_validation=valid,
    )

    # Same-task reuse after consume must fail.
    with pytest.raises(ValueError, match="(already been consumed|terminal status)"):
        provider.update_task_status(
            task.id,
            "completed",
            result_path=str(artifact),
            allowed_output_dir=str(tmp_path),
            trusted_validation=valid,
        )

    # Cross-task reuse of the same nonce must also fail.
    task2 = provider.create_or_get_task("consume-key-2", "fp2", "prompt2")
    provider.update_task_status(task2.id, "generating")
    with pytest.raises(ValueError, match="(already been consumed|No provider attestation)"):
        provider.update_task_status(
            task2.id,
            "completed",
            result_path=str(artifact),
            allowed_output_dir=str(tmp_path),
            trusted_validation=valid,
        )


def test_processor_toctou_source_mutation_before_save(tmp_path, monkeypatch):
    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_toctou.db", "toctou-key", worker_id="worker-toctou"
    )
    _stage_provider_output(provider, artifact)

    real_mock = _attesting_ffmpeg_mock(provider)

    def _validate_and_mutate(path, allowed_output_dir=None, task_id=None):
        receipt = real_mock(path, allowed_output_dir=allowed_output_dir, task_id=task_id)
        with open(path, "wb") as f:
            f.write(b"\x00\x00\x00\x00mutated")
        return receipt

    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _validate_and_mutate)

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(
            provider=provider, allowed_output_dir=str(tmp_path)
        )
        success = processor(claimed.id, "worker-toctou", claimed.fencing_token)
        assert success is False
    finally:
        database.SessionLocal = orig_session_local

    db_verify = TestSessionLocal()
    videos = crud.get_scene_videos(db_verify, scene.id)
    assert len(videos) == 0
    db_verify.close()
    test_engine.dispose()


def test_processor_crash_recovery_reuses_stored_file(tmp_path, monkeypatch):
    from pathlib import Path
    from config import settings

    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_crash.db", "crash-key", worker_id="worker-crash"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    call_count = {"n": 0}
    real_finalize = crud.finalize_scene_video_for_job

    def _fail_first_finalize(**kwargs):
        call_count["n"] += 1
        before_commit = kwargs.get("before_commit")
        saved = None

        def _fail_after_storage(tx, version):
            nonlocal saved
            saved = before_commit(tx, version)
            if call_count["n"] == 1:
                raise RuntimeError("Simulated crash after storage")
            return saved

        if before_commit is not None:
            kwargs["before_commit"] = _fail_after_storage
        return real_finalize(**kwargs)

    monkeypatch.setattr(crud, "finalize_scene_video_for_job", _fail_first_finalize)

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(
            provider=provider, allowed_output_dir=str(tmp_path)
        )
        first = processor(claimed.id, "worker-crash", claimed.fencing_token)
        assert first is False

        matches = list(Path(settings.asset_storage_root).rglob(f"*job{job.id}.mp4"))
        assert len(matches) == 1
        original_bytes = matches[0].read_bytes()

        second = processor(claimed.id, "worker-crash", claimed.fencing_token)
        assert second is True

        matches_after = list(Path(settings.asset_storage_root).rglob(f"*job{job.id}.mp4"))
        assert len(matches_after) == 1
        assert matches_after[0].read_bytes() == original_bytes

        db_verify = TestSessionLocal()
        j_verify = crud.get_video_generation_job(db_verify, job.id)
        videos = crud.get_scene_videos(db_verify, scene.id)
        assert j_verify.scene_video_id is not None
        assert len(videos) == 1
        db_verify.close()
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()


def test_processor_cancellation_stops_before_irreversible_storage(tmp_path, monkeypatch):
    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "cancel.mp4"
    _make_artifact(artifact, valid=True)
    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_cancel.db", "cancel-boundary-key", worker_id="worker-cancel-boundary"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
        cancel_state = {"cancelled": False}
        processor.set_cancellation_check(lambda: cancel_state["cancelled"])
        original_save_file = __import__("storage").save_file

        def _cancel_before_save(*args, **kwargs):
            cancel_state["cancelled"] = True
            return original_save_file(*args, **kwargs)

        monkeypatch.setattr(
            __import__("ai.video_generation_processor", fromlist=["save_file"]),
            "save_file",
            _cancel_before_save,
        )
        assert processor(claimed.id, "worker-cancel-boundary", claimed.fencing_token) is False
    finally:
        database.SessionLocal = orig_session_local

    db_verify = TestSessionLocal()
    j_verify = crud.get_video_generation_job(db_verify, job.id)
    assert j_verify.scene_video_id is None
    assert crud.get_scene_videos(db_verify, scene.id) == []
    db_verify.close()
    session = provider.SessionLocal()
    tasks = session.query(ProviderTaskModel).all()
    assert tasks and all(t.status != "completed" for t in tasks)
    session.close()
    test_engine.dispose()


def test_concurrent_same_scene_finalization_allocates_distinct_versions(tmp_path):
    """Two jobs for the same scene cannot collide on version or stored path."""
    import threading
    import database
    from storage import resolve_relative_path

    app_db = tmp_path / "concurrent_app.db"
    test_engine = database.create_engine(
        database.URL.create(drivername="sqlite", database=str(app_db))
    )
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False
    )
    db = TestSessionLocal()
    project = models.Project(title="Proj", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)
    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)
    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene 1",
        duration_seconds=5,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)

    job_ids = []
    tokens = []
    for i in range(2):
        job_in = schemas.VideoGenerationJobCreate(
            provider="mock",
            prompt=f"Concurrent {i}",
            max_retries=2,
            idempotency_key=f"concurrent-same-scene-{i}",
        )
        job = crud.create_video_generation_job(db, scene.id, job_in)
        claimed = crud.claim_pending_job(db, f"worker-concurrent-{i}", 60)
        job_ids.append((job.id, claimed.id, claimed.fencing_token))
        tokens.append(f"worker-concurrent-{i}")
    db.close()

    results = []
    errors = []
    barrier = threading.Barrier(2)

    def _finalize(idx):
        job_id, claimed_id, token = job_ids[idx]
        session = TestSessionLocal()
        try:
            barrier.wait(timeout=10)
            rel = (
                f"uploads/projects/{project.id}/videos/video_{scene.id}/"
                f"v{idx + 1}_job{claimed_id}.mp4"
            )
            path = resolve_relative_path(rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"artifact-{claimed_id}".encode())
            sv = crud.finalize_scene_video_for_job(
                session, claimed_id, tokens[idx], token, rel
            )
            results.append((claimed_id, sv))
        except Exception as exc:
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=_finalize, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errors
    assert len(results) == 2
    versions = sorted(sv.version for _, sv in results)
    assert versions == [1, 2]
    db_verify = TestSessionLocal()
    try:
        videos = crud.get_scene_videos(db_verify, scene.id)
        assert len(videos) == 2
        assert {v.version for v in videos} == {1, 2}
        assert len({v.file_path for v in videos}) == 2
    finally:
        db_verify.close()
    test_engine.dispose()

def test_concurrent_finalization_before_commit_allocates_and_stores_distinct_versions(tmp_path):
    """Concurrent finalizations using before_commit receive transactionally allocated versions,
    build non-colliding paths, store expected bytes, and link SceneVideos safely."""
    import threading
    import database
    from storage import resolve_relative_path, build_relative_path, save_file, ASSET_VIDEO

    app_db = tmp_path / "concurrent_before_commit.db"
    test_engine = database.create_engine(
        database.URL.create(drivername="sqlite", database=str(app_db))
    )
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False
    )
    db = TestSessionLocal()
    project = models.Project(title="Proj-BC", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)
    story = models.Story(project_id=project.id, title="Story-BC", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)
    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene BC",
        duration_seconds=5,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)

    job_data = []
    for i in range(2):
        job_in = schemas.VideoGenerationJobCreate(
            provider="mock",
            prompt=f"Concurrent BC {i}",
            max_retries=2,
            idempotency_key=f"concurrent-bc-{i}",
        )
        job = crud.create_video_generation_job(db, scene.id, job_in)
        claimed = crud.claim_pending_job(db, f"worker-bc-{i}", 60)
        job_data.append((job.id, claimed.id, claimed.fencing_token, f"worker-bc-{i}"))
    db.close()

    expected_bytes = {
        0: b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00JOB-0-BYTES-VERIFIED",
        1: b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00JOB-1-BYTES-VERIFIED",
    }
    allocated_versions = {}
    stored_relative_paths = {}
    results = []
    errors = []
    barrier = threading.Barrier(2)

    def _finalize_worker(idx):
        _, claimed_id, token, worker_id = job_data[idx]
        session = TestSessionLocal()
        try:
            barrier.wait(timeout=10)

            def _before_commit(tx, allocated_version):
                # 1. Verify the callback receives the transactionally allocated version
                allocated_versions[idx] = allocated_version
                # 2. The generated relative path uses that exact version
                rel_path = build_relative_path(
                    project_id=project.id,
                    asset_type=ASSET_VIDEO,
                    asset_id=scene.id,
                    version=allocated_version,
                    extension=".mp4",
                    suffix=f"job{claimed_id}",
                )
                stored_relative_paths[idx] = rel_path
                # 3. Store the artifact bytes safely at the allocated relative path
                save_file(expected_bytes[idx], rel_path)
                return rel_path

            sv = crud.finalize_scene_video_for_job(
                session,
                job_id=claimed_id,
                worker_id=worker_id,
                fencing_token=token,
                file_path="",
                before_commit=_before_commit,
            )
            results.append((idx, claimed_id, sv))
        except Exception as exc:
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=_finalize_worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errors, f"Unexpected errors during concurrent finalization: {errors}"
    assert len(results) == 2

    # Verify versions are distinct and sequential [1, 2]
    ver_list = sorted(allocated_versions.values())
    assert ver_list == [1, 2]

    # Verify non-colliding paths
    assert stored_relative_paths[0] != stored_relative_paths[1]

    # Verify each SceneVideo matches its allocated version and relative path
    for idx, claimed_id, sv in results:
        assert sv is not None
        assert sv.version == allocated_versions[idx]
        assert sv.file_path == stored_relative_paths[idx]
        assert f"v{allocated_versions[idx]}_job{claimed_id}.mp4" in sv.file_path

        # Verify stored bytes match expected artifact bytes
        stored_disk_path = resolve_relative_path(sv.file_path)
        assert stored_disk_path.is_file()
        assert stored_disk_path.read_bytes() == expected_bytes[idx]

    # Verify fresh database state
    db_verify = TestSessionLocal()
    try:
        videos = crud.get_scene_videos(db_verify, scene.id)
        assert len(videos) == 2
        assert {v.version for v in videos} == {1, 2}
        assert {v.file_path for v in videos} == {stored_relative_paths[0], stored_relative_paths[1]}
    finally:
        db_verify.close()
    test_engine.dispose()



def test_concurrent_processor_execution_same_scene_allocates_distinct_versions(tmp_path, monkeypatch):
    """Two concurrent VideoGenerationProcessor instances executing for the same scene
    allocate distinct versions via before_commit and store without collisions."""
    import threading
    from storage import resolve_relative_path

    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))

    artifact0 = tmp_path / "outputs" / "scene_race_0.mp4"
    artifact1 = tmp_path / "outputs" / "scene_race_1.mp4"
    bytes0 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00PIPELINE-CONCUR-0"
    bytes1 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00PIPELINE-CONCUR-1"
    artifact0.parent.mkdir(parents=True, exist_ok=True)
    artifact0.write_bytes(bytes0)
    artifact1.write_bytes(bytes1)

    app_db = tmp_path / "pipeline_concurrent.db"
    test_engine = database.create_engine(
        database.URL.create(drivername="sqlite", database=str(app_db))
    )
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False
    )
    db = TestSessionLocal()
    project = models.Project(title="Proj-ProcRace", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)
    story = models.Story(project_id=project.id, title="Story-ProcRace", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)
    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene ProcRace",
        duration_seconds=5,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)

    job_data = []
    for i in range(2):
        job_in = schemas.VideoGenerationJobCreate(
            provider="mock",
            prompt=f"Pipeline Race {i}",
            max_retries=2,
            idempotency_key=f"pipe-race-key-{i}",
        )
        job = crud.create_video_generation_job(db, scene.id, job_in)
        claimed = crud.claim_pending_job(db, f"worker-pipe-{i}", 60)
        job_data.append((job.id, claimed.id, claimed.fencing_token, f"worker-pipe-{i}"))
    db.close()

    # Stage provider outputs mapped to each job's task
    original_update = MockVideoProvider.update_task_status

    def _stage_task_output(_self, task_id, new_status, **kwargs):
        updated = original_update(provider, task_id, new_status, **kwargs)
        session = provider.SessionLocal()
        try:
            from ai.mock_video_provider import ProviderTaskModel

            row = session.query(ProviderTaskModel).filter_by(id=task_id).first()
            if row is not None:
                if row.idempotency_key == "pipe-race-key-0":
                    row.result_path = str(artifact0)
                elif row.idempotency_key == "pipe-race-key-1":
                    row.result_path = str(artifact1)
                session.commit()
        finally:
            session.close()
        return updated

    monkeypatch.setattr(MockVideoProvider, "update_task_status", _stage_task_output)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        barrier = threading.Barrier(2)
        results = {}
        errors = []

        def _run_processor(idx):
            try:
                barrier.wait(timeout=10)
                _, claimed_id, token, worker_id = job_data[idx]
                proc = VideoGenerationProcessor(provider=provider, allowed_output_dir=str(tmp_path))
                success = proc(claimed_id, worker_id, token)
                results[idx] = success
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_run_processor, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)

        assert not errors, f"Unexpected errors: {errors}"
        assert results == {0: True, 1: True}

        db_verify = TestSessionLocal()
        try:
            # 1. Verify the exact association between each job and its SceneVideo
            job0_row = crud.get_video_generation_job(db_verify, job_data[0][0])
            job1_row = crud.get_video_generation_job(db_verify, job_data[1][0])
            assert job0_row.scene_video_id is not None
            assert job1_row.scene_video_id is not None
            assert job0_row.scene_video_id != job1_row.scene_video_id

            sv0 = db_verify.get(models.SceneVideo, job0_row.scene_video_id)
            sv1 = db_verify.get(models.SceneVideo, job1_row.scene_video_id)
            assert sv0 is not None and sv1 is not None
            assert sv0.scene_id == scene.id and sv1.scene_id == scene.id

            # 2. Verify versions are distinct sequential {1, 2}
            assert sv0.version != sv1.version
            assert {sv0.version, sv1.version} == {1, 2}

            # 3. Verify paths are non-colliding and reflect each job's id
            assert sv0.file_path != sv1.file_path
            assert f"job{job_data[0][1]}.mp4" in sv0.file_path
            assert f"job{job_data[1][1]}.mp4" in sv1.file_path

            # 4. Verify stored bytes for each SceneVideo match that job's corresponding expected provider artifact
            p0 = resolve_relative_path(sv0.file_path)
            p1 = resolve_relative_path(sv1.file_path)
            assert p0.is_file()
            assert p1.is_file()
            assert p0.read_bytes() == bytes0, "Job 0's SceneVideo must match artifact0 bytes exactly"
            assert p1.read_bytes() == bytes1, "Job 1's SceneVideo must match artifact1 bytes exactly"

            videos = crud.get_scene_videos(db_verify, scene.id)
            assert len(videos) == 2
            assert {v.id for v in videos} == {sv0.id, sv1.id}
        finally:
            db_verify.close()
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()




def test_concurrent_receipt_consumption_cannot_succeed_twice(tmp_path, monkeypatch):
    """Two concurrent completions using the same provider receipt cannot both succeed."""
    import threading

    provider = MockVideoProvider(db_path=str(tmp_path / "data" / "provider_state.db"))
    artifact = tmp_path / "outputs" / "receipt.mp4"
    _make_artifact(artifact, valid=True)
    task = provider.create_or_get_task("receipt-race-key", "fp-receipt-race")
    provider.update_task_status(task.id, "generating")
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))
    receipt = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=task.id
    )

    barrier = threading.Barrier(2)
    successes = []
    failures = []

    def _complete():
        try:
            barrier.wait(timeout=10)
            provider.update_task_status(
                task.id,
                "completed",
                result_path=str(artifact),
                allowed_output_dir=str(tmp_path),
                trusted_validation=receipt,
            )
            successes.append(True)
        except Exception as exc:
            failures.append(exc)

    threads = [threading.Thread(target=_complete) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert len(successes) == 1
    assert len(failures) == 1
    session = provider.SessionLocal()
    try:
        att = session.query(ProviderValidationAttestation).filter_by(nonce=receipt.nonce).first()
        assert att is not None and att.consumed is True
        row = session.query(ProviderTaskModel).filter_by(id=task.id).first()
        assert row.status == "completed"
    finally:
        session.close()


def test_immediate_transaction_preserves_caller_session_for_reuse(tmp_path):
    """Callers can continue using their Session after successful or failed finalization."""
    import database

    app_db = tmp_path / "session_reuse.db"
    test_engine = database.create_engine(
        database.URL.create(drivername="sqlite", database=str(app_db))
    )
    database.Base.metadata.create_all(bind=test_engine)
    TestSessionLocal = database.sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, expire_on_commit=False
    )
    db = TestSessionLocal()
    project = models.Project(title="Proj", status="planning")
    db.add(project)
    db.commit()
    db.refresh(project)
    story = models.Story(project_id=project.id, title="Story", language="en")
    db.add(story)
    db.commit()
    db.refresh(story)
    scene = models.Scene(
        story_id=story.id,
        scene_number=1,
        order_index=0,
        title="Scene 1",
        duration_seconds=5,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)
    job_in = schemas.VideoGenerationJobCreate(
        provider="mock",
        prompt="Session reuse",
        max_retries=2,
        idempotency_key="session-reuse-key",
    )
    job = crud.create_video_generation_job(db, scene.id, job_in)
    claimed = crud.claim_pending_job(db, "worker-reuse", 60)

    # Active read on caller Session before immediate transaction begins.
    assert crud.get_video_generation_job(db, claimed.id).id == claimed.id
    sv = crud.finalize_scene_video_for_job(
        db, claimed.id, "worker-reuse", claimed.fencing_token, "uploads/reuse.mp4"
    )
    assert sv is not None
    # Caller Session remains usable for subsequent queries and commits.
    assert crud.get_video_generation_job(db, claimed.id).scene_video_id == sv.id
    assert crud.get_scene_videos(db, scene.id)[0].version == 1

    # A second finalization attempt with stale worker returns None without breaking Session.
    assert crud.finalize_scene_video_for_job(
        db, claimed.id, "worker-stale", claimed.fencing_token, "uploads/other.mp4"
    ) is None
    assert crud.get_video_generation_job(db, claimed.id).scene_video_id == sv.id
    db.close()
    test_engine.dispose()


def test_processor_cancellation_check_raises_when_lease_lost(tmp_path):
    from ai.job_worker import JobCancelledError

    processor = VideoGenerationProcessor(provider=MockVideoProvider(db_path=str(tmp_path / "p.db")))
    processor.set_cancellation_check(lambda: True)
    with pytest.raises(JobCancelledError):
        processor._check_cancelled()


def test_processor_rejects_cross_job_artifact_adoption(tmp_path, monkeypatch):
    from storage import save_file, build_relative_path, ASSET_VIDEO, resolve_relative_path

    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_xjob.db", "xjob-key", worker_id="worker-xjob"
    )

    rel = build_relative_path(
        project_id=1,
        asset_type=ASSET_VIDEO,
        asset_id=scene.id,
        version=1,
        extension=".mp4",
        suffix=f"job{job.id}",
    )
    # Pre-populate with a file from another job (direct write to bypass save_file's uniqueness check)
    target_path = resolve_relative_path(rel)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00OTHERJOB")

    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(
            provider=provider, allowed_output_dir=str(tmp_path)
        )
        success = processor(claimed.id, "worker-xjob", claimed.fencing_token)
        assert success is False
    finally:
        database.SessionLocal = orig_session_local

    db_verify = TestSessionLocal()
    videos = crud.get_scene_videos(db_verify, scene.id)
    assert len(videos) == 0
    db_verify.close()
    test_engine.dispose()


def test_existing_scene_video_with_failed_provider_returns_false(tmp_path, monkeypatch):
    from datetime import timedelta

    prov_db = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(prov_db))
    artifact = tmp_path / "outputs" / "ok2.mp4"
    _make_artifact(artifact, valid=True)

    TestSessionLocal, test_engine, scene, job, claimed = _setup_app_db(
        tmp_path, "test_app_provfail.db", "provfail-key-unique", worker_id="worker-provfail"
    )
    _stage_provider_output(provider, artifact)
    monkeypatch.setattr(provider, "validate_video_with_ffmpeg", _attesting_ffmpeg_mock(provider))

    orig_session_local = database.SessionLocal
    database.SessionLocal = TestSessionLocal
    try:
        processor = VideoGenerationProcessor(
            provider=provider, allowed_output_dir=str(tmp_path)
        )
        assert processor(claimed.id, "worker-provfail", claimed.fencing_token) is True

        db = TestSessionLocal()
        j = crud.get_video_generation_job(db, job.id)
        assert j.scene_video_id is not None
        task_id = int(j.provider_job_id.replace("prov-task-", ""))
        session = provider.SessionLocal()
        try:
            from ai.mock_video_provider import ProviderTaskModel

            row = session.query(ProviderTaskModel).filter_by(id=task_id).first()
            row.status = "failed"
            row.error_message = "forced failure"
            session.commit()
        finally:
            session.close()

        j.status = "generating"
        j.locked_by = "worker-provfail"
        j.locked_until = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
        db.commit()
        fencing = j.fencing_token
        db.close()

        # Second call should return False because provider is failed
        assert processor(claimed.id, "worker-provfail", fencing) is False
    finally:
        database.SessionLocal = orig_session_local

    test_engine.dispose()
