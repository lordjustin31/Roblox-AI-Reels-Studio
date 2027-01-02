"""Tests for the isolated Persistent Mock Video Provider (Milestone 05F-4D-C)."""

import os
import time
import pytest
from datetime import datetime, timezone, timedelta
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, DatabaseError

from ai.mock_video_provider import (
    MockVideoProvider,
    SecurityError,
    ProviderTaskModel,
    ProviderValidationAttestation,
)


def test_01_first_initialization(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    assert os.path.exists(db_file)
    assert os.path.exists(provider.flag_path)

    test_engine = create_engine(f"sqlite:///{db_file}")
    with test_engine.connect() as conn:
        uv = conn.execute(text("PRAGMA user_version")).fetchone()[0]
        assert uv == 1
        jm = conn.execute(text("PRAGMA journal_mode")).fetchone()[0]
        assert jm.lower() == "wal"
    test_engine.dispose()


def test_02_wal_and_busy_timeout(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    with provider.engine.connect() as conn:
        jm = conn.execute(text("PRAGMA journal_mode")).fetchone()[0]
        assert jm.lower() == "wal"
        bt = conn.execute(text("PRAGMA busy_timeout")).fetchone()[0]
        assert bt == 5000


def test_03_restart_persistence(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider1 = MockVideoProvider(db_path=str(db_file))
    task = provider1.create_or_get_task("key-persist-1", "fp-123", "prompt 1")
    assert task.id is not None

    provider2 = MockVideoProvider(db_path=str(db_file))
    db = provider2.SessionLocal()
    fetched = db.query(ProviderTaskModel).filter_by(idempotency_key="key-persist-1").first()
    assert fetched is not None
    assert fetched.payload_fingerprint == "fp-123"
    db.close()

def test_04_interrupted_marker_recovery(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider1 = MockVideoProvider(db_path=str(db_file))

    if os.path.exists(provider1.flag_path):
        os.remove(provider1.flag_path)

    assert not os.path.exists(provider1.flag_path)
    assert os.path.exists(db_file)

    provider2 = MockVideoProvider(db_path=str(db_file))
    assert os.path.exists(provider2.flag_path)


def test_05_missing_initialized_database(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    if os.path.exists(db_file):
        os.remove(db_file)

    assert os.path.exists(provider.flag_path)
    assert not os.path.exists(db_file)

    with pytest.raises(RuntimeError, match="unexpectedly missing"):
        MockVideoProvider(db_path=str(db_file))


def test_06_corruption_and_unsupported_schema(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    data_dir = tmp_path / "data"
    os.makedirs(data_dir, exist_ok=True)

    with open(db_file, "w", encoding="utf-8") as f:
        f.write("corrupted database garbage data")

    flag_file = data_dir / "provider_initialized.flag"
    with open(flag_file, "w", encoding="utf-8") as f:
        f.write("initialized=true\n")

    with pytest.raises(RuntimeError, match="corruption or validation failure"):
        MockVideoProvider(db_path=str(db_file))

def test_06b_unverified_staging_artifact_fails_closed(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    data_dir = tmp_path / "data"
    os.makedirs(data_dir, exist_ok=True)

    # Pre-create a dummy .tmp staging file to simulate an unverified prior attempt
    tmp_file = data_dir / "provider_state.db.tmp"
    with open(tmp_file, "w", encoding="utf-8") as f:
        f.write("leftover tmp artifact")

    with pytest.raises(RuntimeError, match="Unverified temporary staging artifact or sidecar already exists"):
        MockVideoProvider(db_path=str(db_file))

    # Verify the conflicting staging artifact was preserved (not deleted)
    assert os.path.exists(tmp_file)


def test_06c_unverified_staging_sidecar_wal_fails_closed(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    data_dir = tmp_path / "data"
    os.makedirs(data_dir, exist_ok=True)

    # Pre-create a dummy .tmp-wal sidecar file
    wal_file = data_dir / "provider_state.db.tmp-wal"
    with open(wal_file, "w", encoding="utf-8") as f:
        f.write("leftover wal sidecar")

    with pytest.raises(RuntimeError, match="Unverified temporary staging artifact or sidecar already exists"):
        MockVideoProvider(db_path=str(db_file))

    assert os.path.exists(wal_file)


def test_06d_unverified_staging_sidecar_shm_fails_closed(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    data_dir = tmp_path / "data"
    os.makedirs(data_dir, exist_ok=True)

    # Pre-create a dummy .tmp-shm sidecar file
    shm_file = data_dir / "provider_state.db.tmp-shm"
    with open(shm_file, "w", encoding="utf-8") as f:
        f.write("leftover shm sidecar")

    with pytest.raises(RuntimeError, match="Unverified temporary staging artifact or sidecar already exists"):
        MockVideoProvider(db_path=str(db_file))

    assert os.path.exists(shm_file)

def test_07_idempotency_and_fingerprint_conflict(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    task1 = provider.create_or_get_task("key-idem-1", "fp-aaa", "Prompt A")
    task2 = provider.create_or_get_task("key-idem-1", "fp-aaa", "Prompt A")
    assert task1.id == task2.id

    with pytest.raises(ValueError, match="Idempotency conflict"):
        provider.create_or_get_task("key-idem-1", "fp-bbb", "Prompt B")

def test_07b_unrelated_integrity_error_not_swallowed(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    # Test that calling create_or_get_task with a payload that violates an unrelated check constraint
    # (e.g. status constraint if passed or foreign key/check constraint) raises IntegrityError directly
    # through create_or_get_task() and is neither swallowed nor converted into an idempotency conflict.
    # To simulate an unrelated IntegrityError inside create_or_get_task(), we can provide an invalid status
    # or monkeypatch session commit to raise an unrelated IntegrityError, or invoke create_or_get_task
    # with an invalid model state that triggers check constraint violation on commit.
    # ProviderTaskModel enforces CHECK (status IN ('pending', 'generating', 'completed', 'failed', 'cancelled')).
    # However, create_or_get_task sets status='pending' hardcoded.
    # Therefore, we can patch or subclass/test an IntegrityError where err_name is SQLITE_CONSTRAINT_CHECK
    # or unique constraint on another column (not idempotency_key).

    from unittest.mock import patch

    with patch("ai.mock_video_provider.Session.commit", side_effect=IntegrityError("INSERT INTO provider_tasks...", None, Exception("SQLITE_CONSTRAINT_CHECK"))):
        with pytest.raises(IntegrityError):
            provider.create_or_get_task("key-unrelated-2", "fp-333")

def test_08_state_transitions(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    task = provider.create_or_get_task("key-trans-1", "fp-ccc")
    assert task.status == "pending"

    gen_task = provider.update_task_status(task.id, "generating")
    assert gen_task.status == "generating"

    art_file = tmp_path / "data" / "video.mp4"
    with open(art_file, "w", encoding="utf-8") as f:
        f.write("fake mp4 content")

    with pytest.raises(NotImplementedError, match="trusted FFmpeg validation receipt"):
        provider.update_task_status(task.id, "completed", result_path=str(art_file))

    # Verify failed completion leaves database state unchanged (still generating)
    db = provider.SessionLocal()
    persisted = db.query(ProviderTaskModel).filter_by(id=task.id).first()
    assert persisted.status == "generating"
    assert persisted.result_path is None
    db.close()

    # Move task to failed terminal state
    failed_task = provider.update_task_status(task.id, "failed", error_message="Simulated failure")
    assert failed_task.status == "failed"

    with pytest.raises(ValueError, match="Cannot transition from terminal status"):
        provider.update_task_status(task.id, "generating")


def test_09_completion_without_valid_artifact(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    task = provider.create_or_get_task("key-comp-fail", "fp-ddd")
    provider.update_task_status(task.id, "generating")

    with pytest.raises(ValueError, match="result_path is required"):
        provider.update_task_status(task.id, "completed")

    with pytest.raises(FileNotFoundError):
        provider.update_task_status(task.id, "completed", result_path=str(tmp_path / "nonexistent.mp4"))


def test_10_traversal_and_symlink_rejection(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    task = provider.create_or_get_task("key-sec-1", "fp-eee")
    provider.update_task_status(task.id, "generating")

    outside_file = tmp_path / "outside.mp4"
    with open(outside_file, "w", encoding="utf-8") as f:
        f.write("outside content")

    with pytest.raises(SecurityError, match="escapes permitted output directory"):
        provider.update_task_status(task.id, "completed", result_path=str(outside_file))

    # Test genuine symlink escape rejection
    symlink_file = tmp_path / "data" / "symlink_escape.mp4"
    try:
        os.symlink(outside_file, symlink_file)
        with pytest.raises(SecurityError, match="escapes permitted output directory"):
            provider.validate_artifact_path(str(symlink_file))
    except (OSError, NotImplementedError):
        pytest.skip("OS does not permit symlink creation without elevated privileges.")

    # Test directory path rejection
    sub_dir = tmp_path / "data" / "subdir"
    os.makedirs(sub_dir, exist_ok=True)
    with pytest.raises(SecurityError, match="must be a regular file, not a directory"):
        provider.validate_artifact_path(str(sub_dir))


def test_11_monotonic_utc_timestamps(tmp_path):
    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    task = provider.create_or_get_task("key-time-1", "fp-fff")
    t1 = task.updated_at

    updated1 = provider.update_task_status(task.id, "generating")
    t2 = updated1.updated_at
    assert t2 >= t1

    art_file = tmp_path / "data" / "video2.mp4"
    with open(art_file, "w", encoding="utf-8") as f:
        f.write("content")

    with pytest.raises(NotImplementedError):
        provider.update_task_status(task.id, "completed", result_path=str(art_file))

    # Test monotonic timestamp increment on non-completed status update (e.g. failing)
    updated2 = provider.update_task_status(task.id, "failed", error_message="test failure")
    t3 = updated2.updated_at
    assert t3 > t2


def test_12_receipt_consumption_rolled_back_on_status_update_failure(tmp_path, monkeypatch):
    """When task status update fails after receipt consumption, transaction rollback
    must restore attestation to consumed=False and keep task in generating state."""
    import ai.video_validator

    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(db_path=str(db_file))

    # 1. Create a provider task in generating state
    task = provider.create_or_get_task("key-rollback-test", "fp-rollback-test")
    task = provider.update_task_status(task.id, "generating")
    assert task.status == "generating"

    artifact = tmp_path / "data" / "rollback_test.mp4"
    artifact.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isomiso2")

    # 2. Generate a valid trusted FFmpeg receipt
    monkeypatch.setattr(ai.video_validator, "validate_video_file", lambda path: True)
    receipt = provider.validate_video_with_ffmpeg(str(artifact), task_id=task.id)


def test_13_explicit_empty_string_ffmpeg_override_is_forwarded(tmp_path, monkeypatch):
    """An explicit empty-string ffmpeg_path must be forwarded, not replaced by provider setting."""
    import ai.video_validator

    db_file = tmp_path / "data" / "provider_state.db"
    provider = MockVideoProvider(
        db_path=str(db_file), ffmpeg_path="provider-configured-ffmpeg"
    )

    artifact = tmp_path / "outputs" / "empty_override.mp4"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"\x00\x00\x00\x18ftypisom")

    task = provider.create_or_get_task("empty-override-key", "fp-empty", "prompt")
    provider.update_task_status(task.id, "generating")

    captured = {}

    def mock_validate(canonical_path, ffmpeg_path=None, **kwargs):
        captured["canonical_path"] = canonical_path
        captured["ffmpeg_path"] = ffmpeg_path
        return True

    monkeypatch.setattr(ai.video_validator, "validate_video_file", mock_validate)

    receipt = provider.validate_video_with_ffmpeg(
        str(artifact),
        allowed_output_dir=str(tmp_path),
        task_id=task.id,
        ffmpeg_path="",
    )

    assert receipt is not None
    assert "canonical_path" in captured
    assert captured["canonical_path"] == str(artifact.resolve())
    assert "ffmpeg_path" in captured
    assert captured["ffmpeg_path"] == ""
    assert captured["ffmpeg_path"] != "provider-configured-ffmpeg"

    # Verify initial persisted state in a fresh session: consumed=False
    s0 = provider.SessionLocal()
    try:
        att0 = s0.query(ProviderValidationAttestation).filter_by(nonce=receipt.nonce).first()
        assert att0 is not None
        assert att0.consumed is False
    finally:
        s0.close()

    # 3. Controlled hook: force conditional update failure after receipt consumption.
    # In update_task_status, _require_trusted_ffmpeg_receipt consumes and flushes the attestation.
    # Then _get_monotonic_updated_at is evaluated for update_task_stmt.
    # We hook _get_monotonic_updated_at to prove receipt consumption occurred, then raise.
    real_get_monotonic = provider._get_monotonic_updated_at

    def _fail_after_receipt_consumed(db, tid):
        # 3. Confirm receipt consumption already occurred inside this transaction
        in_tx_att = db.query(ProviderValidationAttestation).filter_by(nonce=receipt.nonce).first()
        assert in_tx_att is not None
        assert in_tx_att.consumed is True
        # 4. Force failure after consumption
        raise RuntimeError("Forced failure during task status update after receipt consumption")

    monkeypatch.setattr(provider, "_get_monotonic_updated_at", _fail_after_receipt_consumed)

    # 5. Confirm the completion operation fails
    with pytest.raises(RuntimeError, match="Forced failure during task status update"):
        provider.update_task_status(
            task.id,
            "completed",
            result_path=str(artifact),
            trusted_validation=receipt,
            allowed_output_dir=str(tmp_path),
        )

    # 6 & 7. Verify persisted database state using a fresh session
    fresh_session = provider.SessionLocal()
    try:
        # 6. Attestation must be restored to consumed=False by rollback
        att_fresh = fresh_session.query(ProviderValidationAttestation).filter_by(nonce=receipt.nonce).first()
        assert att_fresh is not None
        assert att_fresh.consumed is False

        # 7. Provider task must remain in generating state
        task_fresh = fresh_session.query(ProviderTaskModel).filter_by(id=task.id).first()
        assert task_fresh is not None
        assert task_fresh.status == "generating"
        assert task_fresh.result_path is None
    finally:
        fresh_session.close()
