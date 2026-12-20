"""Storage audit and orphan-file management for Milestone 05C Task 5.

Responsibilities:
- Walk the configured asset storage root and classify files as *managed*
  (matching the exact ``build_relative_path`` filename convention) or
  *unknown*.
- Detect orphan files: managed files with no corresponding
  CharacterReference/EnvironmentReference database row.
- Detect missing files: database references whose physical file is absent.
- Dry-run cleanup preview (the default) and explicit, revalidated cleanup.

Safety model:
- Never automatic: only runs when the API/service function is invoked.
- Never recursive: only regular files directly under the managed layout are
  considered; directories are never descended for deletion.
- Symlink-safe: every component of the original stored path is checked with
  no-follow operations, and unlink is performed with a directory file
  descriptor + ``os.unlink(name, dir_fd=...)`` on POSIX. Windows has no
  atomic no-follow unlink primitive, so cleanup fails closed there.
- Revalidation: immediately before each unlink, the database is re-queried
  independently in BOTH reference tables for the exact relative path. A new
  reference created after the audit snapshot is never deleted.
- Incomplete audits (any traversal error, stat failure, or directory
  classification failure) always abort actual destructive cleanup.
- Every orphan must carry a valid audit-time ``(st_dev, st_ino)`` identity and
  internal file fingerprint; missing or malformed values fail closed and never
  authorize deletion.
- Grace period: files younger than ``grace_seconds`` are excluded from
  cleanup candidates to avoid racing in-flight uploads.
- No absolute paths in API responses: only validated relative paths and
  generic error codes.

TRUST BOUNDARY:
- POSIX path safety assumes the configured storage root and every ancestor
  directory are trusted and cannot be written, renamed, or replaced by an
  untrusted process. On POSIX, cleanup pins directory descriptors from the
  configured root and rejects unexpected directory identity changes; this
  is not a substitute for filesystem-level access control.
- A validating open plus a later unlink is not a kernel-atomic transaction.
  Retaining the audited ``(st_dev, st_ino)`` plus an internal metadata
  fingerprint closes the common replacement race, but a malicious process with
  write access to managed directories remains outside the supported deployment
  boundary. Metadata can also be legitimately changed by a trusted writer;
  such changes are rejected rather than silently re-authenticated.
"""

from __future__ import annotations

import errno
import math
import os
import re
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Set, Tuple, Union

from sqlalchemy.orm import Session

import storage

# Managed filename pattern produced by storage.build_relative_path:
#   v{version}_{uuid4().hex[:12]}{ext}
# uuid4().hex[:12] is exactly 12 lowercase hex characters; canonical
# extensions are .png/.jpg/.webp (.jpeg is normalized to .jpg).
_MANAGED_FILENAME_RE = re.compile(
    r"^v[1-9][0-9]*_[0-9a-f]{12}\.(png|jpg|webp)$"
)

# Directory layout: project_{id}/{type}s/{type}_{id}/filename
_PROJECT_DIR_RE = re.compile(r"^project_[1-9][0-9]*$")
_ASSET_DIR_RE = re.compile(r"^(characters|environments)$")

# Default grace period for cleanup candidates (seconds). Uploads that just
# wrote a file but have not yet committed their DB row are protected.
DEFAULT_GRACE_SECONDS = 3600.0


def validate_grace_seconds(grace_seconds: float) -> float:
    """Return a finite grace period greater than zero, or raise ``ValueError``.

    This validation is shared by the service functions and API boundary so a
    zero/negative/non-finite value cannot disable the in-flight upload grace
    period through either endpoint.
    """
    try:
        value = float(grace_seconds)
    except (TypeError, ValueError):
        raise ValueError("grace_seconds must be a finite number greater than zero")
    if not math.isfinite(value) or value <= 0:
        raise ValueError("grace_seconds must be a finite number greater than zero")
    return value


# Generic, non-sensitive error codes exposed through the API.
_ERROR_STORAGE_ROOT = "storage_root_unavailable"
_ERROR_DATABASE = "database_reference_query_failed"
_ERROR_DB_REVALIDATION = "database_revalidation_failed"
_ERROR_UNSAFE_PATH = "unsafe_path"
_ERROR_SYMLINK = "symlink_not_allowed"
_ERROR_NOT_REGULAR_FILE = "not_regular_file"
_ERROR_OUTSIDE_ROOT = "outside_storage_root"
_ERROR_STAT = "stat_failed"
_ERROR_TRAVERSAL = "traversal_failed"
_ERROR_DELETE = "delete_failed"
_ERROR_UNSUPPORTED_PLATFORM = "unsafe_delete_platform"
_ERROR_DIRECTORY_CLASSIFICATION = "directory_classification_failed"
_ERROR_DIRECTORY_IDENTITY = "directory_identity_mismatch"
_ERROR_FILE_IDENTITY = "file_identity_mismatch"
_ERROR_MISSING_FILE_IDENTITY = "missing_file_identity"
_ERROR_INVALID_FILE_IDENTITY = "invalid_file_identity"
_ERROR_MISSING_FILE_FINGERPRINT = "missing_file_identity"
_ERROR_INVALID_FILE_FINGERPRINT = "invalid_file_identity"
_ERROR_INCOMPLETE_AUDIT = "incomplete_audit_cleanup_aborted"


# Internal file fingerprint: ctime_ns, mtime_ns, size. It is never serialized
# in API responses; clients receive only the generic identity codes above.
FileFingerprint = Tuple[int, int, int]
IdentityLike = Union[Tuple[int, ...], List[int]]
FingerprintLike = Optional[Sequence[int]]


@dataclass
class AuditFinding:
    """A single audit observation. ``path`` is always storage-relative.

    ``file_identity`` and ``file_fingerprint`` are internal-only and are never
    included in API responses.
    """

    kind: str  # "orphan" | "missing" | "unknown" | "skipped"
    path: str  # relative path, or "" for non-file findings
    reason: str = ""
    file_identity: Optional[Tuple[int, int]] = None
    file_fingerprint: FingerprintLike = None


@dataclass
class AuditResult:
    """Aggregated audit outcome; safe to serialize (relative paths only)."""

    orphans: List[AuditFinding] = field(default_factory=list)
    missing: List[AuditFinding] = field(default_factory=list)
    skipped: List[AuditFinding] = field(default_factory=list)
    failed: List[AuditFinding] = field(default_factory=list)
    unknown_files: int = 0
    skipped_symlinks: int = 0
    scanned_files: int = 0
    referenced_paths: int = 0
    errors: List[str] = field(default_factory=list)


@dataclass
class CleanupResult:
    """Outcome of an explicit cleanup pass.

    ``would_delete`` is populated only for dry runs; ``deleted`` is populated
    only after a successful unlink.
    """

    deleted: List[str] = field(default_factory=list)
    would_delete: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    skipped: List[AuditFinding] = field(default_factory=list)
    failed: List[AuditFinding] = field(default_factory=list)
    dry_run: bool = True
    incomplete_audit: bool = False
    cleanup_aborted: bool = False


def _safe_path(path: str) -> str:
    """Return a storage-relative path only if it passes strict validation.

    Unsafe DB values are replaced with a placeholder before serialization so
    absolute paths, Windows paths, and traversal segments can never appear in
    an API response.
    """
    if not isinstance(path, str):
        return "<unsafe-db-path>"
    if not _is_managed_relative_path(path):
        return "<unsafe-db-path>"
    return path


def _is_managed_relative_path(relative_path: str) -> bool:
    """Return True only for paths matching the exact managed file layout."""
    parts = relative_path.split("/")
    if len(parts) != 4:
        return False
    if not _PROJECT_DIR_RE.match(parts[0]) or not _ASSET_DIR_RE.match(parts[1]):
        return False
    if parts[1] == "characters":
        if not re.match(r"^character_[1-9][0-9]*$", parts[2]):
            return False
    else:  # environments
        if not re.match(r"^environment_[1-9][0-9]*$", parts[2]):
            return False
    return bool(_MANAGED_FILENAME_RE.match(parts[3]))



def _referenced_paths(db: Session) -> Set[str]:
    """Return every file_path referenced by either reference table."""
    from models import CharacterReference, EnvironmentReference

    paths: Set[str] = set()
    paths.update(
        row[0]
        for row in db.query(CharacterReference.file_path).all()
        if row[0]
    )
    paths.update(
        row[0]
        for row in db.query(EnvironmentReference.file_path).all()
        if row[0]
    )
    return paths


def _iter_storage_files(
    root: Path,
) -> Iterator[
    Tuple[
        str,
        Path,
        Optional[float],
        Optional[Tuple[int, int]],
        Optional[FileFingerprint],
        Optional[str],
    ]
]:
    """Yield file metadata captured from the same no-follow stat.

    The tuple is
    ``(relative_path, Path, mtime, file_identity, file_fingerprint, error_code)``.
    Directory symlinks are never traversed. Stat and traversal errors are
    reported as per-file error codes instead of being converted to mtime=0.
    """
    walk_errors: List[bool] = []

    def on_walk_error(exc: OSError) -> None:
        # Record only that an error occurred; never expose exception text.
        walk_errors.append(True)

    for dirpath, dirnames, filenames in os.walk(
        root, followlinks=False, onerror=on_walk_error
    ):
        safe_dirnames = []
        for name in dirnames:
            candidate = Path(dirpath) / name
            try:
                if candidate.is_symlink():
                    continue
                safe_dirnames.append(name)
            except OSError:
                # Do not prune an unknown directory and pretend the scan was
                # complete. The generic code becomes an audit error below.
                walk_errors.append(True)
        dirnames[:] = safe_dirnames

        for name in filenames:
            full = Path(dirpath) / name
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            try:
                stats = os.stat(full, follow_symlinks=False)
                yield (
                    rel,
                    full,
                    stats.st_mtime,
                    _identity(stats),
                    _fingerprint(stats),
                    None,
                )
            except OSError:
                yield rel, full, None, None, None, _ERROR_STAT

    if walk_errors:
        yield "", root, None, None, None, _ERROR_DIRECTORY_CLASSIFICATION


def audit_storage(db: Session, grace_seconds: float = DEFAULT_GRACE_SECONDS) -> AuditResult:
    """Scan storage and DB; classify orphans, missing files, unknown files.

    Read-only. Never deletes anything. A managed file with no DB reference is
    an orphan candidate only when older than ``grace_seconds``.
    """
    grace_seconds = validate_grace_seconds(grace_seconds)
    result = AuditResult()
    root = storage.settings.asset_storage_root.resolve()
    if not root.is_dir():
        result.errors.append(_ERROR_STORAGE_ROOT)
        return result

    try:
        referenced = _referenced_paths(db)
    except Exception:
        result.errors.append(_ERROR_DATABASE)
        return result
    result.referenced_paths = len(referenced)

    now = time.time()
    disk_paths: Set[str] = set()

    for (
        rel,
        full,
        mtime,
        file_identity,
        file_fingerprint,
        error_code,
    ) in _iter_storage_files(root):
        if error_code is not None:
            if error_code in (_ERROR_TRAVERSAL, _ERROR_DIRECTORY_CLASSIFICATION):
                result.errors.append(error_code)
            else:
                result.failed.append(AuditFinding("failed", rel, error_code))
            continue

        result.scanned_files += 1
        disk_paths.add(rel)

        try:
            if full.is_symlink():
                result.skipped_symlinks += 1
                result.skipped.append(
                    AuditFinding("skipped", rel, _ERROR_SYMLINK)
                )
                continue
        except OSError:
            result.failed.append(AuditFinding("failed", rel, _ERROR_STAT))
            continue
        if not _is_managed_relative_path(rel):
            result.unknown_files += 1
            continue
        if rel in referenced:
            continue
        age = now - mtime
        if age < grace_seconds:
            result.orphans.append(
                AuditFinding(
                    "skipped",
                    rel,
                    "within grace period",
                    file_identity,
                    file_fingerprint,
                )
            )
        else:
            result.orphans.append(
                AuditFinding(
                    "orphan",
                    rel,
                    "no database reference",
                    file_identity,
                    file_fingerprint,
                )
            )

    for rel in sorted(referenced):
        if rel not in disk_paths:
            result.missing.append(AuditFinding("missing", _safe_path(rel), "missing_file"))

    return result


def _path_is_referenced(db: Session, relative_path: str) -> bool:
    """Re-query BOTH reference tables independently for an exact path match.

    Both queries are always executed. A failure in either table is propagated
    and treated as an incomplete destructive pass, even if the other table
    already produced a match.
    """
    from models import CharacterReference, EnvironmentReference

    character_match = (
        db.query(CharacterReference.id)
        .filter(CharacterReference.file_path == relative_path)
        .first()
        is not None
    )
    environment_match = (
        db.query(EnvironmentReference.id)
        .filter(EnvironmentReference.file_path == relative_path)
        .first()
        is not None
    )
    return character_match or environment_match


@dataclass(frozen=True)
class ValidatedFile:
    """A relative path pinned to the audited directory and file identity."""

    parent_path: Path
    name: str
    parent_identity: Tuple[int, int]
    file_identity: Tuple[int, int]
    file_fingerprint: FileFingerprint


def _identity(info: os.stat_result) -> Tuple[int, int]:
    """Return the ``(device, inode)`` pair used for identity binding."""
    return (int(info.st_dev), int(info.st_ino))


def _fingerprint(info: os.stat_result) -> FileFingerprint:
    """Return the internal metadata fingerprint from the supplied stat."""
    return (
        int(info.st_ctime_ns),
        int(info.st_mtime_ns),
        int(info.st_size),
    )


def _validate_audited_identity(
    audited_identity: Optional[Tuple[int, int]],
) -> Optional[str]:
    """Return a generic error code unless the value is a valid identity pair."""
    if audited_identity is None:
        return _ERROR_MISSING_FILE_IDENTITY

    if (
        isinstance(audited_identity, (str, bytes, bool))
        or not isinstance(audited_identity, (tuple, list))
        or len(audited_identity) != 2
    ):
        return _ERROR_INVALID_FILE_IDENTITY

    first, second = audited_identity
    for value in (first, second):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return _ERROR_INVALID_FILE_IDENTITY
    return None


def _validate_audited_fingerprint(
    audited_fingerprint: FingerprintLike,
) -> Optional[str]:
    """Return a generic error code unless the fingerprint has strict shape."""
    if audited_fingerprint is None:
        return _ERROR_MISSING_FILE_FINGERPRINT

    if isinstance(audited_fingerprint, (str, bytes, bool)) or not isinstance(
        audited_fingerprint, Sequence
    ):
        return _ERROR_INVALID_FILE_FINGERPRINT
    if len(audited_fingerprint) != 3:
        return _ERROR_INVALID_FILE_FINGERPRINT
    for value in audited_fingerprint:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return _ERROR_INVALID_FILE_FINGERPRINT
    return None


def _validate_no_follow_path(
    root: Path,
    relative_path: str,
    audited_identity: Optional[Tuple[int, int]],
    audited_fingerprint: FingerprintLike = None,
) -> Tuple[Optional[ValidatedFile], Optional[str]]:
    """Validate a relative path without following symlinks and pin identity.

    POSIX traversal opens each ancestor from the configured root with
    ``O_NOFOLLOW`` and verifies that the path still resolves to the opened
    directory. A valid ``audited_identity`` and ``audited_fingerprint`` are
    mandatory; the final no-follow stat must still match both values captured
    during the original audit. Windows lacks the required descriptor-relative
    primitives, so destructive validation fails closed there.
    """
    identity_error = _validate_audited_identity(audited_identity)
    if identity_error is not None:
        return None, identity_error
    fingerprint_error = _validate_audited_fingerprint(audited_fingerprint)
    if fingerprint_error is not None:
        return None, fingerprint_error

    try:
        storage.resolve_relative_path(relative_path)
    except storage.InvalidAssetPathError:
        return None, _ERROR_UNSAFE_PATH
    except (OSError, ValueError):
        return None, _ERROR_UNSAFE_PATH

    if os.name != "posix" or not hasattr(os, "open") or not hasattr(os, "O_NOFOLLOW"):
        return None, _ERROR_UNSUPPORTED_PLATFORM

    parts = relative_path.split("/")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    try:
        dir_fd = os.open(root, flags)
    except OSError:
        return None, _ERROR_OUTSIDE_ROOT

    current_fd = dir_fd
    parent_identity: Tuple[int, int] = (0, 0)
    parent_path = root
    try:
        root_info = os.fstat(current_fd)
        if not stat.S_ISDIR(root_info.st_mode):
            return None, _ERROR_OUTSIDE_ROOT
        parent_identity = _identity(root_info)

        for part in parts[:-1]:
            try:
                next_fd = os.open(part, flags, dir_fd=current_fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.EMLINK):
                    return None, _ERROR_SYMLINK
                return None, _ERROR_OUTSIDE_ROOT
            os.close(current_fd)
            current_fd = next_fd
            info = os.fstat(current_fd)
            if not stat.S_ISDIR(info.st_mode):
                return None, _ERROR_NOT_REGULAR_FILE
            parent_identity = _identity(info)
            parent_path = parent_path / part

            # Reject a parent directory replaced after it was opened.
            try:
                current_info = os.stat(parent_path, follow_symlinks=False)
            except OSError:
                return None, _ERROR_DIRECTORY_IDENTITY
            if stat.S_ISLNK(current_info.st_mode):
                return None, _ERROR_SYMLINK
            if (
                not stat.S_ISDIR(current_info.st_mode)
                or _identity(current_info) != parent_identity
            ):
                return None, _ERROR_DIRECTORY_IDENTITY

        try:
            final_info = os.stat(
                parts[-1], dir_fd=current_fd, follow_symlinks=False
            )
        except FileNotFoundError:
            return None, _ERROR_NOT_REGULAR_FILE
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.EMLINK):
                return None, _ERROR_SYMLINK
            return None, _ERROR_STAT
    finally:
        os.close(current_fd)

    if stat.S_ISLNK(final_info.st_mode):
        return None, _ERROR_SYMLINK
    if not stat.S_ISREG(final_info.st_mode):
        return None, _ERROR_NOT_REGULAR_FILE

    current_identity = _identity(final_info)
    current_fingerprint = _fingerprint(final_info)
    if (
        current_identity != tuple(audited_identity)
        or current_fingerprint != tuple(audited_fingerprint)
    ):
        return None, _ERROR_FILE_IDENTITY

    return (
        ValidatedFile(
            parent_path=parent_path,
            name=parts[-1],
            parent_identity=parent_identity,
            file_identity=current_identity,
            file_fingerprint=current_fingerprint,
        ),
        None,
    )


def _delete_no_follow(validated: ValidatedFile) -> Optional[str]:
    """Delete only the file whose directory and inode were validated.

    On POSIX, the configured root hierarchy is reopened with ``O_NOFOLLOW``,
    each ancestor identity is checked, and the final directory entry is
    compared with the audited ``(st_dev, st_ino)`` and internal fingerprint
    before unlink. Windows has no atomic no-follow unlink primitive, so
    destructive cleanup fails closed.

    Returns ``None`` on success, ``"already_gone"`` if the name disappeared,
    or a generic error code.
    """
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "unlink"):
        return _ERROR_UNSUPPORTED_PLATFORM

    root = storage.settings.asset_storage_root.resolve()
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
    try:
        current_fd = os.open(root, flags)
    except OSError:
        return _ERROR_OUTSIDE_ROOT

    try:
        root_info = os.fstat(current_fd)
        if not stat.S_ISDIR(root_info.st_mode) or _identity(root_info) != _identity_from_path(root):
            return _ERROR_DIRECTORY_IDENTITY

        relative_parts = validated.parent_path.relative_to(root).parts
        for part in relative_parts:
            try:
                next_fd = os.open(part, flags, dir_fd=current_fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.EMLINK):
                    return _ERROR_SYMLINK
                return _ERROR_DIRECTORY_IDENTITY
            os.close(current_fd)
            current_fd = next_fd
            info = os.fstat(current_fd)
            if not stat.S_ISDIR(info.st_mode):
                return _ERROR_DIRECTORY_IDENTITY

        if _identity(os.fstat(current_fd)) != validated.parent_identity:
            return _ERROR_DIRECTORY_IDENTITY

        try:
            info = os.stat(validated.name, dir_fd=current_fd, follow_symlinks=False)
        except FileNotFoundError:
            return "already_gone"
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.EMLINK):
                return _ERROR_SYMLINK
            return _ERROR_STAT
        if stat.S_ISLNK(info.st_mode):
            return _ERROR_SYMLINK
        if not stat.S_ISREG(info.st_mode):
            return _ERROR_NOT_REGULAR_FILE
        if (
            _identity(info) != validated.file_identity
            or _fingerprint(info) != validated.file_fingerprint
        ):
            return _ERROR_FILE_IDENTITY

        try:
            os.unlink(validated.name, dir_fd=current_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return _ERROR_SYMLINK
            if exc.errno == errno.ENOENT:
                return "already_gone"
            return _ERROR_DELETE
        return None
    finally:
        os.close(current_fd)


def _identity_from_path(path: Path) -> Tuple[int, int]:
    """Return a path's identity using a no-follow stat, or a sentinel."""
    try:
        return _identity(os.stat(path, follow_symlinks=False))
    except OSError:
        return (-1, -1)


def cleanup_orphans(
    db: Session,
    *,
    dry_run: bool = True,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
) -> CleanupResult:
    """Delete orphan files. Dry-run by default; explicit only when asked.

    For every orphan candidate, immediately before unlinking we:
      1. Re-validate the ORIGINAL stored path with no-follow operations.
      2. Re-query the DB for the exact relative path in both tables.
      3. Delete via a pinned directory descriptor on supported platforms.
    Any verification failure skips that file. A DB query exception aborts the
    whole pass (already-deleted files stay deleted; the rest are preserved).
    """
    result = CleanupResult(dry_run=dry_run)
    audit = audit_storage(db, grace_seconds=grace_seconds)
    for finding in audit.skipped:
        result.skipped.append(finding)
    for finding in audit.failed:
        result.failed.append(finding)

    if audit.errors or audit.failed:
        # Any incomplete scan invalidates destructive cleanup. Dry runs still
        # report the candidate list, with explicit abort/flag information.
        result.incomplete_audit = True
        result.cleanup_aborted = True
        result.errors.extend(audit.errors)
        result.errors.append(_ERROR_INCOMPLETE_AUDIT)
        for finding in audit.orphans:
            if finding.kind == "orphan":
                if dry_run:
                    result.would_delete.append(finding.path)
                else:
                    result.failed.append(
                        AuditFinding("failed", finding.path, _ERROR_INCOMPLETE_AUDIT)
                    )
                    result.skipped.append(
                        AuditFinding("skipped", finding.path, "cleanup_aborted")
                    )
        return result

    root = storage.settings.asset_storage_root.resolve()
    orphan_candidates = [f for f in audit.orphans if f.kind == "orphan"]

    for candidate_index, finding in enumerate(orphan_candidates):
        rel = finding.path

        # 0. Never authorize deletion from a finding without a valid audit-time
        # identity. This is an explicit defense-in-depth guard even though
        # _validate_no_follow_path() performs the same check.
        identity_error = _validate_audited_identity(finding.file_identity)
        if identity_error is not None:
            result.failed.append(AuditFinding("failed", rel, identity_error))
            result.skipped.append(AuditFinding("skipped", rel, identity_error))
            continue

        fingerprint_error = _validate_audited_fingerprint(
            finding.file_fingerprint
        )
        if fingerprint_error is not None:
            result.failed.append(
                AuditFinding("failed", rel, fingerprint_error)
            )
            result.skipped.append(
                AuditFinding("skipped", rel, fingerprint_error)
            )
            continue

        # 1. No-follow filesystem revalidation on the ORIGINAL path, including
        # comparison with the identity and fingerprint captured when this file
        # was audited.
        final_path, error_code = _validate_no_follow_path(
            root, rel, finding.file_identity, finding.file_fingerprint
        )
        if error_code is not None:
            result.failed.append(AuditFinding("failed", rel, error_code))
            result.skipped.append(AuditFinding("skipped", rel, error_code))
            continue

        # 2. Fresh DB revalidation - abort entirely if the query fails.
        try:
            if _path_is_referenced(db, rel):
                result.skipped.append(AuditFinding("skipped", rel, "now_referenced"))
                continue
        except Exception:
            result.failed.append(
                AuditFinding("failed", rel, _ERROR_DB_REVALIDATION)
            )
            result.cleanup_aborted = True
            # Stop destructive work; preserve everything not yet processed.
            for remaining in orphan_candidates[candidate_index + 1:]:
                result.skipped.append(
                    AuditFinding("skipped", remaining.path, "cleanup_aborted")
                )
            return result

        if dry_run:
            result.would_delete.append(rel)
            continue

        # 3. Explicit delete through the validated, no-follow operation.
        delete_result = _delete_no_follow(final_path)
        if delete_result is None:
            result.deleted.append(rel)
        elif delete_result == "already_gone":
            result.skipped.append(AuditFinding("skipped", rel, "already_gone"))
        else:
            result.failed.append(AuditFinding("failed", rel, delete_result))

    return result
