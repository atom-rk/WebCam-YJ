# Deployment Guide

## Supported systems

- **Debian 13** (production target)
- **Kali Linux rolling** (compatible test/dev boxes such as RK3)

Both require root/sudo access, systemd, apt, network access to packages/registries, and a USB camera (Lanseyaoji by-id path recommended).

## One-click install

```bash
d=$(mktemp -d) && curl -fsSL -o "$d/install.sh" "https://raw.githubusercontent.com/atom-rk/WebCam-YJ/main/deploy/install.sh?v=$(date +%s)" && bash "$d/install.sh"; rm -rf "$d"
```

If running interactively, the script asks for the web port, recording mode and admin password (blank generates a strong random password). For automation:

```bash
bash deploy/install.sh --non-interactive --password 'strong-password' --mode on_demand --port 3000
```

Useful flags:

- `--password PASS` / `--password-file FILE`: set admin login password
- `--port PORT`: web listen port (default 3000)
- `--mode on_demand|continuous`: default recording mode
- `--segment-seconds N`: continuous segment length, default 120
- `--max-bytes N`: recording quota, default 5 GiB
- `--install-dir DIR`: application path, default `/opt/webcam-yj`
- `--data-dir DIR`: recordings/snapshots path, default `/var/lib/webcam-yj`
- `--non-interactive`: never prompt
- `--rotate-secrets`: regenerate backend token and session secret on upgrade
- `--skip-verify`: skip post-install smoke test

Re-running the installer is an idempotent upgrade: code and systemd units are refreshed while existing secrets/admin password hash are preserved unless replaced via flags.

## Paths and services

| Item | Path/unit |
| --- | --- |
| Application code | `/opt/webcam-yj` |
| Python venv | `/opt/webcam-yj/backend/.venv` |
| Config (0600 root) | `/etc/webcam-yj/webcam.env` |
| Recordings | `/var/lib/webcam-yj/recordings` |
| Snapshots | `/var/lib/webcam-yj/snapshots` |
| Backend service | `webcam-yj-backend.service` |
| Web gateway service | `webcam-yj-web.service` |

Both services run as system user `webcam` (supplementary groups `video` and `audio`), are enabled at boot and use `Restart=always`.

## Tailscale access

The web gateway listens on `0.0.0.0:3000` and is reachable via the box's Tailscale IP as well as the LAN IP. During installation, if UFW is active the installer adds a scoped rule for the Tailscale interface:

```bash
ufw allow in on tailscale0 to any port 3000 proto tcp
```

If you use a custom firewall instead of UFW, allow TCP port 3000 on `tailscale0` manually. The backend API remains bound to `127.0.0.1:41201` and is not exposed on Tailscale; only the authenticated Node gateway is reachable.

Find the Tailscale address and verify:

```bash
tailscale ip -4
ufw status | grep 3000
curl -fsS http://$(tailscale ip -4):3000/app-config
```

The uninstaller removes the UFW rule automatically. Access control within the tailnet is governed by your Tailscale ACLs.

## Service management

```bash
systemctl status webcam-yj-backend webcam-yj-web
systemctl restart webcam-yj-backend webcam-yj-web
journalctl -u webcam-yj-backend -f
journalctl -u webcam-yj-web -f
```

Health checks (from the box):

```bash
curl -fsS http://127.0.0.1:3000/app-config
curl -fsS -X POST -H 'Content-Type: application/json' -d '{"password":"YOUR_PASSWORD"}' http://127.0.0.1:3000/login
```

Backend is bound to `127.0.0.1:41201`; only Node port `3000` is exposed to the LAN.

## Camera and resolution

The default target is `1920x1080@30 MJPG` with fallback:

`1920x1080@30:MJPG -> 1920x1080@25:MJPG -> 1280x720@30:MJPG -> 1280x720@25:MJPG -> 640x480@30:MJPG -> 640x480@30:YUYV`

If measured capture FPS stays below `55%` of target for two consecutive 3-second windows, the backend downgrades and records the switch reason (visible in Debug tab / `/api/debug/status`). The camera supports 1080p30 MJPG on RK3 and was verified at ~30 FPS while streaming and recording.

Check supported modes manually:

```bash
v4l2-ctl -d /dev/v4l/by-id/usb-FCE_V03_Lanseyaoji_200901010001-video-index0 --list-formats-ext
```

## Data management
## 系统设置与密码修改

登录后在“系统设置”页可以修改管理员密码，并调整采集分辨率、麦克风开关、录制模式、分段时长、录像磁盘配额和抓拍质量。运行时配置保存在 /var/lib/webcam-yj/settings.json（0600，由 webcam 用户读写，密码以 scrypt 哈希保存）。保存媒体配置时，Node 网关写入触发文件 /var/lib/webcam-yj/restart-backend.request，由 systemd path 单元 webcam-yj-reload.path / webcam-yj-reload.service 以 root 身份重启 webcam-yj-backend.service 使配置生效（无需 sudo，也不放宽 Web 服务的 NoNewPrivileges）；卸载脚本会移除相关单元。


- Recordings are stored as `YYYYMMDD-HHMMSS-manual-<id>.mp4` (on-demand) or `...-cont-<id>.mp4` (continuous segments).
- Oldest recordings are pruned automatically when total recordings exceed `RECORD_MAX_BYTES`.
- Snapshots are `YYYYMMDD-HHMMSS-<label>-<id>.jpg` under `snapshots/`.
- Both can be downloaded/deleted from the web UI or API; deleting a recording requires it not be the active file.

## Uninstall

```bash
bash /opt/webcam-yj/deploy/uninstall.sh
# also remove recordings/snapshots:
bash /opt/webcam-yj/deploy/uninstall.sh --purge-data --yes
```

## Troubleshooting

- **Services fail to start**: `journalctl -u webcam-yj-backend -n 100 --no-pager`; check camera/audio device presence and config permissions.
- **Camera not found**: verify `/dev/v4l/by-id/` symlink; adjust `CAMERA_DEVICE` in `/etc/webcam-yj/webcam.env` and restart backend.
- **Audio unavailable**: check `/proc/asound/cards` for `Lanseyaoji`; `AUDIO_ENABLED=0` runs video-only gracefully.
- **Port already in use**: stop the previous service/process listening on 3000 or 41201 before installing, or use `--port`.
- **Slow/choppy video**: check Debug tab `measured_fps`, `active_profile` and `profile_switches`; 1080p needs MJPG and sufficient CPU. Automatic fallback may select 720p; check `journalctl` for downgrade logs.
- **Forgot admin password**: re-run installer with `--password 'new-password'` (preserves tokens, updates hash), then restart `webcam-yj-web`.

## Security note

This deployment is LAN-only by design. Do not expose port 3000 directly to the internet without adding TLS/reverse proxy, stronger auth/rate limiting review, and WAN hardening (TURN/STUN or tunnel) in a future iteration.

## 镜头实时控制

登录后在“镜头控制”页可实时调整 V4L2 图像/曝光/云台/变焦控制项；后端通过 v4l2-ctl 直接写入摄像头设备，效果同时作用于 WebRTC 实时流和录制文件。该摄像头无 focus 对焦控制项；pan/tilt/zoom 控制值可设置，但在当前固定室内画面中视觉变化较小，图像与曝光类控制（亮度、对比度、饱和度、锐度、曝光时间）实测有明显画面变化。

## 初始摄像头控制

安装配置包含 CAMERA_INIT_CONTROLS=exposure_dynamic_framerate=0，后端启动时通过 v4l2-ctl 应用，避免低照度下摄像头降到约 15fps；可在“镜头控制”页随时开启/关闭动态帧率。
