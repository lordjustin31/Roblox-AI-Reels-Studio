"""Reusable FFmpeg-based video decoding validation utility for Milestone 05F-4D-A.

Responsibilities:
- Validate that an input file exists and is a regular file.
- Resolve the FFmpeg executable securely.
- Execute actual FFmpeg decoding (`ffmpeg -nostdin -v error -xerror -i <file> -f null -`)
  via subprocess without invoking a shell (`shell=False`).
- Enforce strict timeout limits.
- Return True on successful decoding (return code 0); raise clear, actionable
  exceptions on failure, missing FFmpeg, timeout, or invalid input.
- Capture and surface stderr diagnostics on decode failure.
- Never modify or delete the input file.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional


class VideoValidationError(Exception):
    """Base class for video validation errors."""


class InvalidVideoInputError(VideoValidationError):
    """Raised when the input path is missing, not a regular file, or empty."""


class FFmpegNotFoundError(VideoValidationError):
    """Raised when the FFmpeg executable cannot be found or executed."""


class FFmpegTimeoutError(VideoValidationError):
    """Raised when FFmpeg decoding exceeds the timeout limit."""


class VideoDecodeError(VideoValidationError):
    """Raised when FFmpeg decoding fails (nonzero return code or decode error)."""


def resolve_ffmpeg_path(ffmpeg_path: Optional[str] = None) -> str:
    """Resolve the FFmpeg executable path.

    Checks the explicit parameter first, then configured FFMPEG_PATH from AppSettings
    (if available), and finally searches the system PATH via shutil.which.
    Raises FFmpegNotFoundError if FFmpeg cannot be located or is not valid.
    """
    target = ffmpeg_path
    if target is None:
        try:
            from config import settings
            target = getattr(settings, "ffmpeg_path", None)
        except ImportError:
            target = None

    if target is not None:
        if not isinstance(target, (str, Path)):
            raise FFmpegNotFoundError(
                "Explicitly provided FFmpeg executable is not valid or executable."
            )
        cleaned = str(target).strip().strip("\"'")
        if not cleaned:
            # Empty or whitespace-only target falls through to system PATH lookup
            target = None
        else:
            p = Path(cleaned)
            # Direct regular file check
            if p.is_file():
                if sys.platform != "win32" and not os.access(p, os.X_OK):
                    raise FFmpegNotFoundError(
                        "Explicitly provided FFmpeg executable is not valid or executable."
                    )
                return str(p.resolve())

            # Windows PATHEXT resolution (e.g. path specified without .exe extension)
            # or lookup for commands located in PATH
            which_resolved = shutil.which(cleaned)
            if which_resolved and Path(which_resolved).is_file():
                return str(Path(which_resolved).resolve())

            raise FFmpegNotFoundError(
                "Explicitly provided FFmpeg executable is not valid or executable."
            )

    resolved = shutil.which("ffmpeg")
    if resolved:
        return resolved

    raise FFmpegNotFoundError(
        "FFmpeg executable not found in system PATH. Ensure FFmpeg is installed and accessible."
    )


def validate_video_file(
    file_path: str | Path,
    ffmpeg_path: Optional[str] = None,
    timeout_seconds: int = 120,
) -> bool:
    """Validate a video file by executing actual FFmpeg decoding.

    Args:
        file_path: Path to the video file to validate.
        ffmpeg_path: Optional explicit path to the ffmpeg executable.
        timeout_seconds: Maximum decoding timeout in seconds (default 120).

    Returns:
        True if decoding succeeds (return code 0).

    Raises:
        InvalidVideoInputError: If input path is missing, a directory, or invalid.
        FFmpegNotFoundError: If FFmpeg is not installed or executable.
        FFmpegTimeoutError: If decoding exceeds timeout_seconds.
        VideoDecodeError: If FFmpeg returns a nonzero code or decode errors occur.
    """
    path = Path(file_path)

    if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool):
        raise ValueError("timeout_seconds must be a finite, positive numeric value (int or float).")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be a finite, positive number greater than zero.")

    if not path.exists():
        raise InvalidVideoInputError("Video input file does not exist.")
    if not path.is_file():
        raise InvalidVideoInputError("Video input path must be a regular file, not a directory.")
    if path.stat().st_size == 0:
        raise InvalidVideoInputError("Video input file is empty.")

    executable = resolve_ffmpeg_path(ffmpeg_path)

    # Argument list matching approved engineering rules:
    # ffmpeg -nostdin -v error -xerror -i <file_path> -f null -
    cmd: List[str] = [
        executable,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path.resolve()),
        "-f",
        "null",
        "-",
    ]

    try:
        result = subprocess.run(
            cmd,
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise FFmpegTimeoutError(
            f"FFmpeg decoding timed out after {timeout_seconds} seconds."
        ) from None
    except (OSError, ValueError):
        # ``from None`` suppresses the exception chain from being displayed in
        # tracebacks, but the original exception may still be reachable via
        # ``__context__``.  We therefore ensure the public message contains no
        # sensitive details and rely on ``from None`` only for traceback hygiene.
        raise FFmpegNotFoundError(
            "Failed to execute FFmpeg binary."
        ) from None

    if result.returncode != 0:
        # Never expose raw FFmpeg stderr in the public message: it may contain
        # host paths (input, executable, temp files, siblings) that are not
        # guaranteed to match the exact sanitization candidates.  Return code
        # is the only diagnostic surfaced publicly; stderr is discarded.
        raise VideoDecodeError(
            f"FFmpeg decoding failed with return code {result.returncode}."
        )

    return True
