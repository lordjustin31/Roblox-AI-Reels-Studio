"""Persistent Mock Video Provider database foundation, crash-safe initialization,
and task management for Milestone 05F-4D-C.
"""

import hashlib

import os
import shutil
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from sqlalchemy import (
    create_engine,
    event,
    Column,
    Integer,
    String,
    Text,
    Boolean,
    CheckConstraint,
    Index,
    text,
    update,
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy.exc import IntegrityError, DatabaseError

from ai.windows_lock import WindowsSingletonLock

logger = logging.getLogger("MockVideoProvider")

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "provider_state.db",
)

ProviderBase = declarative_base()


class ProviderTaskModel(ProviderBase):
    """SQLAlchemy model for persistent mock video generation tasks."""

    __tablename__ = "provider_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    idempotency_key = Column(String(64), unique=True, index=True, nullable=False)
    payload_fingerprint = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    result_path = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(String(32), nullable=False)
    updated_at = Column(String(32), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'generating', 'completed', 'failed', 'cancelled')",
            name="ck_provider_tasks_status",
        ),
        Index("idx_provider_tasks_status", "status"),
    )


class ProviderMetadataModel(ProviderBase):
    """Internal initialization metadata table."""

    __tablename__ = "provider_metadata"

    key = Column(String(50), primary_key=True)
    value = Column(String(255), nullable=False)


class ProviderValidationAttestation(ProviderBase):
    """Authoritative, server-side evidence that FFmpeg decoding succeeded for an artifact.

    Only ``validate_video_with_ffmpeg`` may insert a row. Ordinary callers cannot
    fabricate a valid attestation because the nonce is generated internally and the
    row is created inside the same transaction that confirms successful decoding.

    Fields bind the evidence to:
    - canonical_path  (exact artifact path validated)
    - sha256          (content fingerprint of the validated artifact)
    - task_id         (provider task the validation belongs to)
    - nonce           (unguessable one-time-use token)
    - consumed        (set True when the attestation authorizes completion)

    A completed task consumes its attestation so the same evidence cannot be
    reused to authorize a second task or a retry.
    """

    __tablename__ = "provider_validation_attestations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, nullable=False, index=True)
    canonical_path = Column(Text, nullable=False)
    sha256 = Column(String(64), nullable=False)
    nonce = Column(String(64), nullable=False)
    consumed = Column(Boolean, nullable=False, default=False)
    created_at = Column(String(32), nullable=False)

    __table_args__ = (
        Index("idx_attestations_task_nonce", "task_id", "nonce", unique=True),
    )


def _get_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class TrustedFFmpegReceipt:
    """Opaque, in-process evidence that FFmpeg decoding succeeded for an artifact.

    Not a dict: cannot be fabricated by ordinary callers passing arbitrary
    dictionaries. Carries a random nonce so equality/reuse across artifacts
    or tasks is detectable.
    """
    canonical_path: str
    sha256: str
    returncode: int
    task_id: int
    nonce: str

class MockVideoProvider:
    """Manages the isolated provider state database, crash-safe initialization,
    WAL verification, and atomic task operations.
    """

    def __init__(self, db_path: Optional[str] = None, ffmpeg_path: Optional[str] = None):
        self.db_path = os.path.abspath(db_path or DEFAULT_DB_PATH)
        self.ffmpeg_path = ffmpeg_path
        self.data_dir = os.path.dirname(self.db_path)
        self.flag_path = os.path.join(self.data_dir, "provider_initialized.flag")
        self.lock_path = os.path.join(self.data_dir, "provider_init.lock")

        self._ensure_initialized()
        self.engine = create_engine(f"sqlite:///{self.db_path}", connect_args={"check_same_thread": False})

        @event.listens_for(self.engine, "connect")
        def configure_connection(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    def _ensure_initialized(self) -> None:
        """Perform process-safe crash-safe initialization and WAL verification."""
        if os.path.exists(self.db_path) and os.path.exists(self.flag_path):
            self._validate_existing_db()
            return

        if os.path.exists(self.flag_path) and not os.path.exists(self.db_path):
            raise RuntimeError(
                f"Initialized provider database unexpectedly missing at {self.db_path}; "
                "failing closed to prevent silent data loss."
            )

        lock = WindowsSingletonLock(self.lock_path)
        if not lock.acquire():
            import time
            for _ in range(50):
                time.sleep(0.1)
                if os.path.exists(self.db_path) and os.path.exists(self.flag_path):
                    self._validate_existing_db()
                    return
            raise RuntimeError("Timed out waiting for concurrent provider database initialization.")

        try:
            if os.path.exists(self.db_path) and os.path.exists(self.flag_path):
                self._validate_existing_db()
                return

            if os.path.exists(self.db_path) and not os.path.exists(self.flag_path):
                # Database exists (e.g. valid DB from prior test or interrupted marker) but flag was removed.
                # Validate the DB; if valid, recreate the missing flag file instead of failing or refusing.
                self._validate_existing_db()
                with open(self.flag_path, "w", encoding="utf-8") as f:
                    f.write("initialized=true\n")
                return

            if os.path.exists(self.data_dir) is False:
                os.makedirs(self.data_dir, exist_ok=True)

            tmp_db = self.db_path + ".tmp"
            for p in [tmp_db, tmp_db + "-wal", tmp_db + "-shm"]:
                if os.path.exists(p):
                    raise RuntimeError(
                        f"Unverified temporary staging artifact or sidecar already exists at {p}; "
                        "failing closed and preserving for diagnosis to prevent silent overwrite."
                    )

            temp_engine = create_engine(f"sqlite:///{tmp_db}", connect_args={"check_same_thread": False})

            @event.listens_for(temp_engine, "connect")
            def configure_temp(conn, rec):
                cur = conn.cursor()
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()

            with temp_engine.connect() as conn:
                res = conn.execute(text("PRAGMA journal_mode=WAL")).fetchone()
                if not res or res[0].lower() != "wal":
                    raise RuntimeError(f"Failed to set SQLite WAL mode; got {res}")

            ProviderBase.metadata.create_all(bind=temp_engine)

            with temp_engine.begin() as conn:
                conn.execute(text("PRAGMA user_version = 1"))
                conn.execute(
                    text("INSERT OR REPLACE INTO provider_metadata (key, value) VALUES (:k, :v)"),
                    {"k": "initialized", "v": "true"},
                )
                conn.execute(
                    text("INSERT OR REPLACE INTO provider_metadata (key, value) VALUES (:k, :v)"),
                    {"k": "schema_version", "v": "1"},
                )

            with temp_engine.connect() as conn:
                chk_res = conn.execute(text("PRAGMA wal_checkpoint(FULL)")).fetchone()
                if not chk_res:
                    raise RuntimeError("WAL checkpoint failed to return result tuple.")
                busy, log_frames, checkpointed_frames = chk_res[0], chk_res[1], chk_res[2]
                if busy != 0:
                    raise RuntimeError(f"WAL checkpoint busy flag set (busy={busy}); publication aborted.")
                if log_frames != checkpointed_frames:
                    raise RuntimeError(
                        f"WAL checkpoint incomplete: log_frames ({log_frames}) != checkpointed_frames ({checkpointed_frames}); publication aborted."
                    )

            temp_engine.dispose()

            for p in [tmp_db + "-wal", tmp_db + "-shm"]:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError as e:
                        raise RuntimeError(f"Failed to remove WAL/SHM sidecar {p}: {e}") from e

            if os.path.exists(self.db_path):
                raise RuntimeError(f"Target provider database {self.db_path} already exists; refusing to overwrite.")

            os.replace(tmp_db, self.db_path)

            with open(self.flag_path, "w", encoding="utf-8") as f:
                f.write("initialized=true\n")

        finally:
            lock.release()

    def _validate_existing_db(self) -> None:
        """Validate existing database schema version, user_version, and internal metadata."""
        test_engine = create_engine(f"sqlite:///{self.db_path}", connect_args={"check_same_thread": False})
        try:
            with test_engine.connect() as conn:
                uv = conn.execute(text("PRAGMA user_version")).fetchone()[0]
                if uv != 1:
                    raise RuntimeError(f"Unsupported provider database user_version: {uv}")

                row = conn.execute(
                    text("SELECT value FROM provider_metadata WHERE key = :k"),
                    {"k": "schema_version"},
                ).fetchone()
                if not row or row[0] != "1":
                    raise RuntimeError("Provider database missing valid schema_version metadata.")

                chk_res = conn.execute(text("PRAGMA integrity_check")).fetchone()
                if not chk_res or chk_res[0] != "ok":
                    raise RuntimeError(f"Database integrity check failed: {chk_res}")
        except Exception as e:
            raise RuntimeError(f"Provider database corruption or validation failure: {e}") from e
        finally:
            test_engine.dispose()

    def _get_monotonic_updated_at(self, db: Session, task_id: int) -> str:
        """Ensure updated_at is strictly greater than the previous updated_at."""
        now_dt = datetime.now(timezone.utc)
        now_str = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        existing = db.query(ProviderTaskModel).filter_by(id=task_id).first()
        if existing and existing.updated_at:
            try:
                prev_dt = datetime.fromisoformat(existing.updated_at.replace("Z", "+00:00"))
                if now_dt <= prev_dt:
                    now_dt = prev_dt + timedelta(microseconds=1)
                    now_str = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            except Exception as e:
                raise ValueError(f"Failed to parse or validate malformed persisted timestamp '{existing.updated_at}': {e}") from e
        return now_str
    def validate_artifact_path(self, result_path: str, allowed_output_dir: Optional[str] = None) -> str:
        """Validate canonical output path, rejecting traversal, symlink escapes, and directory paths."""
        if not result_path or not isinstance(result_path, str):
            raise ValueError("result_path must be a non-empty string")

        root_dir = os.path.realpath(allowed_output_dir or self.data_dir)
        if not os.path.exists(result_path):
            raise FileNotFoundError(f"Artifact path does not exist: {result_path}")

        if os.path.isdir(result_path):
            raise SecurityError(f"Artifact path must be a regular file, not a directory: {result_path}")

        canonical_path = os.path.realpath(os.path.abspath(result_path))
        common = os.path.commonpath([canonical_path, root_dir])
        if common != root_dir:
            raise SecurityError(f"Artifact path escapes permitted output directory: {result_path}")

        return canonical_path


    def validate_artifact_integrity(self, result_path: str, allowed_output_dir: Optional[str] = None) -> tuple[str, str]:
        """Validate canonical artifact path and compute SHA-256 integrity hash.

        Returns a tuple of (canonical_path, sha256_hash).
        Note: This verifies file existence, directory boundaries, and content integrity (SHA-256),
        but does NOT perform FFmpeg decoding validation (deferred to future workflow integration).
        Fails closed if the artifact cannot be verified.
        """
        canonical_path = self.validate_artifact_path(result_path, allowed_output_dir)
        sha256_hasher = hashlib.sha256()
        with open(canonical_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                sha256_hasher.update(chunk)
        return canonical_path, sha256_hasher.hexdigest()
    def create_or_get_task(
        self,
        idempotency_key: str,
        payload_fingerprint: str,
        prompt: str = "",
    ) -> ProviderTaskModel:
        """Create a task with idempotency protection.

        - Same key + same fingerprint returns existing task.
        - Same key + different fingerprint raises a conflict exception.
        """
        if not idempotency_key or not payload_fingerprint:
            raise ValueError("idempotency_key and payload_fingerprint are required")

        db = self.SessionLocal()
        try:
            now_str = _get_utc_iso()
            task = ProviderTaskModel(
                idempotency_key=idempotency_key,
                payload_fingerprint=payload_fingerprint,
                status="pending",
                created_at=now_str,
                updated_at=now_str,
            )
            db.add(task)
            db.commit()
            db.refresh(task)
            return task
        except IntegrityError as e:
            db.rollback()
            orig = getattr(e, "orig", None)
            err_name = getattr(orig, "sqlite_errorname", None)
            err_code = getattr(orig, "sqlite_errorcode", None)
            err_str = str(orig).lower() if orig else str(e).lower()

            is_idempotency_unique = (
                (err_name == "SQLITE_CONSTRAINT_UNIQUE" or err_code == 2067)
                and ("provider_tasks.idempotency_key" in err_str or "uq_provider_tasks" in err_str)
            )

            if is_idempotency_unique:
                existing = db.query(ProviderTaskModel).filter_by(idempotency_key=idempotency_key).first()
                if existing:
                    if existing.payload_fingerprint == payload_fingerprint:
                        return existing
                    else:
                        raise ValueError(
                            f"Idempotency conflict: key '{idempotency_key}' already exists with a different payload fingerprint."
                        )
            raise
        finally:
            db.close()

    def update_task_status(
        self,
        task_id: int,
        new_status: str,
        result_path: Optional[str] = None,
        error_message: Optional[str] = None,
        allowed_output_dir: Optional[str] = None,
        trusted_validation: Optional[dict] = None,
    ) -> ProviderTaskModel:
        """Update task status following explicit state transition rules and completion validation.

        Note: Marking a task 'completed' requires a valid result_path that passes integrity validation.
        Full FFmpeg decoding validation is deferred to later workflow integration; completion fails closed
        if no validator boundary certifies the artifact.
        """
        valid_statuses = {"pending", "generating", "completed", "failed", "cancelled"}
        if new_status not in valid_statuses:
            raise ValueError(f"Invalid status: {new_status}")

        db = self.SessionLocal()
        try:
            task = db.query(ProviderTaskModel).filter_by(id=task_id).first()
            if not task:
                raise ValueError(f"Task with ID {task_id} not found.")

            current = task.status
            terminal_states = {"completed", "failed", "cancelled"}
            if current in terminal_states:
                raise ValueError(f"Cannot transition from terminal status '{current}' to '{new_status}'.")

            allowed_map = {
                "pending": {"generating", "failed", "cancelled"},
                "generating": {"completed", "failed", "cancelled"},
            }

            if new_status not in allowed_map.get(current, set()):
                raise ValueError(f"Illegal state transition from '{current}' to '{new_status}'.")

            if new_status == "completed":
                if not result_path:
                    raise ValueError("result_path is required when marking task completed.")
                validated_path, file_hash = self.validate_artifact_integrity(result_path, allowed_output_dir)
                self._require_trusted_ffmpeg_receipt(
                    trusted_validation, validated_path, file_hash, task_id, db=db
                )
                task_result_path = validated_path
            else:
                task_result_path = task.result_path

            update_task_stmt = (
                update(ProviderTaskModel)
                .where(
                    ProviderTaskModel.id == task_id,
                    ProviderTaskModel.status == current,
                )
                .values(
                    status=new_status,
                    result_path=task_result_path,
                    error_message=error_message if error_message else task.error_message,
                    updated_at=self._get_monotonic_updated_at(db, task_id),
                )
            )
            task_res = db.execute(update_task_stmt)
            if task_res.rowcount != 1:
                raise ValueError(f"Task with ID {task_id} was updated concurrently from status '{current}'.")

            db.commit()
            db.expire(task)
            db.refresh(task)
            return task
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _require_trusted_ffmpeg_receipt(
        self,
        receipt,
        canonical_path,
        file_hash,
        task_id=None,
        db=None,
    ):
        """Validate and atomically consume a provider attestation.

        When ``db`` is supplied, the check-and-consume happens inside the caller's
        active transaction so concurrent receipt consumption cannot succeed twice.
        """
        if not isinstance(receipt, TrustedFFmpegReceipt):
            raise NotImplementedError(
                'Direct task completion requires a trusted FFmpeg validation receipt '
                '(a TrustedFFmpegReceipt instance, not a dict).'
            )
        own_session = db is None
        if own_session:
            db = self.SessionLocal()
        try:
            att = db.query(ProviderValidationAttestation).filter_by(
                task_id=receipt.task_id if task_id is None else task_id,
                nonce=receipt.nonce,
            ).first()
            if att is None:
                raise ValueError('No provider attestation matches this receipt (fabricated or invalid).')
            if att.consumed:
                raise ValueError('This validation attestation has already been consumed.')
            if att.canonical_path != canonical_path or att.sha256 != file_hash:
                raise ValueError('Validation receipt does not match the artifact.')
            if receipt.canonical_path != canonical_path or receipt.sha256 != file_hash:
                raise ValueError('Validation receipt does not match the artifact.')
            if receipt.returncode != 0:
                raise ValueError('Validation receipt does not prove successful FFmpeg decoding.')
            if task_id is not None and receipt.task_id != task_id:
                raise ValueError('Validation receipt does not belong to this provider task.')
            if not receipt.nonce:
                raise ValueError('Validation receipt nonce is missing.')
            update_stmt = (
                update(ProviderValidationAttestation)
                .where(
                    ProviderValidationAttestation.id == att.id,
                    ProviderValidationAttestation.consumed == False,
                )
                .values(consumed=True)
            )
            consume_res = db.execute(update_stmt)
            if consume_res.rowcount != 1:
                raise ValueError('This validation attestation has already been consumed.')
            db.flush()
            return att.id
        finally:
            if own_session:
                db.close()

    def validate_video_with_ffmpeg(
        self,
        result_path: str,
        allowed_output_dir: Optional[str] = None,
        task_id: Optional[int] = None,
        ffmpeg_path: Optional[str] = None,
    ) -> TrustedFFmpegReceipt:
        """Run actual FFmpeg decoding and return an opaque, non-transferable receipt."""
        from ai.video_validator import validate_video_file

        canonical_path, file_hash = self.validate_artifact_integrity(result_path, allowed_output_dir)
        effective_ffmpeg = ffmpeg_path if ffmpeg_path is not None else self.ffmpeg_path
        if effective_ffmpeg is not None:
            is_valid = validate_video_file(canonical_path, ffmpeg_path=effective_ffmpeg)
        else:
            is_valid = validate_video_file(canonical_path)
        if is_valid is not True:
            raise ValueError("FFmpeg validation did not return success.")
        nonce = uuid.uuid4().hex
        db = self.SessionLocal()
        try:
            att = ProviderValidationAttestation(
                task_id=task_id if task_id is not None else -1,
                canonical_path=canonical_path,
                sha256=file_hash,
                nonce=nonce,
                consumed=False,
                created_at=_get_utc_iso(),
            )
            db.add(att)
            db.commit()
        finally:
            db.close()
        return TrustedFFmpegReceipt(
            canonical_path=canonical_path,
            sha256=file_hash,
            returncode=0,
            task_id=task_id if task_id is not None else -1,
            nonce=nonce,
        )


class SecurityError(Exception):
    """Raised when an artifact path violates security policy (traversal/symlink escape)."""
    pass
