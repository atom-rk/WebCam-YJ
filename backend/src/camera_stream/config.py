from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

APP_VERSION = "0.2.0"


@dataclass(frozen=True)
class CameraProfile:
    width: int
    height: int
    fps: int
    fourcc: str = "MJPG"

    @property
    def label(self) -> str:
        return f"{self.width}x{self.height}@{self.fps}:{self.fourcc}"


def parse_profile(text: str) -> CameraProfile:
    value = text.strip()
    if not value:
        raise ValueError("empty camera profile")
    fourcc = "MJPG"
    if ":" in value:
        value, fourcc = value.rsplit(":", 1)
    if "@" in value:
        size_part, fps_part = value.split("@", 1)
    else:
        size_part, fps_part = value, "30"
    width_part, height_part = size_part.lower().split("x", 1)
    return CameraProfile(
        width=int(width_part),
        height=int(height_part),
        fps=int(fps_part),
        fourcc=fourcc.strip().upper() or "MJPG",
    )


def default_profiles(width: int, height: int, fps: int, fourcc: str) -> tuple[CameraProfile, ...]:
    profiles: list[CameraProfile] = []

    def add(w: int, h: int, f: int, cc: str) -> None:
        profile = CameraProfile(w, h, f, cc.upper())
        if profile not in profiles:
            profiles.append(profile)

    add(width, height, fps, fourcc)
    if fps > 25:
        add(width, height, 25, fourcc)
    if width > 1280 or height > 720:
        add(1280, 720, 30, fourcc)
        add(1280, 720, 25, fourcc)
    add(640, 480, 30, "MJPG")
    add(640, 480, 30, "YUYV")
    return tuple(profiles)


@dataclass(frozen=True)
class Settings:
    camera_device: str
    stream_host: str
    stream_port: int
    stream_width: int
    stream_height: int
    stream_fps: int
    stream_token: str
    ice_servers_raw: str
    ice_gather_timeout_ms: int
    idle_release_ms: int
    allowed_origins_raw: str
    audio_enabled: bool
    audio_device_name: str
    audio_device_index: int | None
    audio_sample_rate: int
    audio_channels: int
    audio_queue_frames: int
    audio_block_duration_ms: int
    stream_profiles: tuple[CameraProfile, ...] = ()
    stream_max_bitrate_kbps: int = 4000
    data_dir: str = "/var/lib/webcam-yj"
    record_enabled: bool = True
    record_mode: str = "on_demand"
    record_segment_seconds: int = 120
    record_max_bytes: int = 5 * 1024 * 1024 * 1024
    record_video_crf: int = 28
    record_video_preset: str = "veryfast"
    snapshot_quality: int = 90
    camera_fps_downgrade_ratio: float = 0.55
    camera_fps_downgrade_windows: int = 2
    version: str = APP_VERSION
    pending_peer_timeout_ms: int = 30000
    camera_init_controls_raw: str = ""

    @property
    def allowed_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.allowed_origins_raw.split(",")
            if origin.strip()
        ]

    @property
    def ice_server_urls(self) -> list[str]:
        return [value.strip() for value in self.ice_servers_raw.split(",") if value.strip()]

    @property
    def effective_profiles(self) -> tuple[CameraProfile, ...]:
        if self.stream_profiles:
            return self.stream_profiles
        return default_profiles(
            self.stream_width,
            self.stream_height,
            self.stream_fps,
            "MJPG",
        )

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)


def _load_runtime_settings(data_dir: str) -> dict:
    path = Path(data_dir) / "settings.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


@lru_cache
def get_settings() -> Settings:
    token = os.getenv("STREAM_TOKEN", "").strip()
    if not token:
        raise RuntimeError("STREAM_TOKEN must be set")

    audio_device_index_raw = os.getenv("AUDIO_DEVICE_INDEX", "").strip()
    audio_device_index = int(audio_device_index_raw) if audio_device_index_raw else None

    stream_width = int(os.getenv("STREAM_WIDTH", "1920"))
    stream_height = int(os.getenv("STREAM_HEIGHT", "1080"))
    stream_fps = int(os.getenv("STREAM_FPS", "30"))
    stream_fourcc = os.getenv("STREAM_FOURCC", "MJPG").strip().upper() or "MJPG"
    profiles_raw = os.getenv("STREAM_PROFILES", "").strip()
    if profiles_raw:
        profiles = tuple(parse_profile(item) for item in profiles_raw.split(",") if item.strip())
    else:
        profiles = default_profiles(stream_width, stream_height, stream_fps, stream_fourcc)

    record_mode = os.getenv("RECORD_MODE", "on_demand").strip().lower()
    if record_mode not in {"on_demand", "continuous"}:
        raise RuntimeError("RECORD_MODE must be on_demand or continuous")

    data_dir = os.getenv("DATA_DIR", "/var/lib/webcam-yj")
    runtime = _load_runtime_settings(data_dir)
    runtime_profile = runtime.get("video_profile")
    if isinstance(runtime_profile, str) and runtime_profile.strip():
        try:
            selected_profile = parse_profile(runtime_profile)
            if selected_profile in profiles:
                profiles = profiles[profiles.index(selected_profile):]
            else:
                profiles = tuple([selected_profile] + list(profiles))
        except ValueError:
            pass

    audio_enabled = os.getenv("AUDIO_ENABLED", "1").strip().lower() not in {"0", "false", "no"}
    if isinstance(runtime.get("audio_enabled"), bool):
        audio_enabled = runtime["audio_enabled"]

    runtime_mode = runtime.get("record_mode")
    if isinstance(runtime_mode, str) and runtime_mode.strip().lower() in {"on_demand", "continuous"}:
        record_mode = runtime_mode.strip().lower()

    record_segment_seconds = max(int(os.getenv("RECORD_SEGMENT_SECONDS", "120")), 10)
    if isinstance(runtime.get("record_segment_seconds"), int):
        record_segment_seconds = max(min(runtime["record_segment_seconds"], 3600), 10)

    record_max_bytes = max(int(os.getenv("RECORD_MAX_BYTES", str(5 * 1024 * 1024 * 1024))), 10 * 1024 * 1024)
    if isinstance(runtime.get("record_max_bytes"), int):
        record_max_bytes = max(min(runtime["record_max_bytes"], 1024 * 1024 * 1024 * 1024), 10 * 1024 * 1024)

    snapshot_quality = max(min(int(os.getenv("SNAPSHOT_QUALITY", "90")), 100), 1)
    if isinstance(runtime.get("snapshot_quality"), int):
        snapshot_quality = max(min(runtime["snapshot_quality"], 100), 1)

    return Settings(
        camera_device=os.getenv(
            "CAMERA_DEVICE",
            "/dev/v4l/by-id/usb-FCE_V03_Lanseyaoji_200901010001-video-index0",
        ),
        stream_host=os.getenv("STREAM_HOST", "127.0.0.1"),
        stream_port=int(os.getenv("STREAM_PORT", "41201")),
        stream_width=stream_width,
        stream_height=stream_height,
        stream_fps=stream_fps,
        stream_token=token,
        ice_servers_raw=os.getenv("ICE_SERVERS", ""),
        ice_gather_timeout_ms=int(os.getenv("ICE_GATHER_TIMEOUT_MS", "3000")),
        idle_release_ms=int(os.getenv("IDLE_RELEASE_MS", "5000")),
        allowed_origins_raw=os.getenv("ALLOWED_ORIGINS", ""),
        audio_enabled=audio_enabled,
        audio_device_name=os.getenv("AUDIO_DEVICE_NAME", "Lanseyaoji"),
        audio_device_index=audio_device_index,
        audio_sample_rate=int(os.getenv("AUDIO_SAMPLE_RATE", "48000")),
        audio_channels=int(os.getenv("AUDIO_CHANNELS", "1")),
        audio_queue_frames=int(os.getenv("AUDIO_QUEUE_FRAMES", "10")),
        audio_block_duration_ms=int(os.getenv("AUDIO_BLOCK_DURATION_MS", "20")),
        stream_profiles=profiles,
        stream_max_bitrate_kbps=int(os.getenv("STREAM_MAX_BITRATE_KBPS", "4000")),
        data_dir=data_dir,
        record_enabled=os.getenv("RECORD_ENABLED", "1").strip().lower() not in {"0", "false", "no"},
        record_mode=record_mode,
        record_segment_seconds=record_segment_seconds,
        record_max_bytes=record_max_bytes,
        record_video_crf=int(os.getenv("RECORD_VIDEO_CRF", "28")),
        record_video_preset=os.getenv("RECORD_VIDEO_PRESET", "ultrafast"),
        snapshot_quality=snapshot_quality,
        camera_fps_downgrade_ratio=float(os.getenv("CAMERA_FPS_DOWNGRADE_RATIO", "0.55")),
        camera_fps_downgrade_windows=int(os.getenv("CAMERA_FPS_DOWNGRADE_WINDOWS", "2")),
        version=os.getenv("APP_VERSION", APP_VERSION),
        pending_peer_timeout_ms=max(int(os.getenv("PENDING_PEER_TIMEOUT_MS", "30000")), 1000),
        camera_init_controls_raw=os.getenv("CAMERA_INIT_CONTROLS", ""),
    )
