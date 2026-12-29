# WebCam-YJ

Browser-based live view, snapshot, recording, playback and device diagnostics for a USB webcam (FCE V03 "Lanseyaoji") on an edge box running Debian 13 (Kali is supported for development boxes).

## Architecture

- `backend/`: FastAPI + aiortc camera streaming service
  - shared camera capture (MJPG, 1080p@30 target with automatic fallback ladder)
  - shared microphone capture (sounddevice)
  - WebRTC offer/answer signaling and multi-viewer tracks
  - snapshot (JPEG), recording (H.264/AAC MP4, on-demand or continuous segmented), device enumeration and debug APIs
- `web/`: Node.js + Express same-origin gateway
  - serves the browser UI and login session
  - proxies all backend API/signaling/file requests and injects the backend Bearer token server-side
  - the browser never receives `STREAM_TOKEN`; backend listens only on loopback in production
- `deploy/`: one-click installer, uninstaller, systemd units and backend launcher
- `scripts/`: local test scripts (`test_all.sh`), end-to-end check (`e2e_check.py`) and quick smoke test (`smoke_test.py`)

## One-click installation (Debian 13 / Kali)

```bash
d=$(mktemp -d) && curl -fsSL -o "$d/install.sh" "https://raw.githubusercontent.com/atom-rk/WebCam-YJ/main/deploy/install.sh?v=$(date +%s)" && bash "$d/install.sh"; rm -rf "$d"
```

The installer:

- installs system dependencies (`python3.13`, Node.js, FFmpeg, `v4l-utils`, `alsa-utils`, PortAudio, etc.)
- creates `/opt/webcam-yj` and `/var/lib/webcam-yj/{recordings,snapshots}`
- detects the `Lanseyaoji` camera by-id path and USB audio card
- generates `STREAM_TOKEN`, `SESSION_SECRET` and either uses `--password` or a random admin password
- installs and starts two systemd services: `webcam-yj-backend.service` and `webcam-yj-web.service`
- runs a smoke test and prints the LAN URL and admin password

Interactive defaults can be changed with flags (see `bash deploy/install.sh --help`), for example:

```bash
bash deploy/install.sh --password 'your-strong-password' --port 3000 --mode on_demand --non-interactive
```

## Tailscale / LAN access

The web gateway listens on `0.0.0.0:3000`, so it serves both the LAN address and the Tailscale address of the edge box. The installer automatically allows the web port on the `tailscale0` interface when UFW is active:

```bash
ufw allow in on tailscale0 to any port 3000 proto tcp
```

Access from another device in the same tailnet with `http://<tailscale-ip>:3000` (for RK3: `http://100.103.60.77:3000`). The Python backend remains loopback-only on `127.0.0.1:41201` and is never exposed through Tailscale.

## Local development (from repository checkout)

```bash
cd backend
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
set -a && . ./.env && set +a
.venv/bin/uvicorn camera_stream.main:app --host "$STREAM_HOST" --port "$STREAM_PORT" --app-dir src
```

```bash
cd web
set -a && . ./.env && set +a
node server.js
```

Create local `.env` files from the examples in `backend/.env.example` and `web/.env.example`. For local use, `PY_STREAM_BASE=http://127.0.0.1:41201`, `WEB_PASSWORD_HASH` can be generated with:

```bash
node --input-type=module -e "import {hashPassword} from './server.js'; console.log(hashPassword('your-password'))"
```

## Features

- **Live view**: WebRTC video + optional USB microphone audio, multi-viewer support, idle release after 5 seconds without viewers/recording.
- **Resolution / clarity**: requests 1920x1080@30 MJPG, with automatic fallback ladder `1920x1080@30 -> 1920x1080@25 -> 1280x720@30 -> 1280x720@25 -> 640x480@30 (MJPG) -> 640x480@30 (YUYV)`. Runtime FPS monitoring downgrades automatically if capture falls below the threshold.
- **Snapshots**: JPEG capture with configurable quality (`SNAPSHOT_QUALITY`), list/download/delete in the UI/API.
- **Recording**: on-demand or continuous segmented MP4 (H.264 + AAC), configurable segment length and disk quota with oldest-file pruning. Recording uses a bounded queue and runs in a dedicated writer thread so live streaming is prioritized.
- **Playback**: in-browser playback with HTTP Range support, download and delete.
- **Device/debug**: video device formats/modes (via `v4l2-ctl`), audio input list, effective/configured profiles, actual FPS, reconnect/profile-switch counters, storage usage, service version.
- **中文界面与系统设置**：Web 前端已中文化，新增“系统设置”页支持修改登录密码、切换采集分辨率配置、启用/停用麦克风、默认录制模式、连续录制分段时长、录像磁盘配额和抓拍 JPEG 质量；保存后后端自动重启生效。
- **镜头实时控制**：新增“镜头控制”页，按分组提供滑块/按钮/开关/下拉菜单实时调整图像（亮度、对比度、饱和度、色调、伽马、锐度、背光、白平衡）、曝光（自动曝光模式、曝光时间）和云台/变焦（Pan/Tilt/Zoom）；修改通过 v4l2-ctl 立即作用于视频流与录像。

## Security model

- Backend binds `127.0.0.1:41201` by default and requires Bearer token on all routes.
- Node gateway is the only LAN-facing service; login session cookie is HttpOnly + SameSite=Lax.
- Admin password is stored as scrypt hash; login attempts are rate limited per IP.
- Secrets live only in `/etc/webcam-yj/webcam.env` (mode 0600, root-owned), loaded by systemd; never committed to Git.
- Not included yet: public internet exposure, STUN/TURN, HTTPS termination or reverse proxy. Add these later when doing WAN/inner-penetration access.

## Local automated tests

```bash
bash scripts/test_all.sh
```

This runs backend `compileall` + `pytest`, Node syntax checks + `node:test` API/proxy tests, and shell syntax checks. There is intentionally no GitHub Actions workflow configured; tests are local-only.

For a full end-to-end check against a running deployment:

```bash
cd backend
.venv/bin/python ../scripts/e2e_check.py --web-base http://127.0.0.1:3000 --password 'admin-password'
```

## Documentation

- `DEPLOYMENT.md`: installation, upgrades, service management and troubleshooting
- `SECURITY.md`: security notes and secret handling
- `docs/API.md`: backend API reference (proxied by Node under `/api/...`)
- `ARCHITECTURE.md`: original design notes

## 摄像头能力说明

FCE V03 Lanseyaoji 通过 UVC 暴露的控制项包括 brightness/contrast/saturation/hue/gamma/sharpness/backlight_compensation、white_balance、exposure、pan/tilt_absolute 和 zoom_absolute(0-3)，没有 focus_absolute/focus_auto 控制项，即硬件/固件未提供电子对焦接口，通常为定焦镜头；因此 Web 端目前无法调焦距。
