"""Local-disk asset storage foundation for Milestone 05C.

Responsibilities in this task:
- Build safe, project/asset-type/asset-id isolated relative paths.
- Validate image bytes using Pillow (real content, not just extension/MIME).
- Write bytes via temporary files and atomic, no-overwrite moves.
- Resolve stored relative paths only inside the configured storage root.
- Delete files conservatively by verified relative path.

No upload/serving endpoints are implemented here. This module is deliberately
independent of FastAPI, SQLAlchemy, and the database so it can be tested in
isolation.
"""

from __future__ import annotations

import io
import os
import tempfile
import uuid
import warnings
from pathlib import Path
from typing import Tuple, Optional

from PIL import Image, UnidentifiedImageError

from config import settings

# Asset types accepted by the storage layer. Keep this small and explicit.
ASSET_CHARACTER = "character"
ASSET_ENVIRONMENT = "environment"
ASSET_KEYFRAME = "keyframe"
ASSET_VIDEO = "video"
ASSET_TYPES = frozenset(
    {ASSET_CHARACTER, ASSET_ENVIRONMENT, ASSET_KEYFRAME, ASSET_VIDEO}
)

# Map actual detected format -> canonical extension and MIME type.
# Image formats detected by Pillow; video formats detected by signature checks.
_FORMAT_TO_EXT = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}
_EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

# Extensions accepted from clients; .jpeg is normalized to .jpg internally.
_ACCEPTED_UPLOAD_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})

# Video extensions supported in Milestone 05F-4B. .mov is intentionally excluded
# because its ftyp signature cannot be reliably distinguished from MP4.
_ACCEPTED_VIDEO_EXTENSIONS = frozenset({".mp4", ".webm"})

# Video container magic-byte signatures.
_MP4_FTYP_BRANDS = frozenset(
    {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"mmp4"}
)
_WEBM_EBML_HEADER = b"\x1a\x45\xdf\xa3"
# EBML DocType element ID (0x4282). WebM files use DocType "webm";
# Matroska files use DocType "matroska". Both share the EBML header,
# so the DocType is required to distinguish WebM from Matroska.
_WEBM_DOCTYPE_ID = b"\x42\x82"
_WEBM_DOCTYPE_VALUE = b"webm"

# Maximum decoded pixels allowed for a single image. Guards against
# decompression bombs while staying well below Pillow's default warning
# threshold for legitimate reference images.
_MAX_IMAGE_PIXELS = 40_000_000  # e.g. 8000x5000


class StorageError(Exception):
    """Base class for safe, user-facing storage failures."""


class InvalidAssetPathError(StorageError):
    """Raised when a path is unsafe or escapes the storage root."""


class InvalidImageError(StorageError):
    """Raised when bytes are not a supported image or exceed limits."""


class FileAlreadyExistsError(StorageError):
    """Raised when a destination reference file already exists."""


class InvalidVideoError(StorageError):
    """Raised when bytes are not a supported video or exceed limits."""


def _validate_positive_int(value: int, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise InvalidAssetPathError(f"{name} must be a positive integer")


def build_relative_path(
    project_id: int,
    asset_type: str,
    asset_id: int,
    version: int,
    extension: str,
    suffix: Optional[str] = None,
) -> str:
    """Return a POSIX-style relative path for one reference image version.

    Layout: ``project_{id}/{type}s/{type}_{id}/v{version}_{suffix}{ext}``.

    When ``suffix`` is None, a random UUID suffix is generated to prevent
    overwrites and guessing (used by image uploads). When a deterministic
    ``suffix`` (e.g. a generation job ID) is supplied, the path is stable
    across retries, enabling crash-safe idempotent recovery after
    ``save_file()`` but before database finalization.
    """
    _validate_positive_int(project_id, "project_id")
    _validate_positive_int(asset_id, "asset_id")
    _validate_positive_int(version, "version")
    if asset_type not in ASSET_TYPES:
        raise InvalidAssetPathError(f"Unsupported asset_type: {asset_type!r}")
    ext = extension.lower()
    if ext == ".jpeg":
        ext = ".jpg"  # canonicalize; .jpeg and .jpg are the same format
    if ext not in _EXT_TO_MIME:
        raise InvalidImageError(f"Unsupported extension: {extension!r}")
    if suffix is None:
        suffix = uuid.uuid4().hex[:12]
    return (
        f"project_{project_id}/{asset_type}s/{asset_type}_{asset_id}/"
        f"v{version}_{suffix}{ext}"
    )


def resolve_relative_path(relative_path: str) -> Path:
    """Resolve a stored relative path and enforce root containment."""
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise InvalidAssetPathError("file_path is required")
    if "\x00" in relative_path:
        raise InvalidAssetPathError("file_path contains a NUL byte")
    if "\\" in relative_path:
        raise InvalidAssetPathError("file_path must use forward slashes")
    if os.path.isabs(relative_path) or relative_path.startswith("/"):
        raise InvalidAssetPathError("file_path must be relative")

    parts = relative_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InvalidAssetPathError("file_path contains unsafe path segments")

    root = settings.asset_storage_root.resolve()
    resolved = (root / Path(*parts)).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise InvalidAssetPathError("file_path escapes asset storage root") from exc
    return resolved


def validate_image_bytes(data: bytes) -> Tuple[str, str]:
    """Verify ``data`` is a supported image; return ``(extension, mime_type)``.

    Uses Pillow ``verify`` plus a full ``load`` to reject truncated/malformed
    images. Enforces ``settings.max_upload_bytes`` server-side.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise InvalidImageError("Uploaded file is empty")
    if len(data) > settings.max_upload_bytes:
        raise InvalidImageError("Uploaded file exceeds the maximum allowed size")

    try:
        with warnings.catch_warnings():
            # Turn Pillow's decompression-bomb warning into an error so we can
            # convert it into InvalidImageError rather than logging/500ing.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                detected_format = image.format
                if detected_format not in _FORMAT_TO_EXT:
                    raise InvalidImageError(f"Unsupported image format: {detected_format!r}")
                width, height = image.size
                if width * height > _MAX_IMAGE_PIXELS:
                    raise InvalidImageError("Image dimensions exceed the safe pixel limit")
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
    except InvalidImageError:
        raise
    except Image.DecompressionBombError as exc:
        raise InvalidImageError("Image exceeds the safe pixel limit") from exc
    except Image.DecompressionBombWarning as exc:
        raise InvalidImageError("Image exceeds the safe pixel limit") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InvalidImageError("Uploaded file is not a valid image") from exc

    ext = _FORMAT_TO_EXT[detected_format]
    return ext, _EXT_TO_MIME[ext]

def save_image(data: bytes, relative_path: str) -> str:
    """Atomically write validated ``data`` to ``relative_path`` without overwrite.

    Returns the stored relative path. A temporary file is created in the same
    directory, then hard-linked with ``os.link`` — which is atomic and fails
    if the destination exists — and the temp is removed. There is intentionally
    no ``os.rename`` fallback: rename can silently overwrite on POSIX and has a
    check-then-act race on Windows. If hard links are unsupported, we fail
    closed with a clear error rather than risk overwriting an existing file.
    """
    ext, _ = validate_image_bytes(data)
    expected_ext = Path(relative_path).suffix.lower()
    if expected_ext == ".jpeg":
        expected_ext = ".jpg"
    if expected_ext != ext:
        raise InvalidImageError(
            f"File extension {expected_ext!r} does not match detected image type {ext!r}"
        )

    destination = resolve_relative_path(relative_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileAlreadyExistsError(f"Reference file already exists: {relative_path}")

    fd, temp_name = tempfile.mkstemp(
        prefix=".tmp_", suffix=ext, dir=str(destination.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp_name, destination)
        except FileExistsError:
            raise
        except (AttributeError, NotImplementedError):
            # os.link itself is unavailable on this platform.
            raise StorageError(
                "Atomic no-overwrite writes are not supported on this filesystem"
            )
        except OSError as exc:
            # Hard links unsupported (e.g. some network/FAT filesystems) or
            # another I/O error. Fail closed rather than risk overwrite.
            raise StorageError(
                f"Could not atomically store reference file: {exc}"
            ) from exc
    except FileExistsError as exc:
        raise FileAlreadyExistsError(
            f"Reference file already exists: {relative_path}"
        ) from exc
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return relative_path


def validate_video_bytes(data: bytes) -> Tuple[str, str]:
    """Verify ``data`` is a supported MP4 or WebM video; return ``(extension, mime_type)``.

    Performs container signature (magic-byte) checks only. This confirms the
    container header is syntactically plausible; it does NOT guarantee the video
    is fully decodable or playable.

    Enforces ``settings.max_video_upload_bytes`` server-side.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise InvalidVideoError("Uploaded file is empty")
    if len(data) > settings.max_video_upload_bytes:
        raise InvalidVideoError("Uploaded file exceeds the maximum allowed size")

    # Detect MP4 via ftyp box. Box layout: size(0-3), type(4-7)='ftyp',
    # major brand(8-11). Check both that the box type is 'ftyp' and that the
    # major brand at offset 8-11 is a recognized MP4 brand.
    is_mp4 = False
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in _MP4_FTYP_BRANDS:
            is_mp4 = True

    # Detect WebM via EBML header plus DocType check. Both WebM and Matroska
    # share the EBML magic bytes; the DocType element distinguishes them.
    is_webm = False
    if len(data) >= 4 and data[:4] == _WEBM_EBML_HEADER:
        # Search for the DocType element (ID 0x4282) within the EBML header.
        # EBML elements use variable-length integer (VInt) encoding for ID
        # and size. We perform a simple substring search for the DocType ID
        # followed by its ASCII value "webm".
        doctype_pos = data.find(_WEBM_DOCTYPE_ID)
        if doctype_pos != -1:
            after_id = doctype_pos + len(_WEBM_DOCTYPE_ID)
            if after_id < len(data):
                # Read the VInt size byte (low 7 bits give the length for
                # small values; high bit indicates continuation).
                size_byte = data[after_id]
                value_start = after_id + 1
                value_end = value_start + len(_WEBM_DOCTYPE_VALUE)
                if value_end <= len(data) and data[value_start:value_end] == _WEBM_DOCTYPE_VALUE:
                    is_webm = True

    if is_mp4:
        ext, mime = ".mp4", "video/mp4"
    elif is_webm:
        ext, mime = ".webm", "video/webm"
    else:
        raise InvalidVideoError("Uploaded file is not a valid MP4 or WebM video")

    return ext, mime


def save_file(data: bytes, relative_path: str) -> str:
    """Atomically write validated ``data`` to ``relative_path`` without overwrite.

    Unlike ``save_image``, this does not run image validation. The caller is
    responsible for validating content (e.g. ``validate_video_bytes``) before
    calling this function. Returns the stored relative path.

    Uses the same atomic no-overwrite hard-link pattern as ``save_image``:
    temp file in the same directory, then hard-link — atomic and fails if the
    destination exists.
    """
    destination = resolve_relative_path(relative_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileAlreadyExistsError(f"Reference file already exists: {relative_path}")

    ext = Path(relative_path).suffix.lower()
    fd, temp_name = tempfile.mkstemp(
        prefix=".tmp_", suffix=ext, dir=str(destination.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temp_name, destination)
        except FileExistsError:
            raise
        except (AttributeError, NotImplementedError):
            raise StorageError(
                "Atomic no-overwrite writes are not supported on this filesystem"
            )
        except OSError as exc:
            raise StorageError(
                f"Could not atomically store reference file: {exc}"
            ) from exc
    except FileExistsError as exc:
        raise FileAlreadyExistsError(
            f"Reference file already exists: {relative_path}"
        ) from exc
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return relative_path


def media_type_for_path(relative_path: str) -> str:
    """Return the MIME type for a stored relative path's extension.

    The extension must already be one of the accepted image extensions; this
    helper only maps it to a media type and never touches the filesystem.
    Raises ``InvalidAssetPathError`` for unsupported extensions.
    """
    ext = Path(relative_path).suffix.lower()
    if ext == ".jpeg":
        ext = ".jpg"
    mime = _EXT_TO_MIME.get(ext)
    if mime is None:
        raise InvalidAssetPathError(f"Unsupported image extension: {ext!r}")
    return mime


def delete_file(relative_path: str) -> bool:
    """Delete a file by verified relative path. Returns True if it existed."""
    path = resolve_relative_path(relative_path)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
