# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
import http.server
import json
import struct
import threading
import time
import urllib.error
import urllib.request

import pytest

import camviewer.main as cv


def make_jpeg(width: int, height: int, fill: bytes = b"x", exif_bytes: int = 0) -> bytes:
    """Minimal JPEG-shaped bytes: SOI, optional APP1, SOF0 with the size, payload, EOI."""
    app1 = b""
    if exif_bytes:
        body = b"Exif\x00\x00" + b"\x00" * exif_bytes
        app1 = b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app1 + sof + fill * 40 + b"\xff\xd9"


JPEG_A = make_jpeg(1280, 960, b"A")
JPEG_B = make_jpeg(4056, 3040, b"B")


def part(jpeg: bytes, boundary: bytes = b"FRAME", length: bool = True) -> bytes:
    headers = b"Content-Type: image/jpeg\r\n"
    if length:
        headers += b"Content-Length: %d\r\n" % len(jpeg)
    return b"--" + boundary + b"\r\n" + headers + b"\r\n" + jpeg + b"\r\n"


# --------------------------------------------------------------------------- parsing


def test_multipart_boundary():
    assert cv.multipart_boundary("multipart/x-mixed-replace; boundary=FRAME") == b"FRAME"
    assert cv.multipart_boundary('multipart/x-mixed-replace;boundary="frame"') == b"frame"
    assert cv.multipart_boundary("image/jpeg") is None
    assert cv.multipart_boundary(None) is None


@pytest.mark.parametrize("length", [True, False])
def test_parser_byte_by_byte(length):
    stream = part(JPEG_A, length=length) + part(JPEG_B, length=length) + part(JPEG_A)
    parser = cv.MjpegParser(b"FRAME")
    frames = []
    for i in range(len(stream)):
        frames += parser.feed(stream[i : i + 1])
    # Without Content-Length a part ends at the next boundary, so the last one (sent with a
    # length here) is complete in both cases.
    assert frames == [JPEG_A, JPEG_B, JPEG_A]


def test_parser_body_containing_boundary_text_uses_content_length():
    tricky = make_jpeg(10, 10, b"--FRAME")
    stream = part(tricky) + part(JPEG_A)
    assert cv.MjpegParser(b"FRAME").feed(stream) == [tricky, JPEG_A]


def test_parser_skips_leading_garbage_and_non_jpeg_parts():
    stream = b"junk\r\n" + part(b"not a jpeg") + part(JPEG_B)
    assert cv.MjpegParser(b"FRAME").feed(stream) == [JPEG_B]


def test_parser_without_boundary_uses_markers():
    parser = cv.MjpegParser(None)
    stream = b"--x\r\n\r\n" + JPEG_A + b"\r\n--x\r\n\r\n" + JPEG_B
    half = len(stream) // 2
    assert parser.feed(stream[:half]) + parser.feed(stream[half:]) == [JPEG_A, JPEG_B]


def test_jpeg_size():
    assert cv.jpeg_size(JPEG_A) == (1280, 960)
    assert cv.jpeg_size(make_jpeg(4056, 3040, exif_bytes=30000)) == (4056, 3040)
    assert cv.jpeg_size(b"\xff\xd8garbage") is None


def test_extract_jpeg():
    assert cv.extract_jpeg(b"--x\r\n" + JPEG_A[:-1]) is None
    assert cv.extract_jpeg(b"--x\r\n" + JPEG_A + JPEG_B) == JPEG_A


# --------------------------------------------------------------------------- hub


def test_rate_window_slow_stream_and_stale():
    rate = cv.RateWindow()
    for i in range(10):  # 3 fps
        rate.add(100 + i / 3)
    assert rate.rate(103.1) == 3.0
    assert rate.rate(110.0) == 0.0


def test_hub_newer_than():
    hub = cv.FrameHub("http://unused")
    assert hub.newer_than(0, timeout=0.05) is None
    hub.publish(JPEG_A)
    frame = hub.newer_than(0, timeout=0.05)
    assert frame is not None
    assert frame.seq == 1 and frame.data == JPEG_A and frame.size == (1280, 960)
    assert hub.newer_than(1, timeout=0.05) is None  # nothing newer yet
    threading.Timer(0.05, hub.publish, (JPEG_B,)).start()
    frame = hub.newer_than(1, timeout=2)
    assert frame is not None and frame.data == JPEG_B
    frame = hub.newer_than(999, timeout=0.05)  # seq from before a restart of the service
    assert frame is not None and frame.seq == 2


# --------------------------------------------------------------------------- helpers


def test_view_path():
    assert cv.view_path({}) == "/view"
    assert cv.view_path({"zoom": 2, "fx": 0.25, "fy": 0.5}) == "/view?zoom=2&fx=0.25&fy=0.5"


def test_exposure_path():
    assert cv.exposure_path({}) == "/exposure?us=0&gain=0.0"
    assert cv.exposure_path({"exposure_us": 50000, "gain": 4}) == "/exposure?us=50000&gain=4.0"
    assert cv.exposure_path({"exposure_us": None, "gain": 2.5}) == "/exposure?us=0&gain=2.5"
    with pytest.raises(ValueError):
        cv.exposure_path({"exposure_us": -1})


def test_config_path():
    assert (
        cv.config_path({"sensor": [2028, 1520], "stream": "1014x760"})
        == "/config?sensor=2028x1520&stream=1014x760"
    )
    assert (
        cv.config_path({"camera_fps": 10, "stream_fps": 2.5, "sensor": None})
        == "/config?camera_fps=10.0&stream_fps=2.5"
    )
    for bad in ({}, {"camera_fps": 0}, {"stream": [100]}, {"sensor": "axb"}, {"stream": 5}):
        with pytest.raises((ValueError, TypeError)):
            cv.config_path(bad)


@pytest.mark.parametrize(
    ("status", "ev", "expected"),
    [
        ({"clipped_pct": 5.0}, 0.0, -1.0),
        ({"clipped_pct": 5.0}, -2.0, None),
        ({"clipped_pct": 0.0, "exposure_us": 5000, "gain": 1.0}, 0.0, 1.0),
        ({"clipped_pct": 0.0, "exposure_us": 33013, "gain": 8.0}, 0.0, None),
        ({"clipped_pct": 0.5}, 0.0, None),
    ],
)
def test_next_ev(status, ev, expected):
    assert cv.next_ev(status, ev) == expected


def test_snapshot_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(cv, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(cv, "SAVE_DIR", "/default")
    assert cv.snapshot_dir({}) == "/default"
    assert cv.snapshot_dir({"dir": "sessions/s1/images"}) == str(tmp_path / "sessions/s1/images")
    with pytest.raises(ValueError):
        cv.snapshot_dir({"dir": "../escape"})


# --------------------------------------------------------------------------- end to end

SNAP_JPG = make_jpeg(4056, 3040, b"S", exif_bytes=20000)
SNAP_DNG = b"II*\x00" + b"\x00" * 5000


class FakePi(http.server.BaseHTTPRequestHandler):
    status = {"sharpness": 1.0, "zoom": 1, "ev": 0.0, "clipped_pct": 0.0}
    posts: list[str] = []
    frame_interval = 0.02

    def log_message(self, *args):
        pass

    def send_body(self, code, body, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=FRAME")
            self.end_headers()
            try:
                for i in range(500):
                    self.wfile.write(part(JPEG_A if i % 2 else JPEG_B))
                    self.wfile.flush()
                    time.sleep(self.frame_interval)
            except (BrokenPipeError, ConnectionResetError):
                pass
        elif self.path == "/status":
            self.send_body(200, json.dumps(self.status).encode())
        elif self.path == "/config":
            self.send_body(200, json.dumps({"sensor": [4056, 3040], "camera_fps": 3.0}).encode())
        elif self.path == "/captures/snap.jpg":
            self.send_body(200, SNAP_JPG, "image/jpeg")
        elif self.path == "/captures/snap.dng":
            self.send_body(200, SNAP_DNG, "image/x-adobe-dng")
        else:
            self.send_body(404, b'{"error": "nope"}')

    def do_POST(self):
        FakePi.posts.append(self.path)
        if self.path == "/snapshot":
            self.send_body(200, json.dumps({"files": ["snap.jpg", "snap.dng"]}).encode())
        else:
            self.send_body(200, json.dumps({**self.status, "zoom": 2}).encode())


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def viewer(monkeypatch, tmp_path):
    pi, pi_url = serve(FakePi)
    monkeypatch.setattr(cv, "PLANKTOCAM_URL", pi_url)
    monkeypatch.setattr(cv, "PI_STREAM_URL", f"{pi_url}/stream.mjpg")
    monkeypatch.setattr(cv, "SAVE_DIR", str(tmp_path))
    monkeypatch.setattr(cv, "hub", cv.FrameHub(f"{pi_url}/stream.mjpg", idle_s=1.0))
    app, app_url = serve(cv.Handler)
    FakePi.posts.clear()
    yield app_url, tmp_path
    app.shutdown()
    pi.shutdown()


def call(url, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def test_frame_pull(viewer):
    url, _ = viewer
    code, headers, body = call(f"{url}/frame.jpg?after=0")
    assert code == 200 and headers["Content-Type"] == "image/jpeg"
    assert body in (JPEG_A, JPEG_B)
    seq = int(headers["X-Frame-Seq"])
    code, headers, _ = call(f"{url}/frame.jpg?after={seq}")
    assert code == 200 and int(headers["X-Frame-Seq"]) > seq
    assert headers["Access-Control-Allow-Origin"] == "*"

    time.sleep(0.3)
    code, _, body = call(f"{url}/api/cam/status")
    st = json.loads(body)
    assert code == 200 and st["sharpness"] == 1.0
    assert (st["width"], st["height"]) in ((1280, 960), (4056, 3040))
    assert st["fps"] > 0


def test_stream_mjpeg_sends_parseable_frames(viewer):
    url, _ = viewer
    with urllib.request.urlopen(f"{url}/stream.mjpg?fps=20", timeout=10) as resp:
        parser = cv.MjpegParser(cv.multipart_boundary(resp.headers["Content-Type"]))
        frames: list[bytes] = []
        while len(frames) < 3:
            frames += parser.feed(resp.read1(65536))
    assert all(f in (JPEG_A, JPEG_B) for f in frames)


def test_save_frame_copies_full_resolution_snapshot(viewer):
    url, save_dir = viewer
    code, _, body = call(f"{url}/save-frame", "POST")
    res = json.loads(body)
    assert code == 200, res
    assert FakePi.posts == ["/snapshot"]
    assert res["file"] == str(save_dir / "snap.jpg")
    assert (res["width"], res["height"]) == (4056, 3040)
    assert (save_dir / "snap.jpg").read_bytes() == SNAP_JPG
    assert (save_dir / "snap.dng").read_bytes() == SNAP_DNG
    assert not list(save_dir.glob("*.part"))


def test_view_and_misc(viewer):
    url, _ = viewer
    code, _, body = call(f"{url}/api/cam/view", "POST", {"zoom": 2, "fx": 0.5, "fy": 0.5})
    assert code == 200 and json.loads(body)["zoom"] == 2
    assert FakePi.posts == ["/view?zoom=2&fx=0.5&fy=0.5"]
    code, _, _ = call(f"{url}/api/cam/exposure", "POST", {"exposure_us": 20000, "gain": 2})
    assert code == 200 and FakePi.posts[-1] == "/exposure?us=20000&gain=2.0"
    assert call(f"{url}/api/cam/exposure", "POST", {"exposure_us": -5})[0] == 400
    code, _, _ = call(f"{url}/api/cam/config", "POST", {"camera_fps": 10, "stream_fps": 5})
    assert code == 200 and FakePi.posts[-1] == "/config?camera_fps=10.0&stream_fps=5.0"
    assert call(f"{url}/api/cam/config", "POST", {})[0] == 400
    code, _, body = call(f"{url}/api/cam/config")
    assert code == 200 and json.loads(body)["camera_fps"] == 3.0
    assert call(f"{url}/api/record/status")[0] == 404  # recording moved to the session service
    assert call(f"{url}/healthz")[0] == 200
    assert call(f"{url}/nope")[0] == 404
    assert call(f"{url}/frame.jpg", "OPTIONS")[0] == 204


def test_pi_unreachable(monkeypatch):
    monkeypatch.setattr(cv, "PLANKTOCAM_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(cv, "FRAME_WAIT_S", 0.5)
    monkeypatch.setattr(cv, "hub", cv.FrameHub("http://127.0.0.1:9/stream.mjpg", idle_s=0.5))
    app, url = serve(cv.Handler)
    try:
        assert call(f"{url}/api/cam/status")[0] == 502
        code, _, body = call(f"{url}/frame.jpg")
        assert code == 504 and json.loads(body)["error"]
        assert call(f"{url}/save-frame", "POST")[0] == 502
    finally:
        app.shutdown()
