from __future__ import annotations

from pathlib import Path

import numpy as np

from camera_stream.config import CameraProfile, Settings


def make_settings(data_dir: str | Path, **overrides) -> Settings:
    values = {
        "camera_device": "/dev/video0",
        "stream_host": "127.0.0.1",
        "stream_port": 41201,
        "stream_width": 640,
        "stream_height": 480,
        "stream_fps": 30,
        "stream_token": "secret-token",
        "ice_servers_raw": "",
        "ice_gather_timeout_ms": 3000,
        "idle_release_ms": 50,
        "allowed_origins_raw": "",
        "audio_enabled": False,
        "audio_device_name": "Lanseyaoji",
        "audio_device_index": None,
        "audio_sample_rate": 48000,
        "audio_channels": 1,
        "audio_queue_frames": 10,
        "audio_block_duration_ms": 20,
        "stream_profiles": (
            CameraProfile(640, 480, 30, "MJPG"),
            CameraProfile(640, 480, 25, "MJPG"),
        ),
        "data_dir": str(data_dir),
        "record_enabled": True,
        "record_mode": "on_demand",
        "record_segment_seconds": 30,
        "record_max_bytes": 50 * 1024 * 1024,
        "record_video_crf": 28,
        "record_video_preset": "ultrafast",
        "snapshot_quality": 85,
        "camera_fps_downgrade_ratio": 0.55,
        "camera_fps_downgrade_windows": 2,
        "version": "test",
        "pending_peer_timeout_ms": 30000,
    }
    values.update(overrides)
    return Settings(**values)


class FakeCamera:
    def __init__(self) -> None:
        self.start_calls = 0
        self.stop_calls = 0
        self.is_running = False
        self.active_profile = CameraProfile(640, 480, 30, "MJPG")
        self.configured_profile = self.active_profile
        self._frame_seq = 0

    async def start(self) -> None:
        self.start_calls += 1
        self.is_running = True

    async def stop(self) -> None:
        self.stop_calls += 1
        self.is_running = False

    def wait_for_frame(self, last_seq: int, timeout: float = 1.0):
        self._frame_seq += 1
        return self._frame_seq, np.zeros((48, 64, 3), dtype=np.uint8)

    def latest_frame(self, max_age: float = 1.0):
        return np.zeros((48, 64, 3), dtype=np.uint8)

    def stats(self) -> dict[str, object]:
        return {
            "device": "/dev/video0",
            "configured_profile": self.configured_profile.label,
            "active_profile": self.active_profile.label,
            "is_open": self.is_running,
            "frame_count": self._frame_seq,
            "measured_fps": 30.0,
            "reconnect_count": 0,
            "profile_switches": 0,
            "last_error": "",
        }


class FakeAudio:
    def __init__(self, available: bool = False) -> None:
        self.available = available
        self.is_running = False
        self.start_calls = 0
        self.stop_calls = 0
        self.created_subscriptions: list[str] = []
        self.activated_subscriptions: list[str] = []
        self.unregistered_subscriptions: list[str] = []
        self._counter = 0

    def bind_loop(self, _loop) -> None:
        return None

    async def probe(self) -> bool:
        return self.available

    async def start(self) -> bool:
        self.start_calls += 1
        self.is_running = self.available
        return self.available

    async def stop(self) -> None:
        self.stop_calls += 1
        self.is_running = False

    def create_subscription(self) -> str:
        self._counter += 1
        subscription_id = f"sub-{self._counter}"
        self.created_subscriptions.append(subscription_id)
        return subscription_id

    def activate_subscription(self, subscription_id: str) -> None:
        self.activated_subscriptions.append(subscription_id)

    def unregister_subscription(self, subscription_id: str) -> None:
        self.unregistered_subscriptions.append(subscription_id)

    async def get_chunk(self, subscription_id: str, timeout: float):
        return None

    def stats(self) -> dict[str, object]:
        return {
            "configured_name": "Lanseyaoji",
            "available": self.available,
            "is_running": self.is_running,
            "subscriptions": len(self.created_subscriptions),
            "chunks_received": 0,
            "last_error": "",
        }


class DummyPeer:
    def __init__(self) -> None:
        self.close_calls = 0
        self.connectionState = "new"
        self.iceGatheringState = "new"

    async def close(self) -> None:
        self.close_calls += 1


class DummyRecorder:
    def __init__(self, recording: bool = False, mode: str = "on_demand") -> None:
        self.is_recording = recording
        self.mode = mode
        self.enabled = True
        self.active_path = None

    def state(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "recording": self.is_recording,
            "active_name": None,
            "active_mode": None,
            "active_bytes": 0,
            "started_at": None,
            "segment_seconds": 30,
            "max_bytes": 1000,
            "recordings_bytes": 0,
            "recordings_count": 0,
            "last_error": "",
        }
