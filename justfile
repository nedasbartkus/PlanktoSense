# PlanktoSense tasks. Upstream PlanktoScope tasks (systemd install on a Pi) live in src/justfile.

compose := "docker compose"
hardware := "docker compose -f compose.yaml -f compose.hardware.yaml"

default:
    @just --list

# Laptop: build and run the whole stack with mock hardware (foreground, Ctrl-C to stop)
mock:
    {{ compose }} up --build

# Rock 5B: build and run the stack with real hardware drivers (HAL=real), detached
up:
    {{ hardware }} up -d --build

# Stop and remove the containers (data in $PLANKTOSENSE_DATA / ./data is kept)
down:
    {{ compose }} down

# Follow logs, of all services or one: `just logs oxygen`
logs *service:
    {{ compose }} logs -f --tail=100 {{ service }}

# Show MQTT traffic on the broker: `just sub 'data/#'`
sub topic="#":
    {{ compose }} exec mosquitto mosquitto_sub -v -t '{{ topic }}'

# Run all Python tests (shared library, contract, every service in mock mode)
test:
    uv run --project common pytest common/tests contract/tests
    cd src/controller && uv run --no-default-groups --group dev pytest

# Format + lint the PlanktoSense Python code
lint:
    uv run --project common ruff format common contract
    uv run --project common ruff check common contract
    cd src/controller && uv run --no-default-groups --group dev ruff format .
    cd src/controller && uv run --no-default-groups --group dev ruff check .

# Cross-build the service images for the Rock 5B (needs docker buildx)
build-arm64:
    docker buildx build --platform linux/arm64 -f docker/python.Dockerfile -t planktosense/controller:dev .
    docker buildx build --platform linux/arm64 -f docker/segmenter.Dockerfile -t planktosense/segmenter:dev .
