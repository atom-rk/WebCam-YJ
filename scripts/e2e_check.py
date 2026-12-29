#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

import httpx
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WebCam-YJ end-to-end check")
    parser.add_argument("--web-base", default=os.getenv("E2E_WEB_BASE", "http://127.0.0.1:3000"))
    parser.add_argument("--password", default=os.getenv("E2E_PASSWORD", ""))
    parser.add_argument("--skip-idle-wait", action="store_true")
    return parser.parse_args()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)
    print("OK:", message)


async def run(args: argparse.Namespace) -> None:
    if not args.password:
        raise RuntimeError("password is required via --password or E2E_PASSWORD")
    base = args.web_base.rstrip("/")

    with httpx.Client(timeout=40) as client:
        config = client.get(base + "/app-config")
        require(config.status_code == 200, "app-config reachable")
        config_body = config.json()
        require(config_body.get("authenticated") is False, "app-config starts unauthenticated")
        require("streamToken" not in config_body, "app-config does not expose streamToken")
        require(isinstance(config_body.get("iceServers"), list) and len(config_body.get("iceServers")) > 0, "app-config advertises STUN ICE server")
        ice_servers = [
            RTCIceServer(urls=item.get("urls"))
            for item in config_body.get("iceServers", [])
            if item.get("urls")
        ]

        bad = client.post(base + "/login", json={"password": "definitely-wrong"})
        require(bad.status_code == 401, "wrong password rejected")

        login = client.post(base + "/login", json={"password": args.password})
        require(login.status_code == 200, "admin login succeeds")
        login_body = login.json()
        require(login_body.get("authenticated") is True, "login returns authenticated session")
        require("streamToken" not in login_body, "login response does not expose streamToken")

        health = client.get(base + "/api/healthz")
        require(health.status_code == 200, "authenticated healthz works")
        meta = client.get(base + "/api/stream-meta")
        require(meta.status_code == 200, "stream-meta works")
        meta_body = meta.json()
        print("stream meta:", json.dumps(meta_body, ensure_ascii=False))

        page = client.get(base + "/")
        require(page.status_code == 200 and "WebCam-YJ" in page.text, "web page served")

        pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))
        pc.addTransceiver("video", direction="recvonly")
        pc.addTransceiver("audio", direction="recvonly")
        state: dict[str, object] = {"connected": False}

        @pc.on("connectionstatechange")
        async def on_connection_state_change() -> None:
            print("peer state:", pc.connectionState)
            if pc.connectionState == "connected":
                state["connected"] = True

        @pc.on("track")
        def on_track(track) -> None:
            print("received track:", track.kind)
            state[str(track.kind) + "_track"] = track

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        while pc.iceGatheringState != "complete":
            await asyncio.sleep(0.1)
        require("typ srflx" in pc.localDescription.sdp, "STUN gathered server-reflexive candidate")

        response = client.post(
            base + "/api/webrtc/offer",
            json={"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
        )
        require(response.status_code == 200, "WebRTC offer accepted through same-origin proxy")
        answer = response.json()
        print(
            "answer:",
            {key: answer[key] for key in ("type", "video_enabled", "audio_enabled", "ice_gathering_ms", "partial_candidates")},
        )
        require(answer.get("video_enabled") is True, "video enabled in answer")
        require(answer.get("audio_enabled") is True, "audio enabled in answer")

        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        deadline = time.monotonic() + 12
        while not state["connected"] and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        require(state["connected"] is True, "WebRTC peer connected")

        async def receive(kind: str) -> None:
            track = state.get(kind + "_track")
            require(track is not None, kind + " track received")
            frame = await asyncio.wait_for(track.recv(), timeout=10)
            width = getattr(frame, "width", None)
            height = getattr(frame, "height", None)
            samples = getattr(frame, "samples", None)
            print(kind, "frame:", width, height, samples)
            if kind == "video":
                require(width is not None and height is not None, "video frame decoded")
                require(width >= 640 and height >= 480, "video frame has usable resolution")
            else:
                require(samples is not None and samples > 0, "audio frame decoded")

        await asyncio.gather(receive("video"), receive("audio"))

        health_live = client.get(base + "/api/healthz").json()
        require(health_live.get("viewers") == 1, "viewer counted while connected")
        require(health_live.get("camera_open") is True, "camera open while connected")
        require(health_live.get("audio_open") is True, "audio open while connected")

        snapshot = client.post(base + "/api/snapshots", json={"label": "e2e"})
        require(snapshot.status_code == 200, "snapshot capture")
        snapshot_name = snapshot.json()["item"]["name"]
        fetched = client.get(base + "/api/snapshots/" + snapshot_name)
        require(fetched.status_code == 200 and len(fetched.content) > 1000, "snapshot download")
        deleted = client.delete(base + "/api/snapshots/" + snapshot_name)
        require(deleted.status_code == 200, "snapshot delete")

        started = client.post(base + "/api/recordings/start", json={"mode": "on_demand"})
        require(started.status_code == 200, "start on-demand recording")
        await asyncio.sleep(4)
        state_active = client.get(base + "/api/recordings").json()
        require(state_active["state"]["recording"] is True, "recording active")
        active_name = state_active["state"]["active_name"]
        require(bool(active_name), "active recording name present")
        stopped = client.post(base + "/api/recordings/stop")
        require(stopped.status_code == 200 and stopped.json()["state"]["recording"] is False, "stop recording")
        recordings = client.get(base + "/api/recordings").json()
        require(any(item["name"] == active_name for item in recordings["items"]), "recording finalized and listed")
        ranged = client.get(base + "/api/recordings/" + active_name, headers={"Range": "bytes=0-99"})
        require(ranged.status_code == 206 and len(ranged.content) == 100, "recording HTTP range playback")
        full = client.get(base + "/api/recordings/" + active_name)
        require(full.status_code == 200 and len(full.content) > 1000, "recording full download")
        require(full.content[4:8] == b"ftyp", "recording is MP4 container")

        switched = client.post(base + "/api/recordings/mode", json={"mode": "continuous"})
        require(switched.status_code == 200, "switch to continuous recording mode")
        require(switched.json()["state"]["recording"] is True, "continuous mode starts recording")
        back = client.post(base + "/api/recordings/mode", json={"mode": "on_demand"})
        require(back.status_code == 200 and back.json()["state"]["recording"] is False, "switch back to on-demand stops recording")

        devices_video = client.get(base + "/api/devices/video")
        require(devices_video.status_code == 200, "video devices endpoint")
        devices_audio = client.get(base + "/api/devices/audio")
        require(devices_audio.status_code == 200, "audio devices endpoint")
        debug = client.get(base + "/api/debug/status")
        require(debug.status_code == 200, "debug status endpoint")
        debug_body = debug.json()
        require("stream_token" not in json.dumps(debug_body), "debug status has no secret token")
        print("camera debug:", debug_body["camera"].get("active_profile"), "fps", debug_body["camera"].get("measured_fps"))

        await pc.close()
        await asyncio.sleep(1)
        health_closed = client.get(base + "/api/healthz").json()
        require(health_closed.get("viewers") == 0, "viewer released after close")

        if not args.skip_idle_wait:
            await asyncio.sleep(6)
            health_idle = client.get(base + "/api/healthz").json()
            require(health_idle.get("camera_open") is False, "camera released when idle")
            require(health_idle.get("audio_open") is False, "audio released when idle")

        client.delete(base + "/api/recordings/" + active_name)

    print("E2E RESULT: PASS")


def main() -> int:
    args = parse_args()
    try:
        asyncio.run(run(args))
    except Exception as exc:
        print("E2E RESULT: FAIL:", type(exc).__name__, exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
