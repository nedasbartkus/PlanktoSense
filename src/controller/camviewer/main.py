# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""PlanktoCam viewer: HTTP bridge between the frontend and the PlanktoCam streamer.

The camera (IMX477 HQ camera, 4056x3040) sits behind a Raspberry Pi used as a cable converter,
reachable from the Rock 5B at PLANKTOCAM_URL (default http://10.55.0.2). The Pi serves an MJPEG
stream at /stream.mjpg plus /status, /view, /ev and a full-resolution /snapshot. This service
re-exposes them for the preview page (frontend/src/pages/preview/CameraLive.jsx, through
/planktocam/ in docker/proxy.nginx.conf):

  GET  /frame.jpg?after=N    newest camera frame, waiting (up to 5 s) for one newer than N
  GET  /stream.mjpg[?fps=F]  MJPEG of the newest frames (drops frames for slow clients)
  GET  /api/cam/status       Pi /status plus camera fps and frame size
  POST /api/cam/view         {"zoom", "fx", "fy"} -> Pi /view
  POST /api/cam/exposure     {"exposure_us", "gain"} -> Pi /exposure (0 or absent = automatic)
  GET  /api/cam/config       Pi /config: sensor mode, stream size, camera and stream fps, modes
  POST /api/cam/config       {"sensor", "stream", "camera_fps", "stream_fps"} -> Pi /config
  POST /api/cam/auto-ev      step the Pi EV until highlights stop clipping
  POST /save-frame           full-resolution snapshot on the Pi (JPEG + DNG), copied here
  GET  /api/record/status    recording state
  POST /api/record/start     record the Pi stream to H.264 MP4 with ffmpeg
  POST /api/record/stop
  GET  /healthz              liveness of this service (not of the Pi)

Latency: a plain MJPEG proxy never drops frames, so a client slower than the camera (a laptop
on wifi) falls behind by every socket buffer on the way: seconds of video. Here one reader
(FrameHub) keeps only the newest frame. The page pulls /frame.jpg one frame at a time, so the
delay is one frame plus its transfer time however slow the link is.

Stdlib only. Not an MQTT service: it carries video, not instrument state.
"""

import http.server
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from types import FrameType
from typing import Any

from loguru import logger

PLANKTOCAM_URL = os.environ.get("PLANKTOCAM_URL", "http://10.55.0.2").rstrip("/")
PI_STREAM_URL = f"{PLANKTOCAM_URL}/stream.mjpg"
PORT = int(os.environ.get("CAMVIEWER_PORT", "8080"))
SAVE_DIR = os.environ.get("CAMVIEWER_SAVE_DIR", "/data/planktocam")

SOI = b"\xff\xd8"  # JPEG start-of-image marker
EOI = b"\xff\xd9"  # JPEG end-of-image marker
MAX_FRAME_BYTES = 30_000_000  # a full-resolution 4056x3040 JPEG is a few MB
FRAME_WAIT_S = 5.0  # longest /frame.jpg waits for a newer frame
HUB_IDLE_S = 15.0  # close the Pi stream after this long without a viewer
UPSTREAM_TIMEOUT_S = 15.0  # no byte from the Pi for this long -> reconnect
STREAM_SNDBUF = 256 * 1024  # bounds what /stream.mjpg can queue towards one client
STREAM_GIVE_UP_S = 30.0  # end /stream.mjpg after this long without a camera frame
CONFIG_TIMEOUT_S = 20.0  # a sensor mode change restarts the camera on the Pi
SNAPSHOT_TIMEOUT_S = 90.0  # full-resolution capture plus DNG transfer over the Pi link
MJPEG_BOUNDARY = "frame"

Json = dict[str, Any]


# --------------------------------------------------------------------------- MJPEG parsing


def multipart_boundary(content_type: str | None) -> bytes | None:
    """Boundary of a multipart Content-Type header, or None."""
    for param in (content_type or "").split(";")[1:]:
        key, _, value = param.strip().partition("=")
        if key.lower() == "boundary" and value:
            return value.strip('"').encode()
    return None


def extract_jpeg(buf: bytes | bytearray) -> bytes | None:
    """First complete JPEG in buf, or None if there is none yet."""
    start = buf.find(SOI)
    if start == -1:
        return None
    end = buf.find(EOI, start + 2)
    if end == -1:
        return None
    return bytes(buf[start : end + 2])


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the JPEG frame header, or None."""
    i = 2
    while i + 9 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # markers without a length
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # SOFn
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None


class MjpegParser:
    """Splits a multipart/x-mixed-replace byte stream into JPEG frames.

    Uses each part's Content-Length when present (picamera2 sends it), else the next
    boundary. Without a boundary it falls back to JPEG start/end markers.
    """

    def __init__(self, boundary: bytes | None) -> None:
        self.delim = b"--" + boundary if boundary else None
        self.buf = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        self.buf += chunk
        frames = self._parts() if self.delim else self._markers()
        if len(self.buf) > 2 * MAX_FRAME_BYTES:  # garbage or a broken part: resync
            self.buf.clear()
        return frames

    def _markers(self) -> list[bytes]:
        frames: list[bytes] = []
        while (jpeg := extract_jpeg(self.buf)) is not None:
            frames.append(jpeg)
            del self.buf[: self.buf.find(SOI) + len(jpeg)]
        return frames

    def _parts(self) -> list[bytes]:
        assert self.delim is not None
        frames: list[bytes] = []
        while True:
            start = self.buf.find(self.delim)
            if start == -1:
                # Keep a tail in case the delimiter is split across chunks.
                del self.buf[: max(0, len(self.buf) - len(self.delim))]
                return frames
            del self.buf[:start]
            header_end = self.buf.find(b"\r\n\r\n", len(self.delim))
            if header_end == -1:
                return frames
            body_start = header_end + 4
            length = None
            for line in bytes(self.buf[len(self.delim) : header_end]).split(b"\r\n"):
                key, _, value = line.partition(b":")
                if key.strip().lower() == b"content-length":
                    try:
                        length = int(value.strip())
                    except ValueError:
                        length = None
            if length is not None:
                if len(self.buf) < body_start + length:
                    return frames
                body = bytes(self.buf[body_start : body_start + length])
                del self.buf[: body_start + length]
            else:
                end = self.buf.find(self.delim, body_start)
                if end == -1:
                    return frames
                body = bytes(self.buf[body_start:end]).rstrip(b"\r\n")
                del self.buf[:end]
            if body.startswith(SOI):
                frames.append(body)


# --------------------------------------------------------------------------- frame hub


class RateWindow:
    """Events per second over the last few seconds; 0.0 once events stop."""

    STALE_S = 2.5
    WINDOW_S = 6.0  # long enough to measure a 1-3 fps full-resolution stream

    def __init__(self) -> None:
        self._stamps: deque[float] = deque(maxlen=240)

    def add(self, now: float) -> None:
        self._stamps.append(now)

    def rate(self, now: float) -> float:
        stamps = self._stamps
        while stamps and now - stamps[0] > self.WINDOW_S:
            stamps.popleft()
        if len(stamps) < 2:
            return 0.0
        span = stamps[-1] - stamps[0]
        # Stale when the gap since the last frame is well beyond the measured frame interval.
        interval = span / (len(stamps) - 1)
        if now - stamps[-1] > max(self.STALE_S, 3 * interval) or span <= 0:
            return 0.0
        return round((len(stamps) - 1) / span, 1)


class Frame:
    __slots__ = ("seq", "data", "at", "size")

    def __init__(self, seq: int, data: bytes, at: float) -> None:
        self.seq = seq
        self.data = data
        self.at = at
        self.size = jpeg_size(data)


class FrameHub:
    """One connection to the Pi stream, shared by every viewer; keeps only the newest frame.

    Runs while someone asked for a frame in the last HUB_IDLE_S seconds, so the Pi only
    streams while the preview is open.
    """

    def __init__(self, stream_url: str, idle_s: float = HUB_IDLE_S) -> None:
        self.stream_url = stream_url
        self.idle_s = idle_s
        self._cond = threading.Condition()
        self._frame: Frame | None = None
        self._seq = 0
        self._rate = RateWindow()
        self._last_demand = 0.0
        self._thread: threading.Thread | None = None
        self.error: str | None = None

    def demand(self) -> None:
        with self._cond:
            self._last_demand = time.monotonic()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="frame-hub", daemon=True)
                self._thread.start()

    def _idle(self) -> bool:
        return time.monotonic() - self._last_demand > self.idle_s

    def _run(self) -> None:
        while True:
            with self._cond:
                if self._idle():
                    self._thread = None
                    return
            try:
                self._read_stream()
            except Exception as exc:
                with self._cond:
                    self.error = str(exc)
                logger.warning(f"Pi stream: {exc}")
                time.sleep(1.0)

    def _read_stream(self) -> None:
        with urllib.request.urlopen(self.stream_url, timeout=UPSTREAM_TIMEOUT_S) as upstream:
            parser = MjpegParser(multipart_boundary(upstream.headers.get("Content-Type")))
            with self._cond:
                self.error = None
            while not self._idle():
                chunk = upstream.read1(262144)
                if not chunk:
                    raise ConnectionError("Pi closed the stream")
                for data in parser.feed(chunk):
                    self.publish(data)

    def publish(self, data: bytes) -> None:
        now = time.monotonic()
        frame = Frame(self._seq + 1, data, now)
        with self._cond:
            self._seq = frame.seq
            self._frame = frame
            self._rate.add(now)
            self._cond.notify_all()

    def newer_than(self, after: int, timeout: float) -> Frame | None:
        """The newest frame once its seq exceeds after; None if none arrived in time."""
        with self._cond:
            if after > self._seq:  # client from before a restart of this service
                after = 0
            self._cond.wait_for(
                lambda: self._frame is not None and self._frame.seq > after, timeout
            )
            frame = self._frame
            return frame if frame is not None and frame.seq > after else None

    def latest(self) -> Frame | None:
        with self._cond:
            return self._frame

    def fps(self) -> float:
        with self._cond:
            return self._rate.rate(time.monotonic())


hub = FrameHub(PI_STREAM_URL)


def frame_info() -> Json:
    """Camera fps and size of the newest frame, merged into the status responses."""
    info: Json = {"fps": hub.fps()}
    frame = hub.latest()
    if frame is not None and frame.size is not None:
        info["width"], info["height"] = frame.size
        info["frame_age_ms"] = round((time.monotonic() - frame.at) * 1000)
    return info


# --------------------------------------------------------------------------- Pi camera API


def pi_get_json(path: str, timeout: float = 5.0) -> Json:
    with urllib.request.urlopen(f"{PLANKTOCAM_URL}{path}", timeout=timeout) as resp:
        data: Json = json.loads(resp.read().decode("utf-8"))
        return data


def pi_post_json(path: str, timeout: float = 8.0) -> Json:
    req = urllib.request.Request(f"{PLANKTOCAM_URL}{path}", data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data: Json = json.loads(resp.read().decode("utf-8"))
            return data
    except urllib.error.HTTPError as err:
        # The Pi reports failures as {"error": ...}; surface that instead of "HTTP Error 500".
        try:
            detail = json.loads(err.read().decode("utf-8")).get("error")
        except Exception:
            detail = None
        raise RuntimeError(detail or f"Pi {path}: HTTP {err.code}") from err


def view_path(data: Json) -> str:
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


def exposure_path(data: Json) -> str:
    """Pi /exposure request for a frontend {"exposure_us", "gain"} body.

    0 or a missing value means automatic. The Pi caps the exposure at the frame time,
    so a manual exposure never lowers the frame rate.
    """
    exposure_us = int(data.get("exposure_us") or 0)
    gain = float(data.get("gain") or 0)
    if exposure_us < 0 or gain < 0:
        raise ValueError("exposure_us and gain must be >= 0")
    return "/exposure?" + urllib.parse.urlencode({"us": exposure_us, "gain": gain})


def _size_param(value: Any) -> str:
    """[w, h] or "WxH" -> "WxH"."""
    if isinstance(value, str):
        parts = value.lower().split("x")
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        raise ValueError(f"bad size: {value!r}")
    if len(parts) != 2:
        raise ValueError(f"bad size: {value!r}")
    w, h = (int(part) for part in parts)
    if w <= 0 or h <= 0:
        raise ValueError(f"bad size: {value!r}")
    return f"{w}x{h}"


def config_path(data: Json) -> str:
    """Pi /config request for a frontend {"sensor", "stream", "camera_fps", "stream_fps"} body.

    Only the given settings change. The Pi checks them against the sensor modes; a new
    sensor mode or stream size restarts the camera there (about a second without frames).
    """
    params: dict[str, str | float] = {}
    for key in ("sensor", "stream"):
        if data.get(key) is not None:
            params[key] = _size_param(data[key])
    for key in ("camera_fps", "stream_fps"):
        if data.get(key) is not None:
            value = float(data[key])
            if value <= 0:
                raise ValueError(f"{key} must be > 0")
            params[key] = value
    if not params:
        raise ValueError("nothing to change")
    return "/config?" + urllib.parse.urlencode(params)


def next_ev(status: Json, ev: float) -> float | None:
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


def run_auto_ev() -> Json:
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
    final_st.update(frame_info())
    return {
        "ok": True,
        "ev": final_st.get("ev"),
        "clipped_pct": final_st.get("clipped_pct"),
        "steps_taken": steps_taken,
        "status": final_st,
    }


# --------------------------------------------------------------------------- snapshots

snapshot_lock = threading.Lock()


def save_snapshot(save_dir: str) -> Json:
    """Full-resolution capture on the Pi (/snapshot), then copy its files into save_dir."""
    if not snapshot_lock.acquire(blocking=False):
        return {"ok": False, "error": "A snapshot is already being taken"}
    try:
        reply = pi_post_json("/snapshot", timeout=SNAPSHOT_TIMEOUT_S)
        names = [os.path.basename(str(name)) for name in reply.get("files") or []]
        names = [name for name in names if name and not name.startswith(".")]
        if not names:
            return {"ok": False, "error": f"Pi snapshot returned no files: {reply}"}
        os.makedirs(save_dir, exist_ok=True)
        saved = []
        for name in names:
            path = os.path.join(save_dir, name)
            url = f"{PLANKTOCAM_URL}/captures/{urllib.parse.quote(name)}"
            with urllib.request.urlopen(url, timeout=SNAPSHOT_TIMEOUT_S) as resp:
                with open(path + ".part", "wb") as out:
                    shutil.copyfileobj(resp, out, 1024 * 1024)
            os.replace(path + ".part", path)
            saved.append(path)
        jpg = next((p for p in saved if p.lower().endswith((".jpg", ".jpeg"))), saved[0])
        result: Json = {"ok": True, "file": jpg, "files": saved}
        if jpg.lower().endswith((".jpg", ".jpeg")):
            with open(jpg, "rb") as f:
                size = jpeg_size(f.read(1024 * 1024))  # header + EXIF, not the image
            if size is not None:
                result["width"], result["height"] = size
        logger.info(f"snapshot saved: {', '.join(saved)}")
        return result
    finally:
        snapshot_lock.release()


# --------------------------------------------------------------------------- recording


class Recorder:
    """One ffmpeg process at a time, recording the Pi stream to an H.264 MP4."""

    def __init__(self, save_dir: str, stream_url: str) -> None:
        self.save_dir = save_dir
        self.stream_url = stream_url
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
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

    def status(self) -> Json:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                elapsed = round(time.time() - (self._started_at or time.time()), 1)
                return {"recording": True, "file": self._file, "elapsed": elapsed}
            self._proc = None
            return {"recording": False, "file": self._file}

    def start(self) -> Json:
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

    def stop(self) -> Json:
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
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        # The preview page polls status and pulls frames continuously; keep the log readable.
        pass

    def end_headers(self) -> None:
        # The page may point at this service directly (http://rock:8080) instead of the
        # same-origin proxy path; let it read the responses and the frame headers.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "X-Frame-Seq, X-Frame-Age-Ms")
        super().end_headers()

    def send_json(self, code: int, payload: Json) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def read_json_body(self) -> Json:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def query(self) -> dict[str, str]:
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))

    def do_OPTIONS(self) -> None:  # CORS preflight for JSON POSTs
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/frame.jpg":
            self.send_frame()
        elif path == "/stream.mjpg":
            self.stream_mjpeg()
        elif path == "/api/cam/status":
            try:
                st = pi_get_json("/status")
                st.update(frame_info())
                self.send_json(200, st)
            except Exception as exc:
                self.send_json(502, {"error": str(exc), **frame_info()})
        elif path == "/api/cam/config":
            try:
                self.send_json(200, pi_get_json("/config"))
            except Exception as exc:
                self.send_json(502, {"error": str(exc)})
        elif path == "/api/record/status":
            self.send_json(200, recorder.status())
        elif path == "/healthz":
            self.send_json(200, {"ok": True})
        else:
            self.send_json(404, {"error": f"not found: {path}"})

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/save-frame":
            try:
                res = save_snapshot(SAVE_DIR)
                self.send_json(200 if res["ok"] else 409, res)
            except Exception as exc:
                self.send_json(502, {"ok": False, "error": str(exc)})
        elif path == "/api/cam/view":
            try:
                st = pi_post_json(view_path(self.read_json_body()))
                st.update(frame_info())
                self.send_json(200, st)
            except Exception as exc:
                self.send_json(502, {"error": str(exc)})
        elif path == "/api/cam/exposure":
            try:
                req_path = exposure_path(self.read_json_body())
            except (ValueError, TypeError) as exc:
                self.send_json(400, {"error": str(exc)})
                return
            try:
                st = pi_post_json(req_path)
                st.update(frame_info())
                self.send_json(200, st)
            except Exception as exc:
                self.send_json(502, {"error": str(exc)})
        elif path == "/api/cam/config":
            try:
                req_path = config_path(self.read_json_body())
            except (ValueError, TypeError) as exc:
                self.send_json(400, {"error": str(exc)})
                return
            try:
                st = pi_post_json(req_path, timeout=CONFIG_TIMEOUT_S)
                st.update(frame_info())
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

    def send_frame(self) -> None:
        try:
            after = int(self.query().get("after", "0"))
        except ValueError:
            after = 0
        hub.demand()
        frame = hub.newer_than(after, FRAME_WAIT_S)
        if frame is None:
            error = hub.error or "no frame from the camera"
            self.send_json(504, {"error": error})
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(frame.data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Seq", str(frame.seq))
        self.send_header("X-Frame-Age-Ms", str(round((time.monotonic() - frame.at) * 1000)))
        self.end_headers()
        try:
            self.wfile.write(frame.data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream_mjpeg(self) -> None:
        try:
            max_fps = float(self.query().get("fps", "0"))
        except ValueError:
            max_fps = 0.0
        min_gap = 1.0 / max_fps if max_fps > 0 else 0.0
        # A small send buffer keeps the backlog towards a slow client to about one frame.
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, STREAM_SNDBUF)
        hub.demand()
        self.send_response(200)
        self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seq = 0
        last_frame = time.monotonic()
        try:
            while True:
                started = time.monotonic()
                hub.demand()
                frame = hub.newer_than(seq, FRAME_WAIT_S)
                if frame is None:
                    # Nothing to write means a vanished client goes unnoticed; stop eventually
                    # so it does not keep the Pi stream open.
                    if time.monotonic() - last_frame > STREAM_GIVE_UP_S:
                        return
                    continue
                seq = frame.seq
                last_frame = time.monotonic()
                self.wfile.write(
                    f"--{MJPEG_BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                    f"Content-Length: {len(frame.data)}\r\n\r\n".encode()
                    + frame.data
                    + b"\r\n"
                )
                self.wfile.flush()
                wait = min_gap - (time.monotonic() - started)
                if wait > 0:
                    time.sleep(wait)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client closed the stream


def main() -> None:
    os.makedirs(SAVE_DIR, exist_ok=True)

    # Python is PID 1 in the container: without a handler SIGTERM is ignored and Docker
    # SIGKILLs after the grace period, leaving an unfinished (unplayable) recording.
    def on_term(signum: int, frame: FrameType | None) -> None:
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
