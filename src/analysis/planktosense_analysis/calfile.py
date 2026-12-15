# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Shared helpers for versioned calibration JSON files."""

import datetime as dt
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json_atomic(path: str | Path, payload: dict[str, Any]) -> None:
    """Write JSON to a temp file in the same directory, fsync, then rename over ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_calibration_json(path: str | Path, kind: str, schema_version: int) -> dict[str, Any]:
    """Load a calibration file and check its ``kind`` and ``schema_version``."""
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    if data.get("kind") != kind:
        raise ValueError(f"{path}: expected kind {kind!r}, got {data.get('kind')!r}")
    if data.get("schema_version") != schema_version:
        raise ValueError(
            f"{path}: unsupported schema_version {data.get('schema_version')!r} "
            f"(expected {schema_version})"
        )
    if not data.get("version"):
        raise ValueError(f"{path}: missing 'version'")
    return data
