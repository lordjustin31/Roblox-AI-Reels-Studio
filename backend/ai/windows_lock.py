"""Robust Windows file singleton lock using low-level os.open and msvcrt.locking.

Implements non-truncating byte-0 exclusive locking to ensure only one worker
process runs concurrently on Windows.
"""

import os
import sys
import logging

logger = logging.getLogger(__name__)


class WindowsSingletonLock:
    """Acquires a non-truncating exclusive singleton lock on Windows via msvcrt."""

    def __init__(self, lock_path: str):
        self.lock_path = lock_path
        self._fd: Optional[int] = None

    def acquire(self) -> bool:
        """Attempt to acquire the singleton lock non-blockingly.

        Returns True if acquired successfully.
        Raises RuntimeError on genuine I/O errors.
        Returns False if another worker holds the lock.
        """
        lock_dir = os.path.dirname(os.path.abspath(self.lock_path))
        if lock_dir and not os.path.exists(lock_dir):
            os.makedirs(lock_dir, exist_ok=True)

        try:
            # Low-level open without truncation: O_CREAT | O_RDWR | O_BINARY
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY

            self._fd = os.open(self.lock_path, flags, 0o666)
        except OSError as e:
            raise RuntimeError(f"Failed to open singleton lock file {self.lock_path}: {e}") from e

        try:
            # Explicitly position at byte zero
            os.lseek(self._fd, 0, os.SEEK_SET)

            # Initialize byte zero if file is empty
            file_size = os.fstat(self._fd).st_size
            if file_size == 0:
                os.write(self._fd, b'\x00')
                os.lseek(self._fd, 0, os.SEEK_SET)

            if sys.platform == "win32":
                import msvcrt
                # Lock 1 byte at offset 0 non-blockingly
                # msvcrt.LK_NBLCK = 1
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                except OSError as e:
                    # Windows error codes: ERROR_LOCK_VIOLATION (33), ERROR_ACCESS_DENIED (5), errno 13 (Permission denied)
                    win_err = getattr(e, 'winerror', None)
                    err_no = getattr(e, 'errno', None)
                    if win_err == 33 or err_no in (13, 36, 11):
                        logger.info("Singleton lock contention: another worker instance is already running.")
                        os.close(self._fd)
                        self._fd = None
                        return False
                    raise
            else:
                import fcntl
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except (IOError, OSError) as e:
                    logger.info("Singleton lock contention (POSIX): %s", e)
                    os.close(self._fd)
                    self._fd = None
                    return False

            return True
        except Exception:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except Exception:
                    pass
                self._fd = None
            raise

    def release(self) -> None:
        """Release the singleton lock and close the underlying file descriptor."""
        if self._fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
            except Exception as e:
                logger.warning("Error unlocking singleton lock: %s", e)
            try:
                os.close(self._fd)
            except Exception as e:
                logger.warning("Error closing singleton lock fd: %s", e)
            self._fd = None
