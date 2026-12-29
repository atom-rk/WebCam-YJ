from __future__ import annotations

import asyncio
import importlib
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

import av
from aiortc import AudioStreamTrack
from aiortc.mediastreams import AUDIO_PTIME, MediaStreamError

logger = logging.getLogger(__name__)

_SUBSCRIPTION_CLOSED = object()


class AudioUnavailableError(RuntimeError):
    """Raised when audio capture is unavailable for a subscriber."""


@dataclass(frozen=True)
class AudioChunk:
    payload: bytes
    samples: int


@dataclass
class AudioSubscription:
    id: str
    queue: asyncio.Queue[AudioChunk | object]
    active: bool = False
    closed: bool = False


@dataclass(frozen=True)
class ResolvedAudioDevice:
    index: int
    name: str


class SharedAudioCapture:
    def __init__(
        self,
        device_name: str,
        device_index: int | None,
        sample_rate: int,
        channels: int,
        queue_frames: int,
        block_duration_ms: int,
    ) -> None:
        self._device_name = device_name
        self._device_index = device_index
        self._sample_rate = sample_rate
        self._channels = channels
        self._queue_frames = queue_frames
        self._frame_samples = max(int(round(sample_rate * (block_duration_ms / 1000))), 1)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._stream: Any | None = None
        self._subscriptions: dict[str, AudioSubscription] = {}
        self._available = False
        self._resolved_device: ResolvedAudioDevice | None = None
        self._sounddevice: Any | None = None
        self._chunks_received = 0
        self._status_count = 0
        self._started_at = 0.0
        self._last_error = ""

    @property
    def available(self) -> bool:
        return self._available

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._stream is not None and bool(getattr(self._stream, "active", False))

    @property
    def frame_samples(self) -> int:
        return self._frame_samples

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def channels(self) -> int:
        return self._channels

    @property
    def resolved_device(self) -> ResolvedAudioDevice | None:
        return self._resolved_device

    def stats(self) -> dict[str, object]:
        with self._lock:
            subscriptions = len(self._subscriptions)
            running = self._stream is not None and bool(getattr(self._stream, "active", False))
        return {
            "configured_name": self._device_name,
            "configured_index": self._device_index,
            "resolved_device": (
                {"index": self._resolved_device.index, "name": self._resolved_device.name}
                if self._resolved_device is not None
                else None
            ),
            "available": self._available,
            "is_running": running,
            "sample_rate": self._sample_rate,
            "channels": self._channels,
            "frame_samples": self._frame_samples,
            "subscriptions": subscriptions,
            "chunks_received": self._chunks_received,
            "status_count": self._status_count,
            "started_at": self._started_at,
            "last_error": self._last_error,
        }

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def probe(self) -> bool:
        self._available = await asyncio.to_thread(self._probe_blocking)
        return self._available

    async def start(self) -> bool:
        if not self._available:
            return False
        return await asyncio.to_thread(self._start_blocking)

    async def stop(self) -> None:
        await asyncio.to_thread(self._stop_blocking)

    def create_subscription(self) -> str:
        subscription = AudioSubscription(
            id=str(uuid.uuid4()),
            queue=asyncio.Queue(maxsize=self._queue_frames),
        )
        with self._lock:
            self._subscriptions[subscription.id] = subscription
        return subscription.id

    def activate_subscription(self, subscription_id: str) -> None:
        with self._lock:
            subscription = self._subscriptions.get(subscription_id)
            if subscription is not None and not subscription.closed:
                subscription.active = True

    def unregister_subscription(self, subscription_id: str) -> None:
        queue: asyncio.Queue[AudioChunk | object] | None = None
        with self._lock:
            subscription = self._subscriptions.pop(subscription_id, None)
            if subscription is None:
                return
            subscription.closed = True
            queue = subscription.queue

        self._queue_close_signal(queue)

    async def get_chunk(self, subscription_id: str, timeout: float) -> AudioChunk | None:
        while True:
            with self._lock:
                subscription = self._subscriptions.get(subscription_id)

            if subscription is None or subscription.closed:
                raise AudioUnavailableError("Audio subscription closed")

            if not subscription.active:
                await asyncio.sleep(timeout)
                return None

            try:
                item = await asyncio.wait_for(subscription.queue.get(), timeout=timeout)
            except TimeoutError:
                return None

            if item is _SUBSCRIPTION_CLOSED:
                raise AudioUnavailableError("Audio subscription closed")

            return item

    def _probe_blocking(self) -> bool:
        sounddevice = self._get_sounddevice()
        if sounddevice is None:
            self._last_error = "sounddevice is not installed"
            logger.warning("audio probe skipped because sounddevice is not installed")
            return False

        device = self._resolve_device(sounddevice)
        if device is None:
            self._last_error = f"no matching audio input device found for {self._device_name}"
            return False

        try:
            with sounddevice.InputStream(
                device=device.index,
                samplerate=self._sample_rate,
                channels=self._channels,
                dtype="int16",
                blocksize=self._frame_samples,
            ):
                pass
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning(
                "audio probe failed for %s (index=%s): %s",
                device.name,
                device.index,
                exc,
            )
            return False

        self._resolved_device = device
        self._last_error = ""
        logger.info("audio probe succeeded for %s (index=%s)", device.name, device.index)
        return True

    def _start_blocking(self) -> bool:
        sounddevice = self._get_sounddevice()
        if sounddevice is None:
            self._last_error = "sounddevice is not installed"
            return False

        with self._lock:
            if self._stream is not None and bool(getattr(self._stream, "active", False)):
                return True

        device = self._resolved_device or self._resolve_device(sounddevice)
        if device is None:
            self._last_error = f"no matching audio input device found for {self._device_name}"
            return False

        stream = None
        try:
            stream = sounddevice.InputStream(
                device=device.index,
                samplerate=self._sample_rate,
                channels=self._channels,
                dtype="int16",
                blocksize=self._frame_samples,
                callback=self._audio_callback,
            )
            stream.start()
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning(
                "unable to start audio device %s (index=%s): %s",
                device.name,
                device.index,
                exc,
            )
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            return False

        with self._lock:
            self._stream = stream
            self._stop_event.clear()
            self._resolved_device = device
            self._started_at = time.time()
            self._last_error = ""

        logger.info("audio capture started for %s (index=%s)", device.name, device.index)
        return True

    def _stop_blocking(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            self._stop_event.set()

        if stream is None:
            return

        try:
            if bool(getattr(stream, "active", False)):
                stream.stop()
        except Exception as exc:
            logger.debug("audio stream stop raised: %s", exc)
        finally:
            try:
                stream.close()
            except Exception as exc:
                logger.debug("audio stream close raised: %s", exc)

    def _audio_callback(self, indata, frames: int, _time_info, status) -> None:
        if self._stop_event.is_set() or self._loop is None:
            return

        self._chunks_received += 1
        if status:
            self._status_count += 1
            logger.warning("audio callback status for %s: %s", self._device_name, status)

        chunk = AudioChunk(payload=indata.copy().tobytes(), samples=frames)
        self._broadcast_chunk(chunk)

    def _broadcast_chunk(self, chunk: AudioChunk) -> None:
        if self._loop is None:
            return

        with self._lock:
            subscription_ids = [
                subscription_id
                for subscription_id, subscription in self._subscriptions.items()
                if subscription.active and not subscription.closed
            ]

        for subscription_id in subscription_ids:
            self._loop.call_soon_threadsafe(self._deliver_chunk, subscription_id, chunk)

    def _deliver_chunk(self, subscription_id: str, chunk: AudioChunk) -> None:
        with self._lock:
            subscription = self._subscriptions.get(subscription_id)

        if subscription is None or subscription.closed or not subscription.active:
            return

        while subscription.queue.full():
            try:
                subscription.queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        try:
            subscription.queue.put_nowait(chunk)
        except asyncio.QueueFull:
            logger.debug("dropping audio frame for subscription %s", subscription_id)

    def _queue_close_signal(self, queue: asyncio.Queue[AudioChunk | object] | None) -> None:
        if queue is None:
            return

        try:
            queue.put_nowait(_SUBSCRIPTION_CLOSED)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(_SUBSCRIPTION_CLOSED)
            except asyncio.QueueFull:
                pass

    def _get_sounddevice(self):
        if self._sounddevice is not None:
            return self._sounddevice
        try:
            self._sounddevice = importlib.import_module("sounddevice")
        except ModuleNotFoundError:
            self._sounddevice = None
        return self._sounddevice

    def _resolve_device(self, sounddevice) -> ResolvedAudioDevice | None:
        try:
            if self._device_index is not None:
                info = sounddevice.query_devices(self._device_index)
                if int(info.get("max_input_channels", 0)) <= 0:
                    logger.warning(
                        "configured audio device index %s has no input channels",
                        self._device_index,
                    )
                    return None
                return ResolvedAudioDevice(
                    index=self._device_index,
                    name=str(info.get("name", self._device_index)),
                )

            target = self._device_name.strip().lower()
            for index, info in enumerate(sounddevice.query_devices()):
                name = str(info.get("name", ""))
                max_input = int(info.get("max_input_channels", 0))
                if max_input > 0 and target in name.lower():
                    return ResolvedAudioDevice(index=index, name=name)
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning("failed to resolve audio input device: %s", exc)
            return None

        logger.warning("no matching audio input device found for %r", self._device_name)
        return None


class CameraAudioTrack(AudioStreamTrack):
    def __init__(
        self,
        capture: SharedAudioCapture,
        subscription_id: str,
    ) -> None:
        super().__init__()
        self._capture = capture
        self._subscription_id = subscription_id
        self._sample_rate = capture.sample_rate
        self._channels = capture.channels
        self._layout = "mono" if self._channels == 1 else "stereo"
        self._samples_per_frame = capture.frame_samples
        self._frame_timeout = AUDIO_PTIME * 2

    async def recv(self) -> av.AudioFrame:
        if self.readyState != "live":
            raise MediaStreamError

        if hasattr(self, "_timestamp"):
            self._timestamp += self._samples_per_frame
            wait = self._start + (self._timestamp / self._sample_rate) - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
        else:
            self._start = time.time()
            self._timestamp = 0

        try:
            chunk = await self._capture.get_chunk(self._subscription_id, timeout=self._frame_timeout)
        except AudioUnavailableError as exc:
            self.stop()
            raise MediaStreamError from exc

        if chunk is None:
            return self._build_silence_frame(self._samples_per_frame)

        return self._build_audio_frame(chunk.payload, chunk.samples)

    def _build_audio_frame(self, payload: bytes, samples: int) -> av.AudioFrame:
        frame = av.AudioFrame(format="s16", layout=self._layout, samples=samples)
        frame.planes[0].update(payload)
        frame.pts = self._timestamp
        frame.sample_rate = self._sample_rate
        frame.time_base = Fraction(1, self._sample_rate)
        return frame

    def _build_silence_frame(self, samples: int) -> av.AudioFrame:
        frame = av.AudioFrame(format="s16", layout=self._layout, samples=samples)
        for plane in frame.planes:
            plane.update(bytes(plane.buffer_size))
        frame.pts = self._timestamp
        frame.sample_rate = self._sample_rate
        frame.time_base = Fraction(1, self._sample_rate)
        return frame
