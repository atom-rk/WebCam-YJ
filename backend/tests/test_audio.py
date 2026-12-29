from __future__ import annotations

import asyncio

import pytest

from camera_stream.audio import AudioChunk, ResolvedAudioDevice, SharedAudioCapture


class FakeStream:
    def __init__(self, callback=None) -> None:
        self.callback = callback
        self.active = False
        self.closed = False
        self.started = False
        self.stopped = False

    def __enter__(self):
        self.active = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.active = False
        self.closed = True
        return False

    def start(self) -> None:
        self.started = True
        self.active = True

    def stop(self) -> None:
        self.stopped = True
        self.active = False

    def close(self) -> None:
        self.closed = True


class FakeSoundDevice:
    def __init__(self) -> None:
        self.devices = [
            {"name": "Other Mic", "max_input_channels": 1},
            {"name": "USB Lanseyaoji Audio", "max_input_channels": 2},
        ]
        self.streams: list[FakeStream] = []

    def query_devices(self, index=None):
        if index is None:
            return self.devices
        return self.devices[index]

    def InputStream(self, **kwargs):
        stream = FakeStream(callback=kwargs.get("callback"))
        self.streams.append(stream)
        return stream


def test_probe_uses_context_manager_and_closes_stream() -> None:
    capture = SharedAudioCapture("Lanseyaoji", None, 48000, 1, 10, 20)
    fake_sd = FakeSoundDevice()
    capture._sounddevice = fake_sd

    assert capture._probe_blocking() is True
    assert fake_sd.streams[0].closed is True
    assert capture._resolved_device == ResolvedAudioDevice(index=1, name="USB Lanseyaoji Audio")


@pytest.mark.asyncio
async def test_audio_delivery_requires_activation() -> None:
    capture = SharedAudioCapture("Lanseyaoji", None, 48000, 1, 10, 20)
    capture.bind_loop(asyncio.get_running_loop())
    subscription_id = capture.create_subscription()
    chunk = AudioChunk(payload=b"\x00\x00" * 960, samples=960)

    capture._deliver_chunk(subscription_id, chunk)
    assert capture._subscriptions[subscription_id].queue.empty()

    capture.activate_subscription(subscription_id)
    capture._deliver_chunk(subscription_id, chunk)
    delivered = await capture.get_chunk(subscription_id, timeout=0.01)
    assert delivered == chunk


@pytest.mark.asyncio
async def test_callback_uses_loop_call_soon_threadsafe() -> None:
    capture = SharedAudioCapture("Lanseyaoji", None, 48000, 1, 10, 20)
    subscription_id = capture.create_subscription()
    capture.activate_subscription(subscription_id)

    class FakeLoop:
        def __init__(self) -> None:
            self.calls = []

        def call_soon_threadsafe(self, fn, *args) -> None:
            self.calls.append((fn, args))

    fake_loop = FakeLoop()
    capture._loop = fake_loop
    capture._audio_callback(type("FakeArray", (), {"copy": lambda self: type("Copied", (), {"tobytes": lambda self: b"\x01\x02" * 960})()})(), 960, None, None)

    assert len(fake_loop.calls) == 1
    fn, args = fake_loop.calls[0]
    assert fn == capture._deliver_chunk
    assert args[0] == subscription_id
    assert args[1] == AudioChunk(payload=b"\x01\x02" * 960, samples=960)
