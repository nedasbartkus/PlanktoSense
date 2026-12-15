# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Camera frame -> spectrum line for the Gaudi Labs kit (pure numpy, no camera, no MQTT).

One frame becomes one line:

1. pick the channel plane (``Y`` = raw YUYV luma by default),
2. flip it left-right if the blue end is on the right, so pixel index 0 is always the
   short-wavelength end (everything after this step, including ``extent`` and the wavelength
   calibration, is in these flipped coordinates),
3. sum the band rows -> ``uint16`` line of the full sensor width.

**Full scale** of the line is ``255 x n_rows`` (x 3 for ``sum``); it must fit in 16 bits, so at
most 257 rows (85 for ``sum``). **Saturation** is judged on the raw pixels *before* summing: one
clipped pixel among many summed rows is invisible in the sum. The camera's YUYV luma is limited
range (16..235, see the gaudi_tests README), so ``Y`` counts as saturated from 235 (what OpenCV
converts to BGR 255); the other planes from 255.

The band detection is copied from ``tools/gaudi_tests/gaudi_tests/analysis/band.py``.
"""

import base64
import io
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

CHANNEL_INDEX = {"B": 0, "G": 1, "R": 2}
#: Raw pixel value from which a pixel counts as saturated, per channel mode.
SATURATION_LEVEL = {"Y": 235, "gray": 255, "R": 255, "G": 255, "B": 255, "sum": 255}
#: Largest JPEG (base64 characters) put on MQTT; the broker limit is 256 KiB per packet.
MAX_JPEG_B64 = 60_000


def needs_bgr(channel: str) -> bool:
    return channel != "Y"


def full_scale(channel: str, n_rows: int) -> int:
    """Largest possible value of the summed line: 255 x rows (x 3 for ``sum``)."""
    return 255 * n_rows * (3 if channel == "sum" else 1)


def saturation_level(channel: str) -> int:
    return SATURATION_LEVEL[channel]


def channel_plane(
    y: NDArray[np.uint8] | None, bgr: NDArray[np.uint8] | None, channel: str
) -> NDArray[np.uint8]:
    """The (H, W) uint8 plane that is summed and checked for saturation.

    ``sum`` and ``gray`` return the per-pixel maximum of B, G, R for the saturation check and
    the camera view; their line is computed from all three channels in :func:`extract_line`.
    """
    if channel == "Y":
        if y is None:
            raise ValueError("channel Y needs the luma plane (YUYV capture)")
        return y
    if bgr is None:
        raise ValueError(f"channel {channel} needs the BGR image")
    if channel in CHANNEL_INDEX:
        return np.asarray(bgr[..., CHANNEL_INDEX[channel]], dtype=np.uint8)
    if channel in ("gray", "sum"):
        return np.asarray(bgr.max(axis=-1), dtype=np.uint8)
    raise ValueError(f"unknown channel {channel!r}")


@dataclass(frozen=True)
class Band:
    """How a frame becomes a line. ``rows`` / ``extent``: (start, end), end exclusive."""

    rows: tuple[int, int]
    extent: tuple[int, int]
    channel: str = "Y"
    #: True when the blue end is on the right of the camera image.
    flip: bool = False

    def check(self, width: int, height: int) -> None:
        a, b = self.rows
        if not 0 <= a < b <= height:
            raise ValueError(f"rows {a}:{b} outside the {height}-row frame")
        x0, x1 = self.extent
        if not 0 <= x0 < x1 <= width:
            raise ValueError(f"extent {x0}:{x1} outside the {width}-column frame")
        if full_scale(self.channel, b - a) > 65535:
            raise ValueError(f"{b - a} summed rows do not fit in 16 bits")

    @property
    def n_rows(self) -> int:
        return self.rows[1] - self.rows[0]

    @property
    def full_scale(self) -> int:
        return full_scale(self.channel, self.n_rows)


@dataclass(frozen=True)
class Line:
    """One frame reduced to a spectrum line."""

    #: (W,) uint16, band rows summed, index 0 = blue end.
    counts: NDArray[np.uint16]
    #: Brightest raw pixel inside rows x extent.
    max_pixel: int
    #: Raw pixels at or above the saturation level inside rows x extent.
    saturated_pixels: int
    #: Percent of the pixels inside rows x extent that are saturated.
    saturated_pct: float

    @property
    def saturated(self) -> bool:
        return self.saturated_pixels > 0


def oriented(plane: NDArray[np.uint8], flip: bool) -> NDArray[np.uint8]:
    """The plane with the blue end on the left (a view, no copy)."""
    return plane[..., ::-1] if flip else plane


def extract_line(
    y: NDArray[np.uint8] | None, bgr: NDArray[np.uint8] | None, band: Band
) -> tuple[Line, NDArray[np.uint8]]:
    """``(line, oriented plane)`` of one frame. The plane is what the camera view shows."""
    plane = oriented(channel_plane(y, bgr, band.channel), band.flip)
    a, b = band.rows
    x0, x1 = band.extent
    if band.channel in ("gray", "sum"):
        assert bgr is not None
        rows = oriented(bgr[a:b].astype(np.uint32).sum(axis=-1), band.flip)
        summed = rows.sum(axis=0)
        if band.channel == "gray":
            summed = (summed + 1) // 3
    else:
        summed = plane[a:b].sum(axis=0, dtype=np.uint32)
    window = plane[a:b, x0:x1]
    hot = int(np.count_nonzero(window >= saturation_level(band.channel)))
    line = Line(
        counts=summed.astype(np.uint16),
        max_pixel=int(window.max()) if window.size else 0,
        saturated_pixels=hot,
        saturated_pct=100.0 * hot / window.size if window.size else 0.0,
    )
    return line, plane


# ----------------------------------------------------------------------- band detection


def _baseline(profile: NDArray[np.float64]) -> float:
    return float(np.median(profile))


def detect_band(
    profile: NDArray[np.floating], threshold: float = 0.5, min_contrast: float = 3.0
) -> tuple[int, int]:
    """Rows above ``threshold`` of the way from background to maximum, around the peak.

    Returns ``(start, end)``, end exclusive. Raises ``ValueError`` if the peak stands less than
    ``min_contrast`` above the background (no light: nothing to find).
    """
    p = np.asarray(profile, dtype=np.float64)
    base = _baseline(p)
    peak_i = int(np.argmax(p))
    height = float(p[peak_i]) - base
    if height < min_contrast:
        raise ValueError(f"no band: peak only {height:.2f} above the background")
    above = p >= base + threshold * height
    start = peak_i
    while start > 0 and above[start - 1]:
        start -= 1
    end = peak_i + 1
    while end < len(p) and above[end]:
        end += 1
    return start, end


def auto_band(
    plane: NDArray[np.uint8], extent: tuple[int, int], channel: str = "Y", max_rows: int = 64
) -> tuple[int, int]:
    """The brightest horizontal band of an oriented plane (the UI's "Auto set").

    Uses the columns of ``extent`` that carry signal, so a short spectrum is not diluted by the
    dark columns next to it. The result is limited to ``max_rows`` around the peak.
    """
    x0, x1 = extent
    region = np.asarray(plane[:, x0:x1], dtype=np.float64)
    if region.size == 0:
        raise ValueError("empty extent")
    col = region.max(axis=0)
    lit = col >= np.median(col) + 0.25 * (col.max() - np.median(col))
    profile = region[:, lit].mean(axis=1) if lit.any() else region.mean(axis=1)
    start, end = detect_band(profile)
    if end - start > max_rows:
        peak = int(np.argmax(profile))
        start = max(0, peak - max_rows // 2)
        end = min(len(profile), start + max_rows)
    while full_scale(channel, end - start) > 65535:
        end -= 1
    return start, end


# ------------------------------------------------------------------------- camera view


@dataclass(frozen=True)
class View:
    """A crop of the oriented plane around the band, for the live camera view."""

    image: NDArray[np.uint8]
    #: Frame row of the first image row.
    row0: int


def view_crop(plane: NDArray[np.uint8], rows: tuple[int, int], margin: int) -> View:
    top = max(0, rows[0] - margin)
    bottom = min(plane.shape[0], rows[1] + margin)
    return View(np.ascontiguousarray(plane[top:bottom]), top)


def encode_jpeg(image: NDArray[np.uint8], max_b64: int = MAX_JPEG_B64) -> tuple[str, int]:
    """``(base64 JPEG, scale)``: the image is shrunk by ``scale`` if it would be too big.

    Pillow is a regular dependency of the controller, so this needs no OpenCV.
    """
    from PIL import Image

    scale = 1
    quality = 75
    while True:
        img = Image.fromarray(image[::scale, ::scale], mode="L")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        text = base64.b64encode(buf.getvalue()).decode("ascii")
        if len(text) <= max_b64:
            return text, scale
        if quality > 45:
            quality -= 15
        else:
            scale *= 2
            if scale > 16:
                raise ValueError("camera view does not fit in an MQTT message")
