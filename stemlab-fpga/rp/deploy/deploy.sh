#!/bin/sh
set -eu

apply=false
if [ "$#" -gt 1 ]; then
    printf 'Usage: %s [--apply]\n' "$0" >&2
    exit 2
fi
if [ "$#" -eq 1 ]; then
    if [ "$1" != "--apply" ]; then
        printf 'Usage: %s [--apply]\n' "$0" >&2
        exit 2
    fi
    apply=true
fi

: "${RP_HOST:?Set RP_HOST to the Red Pitaya hostname or IP address}"
: "${RP_USER:?Set RP_USER to the SSH username}"

target="${RP_USER}@${RP_HOST}"
remote_path="/opt/stemlab-fpga/rp"
script_dir=$(CDPATH= cd "$(dirname "$0")" && pwd)
rp_dir="${script_dir}/.."
rsync_flags="-avz"

if [ "$apply" = true ]; then
    ssh "$target" 'mkdir -p /opt/stemlab-fpga/rp'
else
    rsync_flags="${rsync_flags} --dry-run"
    printf 'Dry-run only; pass --apply to copy files.\n'
fi

# Exclude local secrets and host-specific Python environments.
rsync $rsync_flags \
    --exclude=config.yaml \
    --exclude=.env \
    --exclude=.venv/ \
    --exclude=__pycache__/ \
    --exclude=.pytest_cache/ \
    "${rp_dir}/" "${target}:${remote_path}/"
