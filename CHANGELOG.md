# Changelog

## Unreleased

- Added CAMERA_INIT_CONTROLS startup application (default exposure_dynamic_framerate=0) and kept fallback ladder monotonic below selected profile; installer now lists IPv4 LAN URLs and skips unnecessary apt recommends/packages for faster edge-box installs.

- Added live camera controls page (sliders/buttons/toggles/menus) backed by V4L2 for image, exposure, white balance and PTZ/zoom controls; endpoints GET/PUT /api/camera/controls. Verified image/exposure effects on RK3; PTZ values accepted with subtle visual effect.

- Chinese UI translations for all pages/messages; added Settings tab for changing admin password and runtime media/recording configuration (persisted in DATA_DIR/settings.json, backend restart via systemd path unit trigger); added focused camera capability notes (no focus control exposed by the camera).

- Added built-in STUN server (UDP 3478) and iceServers discovery via app-config; fixes Chrome/Edge mDNS .local candidate failures over Tailscale. Installer opens UDP 3478 on tailscale0; uninstaller removes it.

- Installer now explicitly allows the web gateway port on `tailscale0» via UFW (or iptables fallback); uninstaller removes the rule. Tailscale/LAN access documented.

## v0.2.0

- Added same-origin Node gateway with server-side token injection; backend binds loopback only.
- Added scrypt password hashing, login rate limiting, security headers, session protections.
- Added 1080p@30 MJPG capture with automatic profile fallback ladder and FPS monitoring.
- Added snapshots, on-demand and continuous segmented MP4 recording, HTTP Range playback, quota pruning.
- Added device enumeration and debug/status APIs plus Web UI tabs for live/recordings/snapshots/debug.
- Added one-click Debian 13 / Kali installer with systemd services and uninstaller.
- Added local test suite (pytest + node:test + e2e_check.py + test_all.sh).
- Repository restructured with docs, security guide, API reference and MIT license.
