#!/bin/bash
# Install the PlanktoSense Wi-Fi setup hotspot (balena wifi-connect) on the Rock 5B.
# Needs NetworkManager managing the Wi-Fi interface (see migrate-wifi-to-nm.sh).
# Run as root from this directory. Idempotent. Does NOT enable the boot fallback;
# do that with `systemctl enable --now planktosense-wifi-fallback` when ready.
set -euo pipefail

WIFI_CONNECT_VERSION="${WIFI_CONNECT_VERSION:-v4.11.92}"
WIFI_CONNECT_DIR=/opt/planktosense/wifi-connect
BIN_DIR=/opt/planktosense/bin
ENV_FILE=/etc/planktosense/wifi-setup.env
HERE="$(cd "$(dirname "$0")" && pwd)"
URL="https://github.com/balena-os/wifi-connect/releases/download/$WIFI_CONNECT_VERSION"

command -v nmcli >/dev/null || { echo "NetworkManager missing: run migrate-wifi-to-nm.sh first" >&2; exit 1; }

if [[ $(cat "$WIFI_CONNECT_DIR/VERSION" 2>/dev/null) != "$WIFI_CONNECT_VERSION" ]]; then
    tmp=$(mktemp -d)
    curl -fsSL "$URL/wifi-connect-aarch64-unknown-linux-gnu.tar.gz" -o "$tmp/bin.tar.gz"
    curl -fsSL "$URL/wifi-connect-ui.tar.gz" -o "$tmp/ui.tar.gz"
    rm -rf "$WIFI_CONNECT_DIR"
    mkdir -p "$WIFI_CONNECT_DIR/ui"
    tar -xzf "$tmp/bin.tar.gz" -C "$WIFI_CONNECT_DIR" --no-same-owner
    tar -xzf "$tmp/ui.tar.gz" -C "$WIFI_CONNECT_DIR/ui" --no-same-owner
    echo "$WIFI_CONNECT_VERSION" >"$WIFI_CONNECT_DIR/VERSION"
    rm -rf "$tmp"
fi
chown -R root:root "$WIFI_CONNECT_DIR"
# Brand the portal page title.
sed -i 's|<title>[^<]*</title>|<title>PlanktoSense Wi-Fi setup</title>|' "$WIFI_CONNECT_DIR/ui/index.html"

install -D -m 0755 "$HERE/planktosense-wifi-setup.sh" "$BIN_DIR/planktosense-wifi-setup.sh"
install -m 0644 "$HERE/planktosense-wifi-fallback.service" /etc/systemd/system/
install -m 0644 "$HERE/planktosense-wifi-setup.service" /etc/systemd/system/

# Per-device hotspot password, generated once (print it on the device label).
if [[ ! -e $ENV_FILE ]]; then
    mkdir -p "$(dirname "$ENV_FILE")"
    pass=$(python3 -c "import secrets; print(''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(10)))")
    umask 077
    cat >"$ENV_FILE" <<EOF
# PlanktoSense Wi-Fi setup hotspot (read by planktosense-wifi-setup.sh)
SETUP_SSID=PlanktoSense-Setup
SETUP_PASSPHRASE=$pass
# Seconds without Wi-Fi before the fallback opens the hotspot
WAIT=60
# Seconds without portal activity before the hotspot closes and saved networks are retried
ACTIVITY_TIMEOUT=600
# Hard cap on one hotspot session (wifi-connect ignores ACTIVITY_TIMEOUT once the portal was opened)
SESSION_TIMEOUT=900
EOF
    echo "Generated setup hotspot password in $ENV_FILE"
fi

systemctl daemon-reload
echo "Installed. Fallback is $(systemctl is-enabled planktosense-wifi-fallback.service 2>/dev/null || true)."
echo "Open the hotspot now:   systemctl start planktosense-wifi-setup"
echo "Enable boot fallback:   systemctl enable --now planktosense-wifi-fallback"
