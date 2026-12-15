# Shared image for every Python service in controller/ (pump, focus, light, bubbler, imager,
# oxygen, ph, salinity, pressure, optical, spectrometer, classifier, recorder).
# compose.yaml picks the service with `command: python -m <service>.main`.
#
# Multi-arch: the uv base image is published for linux/amd64 and linux/arm64, so the same file
# builds on laptops and on the Rock 5B (RK3588, arm64). Cross-build on a laptop with:
#   docker buildx build --platform linux/arm64,linux/amd64 -f docker/python.Dockerfile .
#
# Build context: src/ (needs contract/, common/, analysis/, controller/, default-configs/).
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

# UV_GROUPS="" -> mock image (no Pi/hardware libraries). compose.hardware.yaml sets "hardware".
# TODO(rock5b): the "hardware" group still lists Raspberry Pi libraries (picamera2 needs
# python3-libcamera from the Raspberry Pi apt repo, rpi-gpio does not work on RK3588).
ARG UV_GROUPS=""

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PLANKTOSENSE_CONTRACT_DIR=/app/contract \
    PLANKTOSCOPE_HARDWARE_CONFIG=/data/config/hardware.json \
    PLANKTOSCOPE_DATA_PATH=/data \
    PLANKTOSENSE_DATA_PATH=/data

# Build tools only when hardware libraries need compiling (spidev, rpi-gpio...).
RUN if [ -n "$UV_GROUPS" ]; then \
      apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libcap-dev git \
      && rm -rf /var/lib/apt/lists/*; \
    fi

# v4l2-ctl: the Gaudi Labs spectrometer source (SPECTROMETER_SOURCE=gaudi) locks and reads back
# the USB camera controls with it. Small, and needed in both the mock and the hardware image.
RUN apt-get update && apt-get install -y --no-install-recommends v4l-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/controller

# Dependencies first (cached layer), then the code.
COPY common/ /app/common/
COPY analysis/ /app/analysis/
COPY controller/pyproject.toml controller/uv.lock /app/controller/

ENV UV_HTTP_CONNECT_TIMEOUT=60 \
    UV_HTTP_TIMEOUT=120 \
    UV_HTTP_RETRIES=8

RUN uv sync --frozen --no-install-project --no-default-groups \
      $(for g in $UV_GROUPS; do printf -- '--group %s ' "$g"; done)

COPY contract/ /app/contract/
COPY default-configs/ /app/default-configs/
COPY controller/ /app/controller/
COPY docker/entrypoint.sh /usr/local/bin/planktosense-entrypoint

ENTRYPOINT ["planktosense-entrypoint"]
CMD ["python", "-c", "print('set `command: python -m <service>.main` in compose.yaml')"]
