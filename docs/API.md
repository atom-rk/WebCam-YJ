# API Reference

Backend listens on `127.0.0.1:41201` and requires `Authorization: Bearer <STREAM_TOKEN>` on all routes.
The Node gateway exposes the same functionality to authenticated browser sessions under `/api/...` and injects the bearer token server-side.

## Health / metadata

### GET /healthz
Returns:
```json
{
  "status": "ok",
  "camera_open": false,
  "viewers": 0,
  "pending_peers": 0,
  "audio_available": true,
  "audio_open": false,
  "recording": false,
  "record_mode": "on_demand"
}
```
`status` is `degraded` if the configured camera device path does not exist.

### GET /api/stream-meta
Returns configured/effective stream info:
```json
{
  "device_name": "usb-FCE_V03_Lanseyaoji_200901010001-video-index0",
  "width": 1920,
  "height": 1080,
  "fps": 30,
  "fourcc": "MJPG",
  "configured_width": 1920,
  "configured_height": 1080,
  "configured_fps": 30,
  "profiles": ["1920x1080@30:MJPG", "1920x1080@25:MJPG", "..."],
  "camera_open": false,
  "audio_enabled": true
}
```

## WebRTC

### POST /api/webrtc/offer
Request: `{"sdp": "...", "type": "offer"}`
Response:
```json
{
  "sdp": "...",
  "type": "answer",
  "audio_enabled": true,
  "video_enabled": true,
  "ice_gathering_ms": 1200,
  "partial_candidates": false
}
```
Non-trickle ICE: backend waits for gathering up to `ICE_GATHER_TIMEOUT_MS`.

## Recordings

### GET /api/recordings
Returns `{"state": {...}, "items": [{"name", "size", "created_at", "active"}]}`.
State fields include `mode`, `recording`, `active_name`, `active_mode`, `active_bytes`, `started_at`, `segment_seconds`, `max_bytes`, `recordings_bytes`, `recordings_count`, `last_error`.

### POST /api/recordings/start
Optional body `{"mode": "on_demand" | "continuous"}`. Starts recording if idle; idempotent when already recording. Returns `{"state": ...}`.

### POST /api/recordings/stop
Stops active recording, finalizes MP4 and returns `{"state": ...}`.

### POST /api/recordings/mode
Body `{"mode": "on_demand" | "continuous"}`. Switching to `continuous` starts segmented recording; switching back to `on_demand` stops the active continuous recording. Returns `{"state": ...}`.

### GET /api/recordings/{name}
Streams/downloads MP4. Supports `Range: bytes=start-end` returning `206 Partial Content` with `Content-Range` and `Accept-Ranges: bytes`.

### DELETE /api/recordings/{name}
Deletes a finalized recording. Active recording returns 409; invalid names return 400; missing returns 404.

## Snapshots

### GET /api/snapshots
Returns `{"items": [{"name", "size", "created_at"}]}`.

### POST /api/snapshots
Optional body `{"label": "front-door"}`. Captures fresh camera frame as JPEG, saves it and returns `{"item": {"name", "size", "created_at"}}`.

### GET /api/snapshots/{name}
Returns `image/jpeg`.

### DELETE /api/snapshots/{name}
Deletes snapshot.

## Devices and diagnostics

### GET /api/devices/video
Lists `/dev/v4l/by-id` video devices with parsed `v4l2-ctl --list-formats-ext` formats/sizes/fps, current configured flag, and errors if `v4l2-ctl` unavailable.

### GET /api/devices/audio
Lists audio input devices from `sounddevice` with index, name, input channel count, default samplerate.

### GET /api/debug/status
Returns version, uptime, device path existence, camera stats (configured/active profile, profiles, measured_fps, frame_count, reconnect_count, profile_switches, last_error, last_frame_age_ms), audio stats, recording state, snapshot count, storage bytes and non-secret effective config. Never returns `STREAM_TOKEN` or password hashes.

## Web gateway auth routes (Node, not proxied)
## Gateway config routes (authenticated session)

### GET /api/config
Returns current effective runtime settings and available_profiles.

### PUT /api/config
Body: {video_profile, audio_enabled, record_mode, record_segment_seconds, record_max_bytes, snapshot_quality}. Validates values, persists to DATA_DIR/settings.json (0600), and restarts webcam-yj-backend.service via restricted sudoers rule if anything changed. Response: {ok, settings, restarted, restart_error}.

### PUT /api/config/password
Body: {current_password, new_password}. Verifies current password, requires new password length 8..128, stores scrypt hash in DATA_DIR/settings.json.


- `GET /app-config`: `{"authenticated": bool, "connectRetryWindowMs": number}` — never returns token.
  - Response includes iceServers, e.g. [{"urls":["stun:<request-host>:3478"]}], so browsers can gather a reachable srflx candidate; no secret is included.
- `POST /login`: body `{"password": "..."}`; sets session cookie; returns `{"authenticated": true, "connectRetryWindowMs": ...}`; 401 on bad password; 429 when rate-limited.
- `POST /logout`: destroys session.
- All `/api/*` routes require authenticated session; otherwise 401 JSON.

## Camera controls

### GET /api/camera/controls
Lists V4L2 controls from v4l2-ctl --list-ctrls-menus with group, type (int/bool/menu), min/max/step/default/value, flags, inactive/read_only and menu options.

### PUT /api/camera/controls
Body: {"controls": {"brightness": 10, "zoom_absolute": 1}}. Validates names/values against current controls and applies via v4l2-ctl --set-ctrl; returns the refreshed controls list. Supported on the RK3 camera: brightness, contrast, saturation, hue, gamma, sharpness, backlight_compensation, white_balance_automatic/temperature, power_line_frequency, auto_exposure, exposure_time_absolute, exposure_dynamic_framerate, pan_absolute, tilt_absolute, zoom_absolute (no focus control).

## Initial camera controls

CAMERA_INIT_CONTROLS (default exposure_dynamic_framerate=0) is applied on backend startup via v4l2-ctl; this keeps 30fps capture in dim scenes on ARM devices (avoids the camera dropping to ~15fps). Can be overridden in the camera controls page at runtime.
