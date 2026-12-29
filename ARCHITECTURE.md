# WebCam-YJ Architecture

## Overview

```text
Browser (LAN)
  └─ HTTP session + static UI + same-origin /api/*  -> Node/Express gateway :3000
        ├─ login/session, CSRF-safe same-site cookie, login rate limit
        ├─ injects Authorization: Bearer STREAM_TOKEN server-side
        ├─ proxies JSON signaling / health / recordings / snapshots / devices / debug
        └─ proxies media files with HTTP Range support
              └─ FastAPI + aiortc backend 127.0.0.1:41201
                    ├─ SharedCameraCapture (V4L2 MJPG 1080p30 + fallback ladder + reconnect)
                    ├─ SharedAudioCapture (sounddevice / PortAudio, optional graceful fallback)
                    ├─ StreamCoordinator (per-viewer RTCPeerConnection, idle release)
                    ├─ RecorderManager (on-demand / continuous segmented MP4, H.264+AAC)
                    └─ SnapshotManager (JPEG files)
```

## Backend modules

- `config.py»: typed settings, camera profile parsing/fallback ladder, data paths, recording and snapshot options.
- `camera.py»: single shared OpenCV V4L2 capture thread. Opens requested profiles in order, seeds/latest frame fan-out, monitors measured FPS and automatically downgrades profiles after sustained slow windows; read failure triggers invalidate/reopen with profile fallback. Exposes stats for debug.
- `audio.py»: shared `sounddevice.InputStream», per-subscriber queues, thread-safe callbacks via `loop.call_soon_threadsafe», graceful probe/fallback, stats.
- `service.py»: `StreamCoordinator» owns shared media, viewers, pending peers, unified idle release (blocked while recording), recording/snapshot orchestration, and all API payload builders.
- `recorder.py»: `RecorderManager» runs one async session with bounded writer queue per segment. `SegmentRecorder» thread encodes H.264/AAC with sequential PTS into MP4. Continuous mode rotates segments on a timer; quota pruning removes oldest finalized files. Mode switching stops/starts cleanly.
- `snapshots.py»: safe filename generation, JPEG capture with configured quality, list/resolve/delete.
- `devices.py»: video device format parsing from `v4l2-ctl --list-formats-ext» and audio device enumeration from sounddevice.
- `auth.py» / `main.py»: FastAPI app factory, Bearer auth for every route, file Range streaming, CORS optional for dev.

## Web gateway

`server.js» exports `createApp», `loadConfig», password hashing/verification helpers and `startServer» for local tests. In production it is the only LAN-facing service. It:

- serves `public/index.html», `app.js», `styles.css» with CSP/security headers
- stores session state in memory via express-session; cookie HttpOnly/SameSite=Lax
- rate-limits failed logins per IP
- proxies all API calls with backend token injection and strips token from client responses
- avoids exposing `streamToken» or `pyStreamBase» to the browser

## Deployment

- systemd units in `deploy/systemd/» run backend and web as `webcam» user with sandboxing and `Restart=always».
- config in `/etc/webcam-yj/webcam.env» (0600, root-owned) loaded by systemd.
- data under `/var/lib/webcam-yj/{recordings,snapshots}».
- `deploy/install.sh» bootstraps from GitHub (or local checkout), detects devices, installs Python 3.13 venv + Node deps, generates secrets, renders units and enables services.

## Media lifecycle

- Offer arrives: cancel idle timer, start camera and audio if needed.
- Viewer connects: count viewer, activate audio subscription.
- Viewer closes and no pending peers and no active recording: start idle timer (`IDLE_RELEASE_MS»).
- Recording active: prevents idle release; stop recording schedules idle release if no viewers.
- Snapshot capture briefly ensures camera is running then schedules release if idle.

## Test strategy (local scripts only)

- Backend pytest: unit tests for config/profiles/camera freshness/audio/recorder/snapshot/devices + ASGI API tests using fakes.
- Node `node:test»: password hashing, login rate limiting, session cookie, token-injecting proxy, range streaming proxy, validation.
- `scripts/e2e_check.py»: real browser-equivalent flow against deployed gateway (auth → same-origin offer → aiortc video/audio frames at 1080p → snapshot → recording MP4 range playback → mode switch → devices/debug → idle release).
- `scripts/test_all.sh»: runs all local checks. No GitHub Actions workflow is configured by design.
