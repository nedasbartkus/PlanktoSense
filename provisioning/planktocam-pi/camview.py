#!/usr/bin/env python3
"""PlanktoCam focus viewer.

Live MJPEG view of the Raspberry Pi HQ camera in a web browser, with a
sharpness meter for finding focus, click-to-zoom with drag/arrow-key panning,
full-resolution JPEG + DNG snapshots, and two kinds of video recording:
  full - whole sensor, 4056x3040 MJPEG in an AVI file (low frame rate)
  view - the current zoom/position as 1440x1080 H.264

Runs on a Pi Zero 2 W (or any Pi with Picamera2). Open http://<pi>/ in a browser.
"""
import io
import json
import logging
import os
import shutil
import struct
import subprocess
import threading
import time
from datetime import datetime
from http import server
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import numpy as np

PORT = int(os.environ.get("PLANKTOCAM_PORT", "80"))
CAPTURE_DIR = Path(os.environ.get("PLANKTOCAM_CAPTURES", str(Path.home() / "planktocam-captures")))

STREAM_SIZE = (1920, 1440)        # crisper 4:3 live stream at ~3 fps without straining Pi RAM
SENSOR_SIZE = (2028, 1520)       # IMX477 2x2-binned mode: full field of view, light on memory
STREAM_BITRATE = 14_000_000      # higher per-frame JPEG quality at ~3 fps over USB Ethernet
FRAME_US = (333_333, 333_333)    # ~3 fps cap; allows exposures up to 333 ms for dim samples
ZOOM_LEVELS = (1, 2, 4)
EV_RANGE = (-2.0, 2.0)

FULL_SIZE = (4056, 3040)
VIEW_SIZE = (1440, 1080)         # 4:3 like the preview; within the H.264 encoder's 1080 lines
PREVIEW_SIZE = (640, 480)        # live view while recording
FULL_QUALITY = 93                # higher JPEG quality for full-resolution 4056x3040 video frames
VIEW_BITRATE = 16_000_000        # higher H.264 bitrate at ~3 fps for sharper 1440x1080 video
AVI_LIMIT = 1_900_000_000        # classic AVI gets unreliable near 2 GB
MIN_FREE = 2_000_000_000         # stop recording before the SD card gets critically low (2 GB buffer)
MEDIA_TYPES = {".jpg": "image/jpeg", ".dng": "image/x-adobe-dng", ".avi": "video/x-msvideo",
               ".mp4": "video/mp4", ".h264": "video/h264"}

log = logging.getLogger("planktocam")


class StreamingOutput(io.BufferedIOBase):
    """Holds the latest MJPEG frame and wakes up waiting HTTP clients."""

    def __init__(self):
        self.frame = None
        self.seq = 0
        self.condition = threading.Condition()

    def write(self, buf):
        with self.condition:
            self.frame = bytes(buf)
            self.seq += 1
            self.condition.notify_all()
        return len(buf)


class AviWriter:
    """Minimal MJPEG AVI writer. The frame rate is filled in on close from the
    measured duration, so playback runs at real speed."""

    def __init__(self, path, size):
        self.f = open(path, "wb")
        self.size = size
        self.index = []              # (offset, length) of every frame
        self.largest = 0
        self.f.write(self._header(1.0, 0, 0))
        self.movi = self.f.tell() - 4

    def _header(self, fps, riff_size, movi_size):
        w, h = self.size
        n = len(self.index)
        chunk = lambda tag, data: tag + struct.pack("<I", len(data)) + data
        avih = struct.pack("<14I", int(1e6 / fps), 0, 0, 0x10, n, 0, 1,
                           self.largest, w, h, 0, 0, 0, 0)
        strh = struct.pack("<4s4sIHHIIIIIIII4H", b"vids", b"MJPG", 0, 0, 0, 0,
                           1000, max(1, round(fps * 1000)), 0, n, self.largest,
                           0xFFFFFFFF, 0, 0, 0, w, h)
        strf = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", w * h * 3, 0, 0, 0, 0)
        strl = chunk(b"LIST", b"strl" + chunk(b"strh", strh) + chunk(b"strf", strf))
        hdrl = chunk(b"LIST", b"hdrl" + chunk(b"avih", avih) + strl)
        return (b"RIFF" + struct.pack("<I", riff_size) + b"AVI " + hdrl
                + b"LIST" + struct.pack("<I", movi_size) + b"movi")

    def add(self, jpeg):
        self.index.append((self.f.tell() - self.movi, len(jpeg)))
        self.largest = max(self.largest, len(jpeg))
        self.f.write(b"00dc" + struct.pack("<I", len(jpeg)))
        self.f.write(jpeg)
        if len(jpeg) % 2:
            self.f.write(b"\0")

    def tell(self):
        return self.f.tell()

    def close(self, fps):
        movi_size = self.f.tell() - self.movi
        self.f.write(b"idx1" + struct.pack("<I", 16 * len(self.index)))
        for offset, length in self.index:
            self.f.write(b"00dc" + struct.pack("<III", 0x10, offset, length))
        end = self.f.tell()
        self.f.seek(0)
        self.f.write(self._header(fps, end - 8, movi_size))
        self.f.close()


def yuv420_planes(arr, size):
    """Split a (possibly row-padded) YUV420 array into Y, U and V planes."""
    w, h = size
    half = arr.reshape((arr.shape[0] * 2, arr.strides[0] // 2))
    return (arr[:h, :w],
            half[2 * h: 2 * h + h // 2, : w // 2],
            half[2 * h + h // 2: 3 * h, : w // 2])


def _long_exposure_tuning(Picamera2):
    """IMX477 tuning whose 'normal' auto-exposure profile can use the long
    exposures that FRAME_US allows.

    Lengthens shutter up to FRAME_US[1] before pushing gain all the way to 16x,
    keeping noise lower on dim samples at ~3 fps.
    """
    try:
        tuning = Picamera2.load_tuning_file("imx477.json")
        for algo in tuning["algorithms"]:
            agc = algo.get("rpi.agc")
            if agc is None:
                continue
            for channel in agc.get("channels", [agc]):
                normal = channel["exposure_modes"]["normal"]
                shutter_steps = sorted({100, 10000, 30000, 66667, FRAME_US[0], FRAME_US[1]})
                normal["shutter"] = shutter_steps
                # Match gain table length to shutter_steps
                base_gains = [1.0, 1.5, 2.5, 4.0, 8.0, 16.0]
                normal["gain"] = base_gains[:len(shutter_steps)]
        return tuning
    except Exception as e:
        log.warning("long-exposure tuning not applied, using stock tuning: %s", e)
        return None


class Camera:
    def __init__(self):
        from picamera2 import Picamera2
        from picamera2.encoders import JpegEncoder
        from picamera2.outputs import FileOutput

        self._FileOutput = FileOutput
        self.lock = threading.RLock()
        self.picam2 = Picamera2(tuning=_long_exposure_tuning(Picamera2))
        self.output = StreamingOutput()
        self.encoder = JpegEncoder(q=90)
        self.video_config = self.picam2.create_video_configuration(
            main={"size": STREAM_SIZE, "format": "YUV420"},
            sensor={"output_size": SENSOR_SIZE, "bit_depth": 12},
            controls={"FrameDurationLimits": FRAME_US},
            buffer_count=4,
        )
        # Full 4056x3040 sensor readout with raw, so we can save a DNG too.
        self.still_config = self.picam2.create_still_configuration(raw={}, buffer_count=1)

        self.zoom = 1
        self.center = None            # zoom centre in sensor coordinates
        self.ev = 0.0
        self.sharpness = 0.0
        self.peak = 0.0
        self.clipped = 0.0
        self.exposure_us = 0
        self.gain = 0.0
        self.busy = False
        self.error = None
        self.rec = None               # state of the running recording
        self.rec_note = ""            # result of the last recording

        self._start_video()
        threading.Thread(target=self._metric_loop, daemon=True).start()

    # ---- camera modes -------------------------------------------------
    def _start_video(self):
        self.picam2.configure(self.video_config)
        self.crop_max = tuple(self.picam2.camera_controls["ScalerCrop"][1])
        self.picam2.start_recording(self.encoder, self._FileOutput(self.output))
        self._apply_controls()

    def _crop(self):
        x0, y0, W, H = self.crop_max
        w, h = int(W / self.zoom), int(H / self.zoom)
        cx, cy = self.center or (x0 + W / 2, y0 + H / 2)
        x = int(min(max(cx - w / 2, x0), x0 + W - w))
        y = int(min(max(cy - h / 2, y0), y0 + H - h))
        return (x, y, w, h)

    def _apply_controls(self):
        full = self.rec is not None and self.rec["mode"] == "full"
        crop = self.crop_max if full else self._crop()
        self.picam2.set_controls({"ScalerCrop": crop, "ExposureValue": self.ev})

    # ---- user actions -------------------------------------------------
    def set_view(self, zoom=None, fx=None, fy=None):
        with self.lock:
            if fx is not None and fy is not None:
                x, y, w, h = self._crop()
                self.center = (x + fx * w, y + fy * h)
            if zoom is not None:
                self.zoom = zoom
            if self.zoom == 1:
                self.center = None
            self.reset_peak()  # scores are only comparable within one view
            self._apply_controls()

    def pan(self, dx, dy):
        """Move the zoomed window; dx, dy are fractions of the visible width/height."""
        with self.lock:
            if self.zoom == 1:
                return
            x, y, w, h = self._crop()  # already clamped, so edges don't "wind up"
            self.center = (x + w / 2 + dx * w, y + h / 2 + dy * h)
            self.reset_peak()
            self._apply_controls()

    def set_ev(self, ev):
        with self.lock:
            self.ev = ev
            self.reset_peak()
            self._apply_controls()

    def reset_peak(self):
        self.peak = 0.0

    def snapshot(self):
        """Full-resolution JPEG + DNG of the whole field of view (ignores zoom)."""
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        stem = "planktocam-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        jpg, dng = CAPTURE_DIR / f"{stem}.jpg", CAPTURE_DIR / f"{stem}.dng"
        with self.lock:
            if self.rec:
                raise RuntimeError("stop the video recording first")
            self.busy = True
            try:
                self.picam2.stop_recording()
                self.picam2.configure(self.still_config)
                self.picam2.set_controls({"ExposureValue": self.ev})
                self.picam2.start()
                time.sleep(1.0)  # let auto-exposure settle in the new mode
                req = self.picam2.capture_request()
                try:
                    req.save("main", str(jpg))
                    req.save_dng(str(dng))
                finally:
                    req.release()
            finally:
                try:
                    self.picam2.stop()
                except Exception:
                    pass
                self._start_video()
                self.busy = False
        log.info("saved %s and %s", jpg.name, dng.name)
        return [jpg.name, dng.name]

    # ---- video recording ----------------------------------------------
    def start_video_recording(self, mode):
        with self.lock:
            if self.rec:
                raise RuntimeError("already recording")
            CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(CAPTURE_DIR).free < MIN_FREE:
                raise RuntimeError(f"less than {MIN_FREE / 1e9:.1f} GB free on the SD card")
            if mode == "full":
                suffix = ".avi"
            else:
                suffix = ".mp4" if shutil.which("ffmpeg") else ".h264"
            stem = "planktocam-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            rec = {"mode": mode, "path": CAPTURE_DIR / (stem + suffix), "frames": 0,
                   "started": None, "stop": threading.Event(), "error": None,
                   "encoder": None, "writer": None}
            self.busy = True
            self.rec = rec
            self.rec_note = ""
            try:
                self.picam2.stop_recording()
                self._start_recording_camera(rec)
            except Exception:
                self._restore_preview()
                raise
            finally:
                self.busy = False
            rec["thread"] = threading.Thread(target=self._record_loop, args=(rec,), daemon=True)
            rec["thread"].start()

    def _start_recording_camera(self, rec):
        full = rec["mode"] == "full"
        # Zoomed recordings read the whole sensor so no detail is lost to binning.
        native = full or self.zoom > 1
        min_us = max(FRAME_US[0], 333_333) if native else FRAME_US[0]
        max_us = max(min_us, FRAME_US[1])
        config = self.picam2.create_video_configuration(
            main={"size": FULL_SIZE if full else VIEW_SIZE, "format": "YUV420"},
            lores={"size": PREVIEW_SIZE, "format": "YUV420"},
            sensor={"output_size": FULL_SIZE if native else SENSOR_SIZE, "bit_depth": 12},
            controls={"FrameDurationLimits": (min_us, max_us)},
            buffer_count=2 if native else 4,
        )
        self.picam2.configure(config)
        self.crop_max = tuple(self.picam2.camera_controls["ScalerCrop"][1])
        self._apply_controls()
        self.picam2.start()
        time.sleep(1.0)  # let auto-exposure settle
        if full:
            rec["writer"] = AviWriter(rec["path"], FULL_SIZE)
        else:
            from picamera2.encoders import H264Encoder
            if rec["path"].suffix == ".mp4":
                from picamera2.outputs import FfmpegOutput
                output = FfmpegOutput(str(rec["path"]))
            else:
                output = self._FileOutput(str(rec["path"]))
            encoder = H264Encoder(bitrate=VIEW_BITRATE)
            self.picam2.start_encoder(encoder, output, name="main")
            rec["encoder"] = encoder
        rec["started"] = time.monotonic()

    def _record_loop(self, rec):
        """Feeds the live view and, for full-resolution video, writes the frames."""
        import simplejpeg
        full = rec["mode"] == "full"
        first = last = None
        next_check = 0.0
        try:
            while not rec["stop"].is_set():
                req = self.picam2.capture_request()
                try:
                    small = req.make_array("lores")
                    big = req.make_array("main") if full else None
                finally:
                    req.release()
                self.output.write(simplejpeg.encode_jpeg_yuv_planes(
                    *yuv420_planes(small, PREVIEW_SIZE), 70))
                now = time.monotonic()
                if full:
                    rec["writer"].add(simplejpeg.encode_jpeg_yuv_planes(
                        *yuv420_planes(big, FULL_SIZE), FULL_QUALITY))
                    first, last = first or now, now
                    rec["frames"] += 1
                    if rec["writer"].tell() >= AVI_LIMIT:
                        rec["error"] = "reached the 1.9 GB file limit"
                        break
                else:
                    time.sleep(0.25)
                if now >= next_check:
                    next_check = now + 2
                    if shutil.disk_usage(CAPTURE_DIR).free < MIN_FREE:
                        rec["error"] = "SD card almost full"
                        break
        except Exception as e:
            log.exception("recording failed")
            rec["error"] = str(e)
        finally:
            if rec["writer"]:
                n = rec["frames"]
                fps = (n - 1) / (last - first) if n > 1 else 1.0
                try:
                    rec["writer"].close(fps)
                except Exception as e:
                    log.exception("could not finish the AVI file")
                    rec["error"] = str(e)
        if rec["error"] and not rec["stop"].is_set():
            self.stop_video_recording(rec)

    def stop_video_recording(self, rec=None):
        rec = rec or self.rec
        if rec is None:
            return
        rec["stop"].set()
        if rec["thread"] is not threading.current_thread():
            rec["thread"].join()
        with self.lock:
            if self.rec is not rec:  # somebody else already finished it
                return
            self.busy = True
            try:
                self._restore_preview()
            finally:
                self.busy = False
            why = f" (stopped: {rec['error']})" if rec["error"] else ""
            self.rec_note = f"Saved {rec['path'].name}{why}"
            log.info(self.rec_note)

    def _restore_preview(self):
        rec, self.rec = self.rec, None
        try:
            if rec and rec["encoder"]:
                self.picam2.stop_encoder(rec["encoder"])
        finally:
            self.picam2.stop()
            self._start_video()

    def recording_status(self):
        rec = self.rec
        if rec is None or rec["started"] is None:
            return None
        seconds = time.monotonic() - rec["started"]
        try:
            size = rec["path"].stat().st_size
        except OSError:
            size = 0
        return {"mode": rec["mode"], "name": rec["path"].name, "seconds": int(seconds),
                "size": size, "fps": round(rec["frames"] / seconds, 1) if seconds > 0 else 0}

    # ---- focus metric -------------------------------------------------
    def _metric_loop(self):
        w, h = STREAM_SIZE
        while True:
            time.sleep(0.25)
            with self.lock:
                if self.busy or self.rec:
                    continue
                try:
                    req = self.picam2.capture_request()
                    try:
                        arr = req.make_array("main")
                        md = req.get_metadata()
                    finally:
                        req.release()
                except Exception as e:
                    log.warning("metric capture failed: %s", e)
                    continue
            # YUV420: the first h rows are the luminance (Y) plane.
            roi = arr[h // 4: 3 * h // 4, w // 4: 3 * w // 4].astype(np.float32)
            lap = (4 * roi[1:-1, 1:-1] - roi[:-2, 1:-1] - roi[2:, 1:-1]
                   - roi[1:-1, :-2] - roi[1:-1, 2:])
            mean = max(float(roi.mean()), 1.0)
            # RMS of the Laplacian relative to mean brightness: rises with
            # sharpness, largely independent of exposure changes.
            score = 1000.0 * float(lap.std()) / mean
            self.sharpness = 0.5 * self.sharpness + 0.5 * score if self.sharpness else score
            self.peak = max(self.peak, self.sharpness)
            self.clipped = 100.0 * float((roi >= 250).mean())
            self.exposure_us = int(md.get("ExposureTime", 0))
            self.gain = float(md.get("AnalogueGain", 0.0))

    def status(self):
        return {
            "sharpness": round(self.sharpness, 2),
            "peak": round(self.peak, 2),
            "zoom": self.zoom,
            "ev": self.ev,
            "exposure_us": self.exposure_us,
            "gain": round(self.gain, 2),
            "clipped_pct": round(self.clipped, 2),
            "busy": self.busy,
            "recording": self.recording_status(),
            "rec_note": self.rec_note,
        }


cam = None
cam_error = None


def list_captures():
    if not CAPTURE_DIR.is_dir():
        return []
    active = cam.rec["path"] if cam and cam.rec else None  # unfinished files aren't playable
    files = [p for p in CAPTURE_DIR.iterdir()
             if p.is_file() and p.suffix in MEDIA_TYPES and p != active]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size} for p in files[:40]]


class Handler(server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the journal quiet; status is polled often
        pass

    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj), "application/json")

    def _need_cam(self):
        if cam is None:
            self._json({"error": cam_error or "camera not available"}, 503)
            return False
        return True

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/status":
            self._json(cam.status() if cam else {"error": cam_error or "camera not available"})
        elif path == "/stream.mjpg":
            if self._need_cam():
                self._stream()
        elif path == "/captures":
            self._json(list_captures())
        elif path.startswith("/captures/"):
            self._capture_file(unquote(path[len("/captures/"):]))
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if not self._need_cam():
            return
        try:
            if url.path == "/view":
                zoom = int(q["zoom"]) if "zoom" in q else None
                if zoom is not None and zoom not in ZOOM_LEVELS:
                    raise ValueError("bad zoom")
                fx = min(max(float(q["fx"]), 0.0), 1.0) if "fx" in q else None
                fy = min(max(float(q["fy"]), 0.0), 1.0) if "fy" in q else None
                cam.set_view(zoom, fx, fy)
            elif url.path == "/pan":
                dx = min(max(float(q["dx"]), -4.0), 4.0)
                dy = min(max(float(q["dy"]), -4.0), 4.0)
                cam.pan(dx, dy)
            elif url.path == "/record":
                mode = q["mode"]
                if mode not in ("full", "view", "stop"):
                    raise ValueError("bad mode")
                if mode == "stop":
                    cam.stop_video_recording()
                else:
                    cam.start_video_recording(mode)
            elif url.path == "/ev":
                cam.set_ev(min(max(float(q["ev"]), EV_RANGE[0]), EV_RANGE[1]))
            elif url.path == "/reset-peak":
                cam.reset_peak()
            elif url.path == "/snapshot":
                self._json({"files": cam.snapshot()})
                return
            else:
                self._send(404, "not found", "text/plain")
                return
        except (KeyError, ValueError) as e:
            self._json({"error": f"bad request: {e}"}, 400)
            return
        except Exception as e:
            log.exception("request failed")
            self._json({"error": str(e)}, 500)
            return
        self._json(cam.status())

    def _stream(self):
        out = cam.output
        self.send_response(200)
        self.send_header("Age", "0")
        self.send_header("Cache-Control", "no-cache, private")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
        self.end_headers()
        seq = -1
        try:
            while True:
                with out.condition:
                    if not out.condition.wait_for(lambda: out.seq != seq, timeout=5):
                        continue  # stalled, e.g. during a snapshot; keep the connection open
                    frame, seq = out.frame, out.seq
                self.wfile.write(b"--FRAME\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                self.wfile.write(f"Content-Length: {len(frame)}\r\n\r\n".encode())
                self.wfile.write(frame)
                self.wfile.write(b"\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _capture_file(self, name):
        name = os.path.basename(name)
        p = CAPTURE_DIR / name
        if not name or p.suffix not in MEDIA_TYPES or not p.is_file():
            self._send(404, "not found", "text/plain")
            return
        self.send_response(200)
        self.send_header("Content-Type", MEDIA_TYPES[p.suffix])
        self.send_header("Content-Length", str(p.stat().st_size))
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        with open(p, "rb") as f:
            while chunk := f.read(1 << 16):
                self.wfile.write(chunk)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PlanktoCam focus</title>
<style>
:root{--bg:#0f1115;--panel:#181b22;--line:#2a2f3a;--fg:#e6e8ec;--mut:#8a90a0;--ok:#4cc38a;--warn:#e5a44b;--bad:#e5484d}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:10px 14px;display:flex;justify-content:space-between;align-items:baseline}
header h1{font-size:15px;margin:0;font-weight:600}
header span{color:var(--mut);font-size:12px}
main{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:12px;padding:0 12px 12px;max-width:1400px;margin:auto}
@media(max-width:860px){main{grid-template-columns:1fr}}
.view{position:relative;background:#000;border-radius:8px;overflow:hidden;cursor:crosshair;aspect-ratio:4/3}
.view{touch-action:none;user-select:none}
.view.zoomed{cursor:grab} .view.dragging{cursor:grabbing}
button.rec{background:var(--bad);color:#fff;width:100%;padding:10px;font-weight:600;margin-top:6px}
.view img{pointer-events:none;display:block;width:100%;height:100%;object-fit:contain}
.roi{position:absolute;left:25%;top:25%;width:50%;height:50%;border:1px dashed rgba(255,255,255,.4);pointer-events:none}
.hint{color:var(--mut);font-size:12px;margin-top:6px}
.panel{background:var(--panel);border-radius:8px;padding:14px;display:flex;flex-direction:column;gap:16px;align-self:start}
.label{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px}
.big{font:600 44px/1 ui-monospace,SFMono-Regular,Menlo,monospace;font-variant-numeric:tabular-nums}
.bar{height:10px;background:var(--line);border-radius:5px;overflow:hidden;margin:10px 0 6px}
.bar>div{height:100%;width:0;background:var(--warn);transition:width .15s}
.sub{color:var(--mut);font-size:12px}
.row{display:flex;gap:6px;flex-wrap:wrap}
button{background:var(--line);color:var(--fg);border:0;border-radius:6px;padding:7px 11px;font:inherit;cursor:pointer}
button:hover{filter:brightness(1.2)}
button.on{background:var(--ok);color:#06130c;font-weight:600}
button.primary{background:#3b82f6;width:100%;padding:10px;font-weight:600}
button:disabled{opacity:.5;cursor:wait}
button.link{background:none;padding:0;color:#7aa7ff;text-decoration:underline}
ul{list-style:none;margin:8px 0 0;padding:0;font-size:12px}
li{display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid var(--line)}
a{color:#7aa7ff}
.banner{display:none;background:var(--bad);color:#fff;padding:10px 14px;font-weight:600}
details{color:var(--mut);font-size:12px} summary{cursor:pointer;color:var(--fg)}
.warn{color:var(--warn)}
</style></head><body>
<div id="banner" class="banner"></div>
<header><h1>PlanktoCam · focus view</h1><span>HQ camera · Pi Zero 2 W</span></header>
<main>
  <div>
    <div class="view" id="view"><img id="img" src="stream.mjpg" alt="live camera view"><div class="roi"></div></div>
    <div class="hint">Click to zoom in on a spot. When zoomed, drag or use the arrow keys to move around. Sharpness is measured inside the dashed box.</div>
  </div>
  <div class="panel">
    <section>
      <div class="label">Sharpness</div>
      <div class="big" id="score">–</div>
      <div class="bar"><div id="fill"></div></div>
      <div class="sub">Peak <b id="peak">–</b> &nbsp;<span id="atpeak"></span> &nbsp;<button class="link" id="reset">reset peak</button></div>
    </section>
    <section>
      <div class="label">Zoom</div>
      <div class="row" id="zoom"><button data-v="1">1×</button><button data-v="2">2×</button><button data-v="4">4×</button></div>
    </section>
    <section>
      <div class="label">Brightness (EV)</div>
      <div class="row" id="ev"><button data-v="-2">−2</button><button data-v="-1">−1</button><button data-v="0">0</button><button data-v="1">+1</button><button data-v="2">+2</button></div>
      <div class="sub" id="expo" style="margin-top:6px">–</div>
    </section>
    <section>
      <button class="primary" id="snap">Save full-res image</button>
      <div class="sub" id="snapmsg" style="margin-top:6px">Saves JPEG + DNG of the whole field of view.</div>
      <ul id="caps"></ul>
    </section>
    <section>
      <div class="label">Video</div>
      <button class="primary" id="recfull">Record full frame (4056×3040)</button>
      <button class="primary" id="recview" style="margin-top:6px">Record current view (1440×1080)</button>
      <button class="rec" id="recstop" hidden>Stop recording</button>
      <div class="sub" id="recmsg" style="margin-top:6px">Full frame has a low frame rate.</div>
    </section>
    <details><summary>How to focus</summary>
      <ol style="padding-left:18px">
        <li>Put something with fine detail in the centre (stage micrometer, printed text, a sample).</li>
        <li>Rough focus at 1×, then click the detail to zoom to 2× or 4×.</li>
        <li>Press <i>reset peak</i>, sweep slowly through focus, then come back until the bar is green (≥97% of peak).</li>
        <li>Scores only compare within the same zoom, lighting and subject.</li>
      </ol>
    </details>
  </div>
</main>
<script>
const $ = id => document.getElementById(id);
let zoom = 1, recording = null, starting = false, lastNote = '';
function fmtSize(n){ return n >= 1e9 ? (n/1e9).toFixed(2)+' GB' : (n/1e6).toFixed(0)+' MB'; }
function renderRec(s){
  const r = s.recording;
  recording = r ? r.mode : null;
  $('recfull').hidden = $('recview').hidden = !!r;
  $('recstop').hidden = !r;
  $('recfull').disabled = $('recview').disabled = starting;
  $('snap').disabled = !!r || starting || snapping;
  document.querySelectorAll('#zoom button').forEach(x => x.disabled = recording === 'full');
  if(r){
    const t = Math.floor(r.seconds/60)+':'+String(r.seconds%60).padStart(2,'0');
    $('recmsg').textContent = `● ${t} · ${fmtSize(r.size)}` + (r.mode === 'full' ? ` · ${r.fps} fps` : '');
  }else if(!starting && s.rec_note !== lastNote){
    lastNote = s.rec_note;
    if(s.rec_note){ $('recmsg').textContent = s.rec_note; loadCaps(); }
  }
}
let snapping = false;
async function post(url){
  const r = await fetch(url, {method:'POST'});
  const j = await r.json().catch(() => ({}));
  if(!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function fmtExp(us){
  if(!us) return '–';
  const s = us/1e6;
  return s >= 0.1 ? s.toFixed(2)+' s' : '1/'+Math.round(1/s)+' s';
}
function render(s){
  const b = $('banner');
  if(s.error){ b.textContent = 'Camera problem: '+s.error+' — check the ribbon cable, then restart the Pi.'; b.style.display='block'; return; }
  b.style.display = 'none';
  zoom = s.zoom;
  $('view').classList.toggle('zoomed', zoom > 1);
  renderRec(s);
  $('score').textContent = s.sharpness.toFixed(1);
  $('peak').textContent = s.peak.toFixed(1);
  const f = s.peak > 0 ? Math.min(1, s.sharpness/s.peak) : 0;
  $('fill').style.width = (f*100)+'%';
  const near = f >= 0.97 && s.peak > 0;
  $('fill').style.background = near ? 'var(--ok)' : 'var(--warn)';
  $('atpeak').textContent = near ? '● at peak' : '';
  $('atpeak').style.color = 'var(--ok)';
  document.querySelectorAll('#zoom button').forEach(x => x.classList.toggle('on', +x.dataset.v === s.zoom));
  document.querySelectorAll('#ev button').forEach(x => x.classList.toggle('on', +x.dataset.v === s.ev));
  const clip = s.clipped_pct > 1 ? ` · <span class="warn">${s.clipped_pct.toFixed(1)}% overexposed</span>` : '';
  $('expo').innerHTML = `Exposure ${fmtExp(s.exposure_us)} · gain ${s.gain.toFixed(1)}×${clip}`;
}
async function poll(){
  try{ render(await (await fetch('status', {cache:'no-store'})).json()); }catch(e){}
  setTimeout(poll, 300);
}
async function loadCaps(){
  try{
    const files = await (await fetch('captures', {cache:'no-store'})).json();
    const groups = {};
    for(const f of files){ const stem = f.name.replace(/\.(jpg|dng|avi|mp4|h264)$/,''); (groups[stem] ||= []).push(f); }
    $('caps').innerHTML = Object.entries(groups).slice(0,8).map(([stem, fs]) =>
      `<li><span>${stem.replace('planktocam-','')}</span><span>${fs.map(f =>
        `<a href="captures/${encodeURIComponent(f.name)}">${f.name.split('.').pop().toUpperCase()}</a>`).join(' · ')}</span></li>`).join('');
  }catch(e){}
}
$('view').addEventListener('click', e => {
  if(recording === 'full') return;
  const r = $('img').getBoundingClientRect();
  const fx = (e.clientX - r.left)/r.width, fy = (e.clientY - r.top)/r.height;
  const z = zoom === 1 ? 2 : zoom;
  post(`view?zoom=${z}&fx=${fx.toFixed(4)}&fy=${fy.toFixed(4)}`).then(render).catch(()=>{});
});
document.querySelectorAll('#zoom button').forEach(x => x.onclick = () => post('view?zoom='+x.dataset.v).then(render));
document.querySelectorAll('#ev button').forEach(x => x.onclick = () => post('ev?ev='+x.dataset.v).then(render));
$('reset').onclick = () => post('reset-peak').then(render);
$('snap').onclick = async () => {
  const btn = $('snap'); snapping = true; btn.disabled = true; $('snapmsg').textContent = 'Capturing full resolution… (a few seconds)';
  try{ const j = await post('snapshot'); $('snapmsg').textContent = 'Saved '+j.files.join(' and '); loadCaps(); }
  catch(e){ $('snapmsg').textContent = 'Snapshot failed: '+e.message; }
  snapping = false; btn.disabled = false;
};
async function startRec(mode){
  starting = true; $('recfull').disabled = $('recview').disabled = true;
  $('recmsg').textContent = 'Starting recording…';
  try{ render(await post('record?mode='+mode)); }
  catch(e){ $('recmsg').textContent = 'Could not record: '+e.message; }
  starting = false;
}
$('recfull').onclick = () => startRec('full');
$('recview').onclick = () => startRec('view');
$('recstop').onclick = async () => {
  $('recstop').disabled = true; $('recmsg').textContent = 'Finishing file…';
  try{ render(await post('record?mode=stop')); }
  catch(e){ $('recmsg').textContent = 'Stop failed: '+e.message; }
  $('recstop').disabled = false;
};
let drag = null;
$('view').addEventListener('pointerdown', e => {
  if(zoom === 1 || e.button) return;
  drag = {x: e.clientX, y: e.clientY, moved: false};
  $('view').setPointerCapture(e.pointerId);
});
$('view').addEventListener('pointermove', e => {
  if(!drag) return;
  const r = $('img').getBoundingClientRect();
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  if(!drag.moved && Math.hypot(dx, dy) < 6) return;
  drag.moved = true; $('view').classList.add('dragging');
  drag.x = e.clientX; drag.y = e.clientY;
  post(`pan?dx=${(-dx/r.width).toFixed(4)}&dy=${(-dy/r.height).toFixed(4)}`).then(render).catch(()=>{});
});
$('view').addEventListener('pointerup', e => {
  if(!drag) return;
  const moved = drag.moved; drag = null; $('view').classList.remove('dragging');
  if(moved) e.stopPropagation();
});
document.addEventListener('keydown', e => {
  if(zoom === 1 || e.target.tagName === 'INPUT') return;
  const step = e.shiftKey ? 0.25 : 0.08;
  const dirs = {ArrowLeft:[-step,0], ArrowRight:[step,0], ArrowUp:[0,-step], ArrowDown:[0,step]};
  if(dirs[e.key]){ e.preventDefault(); const [dx,dy]=dirs[e.key]; post(`pan?dx=${dx}&dy=${dy}`).then(render).catch(()=>{}); }
});
$('img').onerror = () => setTimeout(() => { $('img').src = 'stream.mjpg?'+Date.now(); }, 1500);
poll(); loadCaps();
</script></body></html>
"""


def main():
    global cam, cam_error
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        cam = Camera()
    except Exception as e:  # e.g. no camera detected: still serve the page so the user sees why
        cam_error = "no camera detected" if isinstance(e, IndexError) else f"{type(e).__name__}: {e}"
        log.error("camera init failed: %s", cam_error)
    httpd = server.ThreadingHTTPServer(("", PORT), Handler)
    httpd.daemon_threads = True
    log.info("PlanktoCam focus viewer on port %d, captures in %s", PORT, CAPTURE_DIR)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
