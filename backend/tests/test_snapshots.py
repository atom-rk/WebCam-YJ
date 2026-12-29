from __future__ import annotations

import numpy as np
import pytest

from camera_stream.snapshots import SnapshotManager, is_safe_snapshot_name
from tests.helpers import make_settings


def test_snapshot_save_list_resolve_delete(tmp_path) -> None:
    manager = SnapshotManager(make_settings(tmp_path))
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    frame[:, :, 2] = 200
    item = manager.save_frame(frame, "front door")
    name = str(item["name"])
    assert name.endswith(".jpg")
    assert item["size"] > 0
    assert [entry["name"] for entry in manager.list_snapshots()] == [name]
    assert manager.resolve(name).is_file()
    manager.delete(name)
    assert manager.list_snapshots() == []
    with pytest.raises(FileNotFoundError):
        manager.resolve(name)


def test_snapshot_rejects_path_traversal(tmp_path) -> None:
    manager = SnapshotManager(make_settings(tmp_path))
    assert is_safe_snapshot_name("good.jpg")
    assert not is_safe_snapshot_name("../bad.jpg")
    with pytest.raises(ValueError):
        manager.resolve("../bad.jpg")
    with pytest.raises(ValueError):
        manager.resolve("sub/bad.jpg")
    with pytest.raises(ValueError):
        manager.delete("bad.png")
