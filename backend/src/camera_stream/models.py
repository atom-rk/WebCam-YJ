from __future__ import annotations

from pydantic import BaseModel


class OfferPayload(BaseModel):
    sdp: str
    type: str


class AnswerPayload(BaseModel):
    sdp: str
    type: str
    audio_enabled: bool
    video_enabled: bool
    ice_gathering_ms: int
    partial_candidates: bool


class HealthPayload(BaseModel):
    status: str
    camera_open: bool
    viewers: int
    pending_peers: int
    audio_available: bool
    audio_open: bool
    recording: bool = False
    record_mode: str = "on_demand"


class StreamMetaPayload(BaseModel):
    device_name: str
    width: int
    height: int
    fps: int
    fourcc: str = "MJPG"
    configured_width: int = 0
    configured_height: int = 0
    configured_fps: int = 0
    profiles: list[str] = []
    camera_open: bool = False
    audio_enabled: bool


class SnapshotCreatePayload(BaseModel):
    label: str = ""


class RecordModePayload(BaseModel):
    mode: str


class CameraControlsPayload(BaseModel):
    controls: dict[str, int] = {}
