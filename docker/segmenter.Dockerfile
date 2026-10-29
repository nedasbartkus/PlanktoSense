# Upstream PlanktoScope segmenter, containerised unchanged (code in src/segmenter).
# It uses the legacy paho client, configured with MQTT_HOSTNAME, and PLANKTOSCOPE_DATA_PATH.
# Multi-arch (amd64/arm64): opencv-python-headless ships wheels for both.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PLANKTOSCOPE_DATA_PATH=/data

# Runtime libraries opencv-python-headless still links against.
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/segmenter
COPY src/segmenter/pyproject.toml src/segmenter/uv.lock ./
RUN uv sync --frozen --no-install-project --no-default-groups
COPY src/segmenter/ ./

CMD ["python", "main.py"]
