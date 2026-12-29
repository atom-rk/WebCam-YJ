from __future__ import annotations

from pathlib import Path

import os

os.environ.setdefault("STREAM_TOKEN", "secret-token")
os.environ.setdefault("DATA_DIR", "/tmp/webcam-yj-test-import")

from fastapi.testclient import TestClient

from camera_stream.main import create_app
from tests.helpers import FakeAudio, FakeCamera, make_settings

AUTH = {"Authorization": "Bearer secret-token"}


def make_client(tmp_path) -> tuple[TestClient, object]:
    settings = make_settings(tmp_path, audio_enabled=False)
    app = create_app(settings)
    coordinator = app.state.coordinator
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio
    return TestClient(app), coordinator


def test_health_requires_bearer_token(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        assert client.get("/healthz").status_code == 401
        response = client.get("/healthz", headers={"Authorization": "Bearer wrong"})
        assert response.status_code == 401
        response = client.get("/healthz", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] in {"ok", "degraded"}
        assert body["audio_open"] is False
        assert body["recording"] is False


def test_stream_meta_contains_profiles_and_no_secret(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        response = client.get("/api/stream-meta", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["width"] == 640
        assert body["height"] == 480
        assert "640x480@30:MJPG" in body["profiles"]
        assert "secret-token" not in response.text


def test_snapshot_api_roundtrip(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        response = client.post("/api/snapshots", headers=AUTH, json={"label": "api test"})
        assert response.status_code == 200
        name = response.json()["item"]["name"]
        assert "api-test" in name

        listing = client.get("/api/snapshots", headers=AUTH)
        assert listing.status_code == 200
        assert listing.json()["items"][0]["name"] == name

        fetched = client.get("/api/snapshots/" + name, headers=AUTH)
        assert fetched.status_code == 200
        assert fetched.headers["content-type"].startswith("image/jpeg")
        assert fetched.content

        traversal = client.get("/api/snapshots/..%2Fsecret.jpg", headers=AUTH)
        assert traversal.status_code in {400, 404}

        deleted = client.delete("/api/snapshots/" + name, headers=AUTH)
        assert deleted.status_code == 200
        assert client.get("/api/snapshots", headers=AUTH).json()["items"] == []


def test_recordings_range_and_delete(tmp_path) -> None:
    client, coordinator = make_client(tmp_path)
    recordings_dir = Path(tmp_path) / "recordings"
    recordings_dir.mkdir(parents=True, exist_ok=True)
    content = bytes(range(200))
    (recordings_dir / "sample.mp4").write_bytes(content)
    with client:
        listing = client.get("/api/recordings", headers=AUTH)
        assert listing.status_code == 200
        assert listing.json()["items"][0]["name"] == "sample.mp4"

        ranged = client.get(
            "/api/recordings/sample.mp4",
            headers={**AUTH, "Range": "bytes=10-19"},
        )
        assert ranged.status_code == 206
        assert ranged.headers["content-range"] == "bytes 10-19/200"
        assert ranged.content == content[10:20]

        invalid_range = client.get(
            "/api/recordings/sample.mp4",
            headers={**AUTH, "Range": "bytes=999-1000"},
        )
        assert invalid_range.status_code == 416

        traversal = client.delete("/api/recordings/..%2Fsecret.mp4", headers=AUTH)
        assert traversal.status_code in {400, 404}

        deleted = client.delete("/api/recordings/sample.mp4", headers=AUTH)
        assert deleted.status_code == 200
        assert not (recordings_dir / "sample.mp4").exists()
        assert client.get("/api/recordings", headers=AUTH).json()["items"] == []


def test_recordings_mode_validation(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        response = client.post("/api/recordings/mode", headers=AUTH, json={"mode": "bogus"})
        assert response.status_code == 400
        response = client.get("/api/recordings", headers=AUTH)
        assert response.json()["state"]["mode"] == "on_demand"


def test_debug_status_has_no_stream_token(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        response = client.get("/api/debug/status", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["device"]["path"] == "/dev/video0"
        assert body["camera"]["active_profile"] == "640x480@30:MJPG"
        assert "secret-token" not in response.text
        assert "stream_token" not in response.text


def test_devices_endpoints(tmp_path) -> None:
    client, _coordinator = make_client(tmp_path)
    with client:
        video = client.get("/api/devices/video", headers=AUTH)
        assert video.status_code == 200
        assert "devices" in video.json()
        audio = client.get("/api/devices/audio", headers=AUTH)
        assert audio.status_code == 200
        assert "devices" in audio.json()
