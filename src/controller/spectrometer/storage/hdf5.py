# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``Hdf5Store``: one ``.h5`` per measurement. Optional: needs ``h5py`` (``uv sync --group hdf5``).

Datasets use the same names as ``NpzStore`` keys (``averaged/<phase>/mean`` ...); the root
attribute ``metadata_json`` holds ``MeasurementRecord.summary()``.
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


def _h5py() -> Any:
    try:
        import h5py  # lazy: optional dependency
    except ImportError:
        raise ImportError(
            "SPECTRUM_STORE=hdf5 needs h5py: `uv sync --group hdf5` "
            "(Docker: build with UV_GROUPS=hdf5)"
        ) from None
    return h5py


class Hdf5Store(SpectrumStore):
    store_name = "hdf5"
    extension = ".h5"

    def __init__(self, root: str | Path) -> None:
        super().__init__(root)
        self.h5py = _h5py()

    def write_measurement(self, record: MeasurementRecord) -> list[StoredFile]:
        path = self.measurement_path(record)
        with atomic_path(path) as tmp:
            with self.h5py.File(tmp, "w") as f:
                f.attrs["metadata_json"] = dumps_metadata(record)
                for key, array in record.arrays().items():
                    f.create_dataset(key, data=np.asarray(array), compression="gzip")
        return [StoredFile(self.store_name, str(path), record.measurement_id)]

    def read_measurement(self, path: str | Path) -> LoadedMeasurement:
        arrays: dict[str, np.ndarray] = {}
        with self.h5py.File(path, "r") as f:
            metadata = json.loads(f.attrs["metadata_json"])

            def visit(name: str, obj: Any) -> None:
                if isinstance(obj, self.h5py.Dataset):
                    arrays[name] = obj[()]

            f.visititems(visit)
        return rebuild(metadata, arrays)
