"""Command-line entry point for the STEMlab frame-to-MQTT pipeline."""

import argparse
import logging
import signal
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

from .config import load_config
from .frame_source import HardwareSource, SimulatedSource
from .led_control import LP5814, i2c_bus_number
from .preprocess import average_frames, bin_pixels, subtract_dark
from .publisher import MqttPublisher


logger = logging.getLogger(__name__)
_STOP_EVENT = threading.Event()


def _handle_stop(signum: int, frame: Any) -> None:
    logger.info("Received signal %s; stopping acquisition", signum)
    _STOP_EVENT.set()


def _create_source(config: Dict[str, Any]) -> Any:
    source_config = config["source"]
    if source_config["type"] == "hardware":
        return HardwareSource(n_pixels=source_config["n_pixels"])
    return SimulatedSource(
        n_pixels=source_config["n_pixels"],
        line_rate_hz=source_config["line_rate_hz"],
    )


def _load_dark_frame(path: Optional[str], n_pixels: int) -> Optional[np.ndarray]:
    if not path:
        return None
    frame = np.load(Path(path), allow_pickle=False)
    if frame.ndim != 1 or frame.size != n_pixels:
        raise ValueError(
            "dark frame must be a one-dimensional array of {} pixels".format(
                n_pixels
            )
        )
    return frame


def run(config: Dict[str, Any]) -> None:
    source = _create_source(config)
    publisher_config = dict(config["publisher"])
    publisher_config.update(config["broker"])
    led_controller = None
    led_bus = None
    publisher = None
    source_opened = False

    try:
        if config["led_control"]["enabled"]:
            from smbus2 import SMBus

            led_bus = SMBus(i2c_bus_number(config["led_control"]["i2c_device"]))
            led_controller = LP5814(
                led_bus,
                config["led_control"]["currents_ma"],
                address=config["led_control"]["address"],
            )
            led_controller.initialize()
        publisher = MqttPublisher(publisher_config, light_controller=led_controller)
        processing_config = config["preprocessing"]
        dark_frame = _load_dark_frame(
            processing_config["dark_frame_path"], config["source"]["n_pixels"]
        )
        average_count = processing_config["averaging_count"]
        pixel_bin = processing_config["pixel_bin"]
        publish_interval = 1.0 / publisher_config["publish_rate_hz"]
        sequence = 0
        last_publish_at = None

        source.open()
        source_opened = True
        publisher.start(publisher_config["host"], publisher_config["port"])
        logger.info(
            "Starting %s source: %s pixels, averaging %s frame(s), publishing up to %.3f Hz",
            config["source"]["type"],
            config["source"]["n_pixels"],
            average_count,
            publisher_config["publish_rate_hz"],
        )
        while not _STOP_EVENT.is_set():
            frames = []
            for _ in range(average_count):
                while not _STOP_EVENT.is_set():
                    try:
                        frames.append(source.read_frame(timeout=1.0))
                        break
                    except TimeoutError:
                        continue
            if len(frames) != average_count:
                break
            frame = average_frames(frames)
            if dark_frame is not None:
                frame = subtract_dark(frame, dark_frame)
            if pixel_bin > 1:
                frame = bin_pixels(frame, pixel_bin)

            if last_publish_at is not None:
                remaining = publish_interval - (time.monotonic() - last_publish_at)
                if remaining > 0 and _STOP_EVENT.wait(remaining):
                    break
            if _STOP_EVENT.is_set():
                break

            publisher.publish_frame(frame, sequence=sequence)
            sequence = (sequence + 1) & 0xFFFFFFFF
            last_publish_at = time.monotonic()
    finally:
        try:
            try:
                if publisher is not None:
                    publisher.close()
            finally:
                if led_controller is not None:
                    led_controller.close()
        finally:
            try:
                if led_bus is not None:
                    led_bus.close()
            finally:
                if source_opened:
                    source.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        help="YAML configuration file (default: ./config.yaml if it exists)",
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    config = load_config(args.config)
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    try:
        run(config)
    except KeyboardInterrupt:
        _STOP_EVENT.set()


if __name__ == "__main__":
    main()
