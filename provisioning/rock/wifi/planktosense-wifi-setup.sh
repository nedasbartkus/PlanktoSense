#!/bin/bash
# PlanktoSense Wi-Fi setup hotspot (balena wifi-connect) for the Rock 5B.
#
#   planktosense-wifi-setup.sh watch   # fallback: open the setup hotspot whenever Wi-Fi has
#                                      # been down for $WAIT seconds (planktosense-wifi-fallback.service)
#   planktosense-wifi-setup.sh now     # open the setup hotspot right away, once
#                                      # (planktosense-wifi-setup.service, the UI's "Wi-Fi setup" button)
#
# While the hotspot is up, wifi-connect serves its captive portal on $PORTAL_PORT and runs DHCP/DNS
# for the hotspot clients. Port 80 on the Wi-Fi interface is redirected to the portal so phones
# open it automatically; the PlanktoSense UI (Docker proxy on :80) keeps serving every other
# interface. The radio cannot be an access point and a client at the same time, so the device is
# offline while the hotspot is up. wifi-connect exits once the customer picks a network (saved in
# NetworkManager) or after $ACTIVITY_TIMEOUT seconds without portal activity.
#
# Works around three wifi-connect behaviours (src/network.rs):
#  - the network list comes from one scan taken before the hotspot starts, and the radio cannot
#    scan while it is a hotspot: we run a full rescan first so the list is complete;
#  - before connecting it deletes every saved profile with the chosen SSID, and on failure it
#    deletes the new one too, so a failed attempt loses the network: we snapshot the profiles and
#    restore any that are gone without a replacement with the same SSID;
#  - its activity timeout is ignored once a phone has opened the portal: we cap the whole
#    session at $SESSION_TIMEOUT seconds and clean up the hotspot ourselves.
set -uo pipefail

ENV_FILE="${ENV_FILE:-/etc/planktosense/wifi-setup.env}"
# shellcheck source=/dev/null
[[ -r $ENV_FILE ]] && . "$ENV_FILE"

IFACE="${IFACE:-wlP2p33s0}"
SETUP_SSID="${SETUP_SSID:-PlanktoSense-Setup}"
SETUP_PASSPHRASE="${SETUP_PASSPHRASE:-}"
PORTAL_PORT="${PORTAL_PORT:-8090}"
PORTAL_GATEWAY="${PORTAL_GATEWAY:-192.168.42.1}"
WAIT="${WAIT:-60}"
ACTIVITY_TIMEOUT="${ACTIVITY_TIMEOUT:-600}"
SESSION_TIMEOUT="${SESSION_TIMEOUT:-900}"
NM_CONNS="${NM_CONNS:-/etc/NetworkManager/system-connections}"
WIFI_CONNECT_DIR="${WIFI_CONNECT_DIR:-/opt/planktosense/wifi-connect}"
REDIRECT_RULE=(PREROUTING -i "$IFACE" -p tcp --dport 80 -j REDIRECT --to-ports "$PORTAL_PORT")

log() { echo "[wifi-setup] $*"; }

connected() {
    [[ $(nmcli -t -f GENERAL.STATE device show "$IFACE" 2>/dev/null | cut -d: -f2) == 100* ]]
}

redirect_on() { iptables -t nat -C "${REDIRECT_RULE[@]}" 2>/dev/null || iptables -t nat -I "${REDIRECT_RULE[@]}"; }
redirect_off() { while iptables -t nat -D "${REDIRECT_RULE[@]}" 2>/dev/null; do :; done; }

run_portal() {
    if [[ ${#SETUP_PASSPHRASE} -lt 8 ]]; then
        log "SETUP_PASSPHRASE in $ENV_FILE must be at least 8 characters; refusing to open an open hotspot"
        return 1
    fi
    log "scanning so the portal lists every network in range"
    nmcli --wait 30 -f SSID device wifi list ifname "$IFACE" --rescan yes >/dev/null 2>&1 || true

    local snapshot
    snapshot=$(mktemp -d)
    cp -a "$NM_CONNS"/. "$snapshot"/ 2>/dev/null || true

    log "opening setup hotspot '$SETUP_SSID' on $IFACE (portal http://$PORTAL_GATEWAY, max ${SESSION_TIMEOUT}s)"
    redirect_on
    timeout --signal=INT --kill-after=15 "$SESSION_TIMEOUT" \
        "$WIFI_CONNECT_DIR/wifi-connect" \
        --portal-interface "$IFACE" \
        --portal-ssid "$SETUP_SSID" \
        --portal-passphrase "$SETUP_PASSPHRASE" \
        --portal-gateway "$PORTAL_GATEWAY" \
        --portal-listening-port "$PORTAL_PORT" \
        --activity-timeout "$ACTIVITY_TIMEOUT" \
        --ui-directory "$WIFI_CONNECT_DIR/ui"
    local rc=$?
    redirect_off
    cleanup_portal
    restore_lost_profiles "$snapshot"
    rm -rf "$snapshot"
    log "setup hotspot closed (wifi-connect exit $rc)"
    return $rc
}

# If wifi-connect was cut off by the session timeout, its hotspot profile and dnsmasq can linger.
cleanup_portal() {
    local name
    while IFS=: read -r name; do
        [[ -z $name ]] && continue
        if [[ $(nmcli -g 802-11-wireless.mode,802-11-wireless.ssid connection show "$name" 2>/dev/null | tr '\n' ' ') == "ap $SETUP_SSID "* ]]; then
            log "removing leftover hotspot profile '$name'"
            nmcli connection delete "$name" >/dev/null 2>&1 || true
        fi
    done < <(nmcli -t -f NAME,TYPE connection show | awk -F: '$2=="802-11-wireless"{print $1}')
    pkill -f "dnsmasq.*$PORTAL_GATEWAY" 2>/dev/null || true
}

# Put back saved client networks that wifi-connect deleted, unless a profile with the same SSID
# exists again (the customer re-entered that network successfully).
restore_lost_profiles() {
    local snapshot=$1 file ssid restored=0
    local current_ssids
    current_ssids=$(nmcli -t -f NAME,TYPE connection show | awk -F: '$2=="802-11-wireless"{print $1}' |
        while read -r n; do nmcli -g 802-11-wireless.ssid connection show "$n" 2>/dev/null; done)
    for file in "$snapshot"/*.nmconnection; do
        [[ -e $file ]] || continue
        [[ -e $NM_CONNS/$(basename "$file") ]] && continue
        ssid=$(sed -n 's/^ssid=//p' "$file" | head -1)
        grep -q '^mode=ap' "$file" && continue
        if grep -qxF -- "$ssid" <<<"$current_ssids"; then continue; fi
        cp -a "$file" "$NM_CONNS/"
        log "restored saved network '$ssid' that wifi-connect had deleted"
        restored=1
    done
    ((restored)) && nmcli connection reload
    return 0
}

trap 'redirect_off; exit 0' TERM INT
redirect_off # a crash could have left the rule behind

case "${1:-}" in
    now)
        run_portal
        ;;
    watch)
        log "watching $IFACE; setup hotspot after ${WAIT}s without Wi-Fi"
        down_since=""
        while true; do
            if connected; then
                down_since=""
            else
                down_since="${down_since:-$SECONDS}"
                if ((SECONDS - down_since >= WAIT)); then
                    run_portal
                    down_since="" # give the saved networks another $WAIT seconds
                fi
            fi
            sleep 5 &
            wait $!
        done
        ;;
    *)
        echo "usage: $0 watch|now" >&2
        exit 2
        ;;
esac
