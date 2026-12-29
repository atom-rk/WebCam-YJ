from __future__ import annotations

import asyncio
import logging
import threading
import time
from fractions import Fraction
from typing import Sequence

import av
import cv2
from aiortc import VideoStreamTrack

from .config import CameraProfile

logger = logging.getLogger(__name__)


class CameraUnavailableError(RuntimeError):
    """Raised when the webcam cannot be opened."""


class SharedCameraCapture:
    def __init__(
        self,
        device: str,
        profiles: Sequence[CameraProfile],
        fps_downgrade_ratio: float = 0.55,
        fps_downgrade_windows: int = 2,
    ) -> None:
        if not profiles:
            raise ValueError("At least one camera profile is required")
        self._device = device
        self._profiles = tuple(profiles)
        self._fps_downgrade_ratio = max(min(fps_downgrade_ratio, 0.95), 0.1)
        self._fps_downgrade_windows = max(fps_downgrade_windows, 1)
        self._capture: cv2.VideoCapture | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._latest_frame = None
        self._frame_seq = 0
        self._profile_index = 0
        self._measured_fps = 0.0
        self._frame_count = 0
        self._reconnect_count = 0
        self._profile_switches = 0
        self._last_error = ""
        self._last_frame_at = 0.0
        self._started_at = 0.0

    @property
    def configured_profile(self) -> CameraProfile:
        return self._profiles[0]

    @property
    def active_profile(self) -> CameraProfile:
        with self._lock:
            return self._profiles[self._profile_index]

    @property
    def fps(self) -> int:
        return self.active_profile.fps

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._capture is not None and self._capture.isOpened()

    def stats(self) -> dict[str, object]:
        with self._lock:
            profile = self._profiles[self._profile_index]
            now = time.time()
            return {
                "device": self._device,
                "configured_profile": self._profiles[0].label,
                "active_profile": profile.label,
                "profile_index": self._profile_index,
                "profiles": [item.label for item in self._profiles],
                "is_open": self._capture is not None and self._capture.isOpened(),
                "frame_count": self._frame_count,
                "frame_seq": self._frame_seq,
                "measured_fps": self._measured_fps,
                "reconnect_count": self._reconnect_count,
                "profile_switches": self._profile_switches,
                "last_error": self._last_error,
                "last_frame_age_ms": int((now - self._last_frame_at) * 1000) if self._last_frame_at else None,
                "started_at": self._started_at,
            }

    async def start(self) -> None:
        await asyncio.to_thread(self._start_blocking)

    async def stop(self) -> None:
        await asyncio.to_thread(self._stop_blocking)

    def wait_for_frame(self, last_seq: int, timeout: float = 1.0):
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._frame_seq <= last_seq and not self._stop_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CameraUnavailableError("Timed out waiting for a fresh camera frame")
                self._condition.wait(timeout=remaining)

            if self._latest_frame is None or self._frame_seq <= last_seq:
                raise CameraUnavailableError("No frame available from camera")

            return self._frame_seq, self._latest_frame.copy()

    def latest_frame(self, max_age: float = 1.0):
        with self._condition:
            if self._latest_frame is None:
                return None
            if self._last_frame_at and (time.time() - self._last_frame_at) > max_age:
                return None
            return self._latest_frame.copy()

    def _start_blocking(self) -> None:
        with self._lock:
            if self._capture is not None and self._capture.isOpened():
                return

            self._stop_event.clear()
            self._last_error = ""
            self._reconnect_count = 0
            self._profile_switches = 0
            self._measured_fps = 0.0
            self._frame_count = 0
            self._profile_index = 0
            self._capture = None
            self._latest_frame = None

            for index in range(len(self._profiles)):
                capture, frame = self._open_capture(self._profiles[index])
                if capture is None:
                    continue
                self._profile_index = index
                self._capture = capture
                if frame is not None:
                    self._latest_frame = frame
                    self._frame_seq += 1
                    self._frame_count += 1
                    self._last_frame_at = time.time()
                logger.info(
                    "camera device %s opened with profile %s",
                    self._device,
                    self._profiles[index].label,
                )
                break

            if self._capture is None:
                raise CameraUnavailableError(
                    f"Unable to open camera device: {self._device}: {self._last_error or 'no supported profile'}"
                )

            self._started_at = time.time()
            self._thread = threading.Thread(
                target=self._capture_loop,
                name="camera-capture",
                daemon=True,
            )
            self._thread.start()

    def _stop_blocking(self) -> None:
        thread = None
        with self._lock:
            if self._capture is None and self._thread is None:
                return
            self._stop_event.set()
            thread = self._thread
            self._condition.notify_all()

        if thread is not None:
            thread.join(timeout=2)

        with self._lock:
            if self._capture is not None:
                self._capture.release()
            self._capture = None
            self._thread = None
            self._latest_frame = None
            self._profile_index = 0
            self._measured_fps = 0.0
            self._condition.notify_all()

    def _capture_loop(self) -> None:
        fps_window_start = time.monotonic()
        frames_in_window = 0
        slow_windows = 0

        while not self._stop_event.is_set():
            with self._lock:
                capture = self._capture

            if capture is None or not capture.isOpened():
                if not self._reopen_capture():
                    time.sleep(0.2)
                else:
                    fps_window_start = time.monotonic()
                    frames_in_window = 0
                    slow_windows = 0
                continue

            try:
                ok, frame = capture.read()
            except Exception as exc:
                ok = False
                frame = None
                with self._lock:
                    self._last_error = str(exc)

            now = time.monotonic()
            if not ok or frame is None:
                logger.warning("camera read failed for %s, attempting reopen", self._device)
                with self._condition:
                    self._last_error = "camera read failed; attempting reopen"
                    self._reconnect_count += 1
                    if self._capture is not None:
                        self._capture.release()
                    self._capture = None
                    self._latest_frame = None
                    self._condition.notify_all()
                time.sleep(0.2)
                continue

            downgraded = False
            with self._condition:
                self._latest_frame = frame
                self._frame_seq += 1
                self._frame_count += 1
                self._last_frame_at = time.time()
                self._condition.notify_all()

                frames_in_window += 1
                elapsed = now - fps_window_start
                if elapsed >= 3.0:
                    measured = frames_in_window / elapsed
                    self._measured_fps = round(measured, 2)
                    profile = self._profiles[self._profile_index]
                    if measured < profile.fps * self._fps_downgrade_ratio:
                        slow_windows += 1
                    else:
                        slow_windows = 0

                    if (
                        slow_windows >= self._fps_downgrade_windows
                        and self._profile_index + 1 < len(self._profiles)
                    ):
                        old_profile = profile
                        self._profile_index += 1
                        new_profile = self._profiles[self._profile_index]
                        self._profile_switches += 1
                        self._measured_fps = 0.0
                        self._last_error = (
                            f"downgraded from {old_profile.label} to {new_profile.label} "
                            f"(measured {measured:.1f} fps)"
                        )
                        logger.warning(
                            "camera profile downgrade %s -> %s (measured %.1f fps)",
                            old_profile.label,
                            new_profile.label,
                            measured,
                        )
                        if self._capture is not None:
                            self._capture.release()
                        self._capture = None
                        self._latest_frame = None
                        self._condition.notify_all()
                        slow_windows = 0
                        frames_in_window = 0
                        fps_window_start = now
                        downgraded = True
                    else:
                        frames_in_window = 0
                        fps_window_start = now

            if downgraded:
                continue

    def _open_capture(self, profile: CameraProfile) -> tuple[cv2.VideoCapture | None, object | None]:
        capture = cv2.VideoCapture(self._device, cv2.CAP_V4L2)
        if not capture.isOpened():
            capture.release()
            capture = cv2.VideoCapture(self._device)
        if not capture.isOpened():
            capture.release()
            self._last_error = f"unable to open device for profile {profile.label}"
            return None, None

        try:
            capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*profile.fourcc))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, profile.width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, profile.height)
            capture.set(cv2.CAP_PROP_FPS, profile.fps)


            frame = None
            for _ in range(4):
                ok, candidate = capture.read()
                if ok and candidate is not None:
                    frame = candidate
                    break
                time.sleep(0.05)

            if frame is None:
                capture.release()
                self._last_error = f"no frame delivered for profile {profile.label}"
                return None, None

            actual_height, actual_width = frame.shape[:2]
            if actual_width != profile.width or actual_height != profile.height:
                capture.release()
                self._last_error = (
                    f"profile {profile.label} returned {actual_width}x{actual_height}"
                )
                return None, None

            return capture, frame
        except Exception as exc:
            capture.release()
            self._last_error = f"failed to open profile {profile.label}: {exc}"
            return None, None

    def _reopen_capture(self) -> bool:
        with self._lock:
            if self._stop_event.is_set():
                return False
            if self._capture is not None and self._capture.isOpened():
                return True

            for index in range(self._profile_index, len(self._profiles)):
                capture, frame = self._open_capture(self._profiles[index])
                if capture is None:
                    continue
                if index != self._profile_index:
                    self._profile_switches += 1
                    logger.warning(
                        "camera reopened with fallback profile %s",
                        self._profiles[index].label,
                    )
                self._profile_index = index
                self._capture = capture
                if frame is not None:
                    self._latest_frame = frame
                    self._frame_seq += 1
                    self._frame_count += 1
                    self._last_frame_at = time.time()
                self._condition.notify_all()
                logger.info(
                    "camera device %s reopened with profile %s",
                    self._device,
                    self._profiles[index].label,
                )
                return True

            return False


class CameraVideoTrack(VideoStreamTrack):
    def __init__(self, camera: SharedCameraCapture) -> None:
        super().__init__()
        self._camera = camera
        self._last_seq = 0
        self._frame_interval = max(1.0 / camera.fps, 0.01)
        self._frame_timeout = max(self._frame_interval * 10, 1.0)

    async def recv(self) -> av.VideoFrame:
        pts, time_base = await self.next_timestamp()
        seq, frame = await asyncio.to_thread(
            self._camera.wait_for_frame,
            self._last_seq,
            self._frame_timeout,
        )
        self._last_seq = seq
        video_frame = av.VideoFrame.from_ndarray(frame, format="bgr24")
        video_frame.pts = pts
        video_frame.time_base = time_base or Fraction(1, max(self._camera.fps, 1))
        return video_frame
