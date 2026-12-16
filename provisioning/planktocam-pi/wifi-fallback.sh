#!/bin/bash
# Starts the PlanktoCam hotspot if wlan0 has not joined a known Wi-Fi network
# within WAIT seconds after boot. Run once at boot by planktocam-wifi-fallback.service.
AP_CON="planktocam-ap"
WAIT="${WAIT:-60}"

for ((i = 0; i < WAIT; i += 5)); do
    state=$(nmcli -t -f GENERAL.STATE device show wlan0 2>/dev/null | cut -d: -f2)
    if [[ $state == 100* ]]; then
        conn=$(nmcli -t -f GENERAL.CONNECTION device show wlan0 | cut -d: -f2-)
        echo "wlan0 connected to '$conn'; hotspot not needed"
        exit 0
    fi
    sleep 5
done

echo "No known Wi-Fi after ${WAIT}s; starting hotspot '$AP_CON'"
exec nmcli connection up "$AP_CON"
