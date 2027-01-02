"""FFmpeg-based video decoding validation, storage integration, and SceneVideo creation
pipeline for Milestone 05F-4D-D (Task 1C-1).
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import time
from datetime import datetime
from typing import Callable, Optional

import crud
import database
import models
from ai.job_worker import FencedJobProcessor, JobCancelledError
from ai.mock_video_provider import MockVideoProvider
from storage import ASSET_VIDEO, build_relative_path, save_file, resolve_relative_path
from storage import FileAlreadyExistsError

logger = logging.getLogger("VideoGenerationProcessor")


MAX_PROVIDER_TASK_ID: int = (1 << 63) - 1  # SQLite signed 64-bit integer maximum



class VideoGenerationProcessor(FencedJobProcessor):
    """Concrete FencedJobProcessor integrating MockVideoProvider, FFmpeg validation,
    atomic storage, and SceneVideo record creation.
    """

    def __init__(
        self,
        provider: Optional[MockVideoProvider] = None,
        allowed_output_dir: Optional[str] = None,
        poll_interval_seconds: float = 0.05,
        poll_timeout_seconds: float = 30.0,
    ):
        self.provider = provider or MockVideoProvider()
        self.allowed_output_dir = allowed_output_dir
        self.poll_interval_seconds = poll_interval_seconds
        self.poll_timeout_seconds = poll_timeout_seconds
        self._cancellation_check = None

    def set_cancellation_check(self, check: Optional[Callable[[], bool]]) -> None:
        """Install the worker's cooperative cancellation probe (None clears it)."""
        self._cancellation_check = check

    def _check_cancelled(self) -> None:
        if self._cancellation_check is not None and self._cancellation_check():
            raise JobCancelledError("Worker lease lost; processor cancelled.")

    def _read_verified_bytes(self, source_video_path: str, receipt):
        """Read artifact bytes once and verify them against the FFmpeg receipt.

        The path is validated through the provider's canonical-path checks
        (rejecting traversal, symlink escapes, and directories).  The file is
        then opened a single time and hashed while reading, so the digest that
        is compared with ``receipt.sha256`` is computed over the exact bytes
        that will be stored.  Any mismatch or path discrepancy raises.
        """
        canonical_path = self.provider.validate_artifact_path(
            source_video_path, self.allowed_output_dir
        )
        if receipt is not None and canonical_path != receipt.canonical_path:
            raise ValueError(
                "Artifact canonical path changed between validation and storage."
            )
        hasher = hashlib.sha256()
        chunks = []
        with open(canonical_path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
                chunks.append(chunk)
        digest = hasher.hexdigest()
        if receipt is not None and digest != receipt.sha256:
            raise ValueError(
                "Artifact bytes do not match the FFmpeg validation receipt."
            )
        return canonical_path, b"".join(chunks), digest

    def _hash_file_at(self, path: str) -> Optional[str]:
        """Return the SHA-256 of the file at ``path``, or None when unreadable."""
        try:
            hasher = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    hasher.update(chunk)
            return hasher.hexdigest()
        except OSError:
            return None

    def _stored_scene_video_digest(self, file_path: str) -> Optional[str]:
        """SHA-256 of the persisted SceneVideo artifact, or None when unusable.

        The stored path is resolved through ``storage.resolve_relative_path`` so
        traversal attempts and paths outside the asset storage root are rejected
        rather than read.
        """
        try:
            resolved = resolve_relative_path(file_path)
        except Exception as exc:
            logger.error("SceneVideo file_path is not resolvable: %s", exc)
            return None
        if not resolved.is_file():
            logger.error("SceneVideo artifact is missing on disk: %s", file_path)
            return None
        return self._hash_file_at(str(resolved))

    def _provider_artifact_digest(self, result_path: str) -> Optional[str]:
        """SHA-256 of the provider artifact, or None when it is not acceptable."""
        try:
            canonical = self.provider.validate_artifact_path(
                result_path, self.allowed_output_dir
            )
        except Exception as exc:
            logger.error("Provider artifact path is not acceptable: %s", exc)
            return None
        return self._hash_file_at(canonical)

    def _provider_completion_attestation_matches(
        self, task_id: int, expected_sha256: str
    ) -> bool:
        """Verify the provider's own attestation proves the expected artifact bytes.

        A completed provider task must carry a consumed, task-bound attestation
        whose recorded SHA-256 equals the digest of the artifact that was stored
        for this job.  This is the provider-owned proof that the bytes behind the
        provider task and the bytes behind the SceneVideo are the same.
        """
        from ai.mock_video_provider import ProviderValidationAttestation

        session = self.provider.SessionLocal()
        try:
            rows = (
                session.query(ProviderValidationAttestation)
                .filter_by(task_id=task_id)
                .all()
            )
        finally:
            session.close()
        if not rows:
            logger.error(
                "Provider task %d has no validation attestation; refusing to accept it.",
                task_id,
            )
            return False
        for row in rows:
            if row.consumed and row.sha256 == expected_sha256:
                return True
        logger.error(
            "Provider task %d has no consumed attestation matching the stored artifact.",
            task_id,
        )
        return False

    @staticmethod
    def _parse_provider_task_id(provider_job_id: Optional[str]) -> Optional[int]:
        """Strictly parse and validate 'prov-task-{positive_integer}'.

        Returns positive int if valid, otherwise None.
        Rejects missing prefix, empty ID, non-numeric, zero/negative,
        Unicode digits, or values exceeding the supported database integer maximum.
        """
        if not provider_job_id or not isinstance(provider_job_id, str):
            return None
        prefix = "prov-task-"
        if not provider_job_id.startswith(prefix):
            return None
        suffix = provider_job_id[len(prefix):]
        # Must be non-empty ASCII decimal digits only ('0'-'9')
        if not suffix or not (suffix.isascii() and suffix.isdigit()):
            return None
        # Reject excessively long numeric strings before calling int() to prevent
        # Python 3.11+ ValueError on integer string conversion limit (e.g. 4300+ digits).
        # A 64-bit signed integer has at most 19 digits.
        if len(suffix) > 19:
            return None
        try:
            task_id = int(suffix)
        except (ValueError, OverflowError):
            return None
        if task_id <= 0 or task_id > MAX_PROVIDER_TASK_ID:
            return None
        return task_id


    def __call__(self, job_id: int, worker_id: str, fencing_token: int) -> bool:
        self._check_cancelled()
        db = database.SessionLocal()
        try:
            job = crud.get_video_generation_job(db, job_id)
            if not job:
                logger.error("VideoGenerationJob ID %d not found during processing.", job_id)
                return False

            if job.locked_by != worker_id or job.fencing_token != fencing_token or job.status != "generating":
                logger.error("Job ID %d ownership or fencing token mismatch during processing.", job_id)
                return False

            scene = db.get(models.Scene, job.scene_id)
            if not scene:
                logger.error("Scene ID %d not found for job ID %d.", job.scene_id, job.id)
                return False

            story = scene.story
            project_id = story.project_id if story else 0

            fingerprint = crud._compute_payload_fingerprint(
                scene_id=scene.id,
                prompt=job.prompt,
                duration_seconds=scene.duration_seconds or 5,
                provider=job.provider,
                model_id=job.model_id,
            )

            idempotency_key = job.idempotency_key
            if not idempotency_key:
                idempotency_key = hashlib.sha256(
                    f"video-generation:{fingerprint}".encode("utf-8")
                ).hexdigest()
                job.idempotency_key = idempotency_key
                db.commit()

            self._check_cancelled()
            task = self.provider.create_or_get_task(
                idempotency_key=idempotency_key,
                payload_fingerprint=fingerprint,
                prompt=job.prompt,
            )
            if task.status == "pending":
                task = self.provider.update_task_status(task.id, "generating")

            self._check_cancelled()
            provider_job_id_str = f"prov-task-{task.id}"
            associated = crud.associate_provider_job_id(
                db=db,
                job_id=job.id,
                worker_id=worker_id,
                fencing_token=fencing_token,
                provider_job_id=provider_job_id_str,
            )
            if not associated:
                logger.error("Failed to atomically associate provider job ID for job ID %d.", job.id)
                return False

            db.refresh(job)
            if job.scene_video_id is not None:
                existing = db.get(models.SceneVideo, job.scene_video_id)
                if existing is None or existing.scene_id != job.scene_id:
                    raise ValueError("Existing SceneVideo linkage is inconsistent.")

                # Recovery invariant: the persisted SceneVideo artifact and the
                # provider's artifact must be the same bytes.  Without this a
                # changed or different provider output could be silently accepted
                # as the output of an already-finalized job.
                stored_digest = self._stored_scene_video_digest(existing.file_path)
                if stored_digest is None:
                    logger.error(
                        "Stored SceneVideo artifact is not verifiable for job ID %d.", job.id
                    )
                    return False

                # Verify provider task is consistent before reporting success.
                task_id = self._parse_provider_task_id(job.provider_job_id)
                if task_id is None:
                    logger.error(
                        "Job ID %d has missing or malformed provider_job_id '%s'; failing recovery.",
                        job.id,
                        job.provider_job_id,
                    )
                    return False

                from ai.mock_video_provider import ProviderTaskModel
                provider_session = self.provider.SessionLocal()
                try:
                    provider_task = provider_session.query(ProviderTaskModel).filter_by(id=task_id).first()
                    if provider_task is None or provider_task.status not in {"generating", "completed"} or not provider_task.result_path:
                        logger.error("Provider task inconsistent for job ID %d.", job.id)
                        return False
                    provider_result_path = provider_task.result_path
                    provider_status = provider_task.status
                finally:
                    provider_session.close()

                provider_digest = self._provider_artifact_digest(provider_result_path)
                if provider_digest is None:
                    logger.error(
                        "Provider artifact is not verifiable for job ID %d.", job.id
                    )
                    return False
                if provider_digest != stored_digest:
                    logger.error(
                        "Provider artifact does not match the stored SceneVideo for job ID %d; "
                        "refusing recovery.",
                        job.id,
                    )
                    return False

                if provider_status != "completed":
                    try:
                        receipt = self.provider.validate_video_with_ffmpeg(
                            provider_result_path,
                            allowed_output_dir=self.allowed_output_dir,
                            task_id=task_id,
                        )
                        if receipt.sha256 != stored_digest:
                            logger.error(
                                "Provider receipt does not match the stored SceneVideo for job ID %d; "
                                "refusing to complete the provider task.",
                                job.id,
                            )
                            return False
                        self.provider.update_task_status(
                            task_id, "completed",
                            result_path=provider_result_path,
                            allowed_output_dir=self.allowed_output_dir,
                            trusted_validation=receipt,
                        )
                    except Exception as exc:
                        logger.error("Failed to finalize provider completion for job ID %d: %s", job.id, exc)
                        return False
                else:
                    # Provider already completed: require its own consumed
                    # attestation to prove the same bytes were validated.
                    if not self._provider_completion_attestation_matches(task_id, stored_digest):
                        logger.error(
                            "Provider completion is not provably bound to the stored SceneVideo for job ID %d.",
                            job.id,
                        )
                        return False
                return True

            self._check_cancelled()
            task = self._wait_for_provider_output(task.id)
            if task.status in {"failed", "cancelled"}:
                logger.error("Provider task %s ended in status %s.", task.id, task.status)
                return False
            if task.status != "generating" or not task.result_path:
                logger.error("Provider task %s has no validated output ready.", task.id)
                return False

            self._check_cancelled()
            source_video_path = task.result_path
            try:
                receipt = self.provider.validate_video_with_ffmpeg(
                    source_video_path,
                    allowed_output_dir=self.allowed_output_dir,
                    task_id=task.id,
                )
            except Exception as val_exc:
                logger.error("FFmpeg video decoding validation failed for job ID %d: %s", job.id, val_exc)
                self.provider.update_task_status(task.id, "failed", error_message=str(val_exc))
                return False

            # Read the artifact exactly once and verify the bytes that will be stored.
            # Hashing and reading happen in a single pass over one open file handle,
            # so there is no window between integrity verification, reading, and
            # storage during which the source file could change.
            try:
                canonical_path, video_bytes, file_hash = self._read_verified_bytes(
                    source_video_path, receipt
                )
            except Exception as read_exc:
                logger.error(
                    "Could not read a verified artifact for job ID %d: %s", job.id, read_exc
                )
                self.provider.update_task_status(
                    task.id, "failed", error_message=str(read_exc)
                )
                return False

            self._check_cancelled()

            def _store_allocated_file(_tx, allocated_version):
                """Store bytes at the version allocated inside the serialized transaction."""
                rel_path = build_relative_path(
                    project_id=project_id,
                    asset_type=ASSET_VIDEO,
                    asset_id=scene.id,
                    version=allocated_version,
                    extension=".mp4",
                    suffix=f"job{job.id}",
                )
                try:
                    save_file(video_bytes, rel_path)
                except FileAlreadyExistsError:
                    stored_path = resolve_relative_path(rel_path)
                    try:
                        with open(stored_path, "rb") as existing_f:
                            existing_bytes = existing_f.read()
                    except OSError as exc:
                        logger.error("Could not read existing artifact for job ID %d: %s", job.id, exc)
                        raise
                    if existing_bytes != video_bytes:
                        logger.error(
                            "Stored artifact for job ID %d does not match validated bytes; aborting.",
                            job.id,
                        )
                        raise ValueError("Stored artifact does not match validated bytes.")
                return rel_path

            def _before_commit(_tx, allocated_version):
                self._check_cancelled()
                stored_path = _store_allocated_file(_tx, allocated_version)
                self._check_cancelled()
                return stored_path

            scene_video = crud.finalize_scene_video_for_job(
                db=db,
                job_id=job.id,
                worker_id=worker_id,
                fencing_token=fencing_token,
                file_path="",
                before_commit=_before_commit,
            )
            if scene_video is None:
                logger.error("Failed to finalize SceneVideo/artifact for job ID %d.", job.id)
                return False

            # Verify stored file matches the validated bytes exactly.
            try:
                stored_path = resolve_relative_path(scene_video.file_path)
                with open(stored_path, "rb") as sf:
                    stored_bytes = sf.read()
            except OSError as exc:
                logger.error("Could not re-read stored artifact for job ID %d: %s", job.id, exc)
                return False
            if stored_bytes != video_bytes:
                logger.error(
                    "Stored file bytes do not match validated bytes for job ID %d; aborting.",
                    job.id,
                )
                self.provider.update_task_status(
                    task.id, "failed", error_message="Stored bytes mismatch validated bytes."
                )
                return False

            self._check_cancelled()
            if task.status != "completed":
                self.provider.update_task_status(
                    task.id,
                    "completed",
                    result_path=source_video_path,
                    allowed_output_dir=self.allowed_output_dir,
                    trusted_validation=receipt,
                )
            return True

        except Exception as e:
            logger.error("Error in VideoGenerationProcessor for job ID %d: %s", job_id, e, exc_info=True)
            db.rollback()
            return False
        finally:
            db.close()

    def _wait_for_provider_output(self, task_id: int):
        """Poll the provider until an output path, failure, or timeout is observed."""
        deadline = time.monotonic() + self.poll_timeout_seconds
        last = None
        while time.monotonic() < deadline:
            self._check_cancelled()
            session = self.provider.SessionLocal()
            try:
                from ai.mock_video_provider import ProviderTaskModel

                last = session.query(ProviderTaskModel).filter_by(id=task_id).first()
            finally:
                session.close()
            if last is None:
                raise ValueError(f"Provider task {task_id} disappeared while polling.")
            if last.status in {"failed", "cancelled"}:
                return last
            if last.result_path and os.path.exists(last.result_path):
                return last
            self._check_cancelled()
            time.sleep(self.poll_interval_seconds)
        raise TimeoutError(f"Timed out waiting for provider task {task_id} output.")
