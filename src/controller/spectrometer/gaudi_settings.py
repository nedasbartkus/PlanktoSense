# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Gaudi Labs source: stored settings, wavelength calibration files, record listing and CSV.

Pure functions on files and arrays (no MQTT, no camera), used by ``gaudi_service``.

* **Settings**: ``store_settings`` writes the user-adjustable ``[gaudi]`` keys to a TOML file
  that ``config.load_config`` reads at the next start; ``reset_settings`` deletes it.
* **Wavelength calibration**: ``fit_calibration`` turns (pixel, nm) pairs into a
  ``planktosense_analysis`` ``WavelengthCalibration``. Two points give a straight line (the
  torch-only case: LED blue peak 450 nm and its second order 900 nm) with a clear warning;
  more points give a least-squares polynomial. Files are versioned JSON, one per calibration,
  and never overwritten. The fit logic follows ``tools/gaudi_tests`` (``analysis/wavelength``).
* **Records**: stored captures are the ordinary ``NpzStore`` files; ``list_records`` and
  ``record_csv`` read them back.
"""

import datetime as dt
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.polynomial import Polynomial
from numpy.typing import NDArray

from planktosense_analysis.calfile import write_json_atomic
from planktosense_analysis.wavelength import WavelengthCalibration

from .config import GaudiConfig
from .storage.atomic import atomic_write_bytes

#: ``[gaudi]`` keys the UI can change and ``store-settings`` persists.
STORED_KEYS = (
    "rows",
    "extent",
    "channel",
    "orientation",
    "integration_time_us",
    "n_average",
    "live_filter",
)

UNCALIBRATED_VERSION = "uncalibrated-pixel"
TWO_POINT_WARNING = "2-point linear, no residual, ±10 nm at best"
#: Chlorophyll-a fluorescence band the calibration should cover (shaded in the UI).
CHL_BAND_NM = (670.0, 700.0)


# ------------------------------------------------------------------------ stored settings


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value))  # a JSON string is a valid TOML basic string


def stored_toml(gaudi: GaudiConfig) -> str:
    data = gaudi.to_dict()
    lines = [
        "# Written by the spectrometer service (store-settings). Loaded at startup after",
        "# SPECTROMETER_CONFIG and before the environment variables; reset-settings deletes it.",
        "[gaudi]",
        *(f"{key} = {_toml_value(data[key])}" for key in STORED_KEYS),
    ]
    return "\n".join(lines) + "\n"


def store_settings(path: str | Path, gaudi: GaudiConfig) -> Path:
    path = Path(path)
    atomic_write_bytes(path, stored_toml(gaudi).encode())
    return path


def reset_settings(path: str | Path) -> bool:
    """Delete the stored settings; True if there were any."""
    path = Path(path)
    if path.is_file():
        path.unlink()
        return True
    return False


# ------------------------------------------------------------------ wavelength calibration


def pixel_identity(n_pixels: int) -> WavelengthCalibration:
    """Stand-in while there is no calibration: "wavelength" = pixel index."""
    return WavelengthCalibration(
        (0.0, 1.0), n_pixels, UNCALIBRATED_VERSION, source="no wavelength calibration"
    )


def is_calibrated(cal: WavelengthCalibration | None) -> bool:
    return cal is not None and cal.version != UNCALIBRATED_VERSION


def _stamp(now: dt.datetime | None = None) -> str:
    return (now or dt.datetime.now(dt.UTC)).strftime("%Y%m%dT%H%M%SZ")


def pixel_of(cal: WavelengthCalibration, nm: float) -> float | None:
    """Pixel position of a wavelength, or None outside the sensor."""
    wl = cal.wavelengths()
    pixels = np.arange(cal.n_pixels, dtype=np.float64)
    if not cal.ascending:
        wl, pixels = wl[::-1], pixels[::-1]
    if not wl[0] <= nm <= wl[-1]:
        return None
    return float(np.interp(nm, wl, pixels))


def calibration_warnings(cal: WavelengthCalibration, extent: tuple[int, int]) -> list[str]:
    warnings: list[str] = []
    n = len(cal.lines)
    if n == 2:
        warnings.append(TWO_POINT_WARNING)
    elif n == 3:
        warnings.append("3 points: one spare point for the residual; use at least 4 lines")
    if cal.rms_residual_nm is not None and cal.rms_residual_nm > 2.0:
        warnings.append(
            f"RMS residual {cal.rms_residual_nm:.1f} nm (> 2 nm): check the line assignment"
        )
    if not cal.ascending:
        warnings.append("wavelength decreases with the pixel index: check the orientation")
    edges = [pixel_of(cal, nm) for nm in CHL_BAND_NM]
    lo_nm, hi_nm = CHL_BAND_NM
    if any(e is None for e in edges) or not all(
        extent[0] <= e <= extent[1] - 1 for e in edges if e is not None
    ):
        warnings.append(f"{lo_nm:g}-{hi_nm:g} nm is outside the spectrum extent")
    elif n:
        line_px = [p for p, _ in cal.lines]
        if not all(min(line_px) <= e <= max(line_px) for e in edges if e is not None):
            warnings.append(f"{lo_nm:g}-{hi_nm:g} nm is extrapolated beyond the calibration points")
    return warnings


def fit_calibration(
    points: Sequence[Sequence[float]],
    n_pixels: int,
    source: str = "",
    notes: str = "",
    max_degree: int = 3,
    now: dt.datetime | None = None,
) -> tuple[WavelengthCalibration, int]:
    """``(calibration, polynomial degree)`` through (pixel, nm) points.

    Two points: the straight line through them (no residual). More: a least-squares polynomial
    of degree ``min(max_degree, 3, n - 2)`` (one spare point for the residual), lowered until
    it is monotonic over the whole sensor. ``ValueError`` with fewer than 2 points, duplicate
    pixels, a pixel outside the sensor, a non-positive wavelength, or no monotonic fit.
    """
    try:
        pts = [(float(p), float(nm)) for p, nm in points]
    except (TypeError, ValueError):
        raise ValueError("points must be [pixel, nm] pairs") from None
    if len(pts) < 2:
        raise ValueError("need at least 2 calibration points")
    pixels = [p for p, _ in pts]
    if len(set(pixels)) != len(pixels):
        raise ValueError("duplicate pixel positions in the calibration points")
    if min(pixels) < 0 or max(pixels) > n_pixels - 1:
        raise ValueError(f"calibration pixel outside 0..{n_pixels - 1}")
    if any(not np.isfinite(nm) or nm <= 0 for _, nm in pts):
        raise ValueError("wavelengths must be positive numbers (nm)")
    pts.sort()
    version = f"gaudi-{len(pts)}pt-{_stamp(now)}"
    if len(pts) == 2:
        (p0, w0), (p1, w1) = pts
        if w0 == w1:
            raise ValueError("the two calibration points have the same wavelength")
        slope = (w1 - w0) / (p1 - p0)
        created = (now or dt.datetime.now(dt.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cal = WavelengthCalibration(
            (w0 - slope * p0, slope),
            n_pixels,
            version,
            created=created,
            rms_residual_nm=None,  # 2 points: nothing left over to estimate a residual
            lines=tuple(pts),
            source=source,
            notes=notes,
        )
        return cal, 1
    error: ValueError | None = None
    for degree in range(min(max_degree, 3, len(pts) - 2), 0, -1):
        try:
            cal = WavelengthCalibration.fit(pts, n_pixels, version, degree, source, notes)
            return cal, degree
        except ValueError as e:  # usually: not monotonic over the sensor
            error = e
    raise ValueError(f"no monotonic fit through the points: {error}")


def residuals_nm(cal: WavelengthCalibration) -> list[float]:
    poly = Polynomial(cal.coefficients)
    return [float(nm - poly(p)) for p, nm in cal.lines]


def save_calibration(
    directory: str | Path,
    cal: WavelengthCalibration,
    orientation: str,
    warnings: Sequence[str],
    degree: int,
) -> Path:
    """Write ``wavelength_<version>.json``; an existing file is never overwritten."""
    directory = Path(directory)
    path = directory / f"wavelength_{cal.version}.json"
    if path.exists():
        raise ValueError(f"{path} exists already: wait a second and save again")
    payload = {
        **cal.to_dict(),
        # Extra block, ignored by WavelengthCalibration.load:
        "gaudi": {"orientation": orientation, "degree": degree, "warnings": list(warnings)},
    }
    write_json_atomic(path, payload)
    return path


def load_calibration(path: str | Path) -> tuple[WavelengthCalibration, dict[str, Any]]:
    """``(calibration, extra)``; ``extra`` is the ``gaudi`` block (empty for other files)."""
    cal = WavelengthCalibration.load(path)
    extra = json.loads(Path(path).read_text()).get("gaudi") or {}
    return cal, extra if isinstance(extra, dict) else {}


def latest_calibration(directory: str | Path) -> Path | None:
    """The newest ``wavelength_gaudi-*.json`` by its timestamp, if any."""
    files = sorted(
        Path(directory).glob("wavelength_gaudi-*.json"),
        key=lambda p: p.stem.rsplit("-", 1)[-1],
    )
    return files[-1] if files else None


# ------------------------------------------------------------------------- stored records


def _fmt(value: float | None, digits: int = 4) -> str:
    if value is None or not np.isfinite(value):
        return ""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{value:.0f}"


def spectrum_csv(
    pixels: NDArray[np.integer],
    wavelength_nm: NDArray[np.floating] | None,
    raw: NDArray[np.floating],
    dark_subtracted: NDArray[np.floating] | None,
    counts_per_ms: NDArray[np.floating] | None,
    comments: Sequence[str] = (),
) -> str:
    """CSV with ``#`` comment lines, then ``pixel,wavelength_nm,raw_counts,
    dark_subtracted_counts,counts_per_ms``. Missing columns stay empty."""
    out = [f"# {c}" for c in comments]
    out.append("pixel,wavelength_nm,raw_counts,dark_subtracted_counts,counts_per_ms")
    for i, pixel in enumerate(pixels):
        out.append(
            ",".join(
                (
                    str(int(pixel)),
                    "" if wavelength_nm is None else _fmt(float(wavelength_nm[i]), 3),
                    _fmt(float(raw[i]), 2),
                    "" if dark_subtracted is None else _fmt(float(dark_subtracted[i]), 2),
                    "" if counts_per_ms is None else _fmt(float(counts_per_ms[i]), 4),
                )
            )
        )
    return "\n".join(out) + "\n"


def read_record(path: str | Path) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    with np.load(path, allow_pickle=False) as data:
        meta = json.loads(str(data["metadata_json"]))
        arrays = {k: data[k] for k in data.files if k != "metadata_json"}
    return meta, arrays


def record_summary(meta: dict[str, Any], path: str | Path) -> dict[str, Any]:
    """One line of ``list-measurements``."""
    extra = meta.get("metadata") or {}
    gaudi = extra.get("gaudi") or {}
    phases = meta.get("averaged") or []
    main = next((p for p in phases if p.get("role") != "dark"), phases[0] if phases else {})
    return {
        "measurement_id": meta.get("measurement_id", ""),
        "kind": meta.get("kind", ""),
        "t_start": meta.get("t_start", ""),
        "label": str(extra.get("label") or ""),
        "integration_time_us": (main.get("settings") or {}).get("integration_time_us"),
        "n_averaged": main.get("n_averaged"),
        "saturated_frames": main.get("n_saturated_frames", 0),
        "dropped_frames": main.get("n_dropped_frames", 0),
        "wavelength_cal_version": (meta.get("wavelength_calibration") or {}).get("version", ""),
        "dark_id": extra.get("dark_id"),
        "source": (extra.get("source") or {}).get("source", ""),
        "rows": gaudi.get("rows"),
        "path": str(path),
    }


def record_files(spectra_dir: str | Path) -> list[Path]:
    """Stored captures (measurements and darks), newest first."""
    root = Path(spectra_dir)
    files = [*root.glob("measurements/*/*.npz"), *root.glob("references/dark_*.npz")]

    def measurement_id(p: Path) -> str:
        return p.stem.removeprefix("dark_")

    return sorted(files, key=measurement_id, reverse=True)


def list_records(spectra_dir: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in record_files(spectra_dir):
        if len(out) >= limit:
            break
        try:
            meta, _ = read_record(path)
        except (OSError, ValueError, KeyError):
            continue  # half-deleted by retention, or not one of ours
        out.append(record_summary(meta, path))
    return out


def find_record(spectra_dir: str | Path, measurement_id: str) -> Path:
    for path in record_files(spectra_dir):
        if path.stem.removeprefix("dark_") == measurement_id:
            return path
    raise ValueError(f"no stored measurement {measurement_id!r}")


def record_csv(path: str | Path) -> tuple[str, str]:
    """``(file name, CSV text)`` of a stored capture, cropped to its spectrum extent."""
    meta, arrays = read_record(path)
    extra = meta.get("metadata") or {}
    gaudi = extra.get("gaudi") or {}
    phases = meta.get("averaged") or []
    if not phases:
        raise ValueError(f"{path}: no spectra stored")
    main = next((p for p in phases if p.get("role") != "dark"), phases[0])
    phase = main["phase"]
    raw = np.asarray(arrays[f"averaged/{phase}/mean"], dtype=np.float64)
    n = len(raw)
    cal = meta.get("wavelength_calibration") or {}
    pixel_wl = np.asarray(arrays.get("pixel_wavelength_nm", np.arange(n)), dtype=np.float64)
    calibrated = cal.get("version", UNCALIBRATED_VERSION) != UNCALIBRATED_VERSION
    t_ms = main["settings"]["integration_time_us"] / 1000.0

    per_ms: np.ndarray | None = None
    dark_sub: np.ndarray | None = None
    flags: list[str] = []
    key = f"processed/{phase}/values"
    if key in arrays:
        per_ms = np.asarray(arrays[key], dtype=np.float64)
        if len(pixel_wl) > 1 and pixel_wl[-1] < pixel_wl[0]:
            per_ms = per_ms[::-1]  # processed spectra are on an ascending wavelength axis
        info: dict[str, Any] = next(
            (p for p in meta.get("processed", []) if p["phase"] == phase), {}
        )
        flags = list(info.get("flags", []))
        if "NO_DARK" not in flags:
            dark_sub = per_ms * t_ms
    else:
        per_ms = raw / t_ms  # a dark capture: nothing to subtract

    x0, x1 = gaudi.get("extent") or (0, n)
    x0, x1 = max(0, int(x0)), min(n, int(x1))
    sl = slice(x0, x1)
    comments = [
        f"measurement_id: {meta.get('measurement_id', '')}",
        f"kind: {meta.get('kind', '')}",
        f"label: {extra.get('label') or ''}",
        f"t_start: {meta.get('t_start', '')}",
        f"integration_time_us: {main['settings']['integration_time_us']}",
        f"n_averaged: {main.get('n_averaged')}",
        f"saturated_frames: {main.get('n_saturated_frames', 0)}",
        f"dark_id: {extra.get('dark_id') or 'none'}",
        f"flags: {' '.join(flags) or 'none'}",
        f"wavelength_calibration: {cal.get('version', '')}",
        f"rows: {gaudi.get('rows')}  channel: {gaudi.get('channel')}  "
        f"orientation: {gaudi.get('orientation')}  extent: {[x0, x1]}",
        "counts_per_ms is dark-subtracted when dark_subtracted_counts is filled, raw otherwise",
    ]
    text = spectrum_csv(
        np.arange(x0, x1),
        pixel_wl[sl] if calibrated else None,
        raw[sl],
        None if dark_sub is None else dark_sub[sl],
        None if per_ms is None else per_ms[sl],
        comments,
    )
    return f"spectrum_{meta.get('measurement_id', 'record')}.csv", text
