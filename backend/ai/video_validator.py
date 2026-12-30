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

import os
import math
import shutil
import subprocess
from pathlib import Path
from typing import Optional, List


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

    Checks the explicit parameter first, then searches the system PATH via shutil.which.
    Raises FFmpegNotFoundError if FFmpeg cannot be located.
    """
    if ffmpeg_path:
        path = Path(ffmpeg_path)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path.resolve())
        raise FFmpegNotFoundError(f"Explicitly provided FFmpeg executable is not valid or executable: {ffmpeg_path}")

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
        raise InvalidVideoInputError(f"Video input file does not exist: {path}")
    if not path.is_file():
        raise InvalidVideoInputError(f"Video input path must be a regular file, not a directory: {path}")
    if path.stat().st_size == 0:
        raise InvalidVideoInputError(f"Video input file is empty: {path}")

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
    except subprocess.TimeoutExpired as exc:
        raise FFmpegTimeoutError(
            f"FFmpeg decoding timed out after {timeout_seconds} seconds for video: {path}"
        ) from exc
    except (OSError, ValueError) as exc:
        raise FFmpegNotFoundError(
            f"Failed to execute FFmpeg binary at '{executable}': {exc}"
        ) from exc

    if result.returncode != 0:
        stderr_output = result.stderr.decode("utf-8", errors="replace").strip()
        raise VideoDecodeError(
            f"FFmpeg decoding failed with return code {result.returncode} for video '{path}'. "
            f"Stderr diagnostics: {stderr_output or '<none>'}"
        )

    return True
