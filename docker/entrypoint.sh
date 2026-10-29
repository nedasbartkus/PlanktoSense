#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Seed /data/config/hardware.json (pump/focus calibration, hat_version) on first start, then run
# the service. Upstream kept this file in /home/pi/PlanktoScope/hardware.json.
set -eu

config="${PLANKTOSCOPE_HARDWARE_CONFIG:-/data/config/hardware.json}"
default="${PLANKTOSENSE_DEFAULT_HARDWARE_CONFIG:-/app/src/default-configs/v3.0.hardware.json}"

if [ ! -f "$config" ] && [ -f "$default" ]; then
    mkdir -p "$(dirname "$config")"
    # Several containers start at once: copy to a temp file and rename atomically.
    tmp="$(mktemp "$(dirname "$config")/.hardware.json.XXXXXX")"
    cp "$default" "$tmp"
    mv -n "$tmp" "$config" 2>/dev/null || true
    rm -f "$tmp"
    echo "seeded $config from $default"
fi

exec "$@"
