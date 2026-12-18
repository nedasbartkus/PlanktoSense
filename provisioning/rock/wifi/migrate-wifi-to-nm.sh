#!/bin/bash
# One-off: move Wi-Fi on the Rock 5B from netplan/networkd/wpa_supplicant to NetworkManager,
# which wifi-connect needs. Ethernet stays on netplan/networkd (see 10-planktosense.conf).
#
# Run as root on the Rock, from the directory holding this script and 10-planktosense.conf:
#   ./migrate-wifi-to-nm.sh install   # install NM (not started), import saved netplan Wi-Fis
#   ./migrate-wifi-to-nm.sh switch    # hand wlP2p33s0 to NM; auto-rollback after $ROLLBACK_AFTER
#   ./migrate-wifi-to-nm.sh confirm   # reconnected over the new stack: cancel the rollback
#   ./migrate-wifi-to-nm.sh rollback  # back to netplan Wi-Fi (the timer runs this unless confirmed)
#
# `switch` drops Wi-Fi (and an SSH session over it) for a few seconds, so it detaches itself
# with systemd-run. If nobody runs `confirm` within ROLLBACK_AFTER, the old setup comes back.
set -euo pipefail

IFACE="${IFACE:-wlP2p33s0}"
NETPLAN_WIFI="/etc/netplan/30-wifis-dhcp.yaml"
BACKUP_DIR="/root/planktosense-wifi-backup"
NM_CONF="/etc/NetworkManager/conf.d/10-planktosense.conf"
NM_CONNS="/etc/NetworkManager/system-connections"
OK_FLAG="/run/planktosense-nm-ok"
ROLLBACK_AFTER="${ROLLBACK_AFTER:-240}"
PREFERRED_SSID="${PREFERRED_SSID:-ArchHotspot}"
HERE="$(cd "$(dirname "$0")" && pwd)"

log() { echo "[migrate-wifi] $*"; logger -t migrate-wifi -- "$*" || true; }

install_nm() {
    mkdir -p "$BACKUP_DIR"
    [[ -e $BACKUP_DIR/$(basename "$NETPLAN_WIFI") ]] || cp -a "$NETPLAN_WIFI" "$BACKUP_DIR/"

    # Until `switch`, NM must not touch anything: everything unmanaged, and no start on install.
    mkdir -p "$(dirname "$NM_CONF")"
    printf '[keyfile]\nunmanaged-devices=*\n' >"$NM_CONF"
    printf '#!/bin/sh\nexit 101\n' >/usr/sbin/policy-rc.d
    chmod +x /usr/sbin/policy-rc.d
    trap 'rm -f /usr/sbin/policy-rc.d' EXIT
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends network-manager dnsmasq-base
    rm -f /usr/sbin/policy-rc.d
    trap - EXIT
    systemctl disable NetworkManager.service NetworkManager-wait-online.service 2>/dev/null || true
    systemctl stop NetworkManager.service 2>/dev/null || true

    import_netplan_wifis
    log "installed; NetworkManager is stopped and manages nothing yet. Next: switch"
}

# Write one NM keyfile per access point in the netplan Wi-Fi file. Passwords never hit stdout.
import_netplan_wifis() {
    mkdir -p "$NM_CONNS"
    python3 - "$BACKUP_DIR/$(basename "$NETPLAN_WIFI")" "$NM_CONNS" "$IFACE" "$PREFERRED_SSID" <<'PY'
import os, re, sys, uuid, yaml

src, dest, iface, preferred = sys.argv[1:5]
with open(src) as f:
    doc = yaml.safe_load(f)
aps = doc["network"]["wifis"][iface]["access-points"]
for ssid, cfg in aps.items():
    cfg = cfg or {}
    password = cfg.get("password")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", ssid)
    lines = [
        "[connection]", f"id={ssid}", f"uuid={uuid.uuid4()}", "type=wifi",
        f"interface-name={iface}", "autoconnect=true",
        f"autoconnect-priority={10 if ssid == preferred else 0}", "",
        "[wifi]", "mode=infrastructure", f"ssid={ssid}", "",
    ]
    if password:
        lines += ["[wifi-security]", "key-mgmt=wpa-psk", f"psk={password}", ""]
    lines += ["[ipv4]", "method=auto", "", "[ipv6]", "method=auto", "addr-gen-mode=stable-privacy", ""]
    path = os.path.join(dest, f"{name}.nmconnection")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines))
    print(f"imported '{ssid}' -> {path}")
PY
}

switch_nm() {
    [[ -e $BACKUP_DIR/$(basename "$NETPLAN_WIFI") ]] || { log "run install first"; exit 1; }
    if [[ ${1:-} != --detached ]]; then
        rm -f "$OK_FLAG"
        systemctl reset-failed planktosense-nm-rollback.timer planktosense-nm-rollback.service 2>/dev/null || true
        systemd-run --unit planktosense-nm-rollback --collect --on-active="$ROLLBACK_AFTER" "$HERE/$(basename "$0")" rollback
        systemd-run --unit planktosense-nm-switch --collect "$HERE/$(basename "$0")" switch --detached
        log "switch started in the background; rollback in ${ROLLBACK_AFTER}s unless confirmed"
        return
    fi

    log "handing $IFACE from netplan to NetworkManager"
    rm -f "$NETPLAN_WIFI"
    netplan generate
    systemctl daemon-reload
    systemctl stop "netplan-wpa-$IFACE.service" || true
    networkctl reload
    ip addr flush dev "$IFACE" || true
    # netplan's /run/udev/rules.d/90-netplan.rules tags every netplan interface NM_UNMANAGED=1.
    # `netplan generate` dropped the Wi-Fi rule, but udev keeps the old property until the
    # device sees a change event.
    refresh_udev
    if udevadm info "/sys/class/net/$IFACE" | grep -q '^E: NM_UNMANAGED=1'; then
        log "$IFACE still tagged NM_UNMANAGED by udev; not starting NetworkManager"
        exit 1
    fi
    install -m 0644 "$HERE/10-planktosense.conf" "$NM_CONF"
    systemctl enable NetworkManager.service
    systemctl restart NetworkManager.service
    log "NetworkManager started; waiting for it to join a saved network"
}

refresh_udev() {
    udevadm control --reload
    udevadm trigger --action=change --subsystem-match=net --sysname-match="$IFACE"
    udevadm settle --timeout=10 || true
}

confirm() {
    touch "$OK_FLAG"
    systemctl stop planktosense-nm-rollback.timer 2>/dev/null || true
    log "confirmed; rollback cancelled"
}

rollback() {
    if [[ -e $OK_FLAG ]]; then log "confirmed earlier; nothing to roll back"; return; fi
    log "rolling back to netplan Wi-Fi"
    systemctl disable --now NetworkManager.service || true
    systemctl restart wpa_supplicant.service || true # drop NM's claim on $IFACE
    printf '[keyfile]\nunmanaged-devices=*\n' >"$NM_CONF"
    cp -a "$BACKUP_DIR/$(basename "$NETPLAN_WIFI")" "$NETPLAN_WIFI"
    netplan generate
    refresh_udev
    systemctl daemon-reload
    networkctl reload
    systemctl restart "netplan-wpa-$IFACE.service"
    networkctl reconfigure "$IFACE" || true
    log "rolled back"
}

case "${1:-}" in
    install) install_nm ;;
    switch) switch_nm "${2:-}" ;;
    confirm) confirm ;;
    rollback) rollback ;;
    *) echo "usage: $0 install|switch|confirm|rollback" >&2; exit 2 ;;
esac
