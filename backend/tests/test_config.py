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
