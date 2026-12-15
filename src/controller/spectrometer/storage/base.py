# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``SpectrumStore`` interface, ``MeasurementRecord`` and measurement IDs.

Layout under ``SPECTRA_DIR`` (default ``/data/spectra``)::

    measurements/YYYY-MM-DD/<measurement_id>.npz|.h5   averaged + processed spectra, results
    references/<kind>_<measurement_id>.npz             clean-water references and darks
    raw/YYYY-MM-DD/<measurement_id>_<phase>_<n>.bin    raw frames (optional) + .json sidecar

Every file, sidecar and MQTT message of a measurement carries the same ``measurement_id``.
"""

import datetime as dt
import json
import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import numpy as np

from planktosense_analysis.chlorophyll import ChlorophyllResult
from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.spectrum import (
    AcquisitionSettings,
    AveragedSpectrum,
    FloatArray,
    PhaseRole,
    Spectrum,
)
from planktosense_analysis.wavelength import WavelengthCalibration

from ..hal import FrameBatch

FORMAT = "planktosense-spectra-v1"


def new_measurement_id(now: dt.datetime | None = None) -> str:
    """Sortable, unique: ``20261126T120000Z-a1b2c3``."""
    now = now or dt.datetime.now(dt.UTC)
    return f"{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"


def day_of(measurement_id: str) -> str:
    """``YYYY-MM-DD`` directory of a measurement id."""
    stamp = measurement_id.split("-", 1)[0]
    try:
        return dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%d")
    except ValueError:
        return "undated"


@dataclass
class MeasurementRecord:
    measurement_id: str
    #: ``measurement`` | ``reference`` | ``dark``
    kind: str
    sequence: str
    t_start: str
    t_end: str
    averaged: list[AveragedSpectrum]
    processed: dict[str, Spectrum]
    results: list[ChlorophyllResult]
    wavelength_cal: WavelengthCalibration
    metadata: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        """Everything except the arrays (JSON-serialisable)."""
        return {
            "format": FORMAT,
            "measurement_id": self.measurement_id,
            "kind": self.kind,
            "sequence": self.sequence,
            "t_start": self.t_start,
            "t_end": self.t_end,
            "averaged": [a.metadata() for a in self.averaged],
            "processed": [
                {
                    "phase": s.phase,
                    "role": str(s.role),
                    "settings": s.settings.to_dict(),
                    "n_averaged": s.n_averaged,
                    "flags": sorted(str(f) for f in s.flags),
                    "unit": s.unit,
                    "wavelength_cal_version": s.wavelength_cal_version,
                    "excitation_intensity": s.excitation_intensity,
                    "t_end": s.t_end,
                }
                for s in self.processed.values()
            ],
            "results": [r.to_dict() for r in self.results],
            "wavelength_calibration": self.wavelength_cal.to_dict(),
            "metadata": self.metadata,
        }

    def arrays(self) -> dict[str, FloatArray]:
        out: dict[str, FloatArray] = {}
        if self.processed:
            out["wavelength_nm"] = next(iter(self.processed.values())).wavelength_nm
        out["pixel_wavelength_nm"] = self.wavelength_cal.wavelengths()
        for a in self.averaged:
            out[f"averaged/{a.phase}/mean"] = a.mean
            out[f"averaged/{a.phase}/std"] = a.std
        for s in self.processed.values():
            out[f"processed/{s.phase}/values"] = s.values
            out[f"processed/{s.phase}/noise"] = s.noise
        return out


@dataclass
class LoadedMeasurement:
    """What a store reads back: metadata plus rebuilt spectra."""

    metadata: dict[str, Any]
    averaged: list[AveragedSpectrum]
    processed: dict[str, Spectrum]

    @property
    def measurement_id(self) -> str:
        return str(self.metadata["measurement_id"])


def rebuild(metadata: dict[str, Any], arrays: dict[str, np.ndarray]) -> LoadedMeasurement:
    if metadata.get("format") != FORMAT:
        raise ValueError(f"unsupported spectra file format {metadata.get('format')!r}")
    averaged = [
        AveragedSpectrum.from_metadata(
            m, arrays[f"averaged/{m['phase']}/mean"], arrays[f"averaged/{m['phase']}/std"]
        )
        for m in metadata["averaged"]
    ]
    wl = arrays.get("wavelength_nm")
    processed: dict[str, Spectrum] = {}
    for m in metadata["processed"]:
        assert wl is not None
        processed[m["phase"]] = Spectrum(
            phase=m["phase"],
            role=PhaseRole(m["role"]),
            wavelength_nm=np.asarray(wl, dtype=np.float64),
            values=np.asarray(arrays[f"processed/{m['phase']}/values"], dtype=np.float64),
            noise=np.asarray(arrays[f"processed/{m['phase']}/noise"], dtype=np.float64),
            settings=AcquisitionSettings(**m["settings"]),
            n_averaged=int(m["n_averaged"]),
            flags={QualityFlag(f) for f in m["flags"]},
            unit=m["unit"],
            wavelength_cal_version=m["wavelength_cal_version"],
            excitation_intensity=m.get("excitation_intensity"),
            t_end=m.get("t_end", ""),
        )
    return LoadedMeasurement(metadata, averaged, processed)


@dataclass(frozen=True)
class StoredFile:
    store: str
    path: str
    measurement_id: str


@dataclass(frozen=True)
class RawChunk:
    """A finished raw chunk; announced on ``data/spectrometer/chunk``."""

    path: str
    sidecar: str
    t_start: str
    t_end: str
    n_spectra: int
    measurement_id: str
    phase: str


class SpectrumStore(ABC):
    store_name: ClassVar[str] = ""
    extension: ClassVar[str] = ""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def measurement_path(self, record: MeasurementRecord) -> Path:
        if record.kind == "measurement":
            folder = self.root / "measurements" / day_of(record.measurement_id)
            return folder / f"{record.measurement_id}{self.extension}"
        # references/reference_<id>.npz, references/dark_<id>.npz
        return self.root / "references" / f"{record.kind}_{record.measurement_id}{self.extension}"

    @abstractmethod
    def write_measurement(self, record: MeasurementRecord) -> list[StoredFile]:
        """Store averaged/processed spectra, results and metadata atomically."""

    @abstractmethod
    def read_measurement(self, path: str | Path) -> LoadedMeasurement: ...

    def write_frames(self, batch: FrameBatch, measurement_id: str, phase: str) -> None:
        """Raw frames; ignored by stores that only keep averages."""

    def completed_chunks(self) -> list[RawChunk]:
        """Raw chunks finished since the last call (to announce on MQTT)."""
        return []

    def flush(self) -> None:
        """Write out buffered raw frames (end of a measurement)."""

    def close(self) -> None:
        self.flush()


def dumps_metadata(record: MeasurementRecord) -> str:
    return json.dumps(record.summary(), allow_nan=False)
