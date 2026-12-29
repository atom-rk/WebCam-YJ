# Security

## Current protections

- **Tailscale access**: the installer adds a UFW rule allowing only the Node gateway port on `tailscale0» (LAN/Tailscale users still need login). Backend `41201» remains loopback-only. Tailnet ACLs are the outer access-control layer.
- **Backend is loopback-only in production**: `STREAM_HOST=127.0.0.1`, port `41201`, Bearer token required on every endpoint.
- **Token convergence**: Node gateway keeps `STREAM_TOKEN` server-side and injects `Authorization: Bearer ...` on proxied requests. Browser `app-config` and login responses do not contain the token.
- **Admin auth**: password stored as scrypt hash (`scrypt:16384:8:1:<salt>:<hash>`) in root-owned `/etc/webcam-yj/webcam.env` (mode 0600). Only the hash is stored by the installer; plaintext is printed once at install time.
- **Login rate limiting**: per-IP failure counter (default 5 failures / 15 minutes) returns 429 while locked.
- **Sessions**: `express-session` cookie is `HttpOnly`, `SameSite=Lax`; `SESSION_SECRET` is random 32-byte hex.
- **Headers**: CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` applied globally.
- **File APIs**: snapshot/recording names are validated (no path separators or `..`); only `.jpg`/`.mp4` within configured data dirs are served.
- **Runtime settings**: the settings page writes /var/lib/webcam-yj/settings.json (mode 0600, owner webcam). It stores the password hash override and non-secret media/recording overrides. Backend restart is triggered by writing a file in the data directory; a systemd path unit (webcam-yj-reload.path) runs a oneshot root service that removes the trigger and restarts only webcam-yj-backend.service. The web service keeps NoNewPrivileges=true and never receives sudo rights.
- **Systemd sandboxing**: dedicated `webcam` user, `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ProtectHome=true`, write access limited to `/var/lib/webcam-yj`, `UMask=0077`, `KillSignal=SIGINT` for graceful recording finalize.
- **Recording resilience**: bounded queue drops recording frames if overloaded rather than blocking or crashing live streaming.

## Secret handling rules

- Never commit `backend/.env`, `web/.env`, `/etc/webcam-yj/webcam.env`, recordings, snapshots or logs; `.gitignore` excludes them.
- Use `.env.example` files only for non-secret placeholders.
- Deploy script generates random secrets on install and preserves them on upgrade; use `--rotate-secrets` to force rotation.
- If a GitHub PAT or password was ever shared in plaintext (conversation, chat, shell history), revoke/rotate it after use. In particular, rotate any PAT used to push this repository.

## Intentionally not included yet

- Public internet exposure / WAN viewing
- STUN/TURN ICE servers (only LAN candidates currently)
- HTTPS / reverse proxy termination
- Multi-user accounts / RBAC
- Playwright browser test suite and GitHub Actions CI (tests are local scripts)

## Reporting

This is a private/LAN edge utility. For security issues, contact the repository owner rather than opening a public exploit report.
