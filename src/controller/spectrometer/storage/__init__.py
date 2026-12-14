# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Pluggable spectrum storage. ``SPECTRUM_STORE=npz`` (default), comma-separated for several:
``npz,hdf5,raw``. See ``base.py`` for the directory layout."""

from pathlib import Path

from .base import (
    LoadedMeasurement,
    MeasurementRecord,
    RawChunk,
    SpectrumStore,
    StoredFile,
    new_measurement_id,
)
from .npz import NpzStore
from .raw import RawChunkStore
from .retention import RetentionManager, RetentionPolicy, RetentionReport

STORE_NAMES = ("npz", "hdf5", "raw")


def make_stores(
    names: list[str] | tuple[str, ...],
    root: str | Path,
    raw_chunk_frames: int = 1024,
    wavelength_cal_version: str = "",
    source: str = "",
) -> list[SpectrumStore]:
    stores: list[SpectrumStore] = []
    for name in dict.fromkeys(n.strip().lower() for n in names if n.strip()):
        if name == "npz":
            stores.append(NpzStore(root))
        elif name == "hdf5":
            from .hdf5 import Hdf5Store

            stores.append(Hdf5Store(root))
        elif name == "raw":
            stores.append(
                RawChunkStore(
                    root,
                    chunk_frames=raw_chunk_frames,
                    wavelength_cal_version=wavelength_cal_version,
                    source=source,
                )
            )
        else:
            raise ValueError(f"unknown spectrum store {name!r}; known: {STORE_NAMES}")
    return stores


__all__ = [
    "STORE_NAMES",
    "LoadedMeasurement",
    "MeasurementRecord",
    "NpzStore",
    "RawChunk",
    "RawChunkStore",
    "RetentionManager",
    "RetentionPolicy",
    "RetentionReport",
    "SpectrumStore",
    "StoredFile",
    "make_stores",
    "new_measurement_id",
]
