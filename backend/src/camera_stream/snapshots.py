from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2

from .config import Settings

_SAFE_LABEL = re.compile(r"[^a-zA-Z0-9_-]+")


def is_safe_snapshot_name(name: str) -> bool:
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    if Path(name).name != name:
        return False
    return name.endswith(".jpg") or name.endswith(".jpeg")


class SnapshotManager:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._dir = settings.data_path / "snapshots"
        self._dir.mkdir(parents=True, exist_ok=True)

    def list_snapshots(self) -> list[dict[str, object]]:
        items = []
        for path in self._dir.glob("*.jpg"):
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(
                {
                    "name": path.name,
                    "size": stat.st_size,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                }
            )
        items.sort(key=lambda item: str(item["created_at"]), reverse=True)
        return items

    def resolve(self, name: str) -> Path:
        if not is_safe_snapshot_name(name):
            raise ValueError("invalid snapshot name")
        path = self._dir / name
        if not path.is_file():
            raise FileNotFoundError(name)
        return path

    def delete(self, name: str) -> None:
        if not is_safe_snapshot_name(name):
            raise ValueError("invalid snapshot name")
        path = self._dir / name
        if not path.is_file():
            raise FileNotFoundError(name)
        path.unlink()

    def save_frame(self, frame, label: str = "") -> dict[str, object]:
        quality = max(min(int(self._settings.snapshot_quality), 100), 1)
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            raise RuntimeError("unable to encode snapshot JPEG")
        safe_label = _SAFE_LABEL.sub("-", label.strip())[:32].strip("-")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        token = uuid.uuid4().hex[:6]
        parts = [stamp]
        if safe_label:
            parts.append(safe_label)
        parts.append(token)
        name = "-".join(parts) + ".jpg"
        path = self._dir / name
        path.write_bytes(encoded.tobytes())
        stat = path.stat()
        return {
            "name": name,
            "size": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        }
