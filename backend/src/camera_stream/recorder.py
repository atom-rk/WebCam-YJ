from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import av

from .audio import AudioUnavailableError, SharedAudioCapture
from .camera import CameraUnavailableError, SharedCameraCapture
from .config import Settings

logger = logging.getLogger(__name__)

VIDEO_TIME_BASE = Fraction(1, 90000)


def is_safe_media_name(name: str, suffix: str) -> bool:
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    if Path(name).name != name:
        return False
    return name.endswith(suffix)


class RecordingUnavailableError(RuntimeError):
    def __init__(self, unavailable: str) -> None:
        self.unavailable = unavailable
        super().__init__(unavailable)


class SegmentRecorder:
    def __init__(
        self,
        path: Path,
        width: int,
        height: int,
        fps: int,
        crf: int,
        preset: str,
        audio_sample_rate: int,
        audio_channels: int,
        start_mono: float,
        audio_enabled: bool,
    ) -> None:
        self.path = path
        self.width = width
        self.height = height
        self.fps = fps
        self.crf = crf
        self.preset = preset
        self.audio_sample_rate = audio_sample_rate
        self.audio_channels = audio_channels
        self.layout = "mono" if audio_channels == 1 else "stereo"
        self.start_mono = start_mono
        self.audio_enabled = audio_enabled

        self._queue: queue.Queue = queue.Queue(maxsize=max(fps * 2, 30))
        self._thread: threading.Thread | None = None
        self._dropped_video = 0
        self._dropped_audio = 0
        self._counter_lock = threading.Lock()
        self.frames_written = 0
        self.audio_chunks_written = 0
        self.packets_muxed = 0
        self.error: str | None = None
        self.finished_at: float | None = None
        self.duration_seconds = 0.0
        self._last_video_pts = -1

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def dropped_frames(self) -> int:
        with self._counter_lock:
            return self._dropped_video + self._dropped_audio

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(
            target=self._run,
            name="recording-writer",
            daemon=True,
        )
        self._thread.start()

    def put_video(self, frame, timestamp: float) -> None:
        try:
            self._queue.put_nowait((0, frame, timestamp))
        except queue.Full:
            with self._counter_lock:
                self._dropped_video += 1

    def put_audio(self, payload: bytes, samples: int, timestamp: float) -> None:
        try:
            self._queue.put_nowait((1, payload, samples, timestamp))
        except queue.Full:
            with self._counter_lock:
                self._dropped_audio += 1

    def finish(self, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + 5.0
        while self.is_alive and time.monotonic() < deadline:
            try:
                self._queue.put(None, timeout=0.1)
                break
            except queue.Full:
                time.sleep(0.05)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                self.error = self.error or "recording writer did not stop in time"

    def _mux_packet(self, container, packet, tag: str) -> None:
        try:
            container.mux(packet)
        except Exception as exc:
            raise RuntimeError(
                tag
                + " mux failed: pts=" + str(packet.pts)
                + " dts=" + str(packet.dts)
                + " packet_tb=" + str(packet.time_base)
                + " stream_tb=" + str(packet.stream.time_base)
                + " stream=" + str(packet.stream.type)
                + " last_video_pts=" + str(self._last_video_pts)
                + " size=" + str(packet.size)
            ) from exc

    def _run(self) -> None:
        container = None
        vstream = None
        astream = None
        resampler = None
        input_audio_samples = 0
        audio_out_samples = 0
        try:
            container = av.open(str(self.path), mode="w", format="mp4")
            vstream = container.add_stream("libx264", rate=self.fps)
            vstream.width = self.width
            vstream.height = self.height
            vstream.pix_fmt = "yuv420p"
            vstream.options = {
                "preset": self.preset,
                "tune": "zerolatency",
                "crf": str(self.crf),
                "g": str(max(self.fps * 2, 30)),
                "bframes": "0",
            }
            vstream.time_base = VIDEO_TIME_BASE

            if self.audio_enabled:
                astream = container.add_stream("aac", rate=self.audio_sample_rate)
                astream.layout = self.layout
                astream.bit_rate = 64000
                resampler = av.AudioResampler(
                    format=astream.codec_context.format.name,
                    layout=self.layout,
                    rate=self.audio_sample_rate,
                )

            while True:
                item = self._queue.get()
                if item is None:
                    break
                if item[0] == 0:
                    _, frame, timestamp = item
                    video_frame = av.VideoFrame.from_ndarray(frame, format="bgr24")
                    video_frame = video_frame.reformat(format="yuv420p")
                    step = max(int(round(90000 / max(self.fps, 1))), 1)
                    pts = self.frames_written * step
                    if pts <= self._last_video_pts:
                        pts = self._last_video_pts + step
                    self._last_video_pts = pts
                    video_frame.pts = pts
                    video_frame.time_base = VIDEO_TIME_BASE
                    for packet in vstream.encode(video_frame):
                        self._mux_packet(container, packet, "video")
                        self.packets_muxed += 1
                    self.frames_written += 1
                    self.duration_seconds = max(self.duration_seconds, pts / 90000.0)
                else:
                    _, payload, samples, timestamp = item
                    if astream is None or resampler is None:
                        continue
                    audio_frame = av.AudioFrame(format="s16", layout=self.layout, samples=samples)
                    audio_frame.planes[0].update(payload)
                    audio_frame.sample_rate = self.audio_sample_rate
                    audio_frame.time_base = Fraction(1, self.audio_sample_rate)
                    audio_frame.pts = input_audio_samples
                    input_audio_samples += samples
                    for resampled in resampler.resample(audio_frame):
                        resampled.pts = audio_out_samples
                        audio_out_samples += resampled.samples
                        resampled.time_base = Fraction(1, self.audio_sample_rate)
                        for packet in astream.encode(resampled):
                            self._mux_packet(container, packet, "audio")
                            self.packets_muxed += 1
                    self.audio_chunks_written += 1

            if vstream is not None:
                for packet in vstream.encode(None):
                    self._mux_packet(container, packet, "video-flush")
                    self.packets_muxed += 1
            if astream is not None:
                for packet in astream.encode(None):
                    self._mux_packet(container, packet, "audio-flush")
                    self.packets_muxed += 1
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            logger.exception("recording writer failed for %s", self.path)
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception as exc:
                    self.error = self.error or f"close failed: {exc}"
            self.finished_at = time.time()


class RecorderManager:
    def __init__(
        self,
        settings: Settings,
        camera: SharedCameraCapture,
        audio: SharedAudioCapture,
    ) -> None:
        self._settings = settings
        self._camera = camera
        self._audio = audio
        self._dir = settings.data_path / "recordings"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._mode = settings.record_mode if settings.record_enabled else "on_demand"
        self._session_task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._active_segment: SegmentRecorder | None = None
        self._active_name: str | None = None
        self._active_started_at: float | None = None
        self._active_mode: str | None = None
        self._last_error: str = ""

    @property
    def enabled(self) -> bool:
        return self._settings.record_enabled

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_recording(self) -> bool:
        return self._session_task is not None and not self._session_task.done()

    @property
    def active_path(self) -> Path | None:
        if self._active_name is None:
            return None
        return self._dir / self._active_name

    def _total_recordings_bytes(self) -> int:
        total = 0
        for path in self._dir.glob("*.mp4"):
            try:
                total += path.stat().st_size
            except OSError:
                continue
        return total

    def state(self) -> dict[str, object]:
        active_size = 0
        if self.active_path is not None:
            try:
                active_size = self.active_path.stat().st_size
            except OSError:
                active_size = 0
        return {
            "enabled": self.enabled,
            "mode": self._mode,
            "recording": self.is_recording,
            "active_name": self._active_name if self.is_recording else None,
            "active_mode": self._active_mode if self.is_recording else None,
            "active_bytes": active_size,
            "started_at": self._active_started_at if self.is_recording else None,
            "segment_seconds": self._settings.record_segment_seconds if self.enabled else 0,
            "max_bytes": self._settings.record_max_bytes if self.enabled else 0,
            "recordings_bytes": self._total_recordings_bytes(),
            "recordings_count": len(list(self._dir.glob("*.mp4"))),
            "last_error": self._last_error,
        }

    def list_recordings(self) -> list[dict[str, object]]:
        items = []
        for path in self._dir.glob("*.mp4"):
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(
                {
                    "name": path.name,
                    "size": stat.st_size,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                    "active": self.is_recording and path.name == self._active_name,
                }
            )
        items.sort(key=lambda item: str(item["created_at"]), reverse=True)
        return items

    def resolve_recording(self, name: str) -> Path:
        if not is_safe_media_name(name, ".mp4"):
            raise ValueError("invalid recording name")
        path = self._dir / name
        if not path.is_file():
            raise FileNotFoundError(name)
        return path

    def delete_recording(self, name: str) -> None:
        if not is_safe_media_name(name, ".mp4"):
            raise ValueError("invalid recording name")
        if self.is_recording and name == self._active_name:
            raise RuntimeError("cannot delete the active recording")
        path = self._dir / name
        if not path.is_file():
            raise FileNotFoundError(name)
        path.unlink()

    async def start(self, mode: str | None = None) -> dict[str, object]:
        if not self.enabled:
            raise RecordingUnavailableError("recording is disabled")
        chosen = (mode or self._mode).strip().lower()
        if chosen not in {"on_demand", "continuous"}:
            raise ValueError("mode must be on_demand or continuous")
        self._mode = chosen
        if self.is_recording:
            return self.state()
        self._stop_event = asyncio.Event()
        self._last_error = ""
        self._session_task = asyncio.create_task(self._run_session(chosen))
        await asyncio.sleep(0)
        return self.state()

    async def stop(self) -> dict[str, object]:
        task = self._session_task
        if task is None:
            return self.state()
        if self._stop_event is not None:
            self._stop_event.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=20.0)
        except TimeoutError:
            self._last_error = "recording session stop timed out"
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        except asyncio.CancelledError:
            pass
        self._session_task = None
        self._stop_event = None
        self._active_segment = None
        self._active_name = None
        self._active_mode = None
        self._active_started_at = None
        return self.state()

    async def set_mode(self, mode: str) -> dict[str, object]:
        value = mode.strip().lower()
        if value not in {"on_demand", "continuous"}:
            raise ValueError("mode must be on_demand or continuous")
        if value == self._mode:
            if value == "on_demand" and self.is_recording and self._active_mode == "continuous":
                await self.stop()
            return self.state()
        await self.stop()
        self._mode = value
        if self.enabled and value == "continuous":
            await self.start("continuous")
        return self.state()

    async def startup(self) -> None:
        if not self.enabled:
            return
        if self._mode == "continuous":
            await self.start("continuous")

    async def shutdown(self) -> None:
        await self.stop()

    async def _run_session(self, mode: str) -> None:
        try:
            while True:
                segment, audio_subscription_id = self._create_segment(mode)
                self._active_segment = segment
                self._active_mode = mode
                self._active_name = segment.path.name
                self._active_started_at = time.time()
                stop_event = self._stop_event
                if stop_event is None:
                    stop_event = asyncio.Event()
                    self._stop_event = stop_event

                tasks = self._start_pumps(segment, audio_subscription_id)
                deadline = (
                    asyncio.get_running_loop().time() + self._settings.record_segment_seconds
                    if mode == "continuous"
                    else None
                )
                try:
                    while True:
                        if stop_event.is_set():
                            break
                        if segment.error:
                            self._last_error = segment.error
                            logger.warning("stopping recording after writer error: %s", segment.error)
                            break
                        if deadline is not None:
                            remaining = deadline - asyncio.get_running_loop().time()
                            if remaining <= 0:
                                break
                            try:
                                await asyncio.wait_for(stop_event.wait(), timeout=min(remaining, 1.0))
                            except TimeoutError:
                                continue
                        else:
                            try:
                                await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                            except TimeoutError:
                                continue
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    if audio_subscription_id is not None:
                        self._audio.unregister_subscription(audio_subscription_id)
                    await asyncio.to_thread(segment.finish)
                    if segment.error:
                        self._last_error = segment.error
                    self._active_segment = None
                    self._active_name = None
                    self._active_mode = None
                    self._active_started_at = None
                    self._prune_recordings()
                    logger.info(
                        "recording segment finished: %s frames=%s audio_chunks=%s dropped=%s error=%s",
                        segment.path.name,
                        segment.frames_written,
                        segment.audio_chunks_written,
                        segment.dropped_frames,
                        segment.error,
                    )

                if stop_event.is_set() or segment.error:
                    break
                if mode != "continuous":
                    break
        finally:
            self._active_segment = None
            self._active_name = None
            self._active_mode = None
            self._active_started_at = None

    def _create_segment(self, mode: str) -> tuple[SegmentRecorder, str | None]:
        profile = self._camera.active_profile
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        token = uuid.uuid4().hex[:6]
        suffix = "manual" if mode == "on_demand" else "cont"
        filename = f"{stamp}-{suffix}-{token}.mp4"
        path = self._dir / filename
        audio_enabled = self._settings.audio_enabled and self._audio.is_running
        subscription_id = None
        if audio_enabled:
            subscription_id = self._audio.create_subscription()
            self._audio.activate_subscription(subscription_id)
        segment = SegmentRecorder(
            path=path,
            width=profile.width,
            height=profile.height,
            fps=profile.fps,
            crf=self._settings.record_video_crf,
            preset=self._settings.record_video_preset,
            audio_sample_rate=self._settings.audio_sample_rate,
            audio_channels=self._settings.audio_channels,
            start_mono=time.monotonic(),
            audio_enabled=audio_enabled,
        )
        segment.start()
        logger.info(
            "recording started: %s (%sx%s@%s audio=%s)",
            path.name,
            profile.width,
            profile.height,
            profile.fps,
            audio_enabled,
        )
        return segment, subscription_id

    def _start_pumps(self, segment: SegmentRecorder, audio_subscription_id: str | None) -> list[asyncio.Task]:
        tasks = [asyncio.create_task(self._pump_video(segment))]
        if audio_subscription_id is not None:
            tasks.append(asyncio.create_task(self._pump_audio(segment, audio_subscription_id)))
        return tasks

    async def _pump_video(self, segment: SegmentRecorder) -> None:
        last_seq = 0
        while True:
            try:
                seq, frame = await asyncio.to_thread(self._camera.wait_for_frame, last_seq, 0.5)
            except CameraUnavailableError:
                await asyncio.sleep(0.05)
                continue
            last_seq = seq
            segment.put_video(frame, time.monotonic())

    async def _pump_audio(self, segment: SegmentRecorder, subscription_id: str) -> None:
        while True:
            try:
                chunk = await self._audio.get_chunk(subscription_id, timeout=0.2)
            except AudioUnavailableError:
                return
            except asyncio.CancelledError:
                raise
            if chunk is not None:
                segment.put_audio(chunk.payload, chunk.samples, time.monotonic())

    def _prune_recordings(self) -> None:
        max_bytes = self._settings.record_max_bytes
        active = self._active_name
        files = []
        for path in self._dir.glob("*.mp4"):
            if active is not None and path.name == active:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size <= 0:
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            files.append((stat.st_mtime, stat.st_size, path))
        total = self._total_recordings_bytes()
        files.sort(key=lambda item: item[0])
        for _mtime, size, path in files:
            if total <= max_bytes:
                break
            try:
                path.unlink()
                total -= size
                logger.info("pruned old recording %s (%s bytes) due to quota", path.name, size)
            except OSError as exc:
                logger.warning("failed to prune recording %s: %s", path.name, exc)
