from __future__ import annotations

import time
from fractions import Fraction

import av
import numpy as np
import pytest

from camera_stream.config import CameraProfile
from camera_stream.recorder import (
    RecorderManager,
    SegmentRecorder,
    is_safe_media_name,
)
from tests.helpers import FakeAudio, FakeCamera, make_settings


def test_is_safe_media_name() -> None:
    assert is_safe_media_name("20261229-000000-manual-abc.mp4", ".mp4")
    assert not is_safe_media_name("../secret.mp4", ".mp4")
    assert not is_safe_media_name("sub/dir.mp4", ".mp4")
    assert not is_safe_media_name("file.jpg", ".mp4")
    assert not is_safe_media_name("", ".mp4")


def test_segment_recorder_writes_playable_video_and_audio(tmp_path) -> None:
    path = tmp_path / "sample.mp4"
    start = time.monotonic()
    recorder = SegmentRecorder(
        path=path,
        width=160,
        height=120,
        fps=10,
        crf=28,
        preset="ultrafast",
        audio_sample_rate=48000,
        audio_channels=1,
        start_mono=start,
        audio_enabled=True,
    )
    recorder.start()
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    frame[:, :, 1] = 180
    for index in range(8):
        recorder.put_video(frame, start + index * 0.1)
        payload = np.zeros((1, 960), dtype=np.int16).tobytes()
        recorder.put_audio(payload, 960, start + index * 0.02)
    recorder.finish()
    assert recorder.error is None
    assert path.is_file()
    assert path.stat().st_size > 0
    assert recorder.frames_written == 8
    assert recorder.audio_chunks_written >= 1

    container = av.open(str(path))
    try:
        kinds = sorted(stream.type for stream in container.streams)
        assert "video" in kinds
        video_stream = next(stream for stream in container.streams if stream.type == "video")
        assert video_stream.width == 160
        assert video_stream.height == 120
        decoded = 0
        for _frame in container.decode(video=0):
            decoded += 1
        assert decoded >= 1
    finally:
        container.close()


def test_recorder_manager_lists_deletes_and_prunes(tmp_path) -> None:
    settings = make_settings(tmp_path, record_max_bytes=100)
    manager = RecorderManager(settings, FakeCamera(), FakeAudio())
    old = manager._dir / "old.mp4"
    new = manager._dir / "new.mp4"
    old.write_bytes(b"a" * 80)
    new.write_bytes(b"b" * 80)
    old_time = time.time() - 100
    old.touch()
    import os

    os.utime(old, (old_time, old_time))

    names = [item["name"] for item in manager.list_recordings()]
    assert set(names) == {"old.mp4", "new.mp4"}

    manager._prune_recordings()
    assert not old.exists()
    assert new.exists()

    manager.delete_recording("new.mp4")
    assert not new.exists()

    with pytest.raises(ValueError):
        manager.resolve_recording("../escape.mp4")
    with pytest.raises(FileNotFoundError):
        manager.resolve_recording("missing.mp4")


@pytest.mark.asyncio
async def test_recorder_manager_rejects_disabled_recording(tmp_path) -> None:
    settings = make_settings(tmp_path, record_enabled=False)
    manager = RecorderManager(settings, FakeCamera(), FakeAudio())
    with pytest.raises(Exception):
        await manager.start("on_demand")


@pytest.mark.asyncio
async def test_recorder_manager_mode_validation(tmp_path) -> None:
    settings = make_settings(tmp_path)
    manager = RecorderManager(settings, FakeCamera(), FakeAudio())
    with pytest.raises(ValueError):
        await manager.set_mode("always")


@pytest.mark.asyncio
async def test_continuous_recording_rotates_segments(tmp_path) -> None:
    import asyncio
    import time

    from camera_stream.config import CameraProfile

    class SlowCamera(FakeCamera):
        def __init__(self) -> None:
            super().__init__()
            self.active_profile = CameraProfile(64, 48, 10, "MJPG")
            self.configured_profile = self.active_profile

        def wait_for_frame(self, last_seq: int, timeout: float = 1.0):
            time.sleep(0.04)
            return super().wait_for_frame(last_seq, timeout)

    settings = make_settings(tmp_path, record_segment_seconds=1, audio_enabled=False)
    camera = SlowCamera()
    manager = RecorderManager(settings, camera, FakeAudio())
    state = await manager.start("continuous")
    assert state["recording"] is True
    await asyncio.sleep(2.4)
    state = await manager.stop()
    assert state["recording"] is False
    items = manager.list_recordings()
    assert len(items) >= 2
    assert all(item["size"] > 0 for item in items)
    assert all(item["active"] is False for item in items)
