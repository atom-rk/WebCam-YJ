from __future__ import annotations

import asyncio

import numpy as np
import pytest

from camera_stream.camera import CameraUnavailableError, SharedCameraCapture
from camera_stream.config import CameraProfile
from camera_stream.service import PeerSession, StreamCoordinator
from tests.helpers import DummyPeer, DummyRecorder, FakeAudio, FakeCamera, make_settings


@pytest.mark.asyncio
async def test_connected_peer_counts_and_release_timer(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path))
    coordinator.bind_loop(asyncio.get_running_loop())
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio

    peer = DummyPeer()
    session = PeerSession(id="peer-1", pc=peer)  # type: ignore[arg-type]

    audio_started = await coordinator._register_offer_session(session)
    assert audio_started is False
    assert fake_camera.start_calls == 1
    assert coordinator.pending_peers == 1
    assert coordinator.active_viewers == 0

    await coordinator._mark_connected("peer-1")
    assert coordinator.pending_peers == 0
    assert coordinator.active_viewers == 1

    await coordinator._teardown_session("peer-1")
    assert peer.close_calls == 1
    assert coordinator.active_viewers == 0
    assert coordinator.pending_peers == 0

    await asyncio.sleep(0.08)
    assert fake_camera.stop_calls == 1
    assert fake_audio.stop_calls == 1


@pytest.mark.asyncio
async def test_new_offer_cancels_release_timer(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path))
    coordinator.bind_loop(asyncio.get_running_loop())
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio

    first_peer = DummyPeer()
    first_session = PeerSession(id="peer-1", pc=first_peer)  # type: ignore[arg-type]
    await coordinator._register_offer_session(first_session)
    await coordinator._mark_connected("peer-1")
    await coordinator._teardown_session("peer-1")

    second_peer = DummyPeer()
    second_session = PeerSession(id="peer-2", pc=second_peer)  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    await coordinator._register_offer_session(second_session)

    await asyncio.sleep(0.08)
    assert fake_camera.stop_calls == 0
    assert fake_audio.stop_calls == 0


@pytest.mark.asyncio
async def test_audio_subscription_activates_on_connected_and_unregisters_on_teardown(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path, audio_enabled=True))
    coordinator.bind_loop(asyncio.get_running_loop())
    coordinator._camera = FakeCamera()
    fake_audio = FakeAudio(available=True)
    coordinator._audio = fake_audio

    peer = DummyPeer()
    session = PeerSession(
        id="peer-audio",
        pc=peer,  # type: ignore[arg-type]
        audio_subscription_id="sub-1",
        audio_enabled=True,
    )

    await coordinator._register_offer_session(session)
    assert fake_audio.start_calls == 1

    async with coordinator._state_lock:
        coordinator._sessions[session.id].audio_subscription_id = "sub-1"

    await coordinator._mark_connected("peer-audio")
    assert fake_audio.activated_subscriptions == ["sub-1"]

    await coordinator._teardown_session("peer-audio")
    assert fake_audio.unregistered_subscriptions == ["sub-1"]


@pytest.mark.asyncio
async def test_recording_prevents_idle_camera_release(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path))
    coordinator.bind_loop(asyncio.get_running_loop())
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio
    coordinator._recordings = DummyRecorder(recording=True)  # type: ignore[assignment]

    peer = DummyPeer()
    session = PeerSession(id="peer-1", pc=peer)  # type: ignore[arg-type]
    await coordinator._register_offer_session(session)
    await coordinator._mark_connected("peer-1")
    await coordinator._teardown_session("peer-1")

    await asyncio.sleep(0.08)
    assert fake_camera.stop_calls == 0
    assert fake_audio.stop_calls == 0


@pytest.mark.asyncio
async def test_capture_snapshot_temporarily_opens_camera(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path))
    coordinator.bind_loop(asyncio.get_running_loop())
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio

    item = await coordinator.capture_snapshot("hello world")
    assert item["name"].endswith(".jpg")
    assert "hello-world" in item["name"]
    assert fake_camera.start_calls == 1
    assert len(coordinator.list_snapshots()) == 1
    name = str(item["name"])
    assert coordinator.resolve_snapshot(name).is_file()
    coordinator.delete_snapshot(name)
    assert coordinator.list_snapshots() == []

    await asyncio.sleep(0.08)
    assert fake_camera.stop_calls == 1


def test_wait_for_frame_requires_fresh_frame() -> None:
    camera = SharedCameraCapture(
        "/dev/video0",
        [CameraProfile(640, 480, 30, "MJPG")],
    )
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    with camera._condition:
        camera._latest_frame = frame
        camera._frame_seq = 1

    seq, _copied = camera.wait_for_frame(0, timeout=0.01)
    assert seq == 1

    with pytest.raises(CameraUnavailableError):
        camera.wait_for_frame(1, timeout=0.01)


@pytest.mark.asyncio
async def test_pending_peer_timeout_releases_session_and_camera(tmp_path) -> None:
    coordinator = StreamCoordinator(make_settings(tmp_path, pending_peer_timeout_ms=30))
    coordinator.bind_loop(asyncio.get_running_loop())
    fake_camera = FakeCamera()
    fake_audio = FakeAudio()
    coordinator._camera = fake_camera
    coordinator._audio = fake_audio

    peer = DummyPeer()
    session = PeerSession(id="peer-stale", pc=peer)  # type: ignore[arg-type]
    await coordinator._register_offer_session(session)
    assert coordinator.pending_peers == 1

    await asyncio.sleep(0.15)
    assert coordinator.pending_peers == 0
    assert coordinator.active_viewers == 0
    assert peer.close_calls == 1
    assert fake_camera.stop_calls == 1
