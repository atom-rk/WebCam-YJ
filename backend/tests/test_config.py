from __future__ import annotations

import pytest

from camera_stream.config import CameraProfile, default_profiles, parse_profile


def test_parse_profile_with_fourcc() -> None:
    profile = parse_profile("1920x1080@30:mjpg")
    assert profile == CameraProfile(1920, 1080, 30, "MJPG")


def test_parse_profile_defaults() -> None:
    profile = parse_profile("1280x720@25")
    assert profile == CameraProfile(1280, 720, 25, "MJPG")


def test_parse_profile_rejects_empty() -> None:
    with pytest.raises(ValueError):
        parse_profile("  ")


def test_default_profiles_builds_1080p_fallback_ladder() -> None:
    profiles = default_profiles(1920, 1080, 30, "MJPG")
    labels = [item.label for item in profiles]
    assert labels[0] == "1920x1080@30:MJPG"
    assert "1920x1080@25:MJPG" in labels
    assert "1280x720@30:MJPG" in labels
    assert "640x480@30:MJPG" in labels
    assert "640x480@30:YUYV" in labels
    assert len(labels) == len(set(labels))


def test_default_profiles_does_not_duplicate_640_start() -> None:
    profiles = default_profiles(640, 480, 30, "MJPG")
    labels = [item.label for item in profiles]
    assert labels == ["640x480@30:MJPG", "640x480@25:MJPG", "640x480@30:YUYV"]


def test_get_settings_applies_runtime_settings_overrides(tmp_path, monkeypatch) -> None:
    import json

    from camera_stream.config import get_settings

    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "video_profile": "1280x720@30:MJPG",
                "audio_enabled": False,
                "record_mode": "continuous",
                "record_segment_seconds": 45,
                "record_max_bytes": 200 * 1024 * 1024,
                "snapshot_quality": 77,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("STREAM_TOKEN", "test-token")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("STREAM_PROFILES", "1920x1080@30:MJPG,1280x720@30:MJPG,640x480@30:MJPG")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.stream_profiles[0].label == "1280x720@30:MJPG"
        assert [item.label for item in settings.stream_profiles].count("1920x1080@30:MJPG") == 1
        assert settings.audio_enabled is False
        assert settings.record_mode == "continuous"
        assert settings.record_segment_seconds == 45
        assert settings.record_max_bytes == 200 * 1024 * 1024
        assert settings.snapshot_quality == 77
    finally:
        get_settings.cache_clear()
