"""Tests for Milestone 05C Task 1+2: storage foundation.

Covers path building, path resolution/containment, image validation, atomic
no-overwrite writes, and conservative deletion. Uses a temporary storage root
so the real backend/uploads directory is never touched.
"""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image

import config
import storage
from storage import (
    ASSET_CHARACTER,
    ASSET_ENVIRONMENT,
    FileAlreadyExistsError,
    InvalidAssetPathError,
    InvalidImageError,
    StorageError,
    build_relative_path,
    delete_file,
    resolve_relative_path,
    save_image,
    validate_image_bytes,
)


def make_image_bytes(fmt="PNG", size=(4, 4)):
    """Return real image bytes of the given Pillow format."""
    buf = io.BytesIO()
    Image.new("RGB", size, color=(10, 20, 30)).save(buf, format=fmt)
    return buf.getvalue()


class TestBuildRelativePath(unittest.TestCase):
    def test_layout(self):
        path = build_relative_path(7, ASSET_CHARACTER, 42, 3, ".png")
        self.assertRegex(
            path,
            r"^project_7/characters/character_42/v3_[0-9a-f]{12}\.png$",
        )

    def test_environment_layout(self):
        path = build_relative_path(2, ASSET_ENVIRONMENT, 9, 1, ".webp")
        self.assertRegex(
            path,
            r"^project_2/environments/environment_9/v1_[0-9a-f]{12}\.webp$",
        )

    def test_unique_suffixes(self):
        a = build_relative_path(1, ASSET_CHARACTER, 1, 1, ".png")
        b = build_relative_path(1, ASSET_CHARACTER, 1, 1, ".png")
        self.assertNotEqual(a, b)

    def test_rejects_bad_inputs(self):
        for args in [
            (0, ASSET_CHARACTER, 1, 1, ".png"),
            (-1, ASSET_CHARACTER, 1, 1, ".png"),
            (1, "bad", 1, 1, ".png"),
            (1, ASSET_CHARACTER, 0, 1, ".png"),
            (1, ASSET_CHARACTER, 1, 0, ".png"),
            (1, ASSET_CHARACTER, 1, 1, ".gif"),
        ]:
            with self.assertRaises((InvalidAssetPathError, InvalidImageError)):
                build_relative_path(*args)


class TestResolveRelativePath(unittest.TestCase):
    def test_accepts_valid(self):
        p = resolve_relative_path("project_1/characters/character_2/v1_abc.png")
        self.assertTrue(str(p).endswith("v1_abc.png"))

    def test_rejects_unsafe(self):
        bad = [
            "",
            "   ",
            "/abs/path.png",
            "C:\\win\\path.png",
            "a\\b.png",
            "../escape.png",
            "a/../b.png",
            "a//b.png",
            "./a.png",
            "a/./b.png",
            "a\x00b.png",
        ]
        for path in bad:
            with self.assertRaises(InvalidAssetPathError, msg=path):
                resolve_relative_path(path)

    def test_containment(self):
        with self.assertRaises(InvalidAssetPathError):
            resolve_relative_path("../../etc/passwd")


class TestValidateImageBytes(unittest.TestCase):
    def test_png(self):
        ext, mime = validate_image_bytes(make_image_bytes("PNG"))
        self.assertEqual(ext, ".png")
        self.assertEqual(mime, "image/png")

    def test_jpeg(self):
        ext, mime = validate_image_bytes(make_image_bytes("JPEG"))
        self.assertEqual(ext, ".jpg")
        self.assertEqual(mime, "image/jpeg")

    def test_webp(self):
        ext, mime = validate_image_bytes(make_image_bytes("WEBP"))
        self.assertEqual(ext, ".webp")
        self.assertEqual(mime, "image/webp")

    def test_rejects_empty(self):
        with self.assertRaises(InvalidImageError):
            validate_image_bytes(b"")

    def test_rejects_non_image(self):
        with self.assertRaises(InvalidImageError):
            validate_image_bytes(b"not an image")

    def test_rejects_unsupported_format(self):
        buf = io.BytesIO()
        Image.new("RGB", (4, 4)).save(buf, format="GIF")
        with self.assertRaises(InvalidImageError):
            validate_image_bytes(buf.getvalue())

    def test_rejects_truncated(self):
        data = make_image_bytes("PNG")[:20]
        with self.assertRaises(InvalidImageError):
            validate_image_bytes(data)

    def test_rejects_oversized(self):
        # Patch the limit low so we don't allocate 10 MB in tests.
        original = storage.settings.max_upload_bytes
        storage.settings.max_upload_bytes = 10
        try:
            with self.assertRaises(InvalidImageError):
                validate_image_bytes(make_image_bytes("PNG"))
        finally:
            storage.settings.max_upload_bytes = original


class StorageTestBase(unittest.TestCase):
    """Redirect the storage root to a temp dir for filesystem tests."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_root = storage.settings.asset_storage_root
        storage.settings.asset_storage_root = Path(self._tmp.name).resolve()

    def tearDown(self):
        storage.settings.asset_storage_root = self._orig_root
        self._tmp.cleanup()

    def rel(self, project=1, atype=ASSET_CHARACTER, aid=2, ver=1, ext=".png"):
        return build_relative_path(project, atype, aid, ver, ext)


class TestSaveAndDelete(StorageTestBase):
    def test_save_creates_file_and_returns_path(self):
        rel = self.rel()
        result = save_image(make_image_bytes("PNG"), rel)
        self.assertEqual(result, rel)
        dest = storage.settings.asset_storage_root / rel
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_bytes(), make_image_bytes("PNG"))

    def test_save_rejects_extension_mismatch(self):
        data = make_image_bytes("PNG")
        rel = self.rel(ext=".jpg")  # PNG bytes but .jpg extension
        with self.assertRaises(InvalidImageError):
            save_image(data, rel)

    def test_save_rejects_invalid_image(self):
        with self.assertRaises(InvalidImageError):
            save_image(b"garbage", self.rel())

    def test_no_overwrite(self):
        rel = self.rel()
        save_image(make_image_bytes("PNG"), rel)
        with self.assertRaises(FileAlreadyExistsError):
            save_image(make_image_bytes("PNG"), rel)

    def test_rejects_unsafe_path(self):
        with self.assertRaises(InvalidAssetPathError):
            save_image(make_image_bytes("PNG"), "../evil.png")

    def test_delete_existing(self):
        rel = self.rel()
        save_image(make_image_bytes("PNG"), rel)
        self.assertTrue(delete_file(rel))
        self.assertFalse((storage.settings.asset_storage_root / rel).exists())

    def test_delete_missing_returns_false(self):
        self.assertFalse(delete_file(self.rel()))

    def test_delete_rejects_unsafe_path(self):
        with self.assertRaises(InvalidAssetPathError):
            delete_file("../outside.png")

    def test_nested_dirs_created(self):
        rel = self.rel(project=5, atype=ASSET_ENVIRONMENT, aid=9, ext=".webp")
        save_image(make_image_bytes("WEBP"), rel)
        self.assertTrue((storage.settings.asset_storage_root / rel).is_file())


class TestHardening(unittest.TestCase):
    """Hardened behaviors: fail-closed rename, decompression bomb, config validation."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage_root = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(config.settings, "asset_storage_root", self.storage_root),
            mock.patch.object(config.settings, "max_upload_bytes", 10 * 1024 * 1024),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _png_bytes(self, width=2, height=2):
        buf = io.BytesIO()
        Image.new("RGB", (width, height), "red").save(buf, format="PNG")
        return buf.getvalue()

    def test_rename_fallback_fails_closed_when_link_unsupported(self):
        rel = "project_1/characters/character_1/v1_abcd1234abcd.png"
        with mock.patch.object(storage.os, "link", side_effect=OSError("no hardlinks")):
            with self.assertRaises(StorageError):
                save_image(self._png_bytes(), rel)
        self.assertFalse((self.storage_root / rel).exists())

    def test_decompression_bomb_rejected_as_invalid_image(self):
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 100):
            with self.assertRaises(InvalidImageError):
                validate_image_bytes(self._png_bytes(50, 50))

    def test_decompression_bomb_warning_raises(self):
        # Pillow emits DecompressionBombWarning above MAX_IMAGE_PIXELS/2 and
        # storage.py promotes it to an error via simplefilter("error").
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 200):
            with self.assertRaises(InvalidImageError):
                validate_image_bytes(self._png_bytes(20, 20))

    def test_jpeg_and_jpg_extensions_consistent(self):
        jpg_bytes = io.BytesIO()
        Image.new("RGB", (2, 2), "blue").save(jpg_bytes, format="JPEG")
        data = jpg_bytes.getvalue()
        ext, mime = validate_image_bytes(data)
        self.assertEqual(ext, ".jpg")
        self.assertEqual(mime, "image/jpeg")
        rel = build_relative_path(1, ASSET_CHARACTER, 1, 1, ".jpeg")
        self.assertTrue(rel.endswith(".jpg"))  # normalized to canonical .jpg
        # .jpeg input is normalized and accepted consistently with .jpg.
        saved = save_image(data, "project_1/characters/character_1/v1_abcd1234abcd.jpeg")
        self.assertTrue(saved.endswith(".jpeg"))

    def test_max_upload_bytes_zero_rejected(self):
        with mock.patch.dict(os.environ, {"MAX_UPLOAD_BYTES": "0"}):
            with self.assertRaises(ValueError):
                config.AppSettings()

    def test_max_upload_bytes_negative_rejected(self):
        with mock.patch.dict(os.environ, {"MAX_UPLOAD_BYTES": "-5"}):
            with self.assertRaises(ValueError):
                config.AppSettings()

    def test_max_upload_bytes_non_integer_rejected(self):
        with mock.patch.dict(os.environ, {"MAX_UPLOAD_BYTES": "abc"}):
            with self.assertRaises(ValueError):
                config.AppSettings()


if __name__ == "__main__":
    unittest.main()
