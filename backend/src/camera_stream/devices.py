from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

_FORMAT_RE = re.compile(r"\[\d+\]:\s+'([^']+)'\s+\((.*)\)")
_SIZE_RE = re.compile(r"Size:\s+Discrete\s+(\d+)x(\d+)")
_FPS_RE = re.compile(r"Interval:\s+Discrete\s+[0-9.]+s\s+\(([0-9.]+)\s+fps\)")


def _parse_v4l2_formats(output: str) -> tuple[bool, list[dict[str, object]]]:
    is_capture = "Type: Video Capture" in output
    formats: list[dict[str, object]] = []
    current_format: dict[str, object] | None = None
    current_size: dict[str, object] | None = None

    for raw_line in output.splitlines():
        line = raw_line.strip()
        match = _FORMAT_RE.search(line)
        if match:
            current_format = {
                "fourcc": match.group(1),
                "description": match.group(2),
                "sizes": [],
            }
            formats.append(current_format)
            current_size = None
            continue
        size_match = _SIZE_RE.search(line)
        if size_match and current_format is not None:
            current_size = {
                "width": int(size_match.group(1)),
                "height": int(size_match.group(2)),
                "fps": [],
            }
            current_format["sizes"].append(current_size)
            continue
        fps_match = _FPS_RE.search(line)
        if fps_match and current_size is not None:
            fps = float(fps_match.group(1))
            fps_value: float | int = int(fps) if fps.is_integer() else round(fps, 2)
            current_size["fps"].append(fps_value)
    return is_capture, formats


def _probe_video_device(path: str) -> tuple[bool, list[dict[str, object]], str | None]:
    try:
        completed = subprocess.run(
            ["v4l2-ctl", "-d", path, "--list-formats-ext"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except FileNotFoundError:
        return True, [], "v4l2-ctl is not installed"
    except Exception as exc:
        return True, [], str(exc)
    if completed.returncode != 0:
        return True, [], (completed.stderr or completed.stdout).strip()[:300]
    is_capture, formats = _parse_v4l2_formats(completed.stdout)
    return is_capture, formats, None


def list_video_devices(configured_device: str | None = None) -> list[dict[str, object]]:
    by_id = Path("/dev/v4l/by-id")
    entries: list[Path] = []
    if by_id.is_dir():
        entries = sorted(by_id.iterdir(), key=lambda item: item.name)
    if not entries:
        entries = sorted(Path("/dev").glob("video*"))

    devices: list[dict[str, object]] = []
    for entry in entries:
        path = str(entry)
        resolved = os.path.realpath(path) if entry.is_symlink() else path
        is_capture, formats, error = _probe_video_device(path)
        devices.append(
            {
                "path": path,
                "name": entry.name,
                "resolved_path": resolved,
                "exists": Path(path).exists(),
                "configured": configured_device is not None and path == configured_device,
                "capture": is_capture,
                "formats": formats,
                "error": error,
            }
        )
    return devices


def list_audio_devices() -> dict[str, object]:
    try:
        import sounddevice as sd
    except Exception as exc:
        return {"available": False, "error": str(exc), "devices": []}

    devices: list[dict[str, object]] = []
    try:
        raw_devices = sd.query_devices()
        default_input = None
        try:
            default_input = sd.default.device[0]
        except Exception:
            default_input = None
        for index, info in enumerate(raw_devices):
            max_input = int(info.get("max_input_channels", 0) or 0)
            if max_input <= 0:
                continue
            devices.append(
                {
                    "index": index,
                    "name": str(info.get("name", "")),
                    "max_input_channels": max_input,
                    "default_samplerate": info.get("default_samplerate"),
                    "is_default": index == default_input,
                }
            )
        return {"available": True, "error": None, "devices": devices}
    except Exception as exc:
        logger.warning("failed to enumerate audio devices: %s", exc)
        return {"available": False, "error": str(exc), "devices": []}
