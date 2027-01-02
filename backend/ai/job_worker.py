import time
import uuid
import logging
import signal
import sys
import threading
import os
from typing import Optional, Callable, Any

import database
import crud
from ai.windows_lock import WindowsSingletonLock

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("JobWorker")




class LegacyJobProcessor:
    """Explicit base class/protocol for legacy 1-argument job processors (job_id)."""
    def __call__(self, job_id: int) -> Any:
        raise NotImplementedError


class JobCancelledError(RuntimeError):
    """Raised when the worker's lease/ownership is lost during active processing."""


class FencedJobProcessor:
    """Explicit base class/protocol for production fenced job processors (job_id, worker_id, fencing_token)."""
    def __call__(self, job_id: int, worker_id: str, fencing_token: int) -> Any:
        raise NotImplementedError

    def set_cancellation_check(self, check: Optional[Callable[[], bool]]) -> None:
        """Optional cooperative cancellation hook (returns True when lease is lost)."""
        return None

class JobWorker:
    """Independent video generation worker managing lease claiming, heartbeats, and lifecycle."""

    def __init__(
        self,
        worker_id: Optional[str] = None,
        poll_interval_seconds: float = 1.0,
        lease_duration_seconds: int = 30,
        heartbeat_interval_seconds: int = 10,
        job_processor: Optional[Callable[[int], Any]] = None,
        lock_path: Optional[str] = None,
    ):
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.poll_interval_seconds = poll_interval_seconds
        self.lease_duration_seconds = lease_duration_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.job_processor = job_processor
        if self.job_processor is not None:
            obj = self.job_processor
            is_legacy = isinstance(obj, LegacyJobProcessor) or getattr(obj, "_is_legacy", False)
            is_fenced = isinstance(obj, FencedJobProcessor) or getattr(obj, "_is_fenced", False)

            # If passed a bound method, check its underlying class/instance or function
            if not is_legacy and not is_fenced and hasattr(obj, "__self__"):
                self_obj = obj.__self__
                is_legacy = isinstance(self_obj, LegacyJobProcessor) or getattr(self_obj, "_is_legacy", False)
                is_fenced = isinstance(self_obj, FencedJobProcessor) or getattr(self_obj, "_is_fenced", False)

            if not is_legacy and not is_fenced:
                raise TypeError(
                    "Job processor must inherit from FencedJobProcessor or LegacyJobProcessor, "
                    "or explicitly set _is_legacy / _is_fenced flags."
                )
            self._is_fenced_processor = is_fenced
        else:
            self._is_fenced_processor = False
        self.lock_path = lock_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "worker_singleton.lock",
        )

        self._stop_event = threading.Event()
        self._active_job_id: Optional[int] = None
        self._active_fencing_token: Optional[int] = None
        self._lease_cancelled_event = threading.Event()
        self._singleton_lock = WindowsSingletonLock(self.lock_path)
        self._is_running = False

    def start(self) -> None:
        """Start the worker process, acquire singleton lock, and enter polling loop."""
        logger.info("Worker %s starting up...", self.worker_id)

        if not self._singleton_lock.acquire():
            logger.info("Another worker instance holds the singleton lock. Exiting cleanly.")
            return

        self._is_running = True
        self._stop_event.clear()

        if threading.current_thread() is threading.main_thread() and sys.platform != "win32":
            signal.signal(signal.SIGINT, self._handle_signal)
            signal.signal(signal.SIGTERM, self._handle_signal)

        try:
            self._run_loop()
        finally:
            self.stop()

    def stop(self) -> None:
        """Request graceful shutdown and release singleton lock once active work finishes."""
        if not self._is_running:
            return
        logger.info("Worker %s shutdown requested. Waiting for active jobs to finish...", self.worker_id)
        self._stop_event.set()
        self._is_running = False

        try:
            self._singleton_lock.release()
            logger.info("Singleton lock released.")
        except Exception as e:
            logger.warning("Error releasing singleton lock: %s", e)

    def _handle_signal(self, signum, frame) -> None:
        logger.info("Received termination signal %s. Initiating graceful shutdown...", signum)
        self.stop()


    def _run_loop(self) -> None:
        logger.info("Worker %s entering main poll loop (poll interval: %.1fs)", self.worker_id, self.poll_interval_seconds)

        while not self._stop_event.is_set():
            try:
                with database.SessionLocal() as db:
                    expired_count = crud.recover_expired_leases(db)
                    if expired_count > 0:
                        logger.warning("Recovered %d expired job leases.", expired_count)

                    if self.job_processor is None:
                        logger.debug("No job processor configured; worker idle.")
                        time.sleep(self.poll_interval_seconds)
                        continue

                    job = crud.claim_pending_job(db, self.worker_id, self.lease_duration_seconds)
                    if not job:
                        time.sleep(self.poll_interval_seconds)
                        continue

                    job_id = job.id
                    fencing_token = job.fencing_token
                    logger.info("Claimed job ID %d (fencing token: %d) for scene %d", job_id, fencing_token, job.scene_id)

                self._process_claimed_job(job_id, fencing_token)

            except Exception as e:
                logger.error("Error in worker poll loop: %s", e, exc_info=True)
                time.sleep(self.poll_interval_seconds)

    def _process_claimed_job(self, job_id: int, fencing_token: int) -> None:
        self._active_job_id = job_id
        self._active_fencing_token = fencing_token
        self._lease_cancelled_event.clear()

        heartbeat_stop = threading.Event()
        hb_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(job_id, fencing_token, heartbeat_stop),
            daemon=True,
        )
        hb_thread.start()

        processor = self.job_processor
        if processor is not None and getattr(self, "_is_fenced_processor", False):
            setter = getattr(processor, "set_cancellation_check", None)
            if callable(setter):
                try:
                    setter(self._is_lease_cancelled)
                except Exception as exc:
                    logger.warning("Could not install cancellation check on processor: %s", exc)

        success = False
        error_msg = None
        scene_video_id = None

        try:
            if processor is not None:
                import asyncio
                import inspect

                if getattr(self, "_is_fenced_processor", False):
                    res = processor(job_id, self.worker_id, fencing_token)
                else:
                    res = processor(job_id)

                if asyncio.iscoroutine(res) or inspect.isawaitable(res):
                    success = asyncio.run(res)
                else:
                    success = res
            else:
                success = False
                error_msg = "No job processor configured"
        except Exception as exc:
            logger.error("Exception during generating job ID %d: %s", job_id, exc, exc_info=True)
            success = False
            error_msg = str(exc)
        finally:
            heartbeat_stop.set()
            hb_thread.join(timeout=2.0)
            self._active_job_id = None
            self._active_fencing_token = None
            if processor is not None and getattr(self, "_is_fenced_processor", False):
                setter = getattr(processor, "set_cancellation_check", None)
                if callable(setter):
                    try:
                        setter(None)
                    except Exception:
                        pass

        # Cooperative cancellation is advisory only; database fencing below is authoritative.
        cancelled = self._lease_cancelled_event.is_set()
        if cancelled:
            success = False
            error_msg = error_msg or "Lease lost; cancellation requested."

        try:
            with database.SessionLocal() as db:
                if success:
                    crud.complete_video_generation_job(
                        db, job_id, self.worker_id, fencing_token, scene_video_id=scene_video_id
                    )
                    logger.info("Successfully completed job ID %d", job_id)
                elif not cancelled:
                    crud.fail_video_generation_job(
                        db, job_id, self.worker_id, fencing_token, error_message=error_msg or "Job generating failed"
                    )
                    logger.info("Marked job ID %d as failed: %s", job_id, error_msg)
                else:
                    logger.warning("Skipping stale failure write for cancelled job ID %d.", job_id)
        except Exception as e:
            logger.error("Failed to finalize job ID %d state: %s", job_id, e, exc_info=True)

    def _is_lease_cancelled(self) -> bool:
        """Return True when heartbeat has rejected this worker's lease."""
        return self._lease_cancelled_event.is_set()

    def _cancel_active_lease(self) -> None:
        """Signal cooperative cancellation after heartbeat rejection or error."""
        self._lease_cancelled_event.set()

    def _heartbeat_loop(self, job_id: int, fencing_token: int, stop_event: threading.Event) -> None:
        logger.debug("Heartbeat thread started for job ID %d", job_id)
        while not stop_event.is_set() and not self._stop_event.is_set():
            stop_event.wait(self.heartbeat_interval_seconds)
            if stop_event.is_set() or self._stop_event.is_set():
                break

            try:
                with database.SessionLocal() as db:
                    updated = crud.heartbeat_job(
                        db, job_id, self.worker_id, fencing_token, self.lease_duration_seconds
                    )
                    if not updated:
                        logger.error("Heartbeat rejected for job ID %d! Lost ownership or lease expired.", job_id)
                        self._cancel_active_lease()
                        break
                    logger.debug("Heartbeat extended lease for job ID %d", job_id)
            except Exception as e:
                logger.error("Error sending heartbeat for job ID %d: %s", job_id, e)
                self._cancel_active_lease()
                break


def main():
    """CLI entry point for running the independent job worker."""
    logger.info("Starting Video Generation Job Worker...")
    worker = JobWorker()
    try:
        worker.start()
    except KeyboardInterrupt:
        logger.info("Worker interrupted by user.")
    finally:
        worker.stop()
    logger.info("Worker process exited.")


if __name__ == "__main__":
    main()
