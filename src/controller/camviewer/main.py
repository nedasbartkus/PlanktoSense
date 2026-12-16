# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""PlanktoCam viewer: HTTP bridge between the frontend and the PlanktoCam streamer.

The camera sits behind a Raspberry Pi Zero 2 W used as a cable converter, reachable from the
Rock 5B at PLANKTOCAM_URL (default http://10.55.0.2). The Pi serves an MJPEG stream at
/stream.mjpg plus /status, /view and /ev. This service re-exposes them for the preview page
(frontend/src/pages/preview/CameraLive.jsx, through /planktocam/ in docker/proxy.nginx.conf):

  GET  /stream.mjpg          MJPEG proxy of the Pi stream (counts frames for the fps readout)
  GET  /api/cam/status       Pi /status plus the measured stream fps
  POST /api/cam/view         {"zoom", "fx", "fy"} -> Pi /view
  POST /api/cam/auto-ev      step the Pi EV until highlights stop clipping
  POST /save-frame           save one JPEG frame to CAMVIEWER_SAVE_DIR
  GET  /api/record/status    recording state
  POST /api/record/start     record the Pi stream to H.264 MP4 with ffmpeg
  POST /api/record/stop
  GET  /healthz              liveness of this service (not of the Pi)

Stdlib only. Not an MQTT service: it carries video, not instrument state.
"""

import http.server
import itertools
import json
import os
import signal
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime

from loguru import logger

PLANKTOCAM_URL = os.environ.get("PLANKTOCAM_URL", "http://10.55.0.2").rstrip("/")
PI_STREAM_URL = f"{PLANKTOCAM_URL}/stream.mjpg"
PORT = int(os.environ.get("CAMVIEWER_PORT", "8080"))
SAVE_DIR = os.environ.get("CAMVIEWER_SAVE_DIR", "/data/planktocam")

SOI = b"\xff\xd8"  # JPEG start-of-image marker
EOI = b"\xff\xd9"  # JPEG end-of-image marker
MAX_FRAME_BYTES = 10_000_000


# --------------------------------------------------------------------------- fps measurement


class FpsMeter:
    """Frame rate of the proxied streams.

    Each open stream has its own window, so two browser tabs do not double the reading; the
    reported value is the fastest active stream. 0.0 when no frame arrived for 2.5 s.
    """

    STALE_S = 2.5
    WINDOW_S = 4.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._streams: dict[int, deque[float]] = {}
        self._keys = itertools.count()

    def open(self) -> int:
        with self._lock:
            key = next(self._keys)
            self._streams[key] = deque(maxlen=120)
            return key

    def close(self, key: int) -> None:
        with self._lock:
            self._streams.pop(key, None)

    def frame(self, key: int, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            stamps = self._streams.get(key)
            if stamps is not None:
                stamps.append(now)

    def fps(self, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        best = 0.0
        with self._lock:
            for stamps in self._streams.values():
                while stamps and now - stamps[0] > self.WINDOW_S:
                    stamps.popleft()
                if len(stamps) < 2 or now - stamps[-1] > self.STALE_S:
                    continue
                span = stamps[-1] - stamps[0]
                if span > 0:
                    best = max(best, (len(stamps) - 1) / span)
        return round(best, 1)


fps_meter = FpsMeter()


class FrameCounter:
    """Counts JPEG start markers in a byte stream that arrives in arbitrary chunks."""

    def __init__(self) -> None:
        self._carry = b""

    def feed(self, chunk: bytes) -> int:
        # Keep the last byte so a marker split across two chunks is counted exactly once.
        data = self._carry + chunk
        self._carry = data[-1:]
        return data.count(SOI)


def extract_jpeg(buf: bytes | bytearray) -> bytes | None:
    """First complete JPEG in buf, or None if there is none yet."""
    start = buf.find(SOI)
    if start == -1:
        return None
    end = buf.find(EOI, start + 2)
    if end == -1:
        return None
    return bytes(buf[start : end + 2])


# --------------------------------------------------------------------------- Pi camera API


def pi_get_json(path: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"{PLANKTOCAM_URL}{path}", timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def pi_post_json(path: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(f"{PLANKTOCAM_URL}{path}", data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def view_path(data: dict) -> str:
    """Pi /view request for a frontend {"zoom", "fx", "fy"} body."""
    params: dict[str, int | float] = {}
    if data.get("zoom") is not None:
        params["zoom"] = int(data["zoom"])
    if data.get("fx") is not None:
        params["fx"] = float(data["fx"])
    if data.get("fy") is not None:
        params["fy"] = float(data["fy"])
    qs = urllib.parse.urlencode(params)
    return f"/view?{qs}" if qs else "/view"


def next_ev(status: dict, ev: float) -> float | None:
    """One Auto-EV step: lower EV when highlights clip, raise it when the image is clearly dark.

    None when the exposure is acceptable or the EV limit (+-2) is reached.
    """
    clipped = float(status.get("clipped_pct", 0.0))
    exp_us = status.get("exposure_us")
    gain = status.get("gain")
    if clipped > 1.5 and ev > -2.0:
        new_ev = max(-2.0, round(ev - 1.0, 1))
    elif (
        clipped == 0.0
        and exp_us is not None
        and exp_us < 15000
        and (gain is None or gain < 1.5)
        and ev < 2.0
    ):
        new_ev = min(2.0, round(ev + 1.0, 1))
    else:
        return None
    return None if new_ev == ev else new_ev


def run_auto_ev() -> dict:
    st = pi_get_json("/status")
    if st.get("error"):
        return {"ok": False, "error": st["error"]}
    if not st.get("ev_supported", True):
        return {"ok": False, "error": "Camera backend does not support manual EV adjustment."}

    ev = float(st.get("ev", 0.0))
    steps_taken = []
    for _ in range(6):
        st = pi_get_json("/status")
        ev = float(st.get("ev", ev))
        new_ev = next_ev(st, ev)
        if new_ev is None:
            break
        pi_post_json(f"/ev?ev={new_ev}")
        steps_taken.append(new_ev)
        ev = new_ev
        time.sleep(0.45)

    final_st = pi_get_json("/status")
    final_st["fps"] = fps_meter.fps()
    return {
        "ok": True,
        "ev": final_st.get("ev"),
        "clipped_pct": final_st.get("clipped_pct"),
        "steps_taken": steps_taken,
        "status": final_st,
    }


# --------------------------------------------------------------------------- recording


class Recorder:
    """One ffmpeg process at a time, recording the Pi stream to an H.264 MP4."""

    def __init__(self, save_dir: str, stream_url: str) -> None:
        self.save_dir = save_dir
        self.stream_url = stream_url
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._file: str | None = None
        self._started_at: float | None = None

    def ffmpeg_cmd(self, path: str) -> list[str]:
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "error",
            "-use_wallclock_as_timestamps", "1",
            "-f", "mjpeg",
            "-i", self.stream_url,
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            path,
        ]  # fmt: skip

    def status(self) -> dict:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                elapsed = round(time.time() - (self._started_at or time.time()), 1)
                return {"recording": True, "file": self._file, "elapsed": elapsed}
            self._proc = None
            return {"recording": False, "file": self._file}

    def start(self) -> dict:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {
                    "ok": False,
                    "error": f"Already recording to {self._file}",
                    "recording": True,
                }
            os.makedirs(self.save_dir, exist_ok=True)
            path = os.path.join(
                self.save_dir, f"video_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
            )
            try:
                proc = subprocess.Popen(
                    self.ffmpeg_cmd(path),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            except FileNotFoundError:
                return {"ok": False, "error": "ffmpeg is not installed in this image"}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

            time.sleep(0.4)
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else "").strip()
                return {"ok": False, "error": err or "ffmpeg failed to start"}

            self._proc = proc
            self._file = path
            self._started_at = time.time()
            logger.info(f"recording to {path}")
            return {"ok": True, "recording": True, "file": path}

    def stop(self) -> dict:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self._proc = None
                return {"ok": False, "error": "No active recording", "recording": False}
            saved = self._file
            try:
                # SIGINT lets ffmpeg write the MP4 index (moov atom); a killed file is unplayable.
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=3)
            finally:
                self._proc = None
                self._started_at = None
            logger.info(f"recording saved to {saved}")
            return {"ok": True, "recording": False, "file": saved}


recorder = Recorder(SAVE_DIR, PI_STREAM_URL)


# --------------------------------------------------------------------------- HTTP server


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib signature
        # The preview page polls /api/cam/status every 0.8 s; keep the container log readable.
        pass

    def send_json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def route(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    def do_GET(self) -> None:
        path = self.route()
        if path == "/stream.mjpg":
            self.proxy_mjpeg()
        elif path == "/api/cam/status":
            try:
                st = pi_get_json("/status")
                st["fps"] = fps_meter.fps()
                self.send_json(200, st)
            except Exception as exc:
                self.send_json(502, {"error": str(exc), "fps": fps_meter.fps()})
        elif path == "/api/record/status":
            self.send_json(200, recorder.status())
        elif path == "/healthz":
            self.send_json(200, {"ok": True})
        else:
            self.send_json(404, {"error": f"not found: {path}"})

    def do_POST(self) -> None:
        path = self.route()
        if path == "/save-frame":
            self.save_single_frame()
        elif path == "/api/cam/view":
            try:
                st = pi_post_json(view_path(self.read_json_body()))
                st["fps"] = fps_meter.fps()
                self.send_json(200, st)
            except Exception as exc:
                self.send_json(502, {"error": str(exc)})
        elif path == "/api/cam/auto-ev":
            try:
                res = run_auto_ev()
                self.send_json(200 if res.get("ok") else 500, res)
            except Exception as exc:
                self.send_json(502, {"ok": False, "error": str(exc)})
        elif path == "/api/record/start":
            res = recorder.start()
            self.send_json(200 if res["ok"] else 500, res)
        elif path == "/api/record/stop":
            res = recorder.stop()
            self.send_json(200 if res["ok"] else 400, res)
        else:
            self.send_json(404, {"error": f"not found: {path}"})

    def proxy_mjpeg(self) -> None:
        try:
            upstream = urllib.request.urlopen(PI_STREAM_URL, timeout=10)
        except Exception as exc:
            self.send_json(502, {"error": f"Upstream stream error: {exc}"})
            return

        key = fps_meter.open()
        counter = FrameCounter()
        try:
            with upstream:
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    upstream.headers.get(
                        "Content-Type", "multipart/x-mixed-replace; boundary=frame"
                    ),
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while True:
                    chunk = upstream.read1(65536)
                    if not chunk:
                        break
                    for _ in range(counter.feed(chunk)):
                        fps_meter.frame(key)
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser closed the stream (reconnect, zoom, page change)
        except Exception as exc:
            logger.warning(f"stream proxy ended: {exc}")
        finally:
            fps_meter.close(key)

    def save_single_frame(self) -> None:
        try:
            with urllib.request.urlopen(PI_STREAM_URL, timeout=10) as upstream:
                buf = bytearray()
                jpeg = None
                while len(buf) < MAX_FRAME_BYTES:
                    chunk = upstream.read1(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    jpeg = extract_jpeg(buf)
                    if jpeg is not None:
                        break
            if jpeg is None:
                raise RuntimeError("Could not extract JPEG frame from stream")
            os.makedirs(SAVE_DIR, exist_ok=True)
            path = os.path.join(
                SAVE_DIR, f"frame_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.jpg"
            )
            with open(path, "wb") as f:
                f.write(jpeg)
            self.send_json(200, {"file": path})
        except Exception as exc:
            self.send_json(500, {"error": str(exc)})


def main() -> None:
    os.makedirs(SAVE_DIR, exist_ok=True)

    # Python is PID 1 in the container: without a handler SIGTERM is ignored and Docker
    # SIGKILLs after the grace period, leaving an unfinished (unplayable) recording.
    def on_term(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, on_term)

    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    logger.info(f"PlanktoCam viewer on :{PORT}, camera at {PLANKTOCAM_URL}, saving to {SAVE_DIR}")
    try:
        server.serve_forever()
    finally:
        recorder.stop()
        server.server_close()


if __name__ == "__main__":
    main()
