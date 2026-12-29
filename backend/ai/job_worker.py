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
        self.lock_path = lock_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "worker_singleton.lock",
        )

        self._stop_event = threading.Event()
        self._active_job_id: Optional[int] = None
        self._active_fencing_token: Optional[int] = None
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

        heartbeat_stop = threading.Event()
        hb_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(job_id, fencing_token, heartbeat_stop),
            daemon=True,
        )
        hb_thread.start()

        success = False
        error_msg = None
        scene_video_id = None

        try:
            processor = self.job_processor
            if processor is not None:
                import asyncio
                if asyncio.iscoroutinefunction(processor):
                    success = asyncio.run(processor(job_id))
                else:
                    success = processor(job_id)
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

        try:
            with database.SessionLocal() as db:
                if success:
                    crud.complete_video_generation_job(
                        db, job_id, self.worker_id, fencing_token, scene_video_id=scene_video_id
                    )
                    logger.info("Successfully completed job ID %d", job_id)
                else:
                    crud.fail_video_generation_job(
                        db, job_id, self.worker_id, fencing_token, error_message=error_msg or "Job generating failed"
                    )
                    logger.info("Marked job ID %d as failed: %s", job_id, error_msg)
        except Exception as e:
            logger.error("Failed to finalize job ID %d state: %s", job_id, e, exc_info=True)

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
                        break
                    logger.debug("Heartbeat extended lease for job ID %d", job_id)
            except Exception as e:
                logger.error("Error sending heartbeat for job ID %d: %s", job_id, e)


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
