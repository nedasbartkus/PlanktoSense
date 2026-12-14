# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``NpzStore``: one compressed ``.npz`` per measurement (numpy only, the default store).

Keys: ``wavelength_nm``, ``pixel_wavelength_nm``, ``averaged/<phase>/{mean,std}``,
``processed/<phase>/{values,noise}`` and ``metadata_json`` (a 0-d string array with
``MeasurementRecord.summary()``). Read with ``np.load(path)`` (no pickle needed).
"""

import json
from pathlib import Path
from typing import Any

import numpy as np

from .atomic import atomic_path
from .base import (
    LoadedMeasurement,
    MeasurementRecord,
    SpectrumStore,
    StoredFile,
    dumps_metadata,
    rebuild,
)


class NpzStore(SpectrumStore):
    store_name = "npz"
    extension = ".npz"

    def write_measurement(self, record: MeasurementRecord) -> list[StoredFile]:
        path = self.measurement_path(record)
        arrays: dict[str, Any] = {k: np.asarray(v) for k, v in record.arrays().items()}
        arrays["metadata_json"] = np.array(dumps_metadata(record))
        with atomic_path(path) as tmp:
            with open(tmp, "wb") as f:
                np.savez_compressed(f, **arrays)
        return [StoredFile(self.store_name, str(path), record.measurement_id)]

    def read_measurement(self, path: str | Path) -> LoadedMeasurement:
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata_json"]))
            arrays = {k: data[k] for k in data.files if k != "metadata_json"}
        return rebuild(metadata, arrays)
