# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Writes ``gaudi_synthetic.npz``: a tiny synthetic ``gaudi_tests record`` recording.

Same arrays as ``recording.npz`` (``y`` raw luma frames, ``settings`` JSON, ``rows``, ``mode``),
but 320 x 96 pixels and 4 frames, so tests and CI never need the camera. A white-LED-like
spectrum on rows 40:52: blue peak at column 60, phosphor hump around column 140, a weak
second-order image of the blue peak at column 250. Dark level 5 DN, a little noise.

Play it with ``SPECTROMETER_SOURCE=gaudi GAUDI_REPLAY=<this file> GAUDI_ROWS=40:52
GAUDI_EXTENT=30:290``. Regenerate: ``python make_gaudi_synthetic.py`` (deterministic).
"""

import json
from pathlib import Path

import numpy as np

WIDTH, HEIGHT, FRAMES = 320, 96, 4
ROWS = (40, 52)
BLUE, HUMP, SECOND = 60, 140, 250


def spectrum() -> np.ndarray:
    x = np.arange(WIDTH, dtype=np.float64)
    return (
        150.0 * np.exp(-0.5 * ((x - BLUE) / 4.0) ** 2)
        + 90.0 * np.exp(-0.5 * ((x - HUMP) / 30.0) ** 2)
        + 25.0 * np.exp(-0.5 * ((x - SECOND) / 6.0) ** 2)
    )


def frames(seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    rows = np.arange(HEIGHT, dtype=np.float64)[:, None]
    centre = (ROWS[0] + ROWS[1] - 1) / 2
    profile = np.exp(-0.5 * ((rows - centre) / 3.5) ** 4)  # flat-topped band
    image = 5.0 + profile * spectrum()[None, :]
    noisy = image[None] + rng.normal(0.0, 1.0, (FRAMES, HEIGHT, WIDTH))
    return np.clip(np.rint(noisy), 0, 235).astype(np.uint8)


def main() -> None:
    settings = {
        "device": "synthetic",
        "fourcc": "YUYV",
        "width": WIDTH,
        "height": HEIGHT,
        "fps": 10.0,
        "controls": {"exposure_time_absolute": 100},
    }
    path = Path(__file__).with_name("gaudi_synthetic.npz")
    np.savez_compressed(
        path,
        y=frames(),
        rows=np.asarray(ROWS),
        mode="Y",
        settings=json.dumps(settings),
        label="synthetic white LED",
    )
    print(f"{path}: {path.stat().st_size / 1e3:.1f} kB")


if __name__ == "__main__":
    main()
