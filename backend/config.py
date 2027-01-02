"""Application-level configuration sourced from environment variables.

Loads the root .env file for local development when python-dotenv is
available. No secrets are ever hardcoded or exposed in logs/errors.

This module holds non-AI settings (asset storage, upload limits). AI provider
settings live in ``backend/ai/config.py``.
"""

from __future__ import annotations

import os
from pathlib import Path

try:  # pragma: no cover - optional dependency for local development
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv not installed
    load_dotenv = None  # type: ignore[assignment]

# Load root .env for local development if available (silently if missing).
# config.py lives at <root>/backend/config.py, so go up two levels to reach
# the project root where .env lives.
if load_dotenv is not None:
    _ROOT_ENV = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
    )
    load_dotenv(_ROOT_ENV, override=False)

_BACKEND_DIR = Path(__file__).resolve().parent


class AppSettings:
    """Application configuration from environment variables.

    Attributes:
        asset_storage_root: Absolute path to the root directory that stores
            uploaded/generated reference image files. File paths stored in the
            database are relative to this root. Defaults to ``backend/uploads``.
        max_upload_bytes: Maximum accepted upload size in bytes (10 MB).
        allowed_image_extensions: Whitelist of file extensions for image uploads.
        allowed_image_mime_types: Whitelist of declared MIME types for uploads.
    """

    def __init__(self) -> None:
        # ASSET_STORAGE_ROOT may be absolute or relative; relative paths are
        # resolved against the backend directory so the default is portable.
        raw_root = os.getenv("ASSET_STORAGE_ROOT", "").strip()
        if raw_root:
            root = Path(raw_root)
            if not root.is_absolute():
                root = _BACKEND_DIR / root
            self.asset_storage_root: Path = root.resolve()
        else:
            self.asset_storage_root = (_BACKEND_DIR / "uploads").resolve()

        try:
            self.max_upload_bytes: int = int(
                os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))
            )
        except ValueError as exc:
            raise ValueError(
                f"MAX_UPLOAD_BYTES must be an integer, got {os.getenv('MAX_UPLOAD_BYTES')!r}"
            ) from exc
        if self.max_upload_bytes <= 0:
            raise ValueError(
                f"MAX_UPLOAD_BYTES must be a positive integer, got {self.max_upload_bytes}"
            )

        # Lowercase, dot-prefixed extensions including the leading dot.
        self.allowed_image_extensions: frozenset = frozenset({".png", ".jpg", ".jpeg", ".webp"})

        self.allowed_image_mime_types: frozenset = frozenset(
            {"image/png", "image/jpeg", "image/webp"}
        )

        # Separate, configurable upload limit for videos. Defaults to the same
        # value as ``max_upload_bytes`` so image behavior is unchanged unless an
        # operator explicitly sets ``MAX_VIDEO_UPLOAD_BYTES`` to a different
        # (typically larger) value for video uploads.
        try:
            self.max_video_upload_bytes: int = int(
                os.getenv("MAX_VIDEO_UPLOAD_BYTES", str(self.max_upload_bytes))
            )
        except ValueError as exc:
            raise ValueError(
                f"MAX_VIDEO_UPLOAD_BYTES must be an integer, got {os.getenv('MAX_VIDEO_UPLOAD_BYTES')!r}"
            ) from exc
        if self.max_video_upload_bytes <= 0:
            raise ValueError(
                f"MAX_VIDEO_UPLOAD_BYTES must be a positive integer, got {self.max_video_upload_bytes}"
            )

        # Optional explicit path to the FFmpeg executable. If unset or empty,
        # defaults to None which falls back to system PATH resolution.
        raw_ffmpeg_path = os.getenv("FFMPEG_PATH", "").strip().strip("\"'")
        self.ffmpeg_path: Optional[str] = raw_ffmpeg_path if raw_ffmpeg_path else None

    def __repr__(self) -> str:  # pragma: no cover - debug only
        return (
            f"AppSettings(asset_storage_root={str(self.asset_storage_root)!r}, "
            f"max_upload_bytes={self.max_upload_bytes!r})"
        )


# Module-level singleton, mirroring how ai.config exposes settings.
settings = AppSettings()
