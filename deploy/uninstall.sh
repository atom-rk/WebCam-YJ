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
systemctl stop webcam-yj-backend webcam-yj-web webcam-yj-reload.path >/dev/null 2>&1 || true
systemctl disable webcam-yj-backend webcam-yj-web webcam-yj-reload.path >/dev/null 2>&1 || true
rm -f /etc/systemd/system/webcam-yj-backend.service /etc/systemd/system/webcam-yj-web.service /etc/systemd/system/webcam-yj-reload.path /etc/systemd/system/webcam-yj-reload.service
rm -f /etc/sudoers.d/webcam-yj
systemctl daemon-reload >/dev/null 2>&1 || true

WEB_PORT="$(grep '^WEB_PORT=' "$CONFIG_DIR/webcam.env" 2>/dev/null | head -1 | cut -d= -f2-)"
if [ -z "$WEB_PORT" ]; then WEB_PORT="3000"; fi
STUN_PORT="$(grep '^STUN_PORT=' "$CONFIG_DIR/webcam.env" 2>/dev/null | head -1 | cut -d= -f2-)"
if [ -z "$STUN_PORT" ]; then STUN_PORT="3478"; fi
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | head -5 | grep -qi 'Status: active'; then
  ufw --force delete allow in on tailscale0 to any port "$WEB_PORT" proto tcp >/dev/null 2>&1 || true
  ufw --force delete allow in on tailscale0 to any port "$STUN_PORT" proto udp >/dev/null 2>&1 || true
fi
if command -v iptables >/dev/null 2>&1; then
  while iptables -C INPUT -i tailscale0 -p tcp --dport "$WEB_PORT" -j ACCEPT >/dev/null 2>&1; do
    iptables -D INPUT -i tailscale0 -p tcp --dport "$WEB_PORT" -j ACCEPT >/dev/null 2>&1 || break
  done
  while iptables -C INPUT -i tailscale0 -p udp --dport "$STUN_PORT" -j ACCEPT >/dev/null 2>&1; do
    iptables -D INPUT -i tailscale0 -p udp --dport "$STUN_PORT" -j ACCEPT >/dev/null 2>&1 || break
  done
fi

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
