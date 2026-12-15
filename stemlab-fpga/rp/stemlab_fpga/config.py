"""Configuration loading with environment variable overrides."""

import math
import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


DEFAULTS = {
    "broker": {
        "host": "localhost",
        "port": 1883,
        "username": "",
        "password": "",
    },
    "publisher": {
        "client_id": "stemlab-fpga",
        "device_id": "demo",
        "topic_prefix": "stemlab-fpga",
        "publish_rate_hz": 1.0,
        "qos": 0,
    },
    "source": {"type": "simulated", "n_pixels": 2048, "line_rate_hz": 10.0},
    "led_control": {
        "enabled": False,
        "i2c_device": "",
        "address": 0x2C,
        "currents_ma": {},
    },
    "preprocessing": {
        "averaging_count": 1,
        "dark_frame_path": None,
        "pixel_bin": 1,
    },
}

_ENV_OVERRIDES = {
    "STEMLAB_FPGA_BROKER_HOST": ("broker", "host", str),
    "STEMLAB_FPGA_BROKER_PORT": ("broker", "port", int),
    "STEMLAB_FPGA_BROKER_USERNAME": ("broker", "username", str),
    "STEMLAB_FPGA_BROKER_PASSWORD": ("broker", "password", str),
    "STEMLAB_FPGA_CLIENT_ID": ("publisher", "client_id", str),
    "STEMLAB_FPGA_DEVICE_ID": ("publisher", "device_id", str),
    "STEMLAB_FPGA_TOPIC_PREFIX": ("publisher", "topic_prefix", str),
    "STEMLAB_FPGA_PUBLISH_RATE_HZ": ("publisher", "publish_rate_hz", float),
    "STEMLAB_FPGA_AVERAGING_COUNT": (
        "preprocessing",
        "averaging_count",
        int,
    ),
    "STEMLAB_FPGA_QOS": ("publisher", "qos", int),
    "STEMLAB_FPGA_SOURCE": ("source", "type", str),
    "STEMLAB_FPGA_N_PIXELS": ("source", "n_pixels", int),
    "STEMLAB_FPGA_LINE_RATE_HZ": ("source", "line_rate_hz", float),
    "STEMLAB_FPGA_DARK_FRAME_PATH": (
        "preprocessing",
        "dark_frame_path",
        str,
    ),
    "STEMLAB_FPGA_PIXEL_BIN": ("preprocessing", "pixel_bin", int),
}


def _merge_config(config: Dict[str, Any]) -> Dict[str, Any]:
    merged = {
        section: values.copy()
        for section, values in DEFAULTS.items()
    }
    for section, values in config.items():
        if section not in merged or not isinstance(values, dict):
            raise ValueError("invalid configuration section: {}".format(section))
        unknown = set(values) - set(merged[section])
        if unknown:
            raise ValueError(
                "unknown keys in {}: {}".format(section, ", ".join(sorted(unknown)))
            )
        merged[section].update(values)
    return merged


def load_config(config_path: Optional[str] = None) -> Dict[str, Any]:
    """Load YAML if available, then apply `STEMLAB_FPGA_*` overrides."""
    path = Path(config_path) if config_path else Path("config.yaml")
    if path.exists():
        with path.open("r", encoding="utf-8") as config_file:
            loaded = yaml.safe_load(config_file) or {}
        if not isinstance(loaded, dict):
            raise ValueError("configuration root must be a mapping")
    elif config_path:
        raise FileNotFoundError(str(path))
    else:
        loaded = {}

    config = _merge_config(loaded)
    for env_name, (section, key, converter) in _ENV_OVERRIDES.items():
        if env_name in os.environ:
            try:
                config[section][key] = converter(os.environ[env_name])
            except ValueError as exc:
                raise ValueError(
                    "invalid value for environment variable {}".format(env_name)
                ) from exc

    _validate_config(config)
    return config


def _validate_config(config: Dict[str, Any]) -> None:
    broker = config["broker"]
    publisher = config["publisher"]
    source = config["source"]
    led_control = config["led_control"]
    preprocessing = config["preprocessing"]

    if not broker["host"]:
        raise ValueError("broker.host must not be empty")
    if not 1 <= broker["port"] <= 65535:
        raise ValueError("broker.port must be in range 1..65535")
    if not publisher["client_id"]:
        raise ValueError("publisher.client_id must not be empty")
    if not publisher["device_id"]:
        raise ValueError("publisher.device_id must not be empty")
    if not publisher["topic_prefix"]:
        raise ValueError("publisher.topic_prefix must not be empty")
    if (
        not math.isfinite(publisher["publish_rate_hz"])
        or publisher["publish_rate_hz"] <= 0
    ):
        raise ValueError("publisher.publish_rate_hz must be positive")
    if not 0 <= publisher["qos"] <= 2:
        raise ValueError("publisher.qos must be 0, 1 or 2")
    if source["type"] not in ("simulated", "hardware"):
        raise ValueError("source.type must be simulated or hardware")
    if not 1 <= source["n_pixels"] <= 65535:
        raise ValueError("source.n_pixels must be in range 1..65535")
    if (
        not math.isfinite(source["line_rate_hz"])
        or source["line_rate_hz"] <= 0
    ):
        raise ValueError("source.line_rate_hz must be positive")
    if preprocessing["averaging_count"] <= 0:
        raise ValueError("preprocessing.averaging_count must be positive")
    if preprocessing["pixel_bin"] <= 0:
        raise ValueError("preprocessing.pixel_bin must be positive")
    if not isinstance(led_control["enabled"], bool):
        raise ValueError("led_control.enabled must be a boolean")
    if led_control["enabled"]:
        from .led_control import i2c_bus_number

        i2c_bus_number(led_control["i2c_device"])
        address = led_control["address"]
        if isinstance(address, bool) or not isinstance(address, int) or not 0x03 <= address <= 0x77:
            raise ValueError("led_control.address must be a 7-bit I2C address")
        try:
            currents = {
                int(channel): float(current)
                for channel, current in led_control["currents_ma"].items()
                if not isinstance(current, bool)
            }
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("led_control.currents_ma must map channels 1..4 to mA") from exc
        if set(currents) != {1, 2, 3, 4} or len(currents) != len(led_control["currents_ma"]):
            raise ValueError("led_control.currents_ma must configure channels 1, 2, 3 and 4")
        if any(
            not math.isfinite(current) or not 0 < current <= 51 for current in currents.values()
        ):
            raise ValueError("LED currents must be in the range (0, 51] mA")
        led_control["currents_ma"] = currents
