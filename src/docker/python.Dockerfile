# Shared image for every Python service in controller/ (pump, focus, light, bubbler, env-pump,
# imager, oxygen, ph, salinity, pressure, optical, spectrometer, classifier, recorder).
# compose.yaml picks the service with `command: python -m <service>.main`. camviewer builds its
# own tag from this file with EXTRA_APT_PACKAGES=ffmpeg.
#
# Multi-arch: the uv base image is published for linux/amd64 and linux/arm64, so the same file
# builds on laptops and on the Rock 5B (RK3588, arm64). Cross-build on a laptop with:
#   docker buildx build --platform linux/arm64,linux/amd64 -f docker/python.Dockerfile .
#
# Build context: src/ (needs contract/, common/, analysis/, controller/, default-configs/).
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

# UV_GROUPS="" -> mock image. compose.hardware.yaml sets "hardware" for pyserial/periphery.
# The upstream picamera2 camera path is not a Rock 5B dependency; RK3588 camera integration remains
# a separate task.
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

# Extra apt packages for one service's own image, e.g. ffmpeg for camviewer recordings
# (compose.yaml). After the dependency layers so those stay shared with planktosense/controller,
# before the code so a code change does not reinstall them.
ARG EXTRA_APT_PACKAGES=""
RUN if [ -n "$EXTRA_APT_PACKAGES" ]; then \
      apt-get update && apt-get install -y --no-install-recommends $EXTRA_APT_PACKAGES \
      && rm -rf /var/lib/apt/lists/*; \
    fi

COPY contract/ /app/contract/
COPY default-configs/ /app/default-configs/
COPY controller/ /app/controller/
COPY docker/entrypoint.sh /usr/local/bin/planktosense-entrypoint

ENTRYPOINT ["planktosense-entrypoint"]
CMD ["python", "-c", "print('set `command: python -m <service>.main` in compose.yaml')"]
