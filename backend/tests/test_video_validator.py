"""Unit tests for the FFmpeg video decoding validator utility (Milestone 05F-4D-A)."""

import os
import subprocess
from pathlib import Path
import pytest

from ai.video_validator import (
    validate_video_file,
    resolve_ffmpeg_path,
    InvalidVideoInputError,
    FFmpegNotFoundError,
    FFmpegTimeoutError,
    VideoDecodeError,
)


def test_01_valid_video_mock(tmp_path, monkeypatch):
    video_file = tmp_path / "valid.mp4"
    video_file.write_bytes(b"dummy mp4 content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockCompletedProcess:
        returncode = 0
        stderr = b""

    monkeypatch.setattr("subprocess.run", lambda cmd, **kwargs: MockCompletedProcess())

    assert validate_video_file(video_file) is True


def test_02_corrupted_video_mock(tmp_path, monkeypatch):
    video_file = tmp_path / "corrupt.mp4"
    video_file.write_bytes(b"corrupt content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockCompletedProcess:
        returncode = 1
        stderr = b"Invalid NAL unit size"

    monkeypatch.setattr("subprocess.run", lambda cmd, **kwargs: MockCompletedProcess())

    with pytest.raises(VideoDecodeError, match="return code 1"):
        validate_video_file(video_file)


def test_03_missing_ffmpeg_executable(tmp_path):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    with pytest.raises(FFmpegNotFoundError, match="Explicitly provided FFmpeg executable is not valid or executable"):
        validate_video_file(video_file, ffmpeg_path="nonexistent-ffmpeg-bin-xyz")


def test_04_ffmpeg_timeout(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    def mock_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1)

    monkeypatch.setattr("subprocess.run", mock_run)

    with pytest.raises(FFmpegTimeoutError, match="timed out"):
        validate_video_file(video_file, timeout_seconds=1)


def test_05_missing_input_file(tmp_path):
    missing = tmp_path / "missing.mp4"
    with pytest.raises(InvalidVideoInputError, match="does not exist"):
        validate_video_file(missing)


def test_06_directory_supplied_instead_of_file(tmp_path):
    sub_dir = tmp_path / "subdir"
    sub_dir.mkdir()

    with pytest.raises(InvalidVideoInputError, match="must be a regular file, not a directory"):
        validate_video_file(sub_dir)


def test_07_subprocess_called_without_shell(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    called_args = {}

    def mock_run(cmd, shell, stdout, stderr, timeout, check):
        called_args["cmd"] = cmd
        called_args["shell"] = shell
        class P:
            returncode = 0
            stderr = b""
        return P()

    monkeypatch.setattr("subprocess.run", mock_run)

    validate_video_file(video_file)

    assert called_args["shell"] is False
    assert isinstance(called_args["cmd"], list)


def test_08_expected_ffmpeg_decode_arguments(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    resolved_bin = str(tmp_path / "ffmpeg-bin")
    Path(resolved_bin).write_text("stub")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: resolved_bin)

    called_cmd = []

    def mock_run(cmd, **kwargs):
        called_cmd.extend(cmd)
        class P:
            returncode = 0
            stderr = b""
        return P()

    monkeypatch.setattr("subprocess.run", mock_run)

    validate_video_file(video_file)

    expected = [
        resolved_bin,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(video_file.resolve()),
        "-f",
        "null",
        "-",
    ]
    assert called_cmd == expected


def test_09_stderr_diagnostics_surfaced(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockCompletedProcess:
        returncode = 233
        stderr = b"Critical decoder failure"

    monkeypatch.setattr("subprocess.run", lambda cmd, **kwargs: MockCompletedProcess())

    with pytest.raises(VideoDecodeError, match="return code 233\\."):
        validate_video_file(video_file)
def test_11_timeout_validation(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    called = []
    monkeypatch.setattr("ai.video_validator.subprocess.run", lambda *args, **kwargs: called.append(1))

    invalid_timeouts = [
        0,
        -5,
        True,
        "120",
        float("nan"),
        float("inf"),
        float("-inf"),
    ]

    for val in invalid_timeouts:
        with pytest.raises(ValueError):
            validate_video_file(video_file, timeout_seconds=val)

    assert len(called) == 0



def test_12_valid_float_timeout(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"content")

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockCompletedProcess:
        returncode = 0
        stderr = b""

    monkeypatch.setattr("subprocess.run", lambda cmd, **kwargs: MockCompletedProcess())

    assert validate_video_file(video_file, timeout_seconds=2.5) is True



def test_10_input_file_not_modified(tmp_path, monkeypatch):
    video_file = tmp_path / "video.mp4"
    original_bytes = b"original content bytes"
    video_file.write_bytes(original_bytes)
    orig_mtime = video_file.stat().st_mtime

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockCompletedProcess:
        returncode = 0
        stderr = b""

    monkeypatch.setattr("subprocess.run", lambda cmd, **kwargs: MockCompletedProcess())

    validate_video_file(video_file)

    assert video_file.read_bytes() == original_bytes
    assert video_file.stat().st_mtime == orig_mtime



def test_13_app_settings_reading_ffmpeg_path(monkeypatch):
    import config

    monkeypatch.setenv("FFMPEG_PATH", r"C:\custom\ffmpeg.exe")
    s = config.AppSettings()
    assert s.ffmpeg_path == r"C:\custom\ffmpeg.exe"

    monkeypatch.setenv("FFMPEG_PATH", '"/usr/local/bin/ffmpeg"')
    s2 = config.AppSettings()
    assert s2.ffmpeg_path == "/usr/local/bin/ffmpeg"


def test_14_app_settings_empty_or_unset_ffmpeg_path(monkeypatch):
    import config

    monkeypatch.setenv("FFMPEG_PATH", "")
    assert config.AppSettings().ffmpeg_path is None

    monkeypatch.setenv("FFMPEG_PATH", "   ")
    assert config.AppSettings().ffmpeg_path is None

    monkeypatch.delenv("FFMPEG_PATH", raising=False)
    assert config.AppSettings().ffmpeg_path is None


def test_15_resolve_ffmpeg_path_explicit_precedence(tmp_path, monkeypatch):
    import config

    explicit_bin = tmp_path / "explicit_ffmpeg.exe"
    explicit_bin.write_bytes(b"dummy")
    configured_bin = tmp_path / "configured_ffmpeg.exe"
    configured_bin.write_bytes(b"dummy")

    monkeypatch.setattr(config.settings, "ffmpeg_path", str(configured_bin))
    resolved = resolve_ffmpeg_path(str(explicit_bin))
    assert resolved == str(explicit_bin.resolve())


def test_16_resolve_ffmpeg_path_configured_path(tmp_path, monkeypatch):
    import config

    configured_bin = tmp_path / "configured_ffmpeg.exe"
    configured_bin.write_bytes(b"dummy")

    monkeypatch.setattr(config.settings, "ffmpeg_path", str(configured_bin))
    resolved = resolve_ffmpeg_path(None)
    assert resolved == str(configured_bin.resolve())


def test_17_resolve_ffmpeg_path_empty_unset_falls_back_to_path(monkeypatch):
    import config

    monkeypatch.setattr(config.settings, "ffmpeg_path", None)
    monkeypatch.setattr("shutil.which", lambda cmd: "/usr/bin/ffmpeg" if cmd == "ffmpeg" else None)

    assert resolve_ffmpeg_path(None) == "/usr/bin/ffmpeg"
    assert resolve_ffmpeg_path("") == "/usr/bin/ffmpeg"
    assert resolve_ffmpeg_path("   ") == "/usr/bin/ffmpeg"



def test_18_resolve_ffmpeg_path_invalid_explicit_raises(tmp_path):
    missing_bin = tmp_path / "nonexistent_ffmpeg_xyz.exe"
    with pytest.raises(FFmpegNotFoundError, match="Explicitly provided FFmpeg executable is not valid or executable"):
        resolve_ffmpeg_path(str(missing_bin))

    sub_dir = tmp_path / "some_dir"
    sub_dir.mkdir()
    with pytest.raises(FFmpegNotFoundError, match="Explicitly provided FFmpeg executable is not valid or executable"):
        resolve_ffmpeg_path(str(sub_dir))


def test_19_resolve_ffmpeg_path_windows_extension_resolution(tmp_path, monkeypatch):
    target_exe = tmp_path / "my_ffmpeg.exe"
    target_exe.write_bytes(b"dummy")

    target_no_ext = str(tmp_path / "my_ffmpeg")
    monkeypatch.setattr("shutil.which", lambda cmd: str(target_exe) if "my_ffmpeg" in cmd else None)

    resolved = resolve_ffmpeg_path(target_no_ext)
    assert resolved == str(target_exe.resolve())


def test_20_provider_passes_configured_executable_to_validator(tmp_path, monkeypatch):
    from ai.mock_video_provider import MockVideoProvider
    import ai.video_validator

    provider = MockVideoProvider(
        db_path=str(tmp_path / "data" / "p.db"),
        ffmpeg_path=r"C:\configured\ffmpeg.exe",
    )
    artifact = tmp_path / "outputs" / "sample.mp4"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isomiso2")

    captured_ffmpeg = []

    def _mock_validate(canonical_path, ffmpeg_path=None, **kwargs):
        captured_ffmpeg.append(ffmpeg_path)
        return True

    monkeypatch.setattr(ai.video_validator, "validate_video_file", _mock_validate)

    receipt = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=1
    )
    assert receipt is not None
    assert captured_ffmpeg == [r"C:\configured\ffmpeg.exe"]

    captured_ffmpeg.clear()
    receipt2 = provider.validate_video_with_ffmpeg(
        str(artifact), allowed_output_dir=str(tmp_path), task_id=2, ffmpeg_path=r"C:\override\ffmpeg.exe"
    )
    assert receipt2 is not None
    assert captured_ffmpeg == [r"C:\override\ffmpeg.exe"]


def test_21_real_ffmpeg_integration_valid_and_corrupt(tmp_path):
    """Real FFmpeg integration test: discovers executable, generates test MP4,
    validates with validate_video_file, and verifies rejection of corrupted copy.
    Skips cleanly ONLY when FFmpeg is genuinely unavailable. Once FFmpeg is resolved,
    unexpected execution failures fail the test.
    """
    try:
        executable = resolve_ffmpeg_path()
    except FFmpegNotFoundError:
        executable = None

    if not executable:
        pytest.skip("No usable FFmpeg executable available via FFMPEG_PATH or system PATH.")

    valid_mp4 = tmp_path / "real_valid.mp4"
    gen_cmd = [
        executable,
        "-nostdin",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=1:size=64x64:rate=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(valid_mp4),
    ]
    gen_res = subprocess.run(
        gen_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    assert gen_res.returncode == 0, (
        f"FFmpeg failed to generate test MP4 (code {gen_res.returncode}): "
        f"{gen_res.stderr.decode('utf-8', errors='replace')}"
    )

    assert validate_video_file(valid_mp4, ffmpeg_path=executable) is True

    corrupt_mp4 = tmp_path / "real_corrupt.mp4"
    raw_bytes = valid_mp4.read_bytes()
    corrupt_mp4.write_bytes(raw_bytes[: max(20, len(raw_bytes) // 4)])

    with pytest.raises(VideoDecodeError):
        validate_video_file(corrupt_mp4, ffmpeg_path=executable)


def test_22_app_settings_repr_does_not_expose_ffmpeg_path(monkeypatch):
    """AppSettings.__repr__() must not expose local filesystem paths even when FFMPEG_PATH is set."""
    import config

    secret_path = r"C:\Sensitive\PersonalUser\bin\ffmpeg.exe"
    monkeypatch.setenv("FFMPEG_PATH", secret_path)
    s = config.AppSettings()

    rep = repr(s)
    assert "asset_storage_root=" in rep
    assert "max_upload_bytes=" in rep
    assert "ffmpeg_path" not in rep
    assert "Sensitive" not in rep
    assert "PersonalUser" not in rep
    assert "ffmpeg.exe" not in rep



def test_23_validation_exceptions_do_not_expose_filesystem_paths(tmp_path, monkeypatch):
    """Validation exceptions must not embed local input or executable filesystem paths."""
    # 1. Missing input file
    secret_missing = tmp_path / "secret_folder" / "secret_missing.mp4"
    with pytest.raises(InvalidVideoInputError) as exc_info:
        validate_video_file(secret_missing)
    msg = str(exc_info.value)
    assert "secret_missing" not in msg
    assert "secret_folder" not in msg
    assert "Video input file does not exist." in msg

    # 2. Directory supplied instead of file
    secret_dir = tmp_path / "secret_directory_target"
    secret_dir.mkdir()
    with pytest.raises(InvalidVideoInputError) as exc_info:
        validate_video_file(secret_dir)
    msg = str(exc_info.value)
    assert "secret_directory_target" not in msg
    assert "Video input path must be a regular file, not a directory." in msg

    # 3. Empty input file
    secret_empty = tmp_path / "secret_empty_video.mp4"
    secret_empty.write_bytes(b"")
    with pytest.raises(InvalidVideoInputError) as exc_info:
        validate_video_file(secret_empty)
    msg = str(exc_info.value)
    assert "secret_empty_video" not in msg
    assert "Video input file is empty." in msg

    # 4. Invalid explicit executable path
    secret_bin = tmp_path / "secret_bin_folder" / "secret_bin.exe"
    with pytest.raises(FFmpegNotFoundError) as exc_info:
        resolve_ffmpeg_path(str(secret_bin))
    msg = str(exc_info.value)
    assert "secret_bin" not in msg
    assert "secret_bin_folder" not in msg
    assert "Explicitly provided FFmpeg executable is not valid or executable." in msg

    # 5. Decode failure exception
    dummy_video = tmp_path / "secret_video.mp4"
    dummy_video.write_bytes(b"some content")
    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")

    class MockFailedProcess:
        returncode = 1
        stderr = b"Corrupt bitstream detected"

    monkeypatch.setattr("subprocess.run", lambda *a, **kw: MockFailedProcess())
    with pytest.raises(VideoDecodeError) as exc_info:
        validate_video_file(dummy_video)
    msg = str(exc_info.value)
    assert "secret_video" not in msg
    assert "FFmpeg decoding failed with return code 1." in msg
    # Raw FFmpeg stderr is no longer exposed publicly.
    assert "Corrupt bitstream detected" not in msg

    # 6. Timeout exception
    def mock_timeout(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1)

    monkeypatch.setattr("subprocess.run", mock_timeout)
    with pytest.raises(FFmpegTimeoutError) as exc_info:
        validate_video_file(dummy_video, timeout_seconds=1)
    msg = str(exc_info.value)
    assert "secret_video" not in msg
    assert "FFmpeg decoding timed out after 1 seconds." in msg

    # 7. Subprocess launch failure (e.g. OSError)
    def mock_oserror(*a, **kw):
        raise OSError("Access denied")

    monkeypatch.setattr("subprocess.run", mock_oserror)
    with pytest.raises(FFmpegNotFoundError) as exc_info:
        validate_video_file(dummy_video)
    msg = str(exc_info.value)
    assert "mock-ffmpeg" not in msg
    # Exception text must never be interpolated into the public message.
    assert "Access denied" not in msg
    assert "Failed to execute FFmpeg binary." in msg


def test_24_resolve_ffmpeg_path_config_import_behavior(monkeypatch):
    """resolve_ffmpeg_path handles missing config gracefully but allows unrelated config errors to surface."""
    import builtins
    import ai.video_validator

    real_import = builtins.__import__

    # A. If importing config raises ImportError, resolve_ffmpeg_path catches it and falls back to PATH
    def mock_import_error(name, *args, **kwargs):
        if name == "config":
            raise ImportError("Simulated missing config module")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_import_error)
    monkeypatch.setattr("shutil.which", lambda cmd: "/usr/bin/ffmpeg" if cmd == "ffmpeg" else None)

    assert ai.video_validator.resolve_ffmpeg_path(None) == "/usr/bin/ffmpeg"

    # B. If config raises an unrelated configuration error (e.g. ValueError), it must surface
    def mock_value_error(name, *args, **kwargs):
        if name == "config":
            raise ValueError("Invalid MAX_UPLOAD_BYTES in configuration")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_value_error)
    with pytest.raises(ValueError, match="Invalid MAX_UPLOAD_BYTES in configuration"):
        ai.video_validator.resolve_ffmpeg_path(None)


def test_25_subprocess_exception_does_not_expose_executable_path(tmp_path, monkeypatch):
    """FileNotFoundError containing a sensitive executable path must not leak into the message."""
    import ai.video_validator

    secret_bin = tmp_path / "secret_bin_folder" / "secret_bin.exe"

    class SensitiveFileNotFoundError(FileNotFoundError):
        pass

    def mock_oserror(*a, **kw):
        raise SensitiveFileNotFoundError(f"No such file or directory: '{secret_bin}'")

    monkeypatch.setattr("subprocess.run", mock_oserror)
    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: str(secret_bin))

    dummy_video = tmp_path / "dummy.mp4"
    dummy_video.write_bytes(b"some content")

    with pytest.raises(FFmpegNotFoundError) as exc_info:
        validate_video_file(dummy_video)
    msg = str(exc_info.value)
    assert "secret_bin" not in msg
    assert "secret_bin_folder" not in msg
    assert "Failed to execute FFmpeg binary." in msg


def test_26_stderr_sanitization_does_not_expose_video_path(tmp_path, monkeypatch):
    """FFmpeg stderr containing a sensitive absolute video path must not leak into the message."""
    import ai.video_validator

    secret_video = tmp_path / "secret_dir" / "secret_video.mp4"
    secret_video.parent.mkdir(parents=True, exist_ok=True)
    secret_video.write_bytes(b"some content")

    class MockFailedProcess:
        returncode = 1
        stderr = f"Error opening input file {secret_video}: No such file".encode()

    monkeypatch.setattr("ai.video_validator.resolve_ffmpeg_path", lambda path: "mock-ffmpeg")
    monkeypatch.setattr("subprocess.run", lambda *a, **kw: MockFailedProcess())

    with pytest.raises(VideoDecodeError) as exc_info:
        validate_video_file(secret_video)
    msg = str(exc_info.value)
    assert "secret_dir" not in msg
    assert "secret_video" not in msg
    assert "FFmpeg decoding failed with return code 1." in msg
    # Raw stderr (including any alternate/relative path) is no longer exposed.
    assert "secret_dir" not in msg
    assert "secret_video" not in msg


def test_27_unexpected_config_initialization_error_propagates(monkeypatch):
    """Errors raised during config module initialization must surface, not be swallowed."""
    import builtins
    import ai.video_validator

    real_import = builtins.__import__

    def mock_import_error(name, *args, **kwargs):
        if name == "config":
            raise RuntimeError("Unexpected config initialization failure")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_import_error)

    with pytest.raises(RuntimeError, match="Unexpected config initialization failure"):
        ai.video_validator.resolve_ffmpeg_path(None)
