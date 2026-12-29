from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from .auth import verify_token
from .camera import CameraUnavailableError
from .config import Settings, get_settings
from .controls import list_video_controls, set_video_controls
from .devices import list_audio_devices, list_video_devices
from .models import (
    AnswerPayload,
    CameraControlsPayload,
    HealthPayload,
    OfferPayload,
    RecordModePayload,
    SnapshotCreatePayload,
    StreamMetaPayload,
)
from .recorder import RecordingUnavailableError
from .service import StreamCoordinator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

logger = logging.getLogger(__name__)


def _parse_range_header(range_header: str, size: int) -> tuple[int, int]:
    value = range_header.strip()
    if not value.lower().startswith("bytes="):
        raise ValueError("unsupported range unit")
    spec = value[6:].split(",", 1)[0].strip()
    if not spec or "-" not in spec:
        raise ValueError("invalid range")
    start_text, end_text = spec.split("-", 1)
    if not start_text:
        suffix = int(end_text)
        if suffix <= 0:
            raise ValueError("invalid suffix range")
        start = max(size - suffix, 0)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    if start < 0 or start >= size or end < start:
        raise ValueError("range out of bounds")
    return start, min(end, size - 1)


def _file_response(path: Path, request: Request, media_type: str) -> StreamingResponse | FileResponse:
    size = path.stat().st_size
    range_header = request.headers.get("range")
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'inline; filename="{path.name}"',
        "Cache-Control": "no-store",
    }
    if not range_header:
        return FileResponse(
            path,
            media_type=media_type,
            headers=headers,
        )

    try:
        start, end = _parse_range_header(range_header, size)
    except ValueError as exc:
        raise HTTPException(
            status_code=416,
            detail=str(exc),
            headers={"Content-Range": f"bytes */{size}"},
        ) from exc

    length = end - start + 1

    def iterator():
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(length)
    return StreamingResponse(iterator(), status_code=206, media_type=media_type, headers=headers)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    coordinator = StreamCoordinator(resolved_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        coordinator.bind_loop(asyncio.get_running_loop())
        await coordinator.startup()
        try:
            yield
        finally:
            await coordinator.shutdown()

    app = FastAPI(
        title="Camera Stream Backend",
        version=resolved_settings.version,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.coordinator = coordinator

    allowed_origins = resolved_settings.allowed_origins
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Range"],
        )

    auth = [Depends(verify_token)]

    @app.get("/healthz", response_model=HealthPayload, dependencies=auth)
    async def healthz():
        return coordinator.health_payload()

    @app.get("/api/stream-meta", response_model=StreamMetaPayload, dependencies=auth)
    async def stream_meta():
        return coordinator.stream_meta_payload()

    @app.post("/api/webrtc/offer", response_model=AnswerPayload, dependencies=auth)
    async def webrtc_offer(payload: OfferPayload):
        try:
            return await coordinator.handle_offer(payload.sdp, payload.type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/recordings", dependencies=auth)
    async def recordings_list():
        return {
            "state": coordinator.recordings_state(),
            "items": coordinator.list_recordings(),
        }

    @app.post("/api/recordings/start", dependencies=auth)
    async def recordings_start(payload: RecordModePayload | None = None):
        try:
            state = await coordinator.start_recording(payload.mode if payload else None)
        except RecordingUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (ValueError, CameraUnavailableError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state}

    @app.post("/api/recordings/stop", dependencies=auth)
    async def recordings_stop():
        return {"state": await coordinator.stop_recording()}

    @app.post("/api/recordings/mode", dependencies=auth)
    async def recordings_mode(payload: RecordModePayload):
        try:
            state = await coordinator.set_record_mode(payload.mode)
        except RecordingUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (ValueError, CameraUnavailableError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state}

    @app.delete("/api/recordings/{name}", dependencies=auth)
    async def recordings_delete(name: str):
        try:
            coordinator.delete_recording(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="recording not found") from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"deleted": name}

    @app.get("/api/recordings/{name}", dependencies=auth)
    async def recordings_get(name: str, request: Request):
        try:
            path = coordinator.resolve_recording(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="recording not found") from exc
        return _file_response(path, request, "video/mp4")

    @app.get("/api/snapshots", dependencies=auth)
    async def snapshots_list():
        return {"items": coordinator.list_snapshots()}

    @app.post("/api/snapshots", dependencies=auth)
    async def snapshots_create(payload: SnapshotCreatePayload | None = None):
        try:
            item = await coordinator.capture_snapshot(payload.label if payload else "")
        except CameraUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"item": item}

    @app.delete("/api/snapshots/{name}", dependencies=auth)
    async def snapshots_delete(name: str):
        try:
            coordinator.delete_snapshot(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="snapshot not found") from exc
        return {"deleted": name}

    @app.get("/api/snapshots/{name}", dependencies=auth)
    async def snapshots_get(name: str, request: Request):
        try:
            path = coordinator.resolve_snapshot(name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="snapshot not found") from exc
        return _file_response(path, request, "image/jpeg")

    @app.get("/api/devices/video", dependencies=auth)
    async def devices_video():
        return {"devices": list_video_devices(resolved_settings.camera_device)}

    @app.get("/api/devices/audio", dependencies=auth)
    async def devices_audio():
        return list_audio_devices()

    @app.get("/api/camera/controls", dependencies=auth)
    async def camera_controls():
        return await asyncio.to_thread(list_video_controls, resolved_settings.camera_device)

    @app.put("/api/camera/controls", dependencies=auth)
    async def camera_controls_set(payload: CameraControlsPayload):
        if not payload.controls:
            raise HTTPException(status_code=400, detail="未提供要修改的控制项")
        try:
            return await asyncio.to_thread(
                set_video_controls,
                resolved_settings.camera_device,
                payload.controls,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="摄像头控制失败: " + str(exc)) from exc

    @app.get("/api/debug/status", dependencies=auth)
    async def debug_status():
        return coordinator.debug_status()

    return app


app = create_app()
