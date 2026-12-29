#!/usr/bin/env bash
set -eo pipefail

INSTALL_DIR="/opt/webcam-yj"
DATA_DIR="/var/lib/webcam-yj"
CONFIG_DIR="/etc/webcam-yj"
SERVICE_USER="webcam"
PURGE_DATA=0
ASSUME_YES=0

log() { printf '[INFO] %s\n' "$*"; }
die() { printf '[ERROR] %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --purge-data) PURGE_DATA=1; shift ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --data-dir) DATA_DIR="$2"; shift 2 ;;
    -h|--help)
      cat <<'EOF'
WebCam-YJ uninstaller
Options:
  --purge-data     Also delete recordings and snapshots
  --yes, -y        Do not ask for confirmation
EOF
      exit 0
      ;;
    *) die "unknown option: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "please run as root"

if [ "$ASSUME_YES" -eq 0 ]; then
  if [ "$PURGE_DATA" -eq 1 ]; then
    printf 'This will remove WebCam-YJ services, code, config and DATA (%s). Continue? [y/N] ' "$DATA_DIR"
  else
    printf 'This will remove WebCam-YJ services, code and config (data kept). Continue? [y/N] '
  fi
  read -r ANSWER
  case "$ANSWER" in
    y|Y|yes|YES) ;;
    *) log "Aborted"; exit 0 ;;
  esac
fi

log "Stopping and disabling services..."
systemctl stop webcam-yj-backend webcam-yj-web >/dev/null 2>&1 || true
systemctl disable webcam-yj-backend webcam-yj-web >/dev/null 2>&1 || true
rm -f /etc/systemd/system/webcam-yj-backend.service /etc/systemd/system/webcam-yj-web.service
systemctl daemon-reload >/dev/null 2>&1 || true

log "Removing application and config..."
rm -rf "$INSTALL_DIR" "$CONFIG_DIR"
if [ "$PURGE_DATA" -eq 1 ]; then
  log "Removing data directory $DATA_DIR..."
  rm -rf "$DATA_DIR"
else
  log "Keeping data directory $DATA_DIR"
fi
if id -u "$SERVICE_USER" >/dev/null 2>&1; then
  userdel "$SERVICE_USER" >/dev/null 2>&1 || true
fi
log "Uninstall complete."
