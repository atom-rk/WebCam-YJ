#!/usr/bin/env bash
set -eo pipefail
umask 022

APP_NAME="webcam-yj"
INSTALL_DIR="/opt/webcam-yj"
DATA_DIR="/var/lib/webcam-yj"
CONFIG_DIR="/etc/webcam-yj"
CONFIG_FILE="/etc/webcam-yj/webcam.env"
SERVICE_USER="webcam"
WEB_PORT="3000"
WEB_HOST="0.0.0.0"
STUN_PORT="3478"
STREAM_PORT="41201"
STREAM_HOST="127.0.0.1"
MODE="on_demand"
SEGMENT_SECONDS="120"
MAX_BYTES="5368709120"
ADMIN_PASSWORD=""
PASSWORD_KNOWN=0
NON_INTERACTIVE=0
ROTATE_SECRETS=0
SKIP_VERIFY=0

log() { printf '[INFO] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
die() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }

configure_firewall() {
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | head -5 | grep -qi 'Status: active'; then
    log "Allowing web port $WEB_PORT on tailscale0 through ufw..."
    if ! ufw allow in on tailscale0 to any port "$WEB_PORT" proto tcp >/dev/null 2>&1; then
      warn "could not add ufw rule for tailscale0 port $WEB_PORT; add it manually"
    fi
    if ! ufw allow in on tailscale0 to any port "$STUN_PORT" proto udp >/dev/null 2>&1; then
      warn "could not add ufw rule for tailscale0 STUN port $STUN_PORT; add it manually"
    fi
  elif command -v iptables >/dev/null 2>&1; then
    if iptables -S INPUT 2>/dev/null | grep -qE '^-P INPUT (DROP|REJECT)'; then
      if ! iptables -C INPUT -i tailscale0 -p tcp --dport "$WEB_PORT" -j ACCEPT >/dev/null 2>&1; then
        if iptables -I INPUT 1 -i tailscale0 -p tcp --dport "$WEB_PORT" -j ACCEPT >/dev/null 2>&1; then
          log "Added iptables accept rule for tailscale0 port $WEB_PORT (persist with your firewall manager)"
        else
          warn "could not add iptables rule for tailscale0 port $WEB_PORT; add it manually"
        fi
      fi
      if ! iptables -C INPUT -i tailscale0 -p udp --dport "$STUN_PORT" -j ACCEPT >/dev/null 2>&1; then
        if iptables -I INPUT 1 -i tailscale0 -p udp --dport "$STUN_PORT" -j ACCEPT >/dev/null 2>&1; then
          log "Added iptables accept rule for tailscale0 STUN udp port $STUN_PORT (persist with your firewall manager)"
        else
          warn "could not add iptables rule for tailscale0 STUN port $STUN_PORT; add it manually"
        fi
      fi
    fi
  fi
}

usage() {
  cat <<'EOF'
WebCam-YJ one-click installer (Debian 13 / Kali)

Usage:
  bash deploy/install.sh [options]

Options:
  --password PASS          Admin web login password
  --password-file FILE     Read admin password from file
  --port PORT              Web listening port (default: 3000)
  --mode MODE              on_demand or continuous (default: on_demand)
  --segment-seconds N      Continuous segment length seconds (default: 120)
  --max-bytes N            Recording disk quota in bytes (default: 5368709120)
  --install-dir DIR        Application dir (default: /opt/webcam-yj)
  --data-dir DIR           Data dir for recordings/snapshots (default: /var/lib/webcam-yj)
  --non-interactive        Do not prompt, use flags/defaults (random password if omitted)
  --rotate-secrets         Regenerate STREAM_TOKEN/SESSION_SECRET even if config exists
  --skip-verify            Skip post-install smoke test
  -h, --help               Show help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --password) ADMIN_PASSWORD="$2"; PASSWORD_KNOWN=1; shift 2 ;;
    --password-file) [ -f "$2" ] || die "password file not found: $2"; ADMIN_PASSWORD="$(cat "$2")"; PASSWORD_KNOWN=1; shift 2 ;;
    --port) WEB_PORT="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --segment-seconds) SEGMENT_SECONDS="$2"; shift 2 ;;
    --max-bytes) MAX_BYTES="$2"; shift 2 ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --data-dir) DATA_DIR="$2"; shift 2 ;;
    --non-interactive|-y) NON_INTERACTIVE=1; shift ;;
    --rotate-secrets) ROTATE_SECRETS=1; shift ;;
    --skip-verify) SKIP_VERIFY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (use --help)" ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [ ! -f "$REPO_ROOT/backend/pyproject.toml" ]; then
  log "Downloading WebCam-YJ source from GitHub..."
  TMP_DIR="$(mktemp -d /tmp/webcam-yj-install.XXXXXX)"
  cleanup() { rm -rf "$TMP_DIR"; }
  trap cleanup EXIT
  ARCHIVE_URL="https://github.com/atom-rk/WebCam-YJ/archive/refs/heads/main.tar.gz?v=$(date +%s)"
  curl -fsSL --retry 4 --retry-all-errors --connect-timeout 10 --max-time 180 -o "$TMP_DIR/repo.tar.gz" "$ARCHIVE_URL" || die "failed to download source archive"
  tar -xzf "$TMP_DIR/repo.tar.gz" -C "$TMP_DIR" || die "failed to extract source archive"
  EXTRACTED="$(find "$TMP_DIR" -maxdepth 1 -type d -name 'WebCam-YJ-*' | head -1)"
  [ -n "$EXTRACTED" ] || die "extracted source directory not found"
  bash "$EXTRACTED/deploy/install.sh" "$@"
  exit $?
fi

[ "$(id -u)" -eq 0 ] || die "please run as root"
. /etc/os-release
case "$ID" in
  debian)
    [ "$VERSION_ID" = "13" ] || die "only Debian 13 is supported for Debian (found $VERSION_ID); Kali is also supported"
    ;;
  kali) ;;
  *) die "unsupported OS: $ID (supported: Debian 13, Kali)" ;;
esac

case "$MODE" in
  on_demand|continuous) ;;
  *) die "--mode must be on_demand or continuous" ;;
esac
case "$WEB_PORT" in
  ''|*[!0-9]*) die "--port must be numeric" ;;
esac
case "$SEGMENT_SECONDS" in
  ''|*[!0-9]*) die "--segment-seconds must be numeric" ;;
esac
if [ "$SEGMENT_SECONDS" -lt 10 ]; then die "--segment-seconds must be >= 10"; fi
case "$MAX_BYTES" in
  ''|*[!0-9]*) die "--max-bytes must be numeric" ;;
esac

if [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ]; then
  printf 'Web port [%s]: ' "$WEB_PORT"
  read -r INPUT_PORT
  if [ -n "$INPUT_PORT" ]; then WEB_PORT="$INPUT_PORT"; fi
  printf 'Recording mode on_demand/continuous [%s]: ' "$MODE"
  read -r INPUT_MODE
  if [ -n "$INPUT_MODE" ]; then MODE="$INPUT_MODE"; fi
  case "$MODE" in
    on_demand|continuous) ;;
    *) die "invalid recording mode: $MODE" ;;
  esac
  if [ "$PASSWORD_KNOWN" -eq 0 ]; then
    printf 'Admin password (leave blank to generate): '
    read -r INPUT_PASSWORD
    if [ -n "$INPUT_PASSWORD" ]; then ADMIN_PASSWORD="$INPUT_PASSWORD"; PASSWORD_KNOWN=1; fi
  fi
fi

log "Installing OS dependencies..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
MISSING_PKGS=""
for pkg in python3.13 python3.13-venv v4l-utils libportaudio2 curl ca-certificates openssl; do
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    MISSING_PKGS="$MISSING_PKGS $pkg"
  fi
done
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  MISSING_PKGS="$MISSING_PKGS nodejs npm"
fi
if [ -n "$MISSING_PKGS" ]; then
  log "Installing packages:$MISSING_PKGS"
  apt-get install -y -qq --no-install-recommends $MISSING_PKGS >/dev/null
fi

[ -x /usr/bin/python3.13 ] || die "python3.13 not found after install"
command -v npm >/dev/null 2>&1 || die "npm not found after install"
SYSTEMCTL_BIN="$(command -v systemctl || true)"
[ -n "$SYSTEMCTL_BIN" ] || SYSTEMCTL_BIN="/usr/bin/systemctl"
NODE_BIN="$(command -v node || true)"
[ -n "$NODE_BIN" ] || die "node not found after install"
NODE_MAJOR="$("$NODE_BIN" -p 'process.versions.node.split(".")[0]')"
[ "$NODE_MAJOR" -ge 18 ] || die "Node.js >= 18 is required (found $NODE_MAJOR)"

log "Preparing service user and directories..."
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi
usermod -a -G video,audio "$SERVICE_USER" >/dev/null 2>&1 || true
mkdir -p "$INSTALL_DIR" "$CONFIG_DIR" "$DATA_DIR/recordings" "$DATA_DIR/snapshots"
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
chmod 750 "$DATA_DIR"
chmod 700 "$CONFIG_DIR"

log "Installing application files to $INSTALL_DIR..."
if systemctl list-unit-files >/dev/null 2>&1; then
  systemctl stop webcam-yj-backend webcam-yj-web >/dev/null 2>&1 || true
fi
tar -C "$REPO_ROOT" \
  --exclude='./.git' \
  --exclude='./logs' \
  --exclude='./data' \
  --exclude='./backend/.env' \
  --exclude='./web/.env' \
  --exclude='./backend/.venv' \
  --exclude='./backend/.venv*' \
  --exclude='./backend/.pytest_cache' \
  --exclude='./backend/.ruff_cache' \
  --exclude='./web/node_modules' \
  --exclude='*.tar.gz' \
  --exclude='*.pyc' \
  --exclude='__pycache__' \
  -cf - . | tar -C "$INSTALL_DIR" -xf -
chmod 755 "$INSTALL_DIR/deploy/run-backend.sh" "$INSTALL_DIR/deploy/install.sh" "$INSTALL_DIR/deploy/uninstall.sh" "$INSTALL_DIR/scripts/"*.sh

log "Installing Python 3.13 virtual environment..."
VENV_DIR="$INSTALL_DIR/backend/.venv"
if [ ! -x "$VENV_DIR/bin/python" ] || ! "$VENV_DIR/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 13)' >/dev/null 2>&1; then
  rm -rf "$VENV_DIR"
  /usr/bin/python3.13 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install -q --disable-pip-version-check -r "$INSTALL_DIR/backend/requirements.lock"
SITE_PACKAGES="$("$VENV_DIR/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
printf '%s\n' "$INSTALL_DIR/backend/src" > "$SITE_PACKAGES/webcam_yj.pth"

log "Installing Node.js web dependencies..."
(cd "$INSTALL_DIR/web" && npm ci --omit=dev --no-audit --no-fund >/dev/null)

chmod -R a+rX "$INSTALL_DIR/backend/.venv" "$INSTALL_DIR/web/node_modules" "$INSTALL_DIR"

log "Detecting camera and audio devices..."
CAMERA_DEVICE=""
for candidate in /dev/v4l/by-id/*Lanseyaoji*-video-index0 /dev/v4l/by-id/*-video-index0; do
  if [ -e "$candidate" ]; then
    CAMERA_DEVICE="$candidate"
    break
  fi
done
if [ -z "$CAMERA_DEVICE" ]; then
  CAMERA_DEVICE="/dev/video0"
  warn "no /dev/v4l/by-id camera found, falling back to /dev/video0"
fi
AUDIO_ENABLED="0"
if grep -qi 'Lanseyaoji' /proc/asound/cards 2>/dev/null; then
  AUDIO_ENABLED="1"
else
  warn "Lanseyaoji audio card not found; deploying with audio disabled"
fi

STREAM_TOKEN=""
SESSION_SECRET=""
WEB_PASSWORD_HASH=""
if [ -f "$CONFIG_FILE" ] && [ "$ROTATE_SECRETS" -eq 0 ]; then
  STREAM_TOKEN="$(grep '^STREAM_TOKEN=' "$CONFIG_FILE" | head -1 | cut -d= -f2-)"
  SESSION_SECRET="$(grep '^SESSION_SECRET=' "$CONFIG_FILE" | head -1 | cut -d= -f2-)"
  WEB_PASSWORD_HASH="$(grep '^WEB_PASSWORD_HASH=' "$CONFIG_FILE" | head -1 | cut -d= -f2-)"
  log "Existing config found; preserving tokens and admin password hash"
fi
if [ -z "$STREAM_TOKEN" ]; then STREAM_TOKEN="$(openssl rand -hex 32)"; fi
if [ -z "$SESSION_SECRET" ]; then SESSION_SECRET="$(openssl rand -hex 32)"; fi

if [ "$PASSWORD_KNOWN" -eq 0 ]; then
  if [ -z "$WEB_PASSWORD_HASH" ]; then
    ADMIN_PASSWORD="$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | cut -c1-20)"
    PASSWORD_KNOWN=1
    HASH_VALUE="$(python3.13 - "$ADMIN_PASSWORD" <<'PY'
import sys, hashlib, secrets
pw = sys.argv[1].encode()
salt = secrets.token_bytes(16)
digest = hashlib.scrypt(pw, salt=salt, n=16384, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)
print("scrypt:16384:8:1:" + salt.hex() + ":" + digest.hex())
PY
)"
    WEB_PASSWORD_HASH="$HASH_VALUE"
  fi
elif [ "$PASSWORD_KNOWN" -eq 1 ]; then
  HASH_VALUE="$(python3.13 - "$ADMIN_PASSWORD" <<'PY'
import sys, hashlib, secrets
pw = sys.argv[1].encode()
salt = secrets.token_bytes(16)
digest = hashlib.scrypt(pw, salt=salt, n=16384, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)
print("scrypt:16384:8:1:" + salt.hex() + ":" + digest.hex())
PY
)"
  WEB_PASSWORD_HASH="$HASH_VALUE"
fi
[ -n "$WEB_PASSWORD_HASH" ] || die "failed to determine admin password hash"

log "Writing $CONFIG_FILE..."
cat > "$CONFIG_FILE" <<EOF
CAMERA_DEVICE=$CAMERA_DEVICE
STREAM_HOST=$STREAM_HOST
STREAM_PORT=$STREAM_PORT
STREAM_WIDTH=1920
STREAM_HEIGHT=1080
STREAM_FPS=30
STREAM_FOURCC=MJPG
STREAM_PROFILES=1920x1080@30:MJPG,1920x1080@25:MJPG,1280x720@30:MJPG,1280x720@25:MJPG,640x480@30:MJPG,640x480@30:YUYV
STREAM_MAX_BITRATE_KBPS=4000
STREAM_TOKEN=$STREAM_TOKEN
ICE_SERVERS=
ICE_GATHER_TIMEOUT_MS=3000
IDLE_RELEASE_MS=5000
ALLOWED_ORIGINS=
AUDIO_ENABLED=$AUDIO_ENABLED
AUDIO_DEVICE_NAME=Lanseyaoji
AUDIO_DEVICE_INDEX=
AUDIO_SAMPLE_RATE=48000
AUDIO_CHANNELS=1
AUDIO_QUEUE_FRAMES=10
AUDIO_BLOCK_DURATION_MS=20
DATA_DIR=$DATA_DIR
RECORD_ENABLED=1
RECORD_MODE=$MODE
RECORD_SEGMENT_SECONDS=$SEGMENT_SECONDS
RECORD_MAX_BYTES=$MAX_BYTES
RECORD_VIDEO_CRF=28
RECORD_VIDEO_PRESET=ultrafast
SNAPSHOT_QUALITY=90
CAMERA_INIT_CONTROLS=exposure_dynamic_framerate=0
CAMERA_FPS_DOWNGRADE_RATIO=0.55
CAMERA_FPS_DOWNGRADE_WINDOWS=2
WEB_HOST=$WEB_HOST
WEB_PORT=$WEB_PORT
STUN_ENABLED=1
STUN_PORT=$STUN_PORT
WEB_PASSWORD_HASH=$WEB_PASSWORD_HASH
SESSION_SECRET=$SESSION_SECRET
PY_STREAM_BASE=http://127.0.0.1:$STREAM_PORT
CONNECT_RETRY_WINDOW_MS=8000
LOGIN_MAX_FAILURES=5
LOGIN_WINDOW_MS=900000
SESSION_COOKIE_SECURE=0
EOF
chown root:root "$CONFIG_FILE"
chmod 600 "$CONFIG_FILE"

log "Installing systemd services..."
render_unit() {
  SRC="$1"
  DST="$2"
  sed -e "s#@INSTALL_DIR@#$INSTALL_DIR#g" \
      -e "s#@DATA_DIR@#$DATA_DIR#g" \
      -e "s#@SERVICE_USER@#$SERVICE_USER#g" \
      -e "s#@NODE_BIN@#$NODE_BIN#g" \
      -e "s#@SYSTEMCTL@#$SYSTEMCTL_BIN#g" \
      "$SRC" > "$DST"
  chmod 644 "$DST"
}
render_unit "$INSTALL_DIR/deploy/systemd/webcam-yj-backend.service" /etc/systemd/system/webcam-yj-backend.service
render_unit "$INSTALL_DIR/deploy/systemd/webcam-yj-web.service" /etc/systemd/system/webcam-yj-web.service
render_unit "$INSTALL_DIR/deploy/systemd/webcam-yj-reload.path" /etc/systemd/system/webcam-yj-reload.path
render_unit "$INSTALL_DIR/deploy/systemd/webcam-yj-reload.service" /etc/systemd/system/webcam-yj-reload.service
rm -f /etc/sudoers.d/webcam-yj
systemctl daemon-reload
systemctl enable webcam-yj-backend.service webcam-yj-web.service webcam-yj-reload.path >/dev/null
systemctl restart webcam-yj-backend.service webcam-yj-web.service
systemctl restart webcam-yj-reload.path
configure_firewall

log "Waiting for services to come up..."
READY=0
for i in $(seq 1 30); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$WEB_PORT/app-config" >/dev/null 2>&1 && curl -fsS --max-time 2 -H "Authorization: Bearer $STREAM_TOKEN" "http://127.0.0.1:$STREAM_PORT/healthz" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done
if [ "$READY" -ne 1 ]; then
  echo '--- backend journal ---' >&2
  journalctl -u webcam-yj-backend -n 60 --no-pager >&2 || true
  echo '--- web journal ---' >&2
  journalctl -u webcam-yj-web -n 60 --no-pager >&2 || true
  die "services did not become ready; check logs above"
fi

if [ "$SKIP_VERIFY" -eq 0 ]; then
  if [ "$PASSWORD_KNOWN" -eq 1 ]; then
    "$VENV_DIR/bin/python" "$INSTALL_DIR/scripts/smoke_test.py" --web-base "http://127.0.0.1:$WEB_PORT" --password "$ADMIN_PASSWORD"
  else
    curl -fsS --max-time 5 -H "Authorization: Bearer $STREAM_TOKEN" "http://127.0.0.1:$STREAM_PORT/healthz" >/dev/null
    log "Smoke login skipped because existing admin password was preserved"
  fi
fi

log "Installation complete."
printf '\n'
printf '  Web URLs (pick your LAN address):\n'
FOUND_IP=0
for ip in $(hostname -I 2>/dev/null); do
  case "$ip" in
    127.*|*:*) continue ;;
  esac
  printf '    http://%s:%s\n' "$ip" "$WEB_PORT"
  FOUND_IP=1
done
if [ "$FOUND_IP" -eq 0 ]; then
  printf '    http://127.0.0.1:%s\n' "$WEB_PORT"
fi
printf '  Camera:       %s\n' "$CAMERA_DEVICE"
printf '  Data dir:     %s\n' "$DATA_DIR"
printf '  Services:     webcam-yj-backend.service, webcam-yj-web.service\n'
printf '  Logs:         journalctl -u webcam-yj-backend -f / journalctl -u webcam-yj-web -f\n'
if [ "$PASSWORD_KNOWN" -eq 1 ]; then
  printf '  Admin pass:   %s\n' "$ADMIN_PASSWORD"
else
  printf '  Admin pass:   (existing password preserved)\n'
fi
printf '\n'
