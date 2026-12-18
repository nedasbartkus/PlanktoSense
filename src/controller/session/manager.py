# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""One session at a time: camera frames + spectrometer spectra into one folder.

* **Recording** (``start`` .. ``stop``): ``CameraPuller`` pulls every new frame from the
  camviewer (``/frame.jpg?after=N``, the same call as the preview page) and saves it as it
  came from the camera (the stream JPEG, no re-encoding) in ``images/``, with a row in
  ``frames.csv``. The spectrometer gets ``record-start`` and writes ``spectrometer.csv``
  itself (10 rows/s). ``stop`` ends both and writes ``index.csv`` (image -> nearest spectrum).
* **Snapshot**: a full-resolution camera snapshot (camviewer ``/save-frame`` into the
  session folder: JPEG + DNG) and one spectrometer row (``record-start`` with ``snapshot``),
  at the same time.

Times are Unix seconds on the Rock clock. A frame's time is when the camviewer received it
from the Pi (its arrival minus ``X-Frame-Age-Ms``); the Pi's own capture-to-send latency
(about 0.1 s, ``latency_ms`` in the camera status) is not subtracted, it is in session.json.

The spectrometer is reached through ``spectro(payload, timeout)`` (MQTT in ``main.py``, a
fake in the tests). If it does not answer, the session records the camera alone and says so.
"""

import csv
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from . import store

Json = dict[str, Any]
SpectroCall = Callable[[Json, float], Json]

#: Stop a recording when the data volume has less free space than this.
MIN_FREE_BYTES = int(float(os.environ.get("SESSION_MIN_FREE_GB", "2")) * 1e9)
FRAME_TIMEOUT_S = 10.0  # camviewer waits up to 5 s for a frame itself
SNAPSHOT_TIMEOUT_S = 120.0
FRAMES_COLUMNS = (
    "frame",
    "file",
    "time_utc",
    "t_unix",
    "t_rel_s",
    "camviewer_seq",
    "skipped_before",
    "bytes",
)


def iso_utc(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_id(kind: str, root: Path, now: float) -> str:
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%d-%H%M%S")
    base = f"{'rec' if kind == 'recording' else 'snap'}-{stamp}"
    session_id, n = base, 1
    while (root / session_id).exists():
        n += 1
        session_id = f"{base}-{n}"
    return session_id


def http_json(
    url: str, method: str = "GET", body: Json | None = None, timeout: float = 5.0
) -> Json:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            detail = json.loads(err.read().decode("utf-8")).get("error")
        except Exception:
            detail = None
        raise RuntimeError(detail or f"HTTP {err.code} from {url}") from err
    return out if isinstance(out, dict) else {"value": out}


class CameraPuller(threading.Thread):
    """Saves every new camviewer frame until stopped."""

    def __init__(self, camviewer_url: str, folder: Path, t0: float) -> None:
        super().__init__(name="camera-puller", daemon=True)
        self.url = camviewer_url.rstrip("/")
        self.folder = folder
        self.images = folder / store.IMAGES
        self.t0 = t0
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.frames = 0
        self.skipped = 0
        self.bytes = 0
        self.errors = 0
        self.last_error = ""
        self.last_frame_at = 0.0
        self._recent: deque[float] = deque(maxlen=50)  # arrival times, for the frame rate

    def stats(self) -> Json:
        with self.lock:
            now = time.time()
            recent = [t for t in self._recent if now - t < 5.0]
            fps = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) > 2 else 0.0
            return {
                "frames": self.frames,
                "skipped": self.skipped,
                "bytes": self.bytes,
                "errors": self.errors,
                "last_error": self.last_error or None,
                "last_frame_age_s": (
                    round(time.time() - self.last_frame_at, 1) if self.last_frame_at else None
                ),
                "fps": round(fps, 1),
            }

    def stop(self, timeout: float = FRAME_TIMEOUT_S + 2) -> None:
        self.stop_event.set()
        if self.is_alive():
            self.join(timeout)

    def run(self) -> None:
        self.images.mkdir(parents=True, exist_ok=True)
        after = 0
        with open(self.folder / store.FRAMES_CSV, "w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out)
            writer.writerow(FRAMES_COLUMNS)
            while not self.stop_event.is_set():
                try:
                    with urllib.request.urlopen(
                        f"{self.url}/frame.jpg?after={after}", timeout=FRAME_TIMEOUT_S
                    ) as resp:
                        arrived = time.time()
                        seq = int(resp.headers.get("X-Frame-Seq") or 0)
                        age = float(resp.headers.get("X-Frame-Age-Ms") or 0) / 1000.0
                        data = resp.read()
                except Exception as exc:  # camviewer down, camera offline (504), timeout
                    with self.lock:
                        self.errors += 1
                        self.last_error = str(exc)
                    self.stop_event.wait(1.0)
                    continue
                if self.stop_event.is_set():
                    break
                t = arrived - age
                skipped = max(0, seq - after - 1) if after and seq > after else 0
                after = seq or after
                n = self.frames + 1
                name = f"frame_{n:06d}.jpg"
                try:
                    (self.images / name).write_bytes(data)
                except OSError as exc:
                    with self.lock:
                        self.errors += 1
                        self.last_error = f"cannot save {name}: {exc}"
                    self.stop_event.wait(1.0)
                    continue
                writer.writerow(
                    (
                        n,
                        f"{store.IMAGES}/{name}",
                        iso_utc(t),
                        f"{t:.3f}",
                        f"{t - self.t0:.3f}",
                        seq,
                        skipped,
                        len(data),
                    )
                )
                if n % 10 == 0:
                    out.flush()
                with self.lock:
                    self.frames = n
                    self.skipped += skipped
                    self.bytes += len(data)
                    self.last_frame_at = time.time()
                    self._recent.append(self.last_frame_at)
                    self.last_error = ""


class Session:
    """The running recording."""

    def __init__(self, session_id: str, folder: Path, t0: float, meta: Json) -> None:
        self.id = session_id
        self.folder = folder
        self.t0 = t0
        self.meta = meta
        self.camera: CameraPuller | None = None
        self.stop_reason = ""


class SessionManager:
    def __init__(
        self,
        sessions_dir: Path,
        data_root: Path,
        camviewer_url: str,
        spectro: SpectroCall,
        legacy: dict[str, Path] | None = None,
    ) -> None:
        self.root = sessions_dir
        self.data_root = data_root
        self.camviewer_url = camviewer_url.rstrip("/")
        self.spectro = spectro
        self.legacy = legacy or {}
        self.lock = threading.RLock()  # one start / stop / snapshot / delete at a time
        self.active: Session | None = None
        self.on_change: Callable[[str, str], None] = lambda state, detail: None

    # ------------------------------------------------------------------ helpers

    def _rel(self, folder: Path) -> str:
        return os.path.relpath(folder, self.data_root)

    def _camera_status(self) -> Json:
        try:
            return http_json(f"{self.camviewer_url}/api/cam/status", timeout=5.0)
        except Exception as exc:
            return {"error": str(exc)}

    def _new_folder(self, kind: str, note: str) -> tuple[str, Path, float, Json]:
        self.root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.root).free
        if free < MIN_FREE_BYTES:
            raise ValueError(
                f"only {free / 1e9:.1f} GB free on the data volume: delete old sessions first"
            )
        t0 = time.time()
        session_id = new_id(kind, self.root, t0)
        folder = self.root / session_id
        folder.mkdir()
        meta: Json = {
            "id": session_id,
            "kind": kind,
            "status": "recording" if kind == "recording" else "taking",
            "note": note,
            "started_utc": iso_utc(t0),
            "t0_unix": round(t0, 3),
            "camera": {"status_at_start": self._camera_status()},
            "spectrometer": {},
            "clock": "Unix seconds on the Rock; camera frame time = arrival at camviewer "
            "(Pi capture-to-send latency not subtracted, see camera.status_at_start.latency_ms)",
        }
        store.write_json(folder / store.SESSION_JSON, meta)
        return session_id, folder, t0, meta

    # ----------------------------------------------------------------- recording

    def start(self, note: str = "") -> Json:
        with self.lock:
            if self.active is not None:
                raise ValueError(f"already recording {self.active.id}")
            session_id, folder, t0, meta = self._new_folder("recording", note)
            session = Session(session_id, folder, t0, meta)
            try:
                reply = self.spectro(
                    {
                        "action": "record-start",
                        "dir": self._rel(folder),
                        "t0": t0,
                        "interval_s": 0.1,
                    },
                    25.0,  # the spectrometer may need to open its camera first (up to 15 s)
                )
                meta["spectrometer"] = {"recording": True, "interval_s": 0.1, **_pick(reply)}
            except Exception as exc:
                logger.warning(f"session {session_id}: spectrometer not recording: {exc}")
                meta["spectrometer"] = {"recording": False, "error": str(exc)}
            session.camera = CameraPuller(self.camviewer_url, folder, t0)
            session.camera.start()
            store.write_json(folder / store.SESSION_JSON, meta)
            self.active = session
            logger.info(f"session {session_id} recording to {folder}")
        self.on_change("running", f"recording {session_id}")
        return self.status()

    def stop(self, reason: str = "") -> Json:
        with self.lock:
            session = self.active
            if session is None:
                raise ValueError("no session is being recorded")
            meta = session.meta
            if session.camera is not None:
                session.camera.stop()
                meta["camera"] = {**meta["camera"], **session.camera.stats()}
            if meta["spectrometer"].get("recording"):
                try:
                    reply = self.spectro({"action": "record-stop"}, 20.0)
                    meta["spectrometer"] = {**meta["spectrometer"], **_pick(reply)}
                except Exception as exc:
                    meta["spectrometer"]["error"] = f"record-stop: {exc}"
                meta["spectrometer"]["recording"] = False
            meta["spectrometer"]["rows"] = store.count_rows(session.folder / store.SPECTRO_CSV)
            stopped = time.time()
            meta["index_rows"] = store.write_index(session.folder)
            meta.update(
                status="done",
                stopped_utc=iso_utc(stopped),
                duration_s=round(stopped - session.t0, 3),
                stop_reason=reason or session.stop_reason or "stopped",
            )
            meta["bytes"], meta["files"] = store.tree_size(session.folder)
            store.write_json(session.folder / store.SESSION_JSON, meta)
            self.active = None
            logger.info(
                f"session {session.id} saved: {meta['camera'].get('frames')} frames, "
                f"{meta['spectrometer'].get('rows')} spectra"
            )
        self.on_change("idle", f"saved {session.id}")
        return store.describe(session.folder)

    def watchdog(self) -> None:
        """Called every few seconds: stop the recording when the disk fills up."""
        session = self.active
        if session is None:
            return
        try:
            free = shutil.disk_usage(session.folder).free
        except OSError:
            return
        if free < MIN_FREE_BYTES:
            logger.warning(f"session {session.id}: {free / 1e9:.1f} GB free, stopping")
            session.stop_reason = f"disk almost full ({free / 1e9:.1f} GB free)"
            try:
                self.stop()
            except ValueError:
                pass

    # ------------------------------------------------------------------ snapshot

    def snapshot(self, note: str = "") -> Json:
        with self.lock:
            session_id, folder, t0, meta = self._new_folder("snapshot", note)
            results: dict[str, Any] = {}

            def camera() -> None:
                try:
                    results["camera"] = http_json(
                        f"{self.camviewer_url}/save-frame",
                        "POST",
                        {"dir": self._rel(folder / store.IMAGES)},
                        timeout=SNAPSHOT_TIMEOUT_S,
                    )
                except Exception as exc:
                    results["camera"] = {"ok": False, "error": str(exc)}

            def spectrometer() -> None:
                try:
                    reply = self.spectro(
                        {
                            "action": "record-start",
                            "dir": self._rel(folder),
                            "t0": t0,
                            "snapshot": True,
                        },
                        SNAPSHOT_TIMEOUT_S,
                    )
                    results["spectrometer"] = _pick(reply)
                except Exception as exc:
                    results["spectrometer"] = {"error": str(exc)}

            threads = [threading.Thread(target=camera), threading.Thread(target=spectrometer)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(SNAPSHOT_TIMEOUT_S + 5)
            cam, spec = results.get("camera", {}), results.get("spectrometer", {})
            cam_ok = bool(cam.get("ok"))
            spec_ok = not spec.get("error") and spec.get("rows", 0) > 0
            if not cam_ok and not spec_ok:
                shutil.rmtree(folder, ignore_errors=True)
                raise RuntimeError(
                    f"snapshot failed: camera: {cam.get('error') or 'no reply'}; "
                    f"spectrometer: {spec.get('error') or 'no reply'}"
                )
            stopped = time.time()
            files = [os.path.basename(f) for f in cam.get("files") or []]
            meta["camera"] = {
                **meta["camera"],
                "ok": cam_ok,
                "error": cam.get("error"),
                "files": files,
                "width": cam.get("width"),
                "height": cam.get("height"),
                "frames": len(files),
            }
            meta["spectrometer"] = {**spec, "ok": spec_ok}
            meta.update(
                status="done", stopped_utc=iso_utc(stopped), duration_s=round(stopped - t0, 3)
            )
            meta["bytes"], meta["files"] = store.tree_size(folder)
            store.write_json(folder / store.SESSION_JSON, meta)
            logger.info(f"snapshot {session_id}: camera {cam_ok}, spectrometer {spec_ok}")
        return store.describe(folder)

    # ------------------------------------------------------------------- reading

    def status(self) -> Json:
        session = self.active
        out: Json = {"active": None, "storage": store.storage(self.root)}
        if session is not None:
            camera = session.camera.stats() if session.camera else {}
            spec = session.meta.get("spectrometer", {})
            out["active"] = {
                "id": session.id,
                "started_utc": session.meta["started_utc"],
                "elapsed_s": round(time.time() - session.t0, 1),
                "note": session.meta.get("note", ""),
                "camera": camera,
                "spectrometer": {
                    "recording": spec.get("recording", False),
                    "error": spec.get("error"),
                    "rows": store.count_rows(session.folder / store.SPECTRO_CSV),
                },
            }
        return out

    def sessions(self) -> Json:
        listed = store.list_sessions(self.root, self.legacy)
        active = self.active.id if self.active else None
        for s in listed:
            if s["id"] == active:
                s["status"] = "recording"
            elif s["status"] in ("recording", "taking"):
                s["status"] = "incomplete"  # the service stopped while it was recording
        return {
            "sessions": listed,
            "storage": {
                **store.storage(self.root),
                "sessions_bytes": sum(s.get("bytes") or 0 for s in listed),
            },
        }

    def folder(self, session_id: str) -> tuple[Path, bool]:
        return store.session_folder(self.root, session_id, self.legacy), session_id in self.legacy

    def delete(self, session_id: str) -> Json:
        with self.lock:
            if self.active is not None and self.active.id == session_id:
                raise ValueError("stop the recording before deleting it")
            return store.delete(self.root, session_id, self.legacy)


def _pick(reply: Json) -> Json:
    """Spectrometer reply fields worth keeping in session.json."""
    keys = (
        "rows",
        "frames",
        "gaps",
        "saturated_frames",
        "integration_time_us",
        "light_channel",
        "interval_s",
        "error",
        "file",
    )
    return {k: reply[k] for k in keys if k in reply and reply[k] is not None}
