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

    with pytest.raises(VideoDecodeError, match="Invalid NAL unit size"):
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

    with pytest.raises(VideoDecodeError, match="return code 233.*Critical decoder failure"):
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
