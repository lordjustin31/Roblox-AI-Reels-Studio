"""Tests for 05C Task 5 — storage audit & orphan cleanup.

Covers audit_storage() and cleanup_orphans() plus the two API endpoints.
Uses in-memory SQLite and temporary storage directories only.
"""

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool
from PIL import Image

import database
from database import Base, SessionLocal
import main
import storage
import storage_audit
import config
import models

passed = []
failed = []


def check(name, condition, detail=""):
    if condition:
        passed.append(name)
        print(f"  PASS: {name}")
    else:
        failed.append((name, detail))
        print(f"  FAIL: {name}  {detail}")


def make_engine():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=eng)
    return eng


def make_client(eng, storage_root):
    def override_get_db():
        db = SessionLocal(bind=eng)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = override_get_db
    config.settings.asset_storage_root = Path(storage_root).resolve()
    return TestClient(main.app)


def clear_override():
    main.app.dependency_overrides.pop(database.get_db, None)


def new_project(client, title="Proj"):
    resp = client.post("/api/projects", json={"title": title})
    return resp.json()["id"]


def new_character(client, pid, name="Char"):
    resp = client.post("/api/characters", json={"project_id": pid, "name": name})
    return resp.json()["id"]


def new_environment(client, pid, name="Env"):
    resp = client.post("/api/environments", json={"project_id": pid, "name": name})
    return resp.json()["id"]


def make_png_bytes(color=(255, 0, 0), size=(8, 8)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def upload_ref(client, kind, parent_id):
    """kind: 'character' or 'environment'. Returns (ref_id, file_path)."""
    url = f"/api/{kind}s/{parent_id}/references/upload"
    files = {"file": ("ref.png", make_png_bytes(), "image/png")}
    resp = client.post(url, files=files)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["id"], data["file_path"]


def create_symlink(target, link_path):
    """Create a symlink or raise unittest.SkipTest with a clear reason."""
    try:
        link_path.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        raise unittest.SkipTest(
            f"symlink creation unavailable on this platform/account: {exc}"
        ) from exc


def write_orphan_file(root, rel_path, age_seconds=3700):
    """Create a managed-looking file with an old mtime (past grace period)."""
    full = Path(root) / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(b"fake image bytes")
    old = time.time() - age_seconds
    os.utime(full, (old, old))
    return full



def test_audit_detects_orphan_and_missing():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            ref_id, ref_path = upload_ref(client, "character", cid)
            orphan_rel = (
                f"project_{pid}/characters/character_{cid}/"
                "v9_aaaaaaaaaaaa.png"
            )
            write_orphan_file(root, orphan_rel)
            db = SessionLocal(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=77,
                file_path=f"project_{pid}/characters/character_{cid}/v77_bbbbbbbbbbbb.png",
                is_primary=False))
            db.commit(); db.close()

            resp = client.get("/api/storage/audit")
            check("audit endpoint 200", resp.status_code == 200, resp.text)
            data = resp.json()
            orphans = {o["path"] for o in data["orphans"]}
            check("orphan detected", orphan_rel in orphans, str(orphans))
            check("healthy upload not orphan", ref_path not in orphans)
            missing = {m["path"] for m in data["missing"]}
            check("missing file detected",
                  f"project_{pid}/characters/character_{cid}/v77_bbbbbbbbbbbb.png" in missing,
                  str(missing))
            check("no absolute paths leaked",
                  all("\\" not in o["path"] and not o["path"].startswith("/")
                      for o in data["orphans"] + data["missing"]))
        finally:
            clear_override()


def test_audit_grace_period_skips_recent():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v3_cccccccccccc.png")
            full = root / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(b"new")
            resp = client.get("/api/storage/audit")
            data = resp.json()
            check("recent file not orphan",
                  rel not in {o["path"] for o in data["orphans"]})
            check("recent file reported as skipped",
                  any(s["path"] == rel for s in data["skipped"]))
        finally:
            clear_override()


def test_audit_ignores_unknown_files():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            (root / "random.txt").write_text("hi")
            sub = root / "project_1/characters/character_1"
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "notes.txt").write_text("x")
            resp = client.get("/api/storage/audit")
            data = resp.json()
            check("unknown files counted", data["unknown_files"] >= 2,
                  str(data["unknown_files"]))
            check("unknown files never orphans",
                  all("notes.txt" not in o["path"] and "random.txt" not in o["path"]
                      for o in data["orphans"]))
        finally:
            clear_override()


def test_dry_run_cleanup_default_deletes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            orphan_rel = (f"project_{pid}/characters/character_{cid}/"
                          "v8_dddddddddddd.png")
            orphan_full = write_orphan_file(root, orphan_rel)

            # Default POST = dry run.
            resp = client.post("/api/storage/cleanup-orphans")
            check("cleanup 200", resp.status_code == 200, resp.text)
            data = resp.json()
            check("dry_run true by default", data["dry_run"] is True)
            if _posix_delete_test():
                check("orphan listed as would_delete candidate",
                      orphan_rel in data["would_delete"])
            else:
                check("unsafe platform candidate not offered for deletion",
                      orphan_rel not in data["would_delete"])
            check("dry run does not report deletions", data["deleted"] == [])
            check("file still exists after dry run", orphan_full.exists())

            # Explicit dry_run=true also safe.
            resp = client.post("/api/storage/cleanup-orphans?dry_run=true")
            check("explicit dry run", resp.json()["dry_run"] is True)
            check("file still exists", orphan_full.exists())
        finally:
            clear_override()


def test_explicit_cleanup_deletes_orphan_only():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            # Healthy referenced file + orphan.
            ref_id, ref_path = upload_ref(client, "character", cid)
            ref_full = root / ref_path
            orphan_rel = (f"project_{pid}/characters/character_{cid}/"
                          "v8_eeeeeeeeeeee.png")
            orphan_full = write_orphan_file(root, orphan_rel)
            unknown = root / "keepme.txt"
            unknown.write_text("do not delete")

            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            data = resp.json()
            check("cleanup executed", data["dry_run"] is False)
            if os.name == "posix":
                check("orphan deleted", orphan_rel in data["deleted"])
                check("orphan file gone", not orphan_full.exists())
            else:
                check("unsafe delete platform recorded",
                      any(f["reason"] == "unsafe_delete_platform"
                          for f in data["failed"] + data["skipped"]))
                check("orphan preserved on unsupported platform",
                      orphan_full.exists())
            check("referenced file kept", ref_full.exists())
            check("unknown file kept", unknown.exists())
        finally:
            clear_override()


def test_cleanup_never_deletes_referenced_or_unknown():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            eid = new_environment(client, pid)
            ref_id, ref_path = upload_ref(client, "environment", eid)
            ref_full = root / ref_path
            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            check("referenced env file kept", ref_full.exists())
            check("referenced not in deleted",
                  ref_path not in resp.json()["deleted"])
        finally:
            clear_override()



def test_cleanup_revalidates_db_before_deletion():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            orphan_rel = (f"project_{pid}/characters/character_{cid}/"
                          "v7_222222222222.png")
            orphan_full = write_orphan_file(root, orphan_rel)

            # Between audit and deletion, someone creates a reference.
            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            data = resp.json()
            if os.name == "posix":
                check("orphan deleted initially", orphan_rel in data["deleted"])
                check("file gone", not orphan_full.exists())
            else:
                check("delete failed closed on unsupported platform",
                      any(f["reason"] == "unsafe_delete_platform"
                          for f in data["failed"] + data["skipped"]))
                check("file preserved on unsupported platform",
                      orphan_full.exists())

            # Now recreate the same path and add a DB reference.
            orphan_full.write_bytes(b"new")
            db = SessionLocal(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=7,
                file_path=orphan_rel, is_primary=False))
            db.commit(); db.close()

            # Second cleanup: the path now has a DB reference, so audit treats
            # it as healthy — it must not appear in deleted or orphans.
            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            data = resp.json()
            check("referenced path never deleted",
                  orphan_rel not in data["deleted"])
            check("file kept", orphan_full.exists())
        finally:
            clear_override()


def test_cleanup_skips_symlinks():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            orphan_rel = (f"project_{pid}/characters/character_{cid}/"
                          "v6_111111111111.png")
            orphan_dir = (root / orphan_rel).parent
            orphan_dir.mkdir(parents=True, exist_ok=True)
            # Symlink pointing outside root.
            outside = root / "outside.txt"
            outside.write_text("outside")
            orphan_full = orphan_dir / (orphan_rel.split("/")[-1])
            create_symlink(outside, orphan_full)  # SkipTest if unsupported

            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            data = resp.json()
            check("symlink not deleted",
                  orphan_full.is_symlink() or orphan_full.exists())
            check("outside target preserved", outside.exists())
            symlink_findings = [
                f for f in data["skipped"] + data["failed"]
                if f["path"] == orphan_rel and f["reason"] == "symlink_not_allowed"
            ]
            check("symlink count preserved",
                  len(symlink_findings) == 1, str(symlink_findings))
            check("symlink safe skip recorded",
                  any(f["path"] == orphan_rel and f["reason"] == "symlink_not_allowed"
                      for f in data["skipped"] + data["failed"]))
        finally:
            clear_override()


def test_cleanup_skips_unsafe_path_in_db():
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            # Inject a DB row with an unsafe path (absolute).
            db = SessionLocal(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=5,
                file_path="/etc/passwd", is_primary=False))
            db.commit(); db.close()

            resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            data = resp.json()
            # Should not crash; unsafe path is simply not found on disk.
            check("no 500 on unsafe path", resp.status_code == 200)
        finally:
            clear_override()



def test_revalidation_aborts_on_db_error():
    """If the per-file DB re-check raises, cleanup must stop, not continue."""
    if os.name != "posix":
        raise unittest.SkipTest(
            "revalidation hook is reached only where deletion validation is supported"
        )
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            r1 = (f"project_{pid}/characters/character_{cid}/v1_aaaaaaaaaaaa.png")
            r2 = (f"project_{pid}/characters/character_{cid}/v2_bbbbbbbbbbbb.png")
            write_orphan_file(root, r1)
            write_orphan_file(root, r2)

            db = SessionLocal(bind=eng)
            real = storage_audit._path_is_referenced
            calls = {"n": 0}

            def boom(db_, path):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("db exploded")
                return real(db_, path)

            original_validate = storage_audit._validate_no_follow_path
            storage_audit._validate_no_follow_path = (
                lambda root, rel, audited_identity=None, audited_fingerprint=None: (
                    storage_audit.ValidatedFile(
                        parent_path=(root / rel).parent,
                        name=(root / rel).name,
                        parent_identity=(0, 0),
                        file_identity=audited_identity,
                        file_fingerprint=audited_fingerprint,
                    ),
                    None,
                )
            )
            storage_audit._path_is_referenced = boom
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                storage_audit._validate_no_follow_path = original_validate
                storage_audit._path_is_referenced = real
            db.close()

            # The first candidate processed fails; every other candidate must
            # be skipped with the abort code, regardless of os.walk ordering.
            failed_paths = [f.path for f in result.failed]
            check("db error recorded",
                  failed_paths and all(
                      f.reason == "database_revalidation_failed"
                      for f in result.failed
                  ), str(failed_paths))
            candidate_paths = {r1, r2}
            check("exactly one candidate failed",
                  len(failed_paths) == 1 and failed_paths[0] in candidate_paths,
                  str(failed_paths))
            failed_path = failed_paths[0] if len(failed_paths) == 1 else None
            aborted_paths = [
                s.path for s in result.skipped if "aborted" in s.reason
            ]
            expected_aborted = candidate_paths - {failed_path}
            check("remaining candidates aborted exactly once",
                  sorted(aborted_paths) == sorted(expected_aborted),
                  f"expected={sorted(expected_aborted)} got={sorted(aborted_paths)}")
            check("all candidates preserved",
                  all((root / rel).exists() for rel in candidate_paths))
        finally:
            clear_override()


def test_unit_revalidation_skips_newly_referenced():
    """Directly exercise cleanup_orphans with a path that becomes referenced."""
    if os.name != "posix":
        raise unittest.SkipTest(
            "revalidation hook is reached only where deletion validation is supported"
        )
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/v5_cccccccccccc.png")
            full = write_orphan_file(root, rel)

            db = SessionLocal(bind=eng)
            original_revalidation = storage_audit._path_is_referenced
            original_validate = storage_audit._validate_no_follow_path
            storage_audit._validate_no_follow_path = (
                lambda root, rel, audited_identity=None, audited_fingerprint=None: (
                    storage_audit.ValidatedFile(
                        parent_path=(root / rel).parent,
                        name=(root / rel).name,
                        parent_identity=(0, 0),
                        file_identity=audited_identity,
                        file_fingerprint=audited_fingerprint,
                    ),
                    None,
                )
            )
            # Pretend the file is referenced at revalidation time.
            storage_audit._path_is_referenced = lambda d, p: True
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                storage_audit._validate_no_follow_path = original_validate
                storage_audit._path_is_referenced = original_revalidation
            db.close()
            check("newly-referenced skipped",
                  any(s.path == rel and "referenced" in s.reason for s in result.skipped))
            check("file preserved", full.exists())
        finally:
            clear_override()




def test_managed_filename_exact_match():
    """Matcher must agree with storage.build_relative_path canonical output."""
    generated = storage.build_relative_path(1, "character", 2, 3, ".jpeg")
    check("canonical .jpeg generated as .jpg", generated.endswith(".jpg"))
    check("canonical generated path matches",
          storage_audit._is_managed_relative_path(generated))
    check("explicit .jpeg rejected",
          not storage_audit._is_managed_relative_path(generated[:-4] + ".jpeg"))
    check("uppercase hex rejected",
          not storage_audit._is_managed_relative_path(
              "project_1/characters/character_1/v1_AAAAAAAAAAAA.png"))
    check("short hex rejected",
          not storage_audit._is_managed_relative_path(
              "project_1/characters/character_1/v1_aaaaaaaaaaa.png"))
    check("long hex rejected",
          not storage_audit._is_managed_relative_path(
              "project_1/characters/character_1/v1_aaaaaaaaaaaaa.png"))


def test_default_grace_period_and_override():
    """Default is 3600 seconds; explicit overrides still work."""
    check("default grace is 3600",
          storage_audit.DEFAULT_GRACE_SECONDS == 3600.0)
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v4_999999999999.png")
            full = write_orphan_file(root, rel, age_seconds=1800)

            default_data = client.get("/api/storage/audit").json()
            check("default grace protects 30-minute file",
                  rel not in {o["path"] for o in default_data["orphans"]})
            check("default grace reports skipped",
                  any(s["path"] == rel for s in default_data["skipped"]))

            override_data = client.get(
                "/api/storage/audit?grace_seconds=60"
            ).json()
            check("explicit grace override applies",
                  rel in {o["path"] for o in override_data["orphans"]})
            check("override file still present", full.exists())
        finally:
            clear_override()


def test_unsafe_db_paths_are_sanitized():
    """Absolute / Windows paths in DB rows must not leak in audit responses."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            db = SessionLocal(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=1,
                file_path="/etc/passwd", is_primary=False))
            db.add(models.CharacterReference(
                character_id=cid, version=2,
                file_path="C:\\Windows\\System32\\config\\SAM", is_primary=False))
            db.commit(); db.close()

            resp = client.get("/api/storage/audit")
            body = resp.text
            check("audit endpoint 200", resp.status_code == 200, body)
            check("no POSIX absolute path leaked", "/etc/passwd" not in body)
            check("no Windows absolute path leaked", "C:\\" not in body)
            check("unsafe paths use placeholder",
                  all(m["path"] == "<unsafe-db-path>"
                      for m in resp.json()["missing"]))
        finally:
            clear_override()


def test_exception_messages_are_sanitized():
    """Raw exception strings containing absolute paths must not be exposed."""
    secret = "C:\\Users\\secret\\database.sqlite"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        try:
            real = storage_audit._referenced_paths
            storage_audit._referenced_paths = lambda db_: (_ for _ in ()).throw(
                RuntimeError(secret))
            try:
                resp = client.get("/api/storage/audit")
            finally:
                storage_audit._referenced_paths = real
            body = resp.text
            check("sanitized audit endpoint 200", resp.status_code == 200, body)
            check("no absolute path in exception leak", secret not in body)
            check("generic DB error code returned",
                  "database_reference_query_failed" in body)
        finally:
            clear_override()


def test_symlinked_parent_directory_rejected():
    """A symlinked parent directory must never be traversed for deletion."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            with tempfile.TemporaryDirectory() as outside_tmp:
                outside = Path(outside_tmp)
                target_file = outside / "v1_aaaaaaaaaaaa.png"
                target_file.write_bytes(b"do not delete")

                link = root / "project_1"
                create_symlink(outside, link)

                resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
                check("cleanup endpoint 200", resp.status_code == 200, resp.text)
                check("symlinked parent target preserved", target_file.exists())
        finally:
            clear_override()


def test_symlink_swap_race_is_fail_closed():
    """A final-component symlink swap must not delete the target file."""
    if os.name != "posix":
        raise unittest.SkipTest(
            "final-path symlink swap race test requires POSIX no-follow unlink"
        )
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v2_aaaaaaaaaaaa.png")
            orphan_full = write_orphan_file(root, rel)
            target = root / "protected_target.png"
            target.write_bytes(b"referenced target")

            original = storage_audit._delete_no_follow

            def swap_then_delete(path):
                orphan_full.unlink()
                orphan_full.symlink_to(target)
                return original(path)

            storage_audit._delete_no_follow = swap_then_delete
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit._delete_no_follow = original

            check("swap race did not delete target", target.exists())
            check("swap race reported failure",
                  any(f.reason == "symlink_not_allowed" for f in result.failed))
        finally:
            clear_override()


def test_stat_and_traversal_errors_recorded():
    """Stat and os.walk errors are recorded as generic codes, not mtime=0."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
            full = write_orphan_file(root, rel)
            real_stat = storage_audit.os.stat

            def fail_once(path, *args, **kwargs):
                if (Path(str(path)).name == full.name
                        and str(path).replace("\\", "/").endswith(rel)
                        and kwargs.get("follow_symlinks") is False):
                    raise OSError("C:\\secret\\stat failure")
                return real_stat(path, *args, **kwargs)

            storage_audit.os.stat = fail_once
            try:
                resp = client.get("/api/storage/audit")
            finally:
                storage_audit.os.stat = real_stat

            check("stat error endpoint 200", resp.status_code == 200, resp.text)
            body = resp.text
            check("stat error has no path leak", "C:\\secret" not in body)
            check("stat error recorded", "stat_failed" in body)
            check("stat error in failed list",
                  any(f["reason"] == "stat_failed"
                      for f in resp.json()["failed"]))
            check("file not classified as orphan",
                  all(o["path"] != rel for o in resp.json()["orphans"]))

            real_walk = storage_audit.os.walk

            def walking(*a, **k):
                for item in real_walk(*a, **k):
                    yield item
                k["onerror"](OSError("C:\\secret\\walk failure"))

            storage_audit.os.walk = walking
            try:
                resp = client.get("/api/storage/audit")
            finally:
                storage_audit.os.walk = real_walk
            check("traversal error recorded", "directory_classification_failed" in resp.text)
            check("walk error has no path leak", "C:\\secret" not in resp.text)
        finally:
            clear_override()


def test_traversal_error_aborts_cleanup():
    """Incomplete audit results must never be used for destructive cleanup."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            rel = "project_1/characters/character_1/v3_aaaaaaaaaaaa.png"
            orphan_full = write_orphan_file(root, rel)
            real_walk = storage_audit.os.walk

            def walking(*a, **k):
                for item in real_walk(*a, **k):
                    yield item
                k["onerror"](OSError("C:\\secret\\walk failure"))

            storage_audit.os.walk = walking
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit.os.walk = real_walk

            check("cleanup aborted on traversal error", result.deleted == [])
            check("orphan preserved on traversal error", orphan_full.exists())
            check("traversal error in cleanup result",
                  "directory_classification_failed" in result.errors)
        finally:
            clear_override()


def test_stat_failure_aborts_actual_cleanup():
    """Any per-file stat failure makes the audit incomplete and blocks deletion."""
    if os.name != "posix":
        raise unittest.SkipTest(
            "actual deletion test requires POSIX no-follow unlink"
        )
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            bad_rel = (f"project_{pid}/characters/character_{cid}/"
                       "v1_aaaaaaaaaaaa.png")
            good_rel = (f"project_{pid}/characters/character_{cid}/"
                        "v2_bbbbbbbbbbbb.png")
            bad_full = write_orphan_file(root, bad_rel)
            good_full = write_orphan_file(root, good_rel)

            real_stat = storage_audit.os.stat

            def fail_bad(path, *args, **kwargs):
                if (Path(str(path)).name == bad_full.name
                        and str(path).replace("\\", "/").endswith(bad_rel)
                        and kwargs.get("follow_symlinks") is False):
                    raise OSError("C:\\secret\\stat failure")
                return real_stat(path, *args, **kwargs)

            storage_audit.os.stat = fail_bad
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit.os.stat = real_stat

            check("incomplete audit blocks all deletions", result.deleted == [])
            check("incomplete audit flagged", result.incomplete_audit is True)
            check("cleanup abort reported",
                  result.cleanup_aborted is True
                  and "incomplete_audit_cleanup_aborted" in result.errors)
            check("valid orphan preserved", good_full.exists())
            check("valid orphan reported skipped",
                  any(s.path == good_rel and s.reason == "cleanup_aborted"
                      for s in result.skipped))
            check("valid orphan failure preserved",
                  any(f.path == good_rel
                      and f.reason == "incomplete_audit_cleanup_aborted"
                      for f in result.failed))
            check("stat failure preserved",
                  any(f.reason == "stat_failed" for f in result.failed))
        finally:
            clear_override()


def test_dry_run_reports_candidates_when_audit_incomplete():
    """Dry runs may show candidates but must clearly say cleanup would abort."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            good_rel = (f"project_{pid}/characters/character_{cid}/"
                        "v3_cccccccccccc.png")
            bad_rel = (f"project_{pid}/characters/character_{cid}/"
                       "v4_dddddddddddd.png")
            good_full = write_orphan_file(root, good_rel)
            bad_full = write_orphan_file(root, bad_rel)
            real_stat = storage_audit.os.stat

            def fail_bad(path, *args, **kwargs):
                if (Path(str(path)).name == bad_full.name
                        and kwargs.get("follow_symlinks") is False):
                    raise OSError("stat failure")
                return real_stat(path, *args, **kwargs)

            storage_audit.os.stat = fail_bad
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=True)
                db.close()
            finally:
                storage_audit.os.stat = real_stat

            check("dry run keeps candidate list", good_rel in result.would_delete)
            check("dry run marks incomplete audit", result.incomplete_audit is True)
            check("dry run marks cleanup aborted", result.cleanup_aborted is True)
            check("dry run preserves failures",
                  any(f.path == bad_rel for f in result.failed))
            check("dry run deletes nothing", good_full.exists() and bad_full.exists())
        finally:
            clear_override()


def test_directory_classification_error_aborts_cleanup():
    """Unexpected directory classification errors must not be silently skipped."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
            orphan_full = write_orphan_file(root, rel)
            real_walk = storage_audit.os.walk

            def walking(*args, **kwargs):
                for dirpath, dirnames, filenames in real_walk(*args, **kwargs):
                    if Path(dirpath).name == "characters":
                        dirnames[:] = ["character_1"]
                    yield dirpath, dirnames, filenames
                kwargs["onerror"](OSError("C:\\secret\\directory failure"))

            storage_audit.os.walk = walking
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit.os.walk = real_walk

            check("directory classification code recorded",
                  any(code in result.errors for code in (
                      "directory_classification_failed",
                      "traversal_failed",
                  )))
            check("directory classification abort flagged",
                  result.incomplete_audit and result.cleanup_aborted)
            check("directory classification preserves file", orphan_full.exists())
            check("directory classification no deletions", result.deleted == [])
        finally:
            clear_override()


def test_missing_and_invalid_audit_identity_fail_closed():
    """Validation and cleanup must never authorize a file without identity."""
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            db = SessionLocal(bind=eng)

            validated, error = storage_audit._validate_no_follow_path(
                root.resolve(), rel, None, _fingerprint_for(root, rel)
            )
            check("missing identity rejected", validated is None
                  and error == "missing_file_identity", str(error))

            malformed = ["1,2", 1, (1,), (1, 2, 3), (-1, 2), (1, -2),
                         (1.0, 2), (1, "2"), (True, 2)]
            for identity in malformed:
                validated, error = storage_audit._validate_no_follow_path(
                    root.resolve(), rel, identity, _fingerprint_for(root, rel)
                )
                check(f"malformed identity rejected: {identity!r}",
                      validated is None and error == "invalid_file_identity",
                      str(error))

            real_audit = storage_audit.audit_storage

            def audit_without_identity(db_, grace_seconds):
                result = real_audit(db_, grace_seconds=grace_seconds)
                for finding in result.orphans:
                    if finding.kind == "orphan":
                        finding.file_identity = None
                return result

            real_delete = storage_audit._delete_no_follow
            delete_calls = []

            def track_delete(validated_file):
                delete_calls.append(validated_file)
                return real_delete(validated_file)

            storage_audit.audit_storage = audit_without_identity
            storage_audit._delete_no_follow = track_delete
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                storage_audit.audit_storage = real_audit
                storage_audit._delete_no_follow = real_delete

            check("missing identity never reaches delete", delete_calls == [],
                  str(delete_calls))
            check("missing identity reported generically",
                  any(f.reason == "missing_file_identity" for f in result.failed))
            check("missing identity has no deletions", result.deleted == [])
            check("missing identity preserves file", full.exists())
            db.close()
        finally:
            clear_override()


def test_endpoint_invalid_grace_preserves_orphan():
    """Invalid grace values must return 422 without invoking cleanup service."""
    invalid_values = ["0", "-1", "nan", "NaN", "inf", "-Infinity"]
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
            orphan_full = write_orphan_file(root, rel)
            real_cleanup = storage_audit.cleanup_orphans
            calls = []

            def tracked_cleanup(*args, **kwargs):
                calls.append((args, kwargs))
                return real_cleanup(*args, **kwargs)

            storage_audit.cleanup_orphans = tracked_cleanup
            try:
                for value in invalid_values:
                    resp = client.post(
                        "/api/storage/cleanup-orphans",
                        params={"dry_run": "false", "grace_seconds": value},
                    )
                    check(f"cleanup rejects invalid grace {value}",
                          resp.status_code == 422,
                          f"{resp.status_code}: {resp.text}")
                    check(f"orphan preserved after grace {value}",
                          orphan_full.exists())
            finally:
                storage_audit.cleanup_orphans = real_cleanup

            check("cleanup service not invoked for invalid grace", calls == [],
                  str(calls))
        finally:
            clear_override()


def test_endpoint_incomplete_audit_response():
    """Incomplete audit flags must be exposed and destructive cleanup aborted."""
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            orphan_full = write_orphan_file(root, rel)
            real_walk = storage_audit.os.walk

            def walking(*args, **kwargs):
                for item in real_walk(*args, **kwargs):
                    yield item
                kwargs["onerror"](OSError("walk failure with secret detail"))

            storage_audit.os.walk = walking
            try:
                dry_resp = client.post("/api/storage/cleanup-orphans?dry_run=true")
                destructive_resp = client.post(
                    "/api/storage/cleanup-orphans?dry_run=false"
                )
            finally:
                storage_audit.os.walk = real_walk

            dry_data = dry_resp.json()
            check("incomplete dry-run endpoint 200", dry_resp.status_code == 200,
                  dry_resp.text)
            check("incomplete audit flag in dry run",
                  dry_data["incomplete_audit"] is True)
            check("cleanup aborted flag in dry run",
                  dry_data["cleanup_aborted"] is True)
            check("dry run candidate remains relative",
                  rel in dry_data["would_delete"], str(dry_data["would_delete"]))

            destructive_data = destructive_resp.json()
            check("incomplete destructive endpoint 200",
                  destructive_resp.status_code == 200, destructive_resp.text)
            check("incomplete audit flag in destructive mode",
                  destructive_data["incomplete_audit"] is True)
            check("cleanup aborted flag in destructive mode",
                  destructive_data["cleanup_aborted"] is True)
            check("no deletions reported for incomplete audit",
                  destructive_data["deleted"] == [])
            check("orphan preserved by incomplete audit", orphan_full.exists())
            check("cleanup-aborted generic reason only",
                  all(f["reason"] in ("incomplete_audit_cleanup_aborted",
                                      "cleanup_aborted")
                      for f in destructive_data["failed"] + destructive_data["skipped"]))
            check("walk failure detail not exposed",
                  "secret detail" not in destructive_resp.text)
        finally:
            clear_override()


def test_endpoint_cleanup_response_is_sanitized():
    """Cleanup responses must expose relative paths and generic codes only."""
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    fake_absolute = "D:\\internal\\secret\\orphan.png"
    fake_error = "RuntimeError: st_dev=99 st_ino=123 file_identity=(99, 123)"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            orphan_full = write_orphan_file(root, rel)
            original_finding = storage_audit.AuditFinding

            def poisoned_finding(
                kind, path, reason="", file_identity=None,
                file_fingerprint=None,
            ):
                if kind == "orphan":
                    return original_finding(
                        kind, fake_absolute, fake_error, (99, 123),
                        (1, 2, 3),
                    )
                return original_finding(
                    kind, path, reason, file_identity, file_fingerprint
                )

            storage_audit.AuditFinding = poisoned_finding
            try:
                resp = client.post("/api/storage/cleanup-orphans?dry_run=false")
            finally:
                storage_audit.AuditFinding = original_finding

            body = resp.text
            check("sanitized cleanup endpoint 200", resp.status_code == 200, body)
            check("response contains no fake absolute path",
                  fake_absolute not in body and "D:\\internal" not in body, body)
            check("response contains no raw exception text",
                  "RuntimeError" not in body and fake_error not in body, body)
            check("response omits st_dev", "st_dev" not in body, body)
            check("response omits st_ino", "st_ino" not in body, body)
            check("response omits file_identity", "file_identity" not in body, body)
            check("response omits fingerprint value", "(1, 2, 3)" not in body, body)

            data = resp.json()
            reported_paths = (
                data["deleted"] + data["would_delete"]
                + [item["path"] for item in data["failed"] + data["skipped"]]
            )
            check("only approved relative paths returned",
                  reported_paths == [] or all(
                      path == "<unsafe-db-path>"
                      or storage_audit._is_managed_relative_path(path)
                      for path in reported_paths
                  ), str(reported_paths))
            check("only generic reason codes returned",
                  all(item["reason"] in {
                      "missing_file_identity", "invalid_file_identity",
                      "unsafe_path", "symlink_not_allowed", "not_regular_file",
                      "outside_storage_root", "stat_failed", "delete_failed",
                      "unsafe_delete_platform", "file_identity_mismatch",
                      "directory_identity_mismatch", "database_revalidation_failed",
                      "incomplete_audit_cleanup_aborted", "cleanup_aborted",
                      "already_gone", "now_referenced",
                  } for item in data["failed"] + data["skipped"]),
                  str(data["failed"] + data["skipped"]))
            check("sanitized cleanup preserves orphan", orphan_full.exists())
        finally:
            clear_override()


def test_invalid_grace_values_rejected_by_both_endpoints():
    """Zero, negative, NaN and infinities must return HTTP 422 on both endpoints."""
    invalid_values = ["0", "-1", "nan", "NaN", "inf", "-Infinity"]
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        try:
            for value in invalid_values:
                audit_resp = client.get(
                    "/api/storage/audit", params={"grace_seconds": value}
                )
                cleanup_resp = client.post(
                    "/api/storage/cleanup-orphans",
                    params={"grace_seconds": value},
                )
                check(f"audit rejects {value}", audit_resp.status_code == 422,
                      f"{audit_resp.status_code}: {audit_resp.text}")
                check(f"cleanup rejects {value}", cleanup_resp.status_code == 422,
                      f"{cleanup_resp.status_code}: {cleanup_resp.text}")

            check("service rejects zero", _raises_value_error(
                lambda: storage_audit.audit_storage(
                    SessionLocal(bind=eng), grace_seconds=0
                )))
            check("service rejects infinity", _raises_value_error(
                lambda: storage_audit.cleanup_orphans(
                    SessionLocal(bind=eng), grace_seconds=float("inf")
                )))
        finally:
            clear_override()


def _posix_delete_test():
    """Return True when actual deletion assertions are meaningful on this OS."""
    return os.name == "posix"


def _raises_value_error(fn):
    try:
        fn()
    except ValueError:
        return True
    except Exception:
        return False
    return False


def _identity_for(root, rel):
    info = (Path(root).resolve() / rel).stat()
    return (int(info.st_dev), int(info.st_ino))


def _fingerprint_for(root, rel):
    info = (Path(root).resolve() / rel).stat()
    return (int(info.st_ctime_ns), int(info.st_mtime_ns), int(info.st_size))


def _audit_for(db, grace_seconds=storage_audit.DEFAULT_GRACE_SECONDS):
    """Capture an audit snapshot before a test creates a post-audit race."""
    return storage_audit.audit_storage(db, grace_seconds=grace_seconds)


def _use_stale_audit(db, audit):
    """Inject a captured audit result into the next cleanup call."""
    original = storage_audit.audit_storage

    def stale_audit(db_, grace_seconds):
        assert db_ is db
        return audit

    storage_audit.audit_storage = stale_audit
    return original


def _restore_audit(original):
    storage_audit.audit_storage = original


def _validated_from_audit(root, rel, audit):
    orphan = next(f for f in audit.orphans if f.path == rel)
    validated, error = storage_audit._validate_no_follow_path(
        Path(root).resolve(), rel, orphan.file_identity,
        orphan.file_fingerprint,
    )
    if error is not None:
        raise AssertionError(f"validation failed unexpectedly: {error}")
    return validated


def _posix_validate(root, rel, audited_identity=None, audited_fingerprint=None):
    if audited_identity is None:
        audited_identity = _identity_for(root, rel)
    if audited_fingerprint is None:
        audited_fingerprint = _fingerprint_for(root, rel)
    validated, error = storage_audit._validate_no_follow_path(
        Path(root).resolve(), rel, audited_identity, audited_fingerprint
    )
    if error is not None:
        raise AssertionError(f"validation failed unexpectedly: {error}")
    return validated


def test_posix_final_file_replacement_rejected():
    """A regular-file replacement after validation must not be deleted."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only file replacement test")
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v1_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)
            original = storage_audit._delete_no_follow

            def replace_then_delete(validated):
                full.unlink()
                full.write_bytes(b"replacement")
                return original(validated)

            storage_audit._delete_no_follow = replace_then_delete
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit._delete_no_follow = original

            check("replacement file preserved",
                  full.exists() and full.read_bytes() == b"replacement")
            check("replacement file identity rejected",
                  any(f.reason == "file_identity_mismatch" for f in result.failed))
        finally:
            clear_override()


def test_posix_final_symlink_replacement_rejected():
    """A final-component symlink replacement must not be followed or deleted."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only symlink replacement test")
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v2_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)
            target = root / "protected.png"
            target.write_bytes(b"protected")
            original = storage_audit._delete_no_follow

            def replace_then_delete(validated):
                full.unlink()
                full.symlink_to(target)
                return original(validated)

            storage_audit._delete_no_follow = replace_then_delete
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit._delete_no_follow = original

            check("symlink replacement target preserved", target.exists())
            check("symlink replacement reported",
                  any(f.reason == "symlink_not_allowed" for f in result.failed))
        finally:
            clear_override()


def test_posix_parent_directory_replacement_rejected():
    """A replaced parent directory must fail identity validation before unlink."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only parent replacement test")
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v3_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)
            validated = _posix_validate(root, rel)
            original_parent = validated.parent_path
            replacement = root / "replacement_parent"
            replacement.mkdir()
            object.__setattr__(validated, "parent_path", replacement)

            result = storage_audit._delete_no_follow(validated)
            check("parent mismatch rejected",
                  result == "directory_identity_mismatch", str(result))
            check("original file preserved", full.exists())
        finally:
            clear_override()


def test_posix_file_identity_mismatch_rejected():
    """A stale validated identity must not authorize deletion of a new file."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only identity mismatch test")
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v4_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)
            validated = _posix_validate(root, rel)
            full.unlink()
            full.write_bytes(b"different inode")
            result = storage_audit._delete_no_follow(validated)
            check("file identity mismatch rejected",
                  result == "file_identity_mismatch", str(result))
            check("replacement preserved", full.exists())
        finally:
            clear_override()


def test_reference_revalidation_queries_both_tables():
    """Every revalidation must query both tables independently."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v5_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)

            from models import CharacterReference, EnvironmentReference

            calls = []

            class FakeQuery:
                def __init__(self, label):
                    self.label = label

                def filter(self, *args, **kwargs):
                    return self

                def first(self):
                    calls.append(self.label)
                    return None

            def fake_query(column, *args, **kwargs):
                model = column.class_
                return FakeQuery(model.__name__)

            db = SessionLocal(bind=eng)
            original_query = db.query
            db.query = fake_query
            try:
                result = storage_audit._path_is_referenced(db, rel)
            finally:
                db.query = original_query
                db.close()

            check("both tables queried", calls == [
                "CharacterReference", "EnvironmentReference"
            ], str(calls))
            check("unreferenced result false", result is False)
            check("test file preserved", full.exists())
        finally:
            clear_override()


def test_revalidation_table_failures_prevent_deletion():
    """A failure in either table query must abort destructive cleanup."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            rel = (f"project_{pid}/characters/character_{cid}/"
                   "v6_aaaaaaaaaaaa.png")
            full = write_orphan_file(root, rel)
            original = storage_audit._path_is_referenced
            original_validate = storage_audit._validate_no_follow_path
            storage_audit._validate_no_follow_path = (
                lambda root, rel, audited_identity=None, audited_fingerprint=None: (
                    storage_audit.ValidatedFile(
                        parent_path=(root / rel).parent,
                        name=(root / rel).name,
                        parent_identity=(0, 0),
                        file_identity=audited_identity,
                        file_fingerprint=audited_fingerprint,
                    ),
                    None,
                )
            )

            def boom(*args, **kwargs):
                raise RuntimeError("query failed with C:\\secret\\path")

            storage_audit._path_is_referenced = boom
            try:
                db = SessionLocal(bind=eng)
                result = storage_audit.cleanup_orphans(db, dry_run=False)
                db.close()
            finally:
                storage_audit._path_is_referenced = original
                storage_audit._validate_no_follow_path = original_validate

            check("table failure recorded",
                  any(f.reason == "database_revalidation_failed"
                      for f in result.failed))
            check("table failure aborts cleanup", result.cleanup_aborted is True)
            check("table failure preserves file", full.exists())
        finally:
            clear_override()


def test_audit_captures_file_identity_internally():
    """Audit findings retain identity and fingerprint for cleanup binding."""
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            info = full.stat()
            expected = (info.st_dev, info.st_ino)
            expected_fingerprint = _fingerprint_for(root, rel)
            db = SessionLocal(bind=eng)
            result = storage_audit.audit_storage(db)
            db.close()
            orphan = next(f for f in result.orphans if f.path == rel)
            check("audit finding captures identity",
                  orphan.file_identity == expected, str(orphan.file_identity))
            check("audit finding captures fingerprint",
                  orphan.file_fingerprint == expected_fingerprint,
                  str(orphan.file_fingerprint))

            serialized = repr(client.get("/api/storage/audit").json())
            check("audit response omits st_dev", "st_dev" not in serialized)
            check("audit response omits st_ino", "st_ino" not in serialized)
            check("audit response omits file identity",
                  "file_identity" not in serialized)
            check("audit response omits fingerprint",
                  "file_fingerprint" not in serialized
                  and "ctime_ns" not in serialized
                  and "mtime_ns" not in serialized)
        finally:
            clear_override()


def test_missing_and_invalid_audit_fingerprint_fail_closed():
    """Validation and cleanup must never re-capture a missing fingerprint."""
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            identity = _identity_for(root, rel)
            fingerprint = _fingerprint_for(root, rel)

            validated, error = storage_audit._validate_no_follow_path(
                root.resolve(), rel, identity, None
            )
            check("missing fingerprint rejected", validated is None
                  and error == "missing_file_identity", str(error))

            malformed = [
                "1,2,3", 1, (1, 2), (1, 2, 3, 4), (-1, 2, 3),
                (1, -2, 3), (1, 2, -3), (1.0, 2, 3), (1, "2", 3),
                (True, 2, 3), (1, 2, False), set(fingerprint),
            ]
            for value in malformed:
                validated, error = storage_audit._validate_no_follow_path(
                    root.resolve(), rel, identity, value
                )
                check(f"malformed fingerprint rejected: {value!r}",
                      validated is None and error == "invalid_file_identity",
                      str(error))

            db = SessionLocal(bind=eng)
            real_audit = storage_audit.audit_storage

            def audit_without_fingerprint(db_, grace_seconds):
                result = real_audit(db_, grace_seconds=grace_seconds)
                for finding in result.orphans:
                    if finding.kind == "orphan":
                        finding.file_fingerprint = None
                return result

            delete_calls = []
            real_delete = storage_audit._delete_no_follow

            def track_delete(validated_file):
                delete_calls.append(validated_file)
                return real_delete(validated_file)

            storage_audit.audit_storage = audit_without_fingerprint
            storage_audit._delete_no_follow = track_delete
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                storage_audit.audit_storage = real_audit
                storage_audit._delete_no_follow = real_delete

            check("missing fingerprint never reaches delete",
                  delete_calls == [], str(delete_calls))
            check("missing fingerprint reported generically",
                  any(f.reason == "missing_file_identity" for f in result.failed))
            check("missing fingerprint has no deletions", result.deleted == [])
            check("missing fingerprint preserves file", full.exists())
            db.close()
        finally:
            clear_override()


def test_unchanged_audited_identity_permits_deletion():
    """An unchanged orphan identity must still permit POSIX deletion."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only audited identity deletion test")
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            db = SessionLocal(bind=eng)
            audit = storage_audit.audit_storage(db)
            orphan = next(f for f in audit.orphans if f.path == rel)
            validated, error = storage_audit._validate_no_follow_path(
                root.resolve(), rel,
                orphan.file_identity, orphan.file_fingerprint
            )
            check("unchanged audit identity validates", error is None, str(error))
            check("unchanged identity delete succeeds",
                  storage_audit._delete_no_follow(validated) is None)
            check("unchanged identity file deleted", not full.exists())
            db.close()
        finally:
            clear_override()


def test_audited_file_replacement_prevents_service_cleanup():
    """Replacement after audit must prevent cleanup and report a generic code."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only audited replacement test")
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            db = SessionLocal(bind=eng)
            # Capture the audit before the post-audit replacement race.
            audit = _audit_for(db)
            orphan = next(f for f in audit.orphans if f.path == rel)
            full.unlink()
            full.write_bytes(b"replacement")

            real_validate = storage_audit._validate_no_follow_path
            calls = []

            def validate_with_audit(
                root_arg, rel_arg, audited_identity=None, audited_fingerprint=None
            ):
                calls.append((audited_identity, audited_fingerprint))
                return real_validate(
                    root_arg, rel_arg, audited_identity, audited_fingerprint
                )

            original_audit = _use_stale_audit(db, audit)
            storage_audit._validate_no_follow_path = validate_with_audit
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                storage_audit._validate_no_follow_path = real_validate
                _restore_audit(original_audit)

            check(
                "cleanup passes audited identity and fingerprint to validation",
                calls == [(orphan.file_identity, orphan.file_fingerprint)],
                str(calls),
            )
            check("replacement reported generically",
                  any(f.path == rel
                      and f.reason == "file_identity_mismatch"
                      for f in result.failed))
            check("replacement file preserved",
                  full.exists() and full.read_bytes() == b"replacement")
            check("identity mismatch has no deletion", result.deleted == [])
            db.close()
        finally:
            clear_override()


def test_audited_file_symlink_replacement_prevents_service_cleanup():
    """A symlink replacing an audited file must not be followed or deleted."""
    if os.name != "posix":
        raise unittest.SkipTest("POSIX-only audited symlink replacement test")
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            db = SessionLocal(bind=eng)
            # Capture the audit before the post-audit symlink replacement.
            audit = _audit_for(db)
            orphan = next(f for f in audit.orphans if f.path == rel)
            target = root / "protected_target.png"
            target.write_bytes(b"do not delete")
            full.unlink()
            full.symlink_to(target)

            original_audit = _use_stale_audit(db, audit)
            try:
                result = storage_audit.cleanup_orphans(db, dry_run=False)
            finally:
                _restore_audit(original_audit)
            check("audited symlink replacement target preserved", target.exists())
            check("audited symlink replacement reported",
                  any(f.path == rel
                      and f.reason == "symlink_not_allowed"
                      for f in result.failed))
            check("audited symlink replacement not deleted", result.deleted == [])
            check("stale audit identity was used",
                  orphan.file_identity is not None
                  and orphan.file_fingerprint is not None,
                  str(orphan))
            payload = repr({
                "failed": [{"path": f.path, "reason": f.reason}
                           for f in result.failed],
                "deleted": result.deleted,
            })
            check("mismatch payload omits st_dev", "st_dev" not in payload)
            check("mismatch payload omits st_ino", "st_ino" not in payload)
            db.close()
        finally:
            clear_override()


def test_windows_cleanup_remains_fail_closed():
    """Destructive cleanup must never call unlink on unsupported platforms."""
    if os.name == "posix":
        raise unittest.SkipTest("Windows fail-closed test requires non-POSIX OS")
    rel = "project_1/characters/character_1/v1_aaaaaaaaaaaa.png"
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        make_client(eng, tmp)
        root = Path(tmp)
        try:
            full = write_orphan_file(root, rel)
            db = SessionLocal(bind=eng)
            result = storage_audit.cleanup_orphans(db, dry_run=False)
            db.close()
            check("windows cleanup has no deletions", result.deleted == [])
            check("windows cleanup reports unsafe platform",
                  any(f.reason == "unsafe_delete_platform"
                      for f in result.failed + result.skipped))
            check("windows orphan preserved", full.exists())
        finally:
            clear_override()


def test_references_in_either_table_prevent_deletion():
    """Character-only, environment-only, and both-table references are safe."""
    with tempfile.TemporaryDirectory() as tmp:
        eng = make_engine()
        client = make_client(eng, tmp)
        root = Path(tmp)
        try:
            pid = new_project(client)
            cid = new_character(client, pid)
            eid = new_environment(client, pid)
            paths = [
                (f"project_{pid}/characters/character_{cid}/v7_aaaaaaaaaaaa.png",
                 "character"),
                (f"project_{pid}/environments/environment_{eid}/v8_bbbbbbbbbbbb.png",
                 "environment"),
                (f"project_{pid}/characters/character_{cid}/v9_cccccccccccc.png",
                 "both"),
            ]
            for rel, _ in paths:
                write_orphan_file(root, rel)

            db = SessionLocal(bind=eng)
            db.add(models.CharacterReference(
                character_id=cid, version=7,
                file_path=paths[0][0], is_primary=False))
            db.add(models.EnvironmentReference(
                environment_id=eid, version=8,
                file_path=paths[1][0], is_primary=False))
            db.add(models.CharacterReference(
                character_id=cid, version=9,
                file_path=paths[2][0], is_primary=False))
            db.add(models.EnvironmentReference(
                environment_id=eid, version=9,
                file_path=paths[2][0], is_primary=False))
            db.commit()

            for rel, kind in paths:
                check(f"{kind} reference recognized",
                      storage_audit._path_is_referenced(db, rel) is True)

            db.close()
            check("all referenced files preserved",
                  all((root / rel).exists() for rel, _ in paths))
        finally:
            clear_override()


if __name__ == "__main__":
    import traceback

    tests = [
        test_audit_detects_orphan_and_missing,
        test_audit_grace_period_skips_recent,
        test_audit_ignores_unknown_files,
        test_dry_run_cleanup_default_deletes_nothing,
        test_explicit_cleanup_deletes_orphan_only,
        test_cleanup_never_deletes_referenced_or_unknown,
        test_cleanup_revalidates_db_before_deletion,
        test_cleanup_skips_symlinks,
        test_cleanup_skips_unsafe_path_in_db,
        test_revalidation_aborts_on_db_error,
        test_unit_revalidation_skips_newly_referenced,
        test_managed_filename_exact_match,
        test_default_grace_period_and_override,
        test_unsafe_db_paths_are_sanitized,
        test_exception_messages_are_sanitized,
        test_symlinked_parent_directory_rejected,
        test_symlink_swap_race_is_fail_closed,
        test_posix_final_file_replacement_rejected,
        test_posix_final_symlink_replacement_rejected,
        test_posix_parent_directory_replacement_rejected,
        test_posix_file_identity_mismatch_rejected,
        test_stat_and_traversal_errors_recorded,
        test_traversal_error_aborts_cleanup,
        test_stat_failure_aborts_actual_cleanup,
        test_dry_run_reports_candidates_when_audit_incomplete,
        test_directory_classification_error_aborts_cleanup,
        test_missing_and_invalid_audit_identity_fail_closed,
        test_endpoint_invalid_grace_preserves_orphan,
        test_endpoint_incomplete_audit_response,
        test_endpoint_cleanup_response_is_sanitized,
        test_invalid_grace_values_rejected_by_both_endpoints,
        test_reference_revalidation_queries_both_tables,
        test_revalidation_table_failures_prevent_deletion,
        test_audit_captures_file_identity_internally,
        test_missing_and_invalid_audit_fingerprint_fail_closed,
        test_unchanged_audited_identity_permits_deletion,
        test_audited_file_replacement_prevents_service_cleanup,
        test_audited_file_symlink_replacement_prevents_service_cleanup,
        test_windows_cleanup_remains_fail_closed,
        test_references_in_either_table_prevent_deletion,
    ]
    for test_fn in tests:
        print(f"\n{'=' * 60}")
        print(f"Running {test_fn.__name__}")
        print("=" * 60)
        try:
            test_fn()
        except unittest.SkipTest as exc:
            print(f"  SKIP: {test_fn.__name__}: {exc}")
        except Exception as exc:
            print(f"  ERROR: {test_fn.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
            failed.append((test_fn.__name__, str(exc)))

    print("\n" + "=" * 60)
    print(f"RESULTS: {len(passed)} passed, {len(failed)} failed out of {len(tests)} tests")
    print("=" * 60)
    if failed:
        print("\nFAILED TESTS:")
        for name, detail in failed:
            print(f"  - {name}: {detail}")
        sys.exit(1)
    else:
        print("\nAll tests passed!")
        sys.exit(0)
