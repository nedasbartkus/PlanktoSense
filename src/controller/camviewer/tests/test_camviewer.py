# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
import http.server
import json
import threading
import urllib.request

import pytest

import camviewer.main as cv

JPEG_A = b"\xff\xd8" + b"A" * 50 + b"\xff\xd9"
JPEG_B = b"\xff\xd8" + b"B" * 70 + b"\xff\xd9"
BOUNDARY = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"


def test_frame_counter_counts_marker_split_across_chunks():
    stream = BOUNDARY + JPEG_A + BOUNDARY + JPEG_B
    split = stream.index(JPEG_B) + 1  # \xff ends one chunk, \xd8 starts the next
    counter = cv.FrameCounter()
    assert counter.feed(stream[:split]) + counter.feed(stream[split:]) == 2


def test_frame_counter_byte_by_byte():
    counter = cv.FrameCounter()
    stream = (BOUNDARY + JPEG_A) * 3
    assert sum(counter.feed(stream[i : i + 1]) for i in range(len(stream))) == 3


def test_extract_jpeg():
    assert cv.extract_jpeg(BOUNDARY + JPEG_A[:-1]) is None
    assert cv.extract_jpeg(BOUNDARY + JPEG_A + BOUNDARY + JPEG_B) == JPEG_A
    assert cv.extract_jpeg(b"no image here") is None


def test_fps_meter_per_stream_and_stale():
    meter = cv.FpsMeter()
    a, b = meter.open(), meter.open()
    for i in range(31):  # 30 fps for 1 s on both streams
        meter.frame(a, now=100 + i / 30)
        meter.frame(b, now=100 + i / 30)
    assert meter.fps(now=101.0) == 30.0  # two viewers do not double the reading
    meter.close(a)
    assert meter.fps(now=101.0) == 30.0
    assert meter.fps(now=104.0) == 0.0  # no frame for > 2.5 s


def test_view_path():
    assert cv.view_path({}) == "/view"
    assert cv.view_path({"zoom": 2, "fx": 0.25, "fy": 0.5}) == "/view?zoom=2&fx=0.25&fy=0.5"
    assert cv.view_path({"zoom": "4"}) == "/view?zoom=4"


@pytest.mark.parametrize(
    ("status", "ev", "expected"),
    [
        ({"clipped_pct": 5.0}, 0.0, -1.0),
        ({"clipped_pct": 5.0}, -2.0, None),  # limit reached
        ({"clipped_pct": 0.0, "exposure_us": 5000, "gain": 1.0}, 0.0, 1.0),
        ({"clipped_pct": 0.0, "exposure_us": 33013, "gain": 8.0}, 0.0, None),  # long exposure
        ({"clipped_pct": 0.5}, 0.0, None),
    ],
)
def test_next_ev(status, ev, expected):
    assert cv.next_ev(status, ev) == expected


def test_ffmpeg_cmd_reads_stream_and_writes_path():
    cmd = cv.Recorder("/tmp", "http://pi/stream.mjpg").ffmpeg_cmd("/tmp/x.mp4")
    assert cmd[0] == "ffmpeg"
    assert cmd[cmd.index("-i") + 1] == "http://pi/stream.mjpg"
    assert cmd[-1] == "/tmp/x.mp4"


def test_stop_without_recording():
    res = cv.Recorder("/tmp", "http://pi/stream.mjpg").stop()
    assert res["ok"] is False and res["recording"] is False


# --------------------------------------------------------------------------- end to end


class FakePi(http.server.BaseHTTPRequestHandler):
    status = {"sharpness": 1.0, "zoom": 1, "ev": 0.0, "clipped_pct": 0.0}
    posts: list[str] = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/stream.mjpg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            for jpeg in (JPEG_A, JPEG_B):
                self.wfile.write(BOUNDARY + jpeg + b"\r\n")
        elif self.path == "/status":
            raw = json.dumps(self.status).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        else:
            self.send_error(404)

    def do_POST(self):
        FakePi.posts.append(self.path)
        raw = json.dumps({**self.status, "zoom": 2}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def viewer(monkeypatch, tmp_path):
    pi, pi_url = serve(FakePi)
    monkeypatch.setattr(cv, "PLANKTOCAM_URL", pi_url)
    monkeypatch.setattr(cv, "PI_STREAM_URL", f"{pi_url}/stream.mjpg")
    monkeypatch.setattr(cv, "SAVE_DIR", str(tmp_path))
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
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def test_endpoints_against_fake_pi(viewer):
    url, save_dir = viewer

    code, _, body = call(f"{url}/api/cam/status")
    assert code == 200 and json.loads(body)["sharpness"] == 1.0
    assert "fps" in json.loads(body)

    code, headers, body = call(f"{url}/stream.mjpg?t=123")
    assert code == 200
    assert headers["Content-Type"].startswith("multipart/x-mixed-replace")
    assert JPEG_A in body and JPEG_B in body

    code, _, body = call(f"{url}/api/cam/view", "POST", {"zoom": 2, "fx": 0.5, "fy": 0.5})
    assert code == 200 and json.loads(body)["zoom"] == 2
    assert FakePi.posts == ["/view?zoom=2&fx=0.5&fy=0.5"]

    code, _, body = call(f"{url}/save-frame", "POST")
    saved = json.loads(body)["file"]
    assert code == 200 and saved.startswith(str(save_dir))
    assert open(saved, "rb").read() == JPEG_A

    assert call(f"{url}/api/record/status")[0] == 200
    assert call(f"{url}/healthz")[0] == 200
    assert call(f"{url}/nope")[0] == 404


def test_pi_unreachable_returns_502(monkeypatch):
    monkeypatch.setattr(cv, "PLANKTOCAM_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(cv, "PI_STREAM_URL", "http://127.0.0.1:9/stream.mjpg")
    app, url = serve(cv.Handler)
    try:
        assert call(f"{url}/api/cam/status")[0] == 502
        assert call(f"{url}/stream.mjpg")[0] == 502
    finally:
        app.shutdown()
