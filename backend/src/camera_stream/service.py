from __future__ import annotations

import asyncio
import logging
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from aiortc import (
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)

from .audio import CameraAudioTrack, SharedAudioCapture
from .camera import CameraVideoTrack, SharedCameraCapture
from .config import Settings
from .controls import set_video_controls
from .models import AnswerPayload
from .recorder import RecorderManager, RecordingUnavailableError
from .snapshots import SnapshotManager

logger = logging.getLogger(__name__)


@dataclass
class PeerSession:
    id: str
    pc: RTCPeerConnection
    counted_as_viewer: bool = False
    pending: bool = True
    audio_subscription_id: str | None = None
    audio_enabled: bool = False
    pending_timeout_handle: asyncio.TimerHandle | None = None


class StreamCoordinator:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._camera = SharedCameraCapture(
            settings.camera_device,
            settings.effective_profiles,
            settings.camera_fps_downgrade_ratio,
            settings.camera_fps_downgrade_windows,
        )
        self._audio = SharedAudioCapture(
            settings.audio_device_name,
            settings.audio_device_index,
            settings.audio_sample_rate,
            settings.audio_channels,
            settings.audio_queue_frames,
            settings.audio_block_duration_ms,
        )
        self._recordings = RecorderManager(settings, self._camera, self._audio)
        self._snapshots = SnapshotManager(settings)
        self._state_lock = asyncio.Lock()
        self._media_lock = asyncio.Lock()
        self._sessions: dict[str, PeerSession] = {}
        self._active_viewers = 0
        self._pending_peers = 0
        self._release_handle: asyncio.TimerHandle | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started_at = time.time()

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._audio.bind_loop(loop)

    async def startup(self) -> None:
        init_raw = getattr(self._settings, "camera_init_controls_raw", "").strip()
        if init_raw:
            controls: dict[str, int] = {}
            for item in init_raw.split(","):
                if "=" not in item:
                    continue
                name, value_text = item.split("=", 1)
                try:
                    controls[name.strip()] = int(value_text.strip())
                except ValueError:
                    logger.warning("invalid initial camera control value: %s", item)
            if controls:
                try:
                    result = await asyncio.to_thread(
                        set_video_controls,
                        self._settings.camera_device,
                        controls,
                    )
                    if result.get("available"):
                        logger.info("applied initial camera controls: %s", controls)
                    else:
                        logger.warning("initial camera controls not applied: %s", result.get("error"))
                except Exception as exc:
                    logger.warning("failed to apply initial camera controls: %s", exc)
        if self._settings.audio_enabled:
            await self._audio.probe()
        if self._recordings.enabled and self._recordings.mode == "continuous":
            await self._ensure_media_started()
            await self._recordings.startup()

    @property
    def active_viewers(self) -> int:
        return self._active_viewers

    @property
    def pending_peers(self) -> int:
        return self._pending_peers

    @property
    def camera_open(self) -> bool:
        return self._camera.is_running

    @property
    def audio_available(self) -> bool:
        return self._settings.audio_enabled and self._audio.available

    @property
    def audio_open(self) -> bool:
        return self._audio.is_running

    @property
    def device_name(self) -> str:
        return Path(self._settings.camera_device).name

    def create_rtc_configuration(self) -> RTCConfiguration:
        if not self._settings.ice_server_urls:
            return RTCConfiguration()

        servers = [RTCIceServer(urls=[url]) for url in self._settings.ice_server_urls]
        return RTCConfiguration(iceServers=servers)

    async def handle_offer(self, offer_sdp: str, offer_type: str) -> AnswerPayload:
        if offer_type != "offer":
            raise ValueError("Only SDP offers are supported")

        if self._loop is None:
            self.bind_loop(asyncio.get_running_loop())

        pc = RTCPeerConnection(configuration=self.create_rtc_configuration())
        session = PeerSession(id=str(uuid.uuid4()), pc=pc)

        audio_started = await self._register_offer_session(session)

        gather_complete = asyncio.Event()
        answer_started_at = time.monotonic()

        @pc.on("icegatheringstatechange")
        async def on_ice_gathering_state_change() -> None:
            if pc.iceGatheringState == "complete":
                gather_complete.set()

        @pc.on("connectionstatechange")
        async def on_connection_state_change() -> None:
            state = pc.connectionState
            logger.info("peer %s connection state -> %s", session.id, state)
            if state == "connected":
                await self._mark_connected(session.id)
            elif state in {"closed", "disconnected", "failed"}:
                await self._teardown_session(session.id)

        try:
            pc.addTrack(CameraVideoTrack(self._camera))
            if audio_started:
                subscription_id = self._audio.create_subscription()
                session.audio_subscription_id = subscription_id
                session.audio_enabled = True
                pc.addTrack(CameraAudioTrack(self._audio, subscription_id))
            await pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type=offer_type))
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)
            if pc.iceGatheringState == "complete":
                gather_complete.set()

            partial_candidates = False
            try:
                await asyncio.wait_for(
                    gather_complete.wait(),
                    timeout=self._settings.ice_gather_timeout_ms / 1000,
                )
            except TimeoutError:
                partial_candidates = True

            gathering_ms = int((time.monotonic() - answer_started_at) * 1000)
            local = pc.localDescription
            if local is None:
                raise RuntimeError("Peer connection did not produce a local description")

            logger.info(
                "peer %s gathered candidates in %sms partial=%s",
                session.id,
                gathering_ms,
                partial_candidates,
            )

            return AnswerPayload(
                sdp=local.sdp,
                type=local.type,
                audio_enabled=session.audio_enabled,
                video_enabled=True,
                ice_gathering_ms=gathering_ms,
                partial_candidates=partial_candidates,
            )
        except Exception:
            await self._teardown_session(session.id)
            raise

    async def shutdown(self) -> None:
        await self._recordings.shutdown()
        async with self._state_lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._active_viewers = 0
            self._pending_peers = 0
            if self._release_handle is not None:
                self._release_handle.cancel()
                self._release_handle = None
            for session in sessions:
                if session.pending_timeout_handle is not None:
                    session.pending_timeout_handle.cancel()
                    session.pending_timeout_handle = None

        await asyncio.gather(*(session.pc.close() for session in sessions), return_exceptions=True)
        await self._camera.stop()
        await self._audio.stop()

    def health_payload(self) -> dict[str, object]:
        device_exists = Path(self._settings.camera_device).exists()
        status = "ok" if device_exists else "degraded"
        recording_state = self._recordings.state()
        return {
            "status": status,
            "camera_open": self.camera_open,
            "viewers": self.active_viewers,
            "pending_peers": self.pending_peers,
            "audio_available": self.audio_available,
            "audio_open": self.audio_open,
            "recording": recording_state["recording"],
            "record_mode": recording_state["mode"],
        }

    def stream_meta_payload(self) -> dict[str, object]:
        active = self._camera.active_profile
        configured = self._camera.configured_profile
        return {
            "device_name": self.device_name,
            "width": active.width,
            "height": active.height,
            "fps": active.fps,
            "fourcc": active.fourcc,
            "configured_width": configured.width,
            "configured_height": configured.height,
            "configured_fps": configured.fps,
            "profiles": [profile.label for profile in self._settings.effective_profiles],
            "camera_open": self.camera_open,
            "audio_enabled": self.audio_available,
        }

    async def start_recording(self, mode: str | None = None) -> dict[str, object]:
        async with self._state_lock:
            self._cancel_release_locked()
        try:
            await self._ensure_media_started()
            return await self._recordings.start(mode)
        except Exception:
            await self._schedule_release_if_idle()
            raise

    async def stop_recording(self) -> dict[str, object]:
        state = await self._recordings.stop()
        await self._schedule_release_if_idle()
        return state

    async def set_record_mode(self, mode: str) -> dict[str, object]:
        value = mode.strip().lower()
        if value not in {"on_demand", "continuous"}:
            raise ValueError("mode must be on_demand or continuous")
        async with self._state_lock:
            self._cancel_release_locked()
        try:
            if value == "continuous" or self._recordings.is_recording:
                await self._ensure_media_started()
            state = await self._recordings.set_mode(value)
            if not state["recording"]:
                await self._schedule_release_if_idle()
            return state
        except Exception:
            await self._schedule_release_if_idle()
            raise

    def recordings_state(self) -> dict[str, object]:
        return self._recordings.state()

    def list_recordings(self) -> list[dict[str, object]]:
        return self._recordings.list_recordings()

    def resolve_recording(self, name: str) -> Path:
        return self._recordings.resolve_recording(name)

    def delete_recording(self, name: str) -> None:
        self._recordings.delete_recording(name)

    async def capture_snapshot(self, label: str = "") -> dict[str, object]:
        async with self._state_lock:
            self._cancel_release_locked()
        try:
            await self._ensure_media_started()
            _seq, frame = await asyncio.to_thread(self._camera.wait_for_frame, 0, 2.0)
            return await asyncio.to_thread(self._snapshots.save_frame, frame, label)
        finally:
            await self._schedule_release_if_idle()

    def list_snapshots(self) -> list[dict[str, object]]:
        return self._snapshots.list_snapshots()

    def resolve_snapshot(self, name: str) -> Path:
        return self._snapshots.resolve(name)

    def delete_snapshot(self, name: str) -> None:
        self._snapshots.delete(name)

    def debug_status(self) -> dict[str, object]:
        data_path = Path(self._settings.data_dir)
        try:
            usage = shutil.disk_usage(data_path)
            storage = {
                "total_bytes": usage.total,
                "used_bytes": usage.used,
                "free_bytes": usage.free,
            }
        except OSError:
            storage = {"total_bytes": 0, "used_bytes": 0, "free_bytes": 0}
        recordings_state = self._recordings.state()
        snapshot_items = self._snapshots.list_snapshots()
        storage["recordings_bytes"] = recordings_state["recordings_bytes"]
        storage["snapshots_bytes"] = sum(int(item["size"]) for item in snapshot_items)
        return {
            "version": self._settings.version,
            "uptime_seconds": int(time.time() - self._started_at),
            "device": {
                "path": self._settings.camera_device,
                "name": self.device_name,
                "exists": Path(self._settings.camera_device).exists(),
            },
            "camera": self._camera.stats(),
            "audio": self._audio.stats(),
            "recordings": recordings_state,
            "snapshots": {"count": len(snapshot_items)},
            "storage": storage,
            "config": {
                "stream_host": self._settings.stream_host,
                "stream_port": self._settings.stream_port,
                "stream_profiles": [item.label for item in self._settings.effective_profiles],
                "stream_max_bitrate_kbps": self._settings.stream_max_bitrate_kbps,
                "idle_release_ms": self._settings.idle_release_ms,
                "audio_enabled": self._settings.audio_enabled,
                "audio_device_name": self._settings.audio_device_name,
                "audio_device_index": self._settings.audio_device_index,
                "record_enabled": self._settings.record_enabled,
                "record_mode": self._settings.record_mode,
                "record_segment_seconds": self._settings.record_segment_seconds,
                "record_max_bytes": self._settings.record_max_bytes,
                "record_video_crf": self._settings.record_video_crf,
                "record_video_preset": self._settings.record_video_preset,
                "snapshot_quality": self._settings.snapshot_quality,
                "data_dir": self._settings.data_dir,
            },
        }

    async def _ensure_media_started(self) -> None:
        async with self._media_lock:
            await self._camera.start()
            if self.audio_available and not self._audio.is_running:
                started = await self._audio.start()
                if not started:
                    logger.warning("audio could not be started, continuing with video only")

    async def _schedule_release_if_idle(self) -> None:
        async with self._state_lock:
            if (
                self._active_viewers == 0
                and self._pending_peers == 0
                and not self._recordings.is_recording
            ):
                self._schedule_release_locked()

    async def _register_offer_session(self, session: PeerSession) -> bool:
        async with self._state_lock:
            self._cancel_release_locked()
            self._sessions[session.id] = session
            self._pending_peers += 1
            if self._loop is not None and session.pending_timeout_handle is None:
                session.pending_timeout_handle = self._loop.call_later(
                    self._settings.pending_peer_timeout_ms / 1000,
                    lambda session_id=session.id: self._loop.create_task(self._pending_peer_timeout(session_id)),
                )
        await self._ensure_media_started()
        audio_started = self.audio_available and self._audio.is_running
        if self.audio_available and not audio_started:
            logger.warning("audio capture could not be started for peer %s, continuing with video only", session.id)
        return audio_started

    async def _mark_connected(self, session_id: str) -> None:
        async with self._state_lock:
            session = self._sessions.get(session_id)
            if session is None:
                return

            self._cancel_release_locked()

            if session.pending:
                session.pending = False
                self._pending_peers = max(self._pending_peers - 1, 0)
                if session.pending_timeout_handle is not None:
                    session.pending_timeout_handle.cancel()
                    session.pending_timeout_handle = None

            if not session.counted_as_viewer:
                session.counted_as_viewer = True
                self._active_viewers += 1

            if session.audio_subscription_id is not None:
                self._audio.activate_subscription(session.audio_subscription_id)

    async def _pending_peer_timeout(self, session_id: str) -> None:
        async with self._state_lock:
            session = self._sessions.get(session_id)
            if session is None or not session.pending:
                return
        logger.warning("peer %s timed out while pending; tearing down stale connection", session_id)
        await self._teardown_session(session_id)

    async def _teardown_session(self, session_id: str) -> None:
        pc = None
        audio_subscription_id = None
        async with self._state_lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                return

            pc = session.pc
            audio_subscription_id = session.audio_subscription_id
            if session.pending_timeout_handle is not None:
                session.pending_timeout_handle.cancel()
                session.pending_timeout_handle = None
            if session.pending:
                session.pending = False
                self._pending_peers = max(self._pending_peers - 1, 0)

            if session.counted_as_viewer:
                session.counted_as_viewer = False
                self._active_viewers = max(self._active_viewers - 1, 0)

            if (
                self._active_viewers == 0
                and self._pending_peers == 0
                and not self._recordings.is_recording
            ):
                self._schedule_release_locked()

        if audio_subscription_id is not None:
            self._audio.unregister_subscription(audio_subscription_id)

        await pc.close()

    def _schedule_release_locked(self) -> None:
        if self._loop is None or self._release_handle is not None:
            return

        self._release_handle = self._loop.call_later(
            self._settings.idle_release_ms / 1000,
            lambda: self._loop.create_task(self._release_if_idle()),
        )

    def _cancel_release_locked(self) -> None:
        if self._release_handle is not None:
            self._release_handle.cancel()
            self._release_handle = None

    async def _release_if_idle(self) -> None:
        async with self._state_lock:
            self._release_handle = None
            if (
                self._active_viewers != 0
                or self._pending_peers != 0
                or self._recordings.is_recording
            ):
                return

        await self._camera.stop()
        await self._audio.stop()
