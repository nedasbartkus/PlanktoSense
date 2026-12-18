# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Session folders on disk: listing, sizes, the image <-> spectrum index, zip and delete.

A session folder (``/data/sessions/<id>``)::

    session.json        what was recorded, when, counters and errors
    images/             camera frames (recording) or the full-resolution JPEG + DNG (snapshot)
    frames.csv          one row per saved frame: file, time, camviewer seq, skipped frames
    spectrometer.csv    averaged spectra, one row per 0.1 s (written by the spectrometer)
    spectrometer.json   spectrometer settings, calibration and dark used
    index.csv           each image with the nearest spectrum row (written when a session stops)

Pure filesystem code, no HTTP or MQTT: tested on its own.
"""

import bisect
import io
import csv
import json
import os
import re
import shutil
import zipfile
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

SESSION_JSON = "session.json"
FRAMES_CSV = "frames.csv"
INDEX_CSV = "index.csv"
SPECTRO_CSV = "spectrometer.csv"
SPECTRO_JSON = "spectrometer.json"
IMAGES = "images"

#: Download groups -> what they hold. session.json and index.csv always go in the zip.
GROUPS = {
    "camera": (IMAGES, FRAMES_CSV),
    "spectrometer": (SPECTRO_CSV, SPECTRO_JSON),
}
ALWAYS = (SESSION_JSON, INDEX_CSV)
#: Already compressed: stored as they are (deflating them only costs CPU time).
STORED_SUFFIXES = {".jpg", ".jpeg", ".dng", ".png", ".mp4", ".avi", ".h264", ".zip", ".gz"}
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")

Json = dict[str, Any]


def check_id(session_id: str) -> str:
    if not SESSION_ID.match(session_id) or ".." in session_id:
        raise ValueError(f"bad session id: {session_id!r}")
    return session_id


def read_json(path: Path) -> Json:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: Json) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, indent=2, default=str) + "\n")
    os.replace(tmp, path)


def tree_size(folder: Path) -> tuple[int, int]:
    """(bytes, files) under folder."""
    total = files = 0
    stack = [folder]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
                    files += 1
            except OSError:
                continue
    return total, files


def storage(root: Path) -> Json:
    """Disk space of the data volume that holds root."""
    path = root if root.exists() else root.parent
    usage = shutil.disk_usage(path)
    return {"total_bytes": usage.total, "used_bytes": usage.used, "free_bytes": usage.free}


def count_rows(path: Path) -> int:
    """Data rows of a CSV with a header line (0 if missing)."""
    try:
        with open(path, "rb") as f:
            lines = sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b""))
    except OSError:
        return 0
    return max(0, lines - 1)


def describe(folder: Path, *, legacy: bool = False) -> Json:
    """Listing entry for one session folder."""
    meta = {} if legacy else read_json(folder / SESSION_JSON)
    size = meta.get("bytes")
    files = meta.get("files")
    if size is None or meta.get("status") != "done":
        size, files = tree_size(folder)
    info: Json = {
        "id": folder.name,
        "kind": "legacy" if legacy else meta.get("kind", "unknown"),
        "status": "done" if legacy else meta.get("status", "unknown"),
        "started_utc": meta.get("started_utc"),
        "stopped_utc": meta.get("stopped_utc"),
        "duration_s": meta.get("duration_s"),
        "note": meta.get("note", ""),
        "stop_reason": meta.get("stop_reason"),
        "bytes": size,
        "files": files,
        "camera": meta.get("camera", {}),
        "spectrometer": meta.get("spectrometer", {}),
        "groups": [g for g, names in GROUPS.items() if any((folder / n).exists() for n in names)],
    }
    if legacy:
        info["groups"] = ["camera"]
        mtimes = [p.stat().st_mtime for p in folder.iterdir() if p.is_file()]
        if mtimes:
            info["started_utc"] = datetime.fromtimestamp(min(mtimes), UTC).isoformat()
            info["stopped_utc"] = datetime.fromtimestamp(max(mtimes), UTC).isoformat()
        info["camera"] = {"frames": files}
    return info


def list_sessions(root: Path, legacy: dict[str, Path] | None = None) -> list[Json]:
    """Newest first. ``legacy``: extra folders shown as one entry each (e.g. old snapshots)."""
    out: list[Json] = []
    if root.is_dir():
        for entry in root.iterdir():
            if entry.is_dir() and SESSION_ID.match(entry.name):
                out.append(describe(entry))
    out.sort(key=lambda s: s.get("started_utc") or "", reverse=True)
    for name, folder in (legacy or {}).items():
        if folder.is_dir() and any(p.is_file() for p in folder.iterdir()):
            out.append({**describe(folder, legacy=True), "id": name})
    return out


def session_folder(root: Path, session_id: str, legacy: dict[str, Path] | None = None) -> Path:
    check_id(session_id)
    if legacy and session_id in legacy:
        return legacy[session_id]
    folder = root / session_id
    if not folder.is_dir():
        raise FileNotFoundError(f"no session {session_id}")
    return folder


def delete(root: Path, session_id: str, legacy: dict[str, Path] | None = None) -> Json:
    folder = session_folder(root, session_id, legacy)
    size, files = tree_size(folder)
    if legacy and session_id in legacy:
        for p in folder.iterdir():  # keep the folder itself: camviewer still saves there
            if p.is_file():
                p.unlink()
    else:
        shutil.rmtree(folder)
    return {"id": session_id, "deleted_bytes": size, "deleted_files": files}


# --------------------------------------------------------------------------- index


def _times(path: Path, column: int) -> list[float]:
    """Float column ``column`` of a CSV, read without parsing the (long) rest of each row."""
    out: list[float] = []
    try:
        with open(path, encoding="utf-8") as f:
            next(f, None)
            for line in f:
                parts = line.split(",", column + 1)
                try:
                    out.append(float(parts[column]))
                except (IndexError, ValueError):
                    out.append(float("nan"))
    except OSError:
        pass
    return out


def write_index(folder: Path) -> int:
    """index.csv: every saved frame with the spectrometer row nearest in time. Returns rows."""
    frames_path = folder / FRAMES_CSV
    if not frames_path.exists():
        return 0
    spectra = _times(folder / SPECTRO_CSV, 1)  # t_unix
    order = sorted((t, i) for i, t in enumerate(spectra) if t == t)
    times = [t for t, _ in order]
    rows = 0
    with (
        open(frames_path, newline="", encoding="utf-8") as src,
        open(folder / INDEX_CSV, "w", newline="", encoding="utf-8") as out,
    ):
        writer = csv.writer(out)
        writer.writerow(
            ["file", "time_utc", "t_unix", "t_rel_s", "spectrum_row", "spectrum_t_unix", "dt_ms"]
        )
        for frame in csv.DictReader(src):
            t = float(frame["t_unix"])
            best: tuple[float, int] | None = None
            if times:
                k = bisect.bisect_left(times, t)
                near = [j for j in (k - 1, k) if 0 <= j < len(times)]
                j = min(near, key=lambda j: abs(times[j] - t))
                best = order[j]
            writer.writerow(
                [
                    frame["file"],
                    frame["time_utc"],
                    frame["t_unix"],
                    frame["t_rel_s"],
                    "" if best is None else best[1] + 1,  # 1 = first data row
                    "" if best is None else f"{best[0]:.3f}",
                    "" if best is None else f"{(best[0] - t) * 1000:.0f}",
                ]
            )
            rows += 1
    return rows


# --------------------------------------------------------------------------- zip


def zip_members(folder: Path, groups: Iterable[str], *, legacy: bool = False) -> list[Path]:
    """Files that go into the download, in a stable order."""
    if legacy:
        return sorted(p for p in folder.iterdir() if p.is_file())
    names = list(ALWAYS)
    for group in groups:
        if group not in GROUPS:
            raise ValueError(f"unknown group {group!r} (known: {', '.join(GROUPS)})")
        names.extend(GROUPS[group])
    members: list[Path] = []
    for name in dict.fromkeys(names):
        path = folder / name
        if path.is_dir():
            members.extend(sorted(p for p in path.rglob("*") if p.is_file()))
        elif path.is_file():
            members.append(path)
    return [m for m in members if not m.name.endswith(".part")]


def write_zip(
    out: IO[bytes] | io.BufferedIOBase, folder: Path, members: list[Path], prefix: str
) -> None:
    """Stream a zip to out (which may be a socket: no seeking needed)."""
    with zipfile.ZipFile(out, "w", allowZip64=True) as zf:
        for path in members:
            arcname = f"{prefix}/{path.relative_to(folder).as_posix()}"
            if path.suffix.lower() in STORED_SUFFIXES:
                zf.write(path, arcname, compress_type=zipfile.ZIP_STORED)
            else:
                zf.write(path, arcname, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
