# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Session service: recording, snapshot, listing, zip download and delete over HTTP, against
a fake camviewer (HTTP) and a fake spectrometer; plus the MQTT request/response path."""

import asyncio
import csv
import http.server
import io
import json
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest

import session.manager as sm
from session import store
from session.main import SessionService, make_handler
from session.manager import SessionManager

JPEG = b"\xff\xd8" + b"img" * 100 + b"\xff\xd9"


class FakeCamviewer(http.server.BaseHTTPRequestHandler):
    data_root: Path = Path("/nonexistent")
    seq = 0
    online = True
    fail_snapshot = False

    def log_message(self, *args: Any) -> None:
        pass

    def send_body(self, code: int, body: bytes, ctype: str = "application/json", **hdr: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in hdr.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.startswith("/frame.jpg"):
            if not FakeCamviewer.online:
                time.sleep(0.05)
                self.send_body(504, b'{"error": "no frame from the camera"}')
                return
            time.sleep(0.02)
            FakeCamviewer.seq += 2  # every other camera frame: one skipped each time
            self.send_body(
                200,
                JPEG,
                "image/jpeg",
                **{"X-Frame-Seq": str(FakeCamviewer.seq), "X-Frame-Age-Ms": "5"},
            )
        elif self.path == "/api/cam/status":
            self.send_body(200, b'{"latency_ms": 90, "fps": 10}')
        else:
            self.send_body(404, b"{}")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/save-frame":
            if FakeCamviewer.fail_snapshot:
                self.send_body(502, b'{"ok": false, "error": "Pi unreachable"}')
                return
            folder = FakeCamviewer.data_root / body["dir"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "planktocam-1.jpg").write_bytes(JPEG)
            (folder / "planktocam-1.dng").write_bytes(b"II*\x00" + b"\x00" * 100)
            files = [str(folder / "planktocam-1.jpg"), str(folder / "planktocam-1.dng")]
            reply = {"ok": True, "file": files[0], "files": files, "width": 4056, "height": 3040}
            self.send_body(200, json.dumps(reply).encode())
        else:
            self.send_body(404, b"{}")


class FakeSpectrometer:
    """Answers record-start / record-stop like the spectrometer service, writing a CSV."""

    def __init__(self, data_root: Path) -> None:
        self.root = data_root
        self.calls: list[dict[str, Any]] = []
        self.folder: Path | None = None
        self.t0 = 0.0
        self.fail: str | None = None

    def __call__(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.calls.append(payload)
        if self.fail:
            raise RuntimeError(self.fail)
        if payload["action"] == "record-start":
            self.folder = self.root / payload["dir"]
            self.t0 = payload["t0"]
            rows = 1 if payload.get("snapshot") else 0
            self._write(rows)
            return {"recording": not payload.get("snapshot"), "rows": rows, "frames": 4 * rows}
        if payload["action"] == "record-stop":
            rows = max(1, int((time.time() - self.t0) / 0.1))
            self._write(rows)
            return {"recording": False, "rows": rows, "frames": rows * 3}
        raise AssertionError(payload)

    def _write(self, rows: int) -> None:
        assert self.folder is not None
        self.folder.mkdir(parents=True, exist_ok=True)
        lines = ["time_utc,t_unix,t_rel_s,n_frames,px0000"]
        for i in range(rows):
            t = self.t0 + 0.05 + 0.1 * i
            lines.append(f"x,{t:.3f},{t - self.t0:.3f},3,{i}.0")
        (self.folder / store.SPECTRO_CSV).write_text("\n".join(lines) + "\n")
        (self.folder / store.SPECTRO_JSON).write_text("{}")


def serve(handler: type) -> tuple[http.server.ThreadingHTTPServer, str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def call(url: str, method: str = "GET", body: Any = None) -> tuple[int, bytes, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "planktocam").mkdir(parents=True)
    FakeCamviewer.data_root = data
    FakeCamviewer.online = True
    FakeCamviewer.fail_snapshot = False
    monkeypatch.setattr(sm, "MIN_FREE_BYTES", 0)
    cam, cam_url = serve(FakeCamviewer)
    spectro = FakeSpectrometer(data)
    manager = SessionManager(
        data / "sessions", data, cam_url, spectro, {"planktocam": data / "planktocam"}
    )
    app, url = serve(make_handler(manager))
    yield url, manager, spectro, data
    if manager.active is not None:
        manager.stop()
    app.shutdown()
    cam.shutdown()


def j(body: bytes) -> Any:
    return json.loads(body)


def test_record_session_then_download_and_delete(env):
    url, manager, spectro, data = env
    code, body, _ = call(f"{url}/api/sessions/start", "POST", {"note": "tank A"})
    assert code == 200, body
    sid = j(body)["active"]["id"]
    assert sid.startswith("rec-")
    assert spectro.calls[0]["dir"] == f"sessions/{sid}" and spectro.calls[0]["interval_s"] == 0.1
    assert call(f"{url}/api/sessions/start", "POST")[0] == 409  # one at a time
    time.sleep(0.6)
    status = j(call(f"{url}/api/status")[1])
    assert status["active"]["camera"]["frames"] > 3 and status["storage"]["free_bytes"] > 0
    code, body, _ = call(f"{url}/api/sessions/stop", "POST")
    assert code == 200, body
    info = j(body)
    assert info["status"] == "done" and info["note"] == "tank A"
    assert info["groups"] == ["camera", "spectrometer"]

    folder = data / "sessions" / sid
    meta = json.loads((folder / store.SESSION_JSON).read_text())
    frames = meta["camera"]["frames"]
    assert frames > 3 and meta["camera"]["skipped"] == frames - 1  # fake skips every other
    assert meta["camera"]["status_at_start"]["latency_ms"] == 90
    assert meta["spectrometer"]["rows"] > 3 and meta["stop_reason"] == "stopped"
    assert len(list((folder / "images").glob("frame_*.jpg"))) == frames
    with open(folder / store.INDEX_CSV, newline="") as f:
        index = list(csv.DictReader(f))
    assert len(index) == frames == meta["index_rows"]
    assert all(r["spectrum_row"] and abs(float(r["dt_ms"])) <= 60 for r in index)

    listed = j(call(f"{url}/api/sessions")[1])
    entry = next(s for s in listed["sessions"] if s["id"] == sid)
    assert entry["bytes"] > 0 and listed["storage"]["sessions_bytes"] >= entry["bytes"]

    code, body, headers = call(f"{url}/api/sessions/{sid}/download")
    assert code == 200 and headers["Content-Type"] == "application/zip"
    assert f'filename="{sid}.zip"' in headers["Content-Disposition"]
    names = zipfile.ZipFile(io.BytesIO(body)).namelist()
    assert f"{sid}/session.json" in names and f"{sid}/index.csv" in names
    assert f"{sid}/spectrometer.csv" in names and f"{sid}/images/frame_000001.jpg" in names

    code, body, headers = call(f"{url}/api/sessions/{sid}/download?include=spectrometer")
    names = zipfile.ZipFile(io.BytesIO(body)).namelist()
    assert f'filename="{sid}-spectrometer.zip"' in headers["Content-Disposition"]
    assert f"{sid}/spectrometer.csv" in names and not any("/images/" in n for n in names)
    assert call(f"{url}/api/sessions/{sid}/download?include=bogus")[0] == 400

    code, body, _ = call(f"{url}/api/sessions/{sid}", "DELETE")
    assert code == 200 and j(body)["deleted_bytes"] > 0
    assert not folder.exists()
    assert call(f"{url}/api/sessions/{sid}", "DELETE")[0] == 404


def test_cannot_delete_the_running_session(env):
    url, manager, _, _ = env
    sid = j(call(f"{url}/api/sessions/start", "POST")[1])["active"]["id"]
    assert call(f"{url}/api/sessions/{sid}", "DELETE")[0] == 409
    listed = j(call(f"{url}/api/sessions")[1])["sessions"]
    assert next(s for s in listed if s["id"] == sid)["status"] == "recording"
    manager.stop()


def test_session_without_spectrometer_or_camera_still_records(env):
    url, manager, spectro, data = env
    spectro.fail = "no reply from sensor/spectrometer in 10 s"
    FakeCamviewer.online = False
    sid = j(call(f"{url}/api/sessions/start", "POST")[1])["active"]["id"]
    time.sleep(0.3)
    active = j(call(f"{url}/api/status")[1])["active"]
    assert active["spectrometer"]["error"].startswith("no reply")
    assert active["camera"]["frames"] == 0 and "504" in active["camera"]["last_error"]
    FakeCamviewer.online = True
    time.sleep(1.5)
    info = manager.stop()
    assert info["camera"]["frames"] > 0
    assert [c["action"] for c in spectro.calls] == ["record-start"]  # no stop without a start
    meta = json.loads((data / "sessions" / sid / store.SESSION_JSON).read_text())
    assert meta["spectrometer"]["recording"] is False and meta["spectrometer"]["rows"] == 0


def test_snapshot_takes_camera_and_spectrometer(env):
    url, _, spectro, data = env
    code, body, _ = call(f"{url}/api/sessions/snapshot", "POST")
    assert code == 200, body
    info = j(body)
    sid = info["id"]
    assert info["kind"] == "snapshot" and info["status"] == "done"
    assert spectro.calls[-1]["snapshot"] is True
    folder = data / "sessions" / sid
    assert sorted(p.name for p in (folder / "images").iterdir()) == [
        "planktocam-1.dng",
        "planktocam-1.jpg",
    ]
    assert store.count_rows(folder / store.SPECTRO_CSV) == 1
    meta = json.loads((folder / store.SESSION_JSON).read_text())
    assert meta["camera"]["ok"] and meta["spectrometer"]["ok"] and meta["camera"]["width"] == 4056
    names = zipfile.ZipFile(io.BytesIO(call(f"{url}/api/sessions/{sid}/download")[1])).namelist()
    assert f"{sid}/images/planktocam-1.dng" in names


def test_snapshot_fails_only_when_both_fail(env):
    url, _, spectro, data = env
    FakeCamviewer.fail_snapshot = True
    code, body, _ = call(f"{url}/api/sessions/snapshot", "POST")
    assert code == 200 and j(body)["camera"]["ok"] is False  # spectrometer row is enough
    spectro.fail = "spectrometer offline"
    code, body, _ = call(f"{url}/api/sessions/snapshot", "POST")
    assert code == 500 and "Pi unreachable" in j(body)["error"]
    assert len(list((data / "sessions").iterdir())) == 1  # the failed one was removed


def test_legacy_snapshots_are_listed_downloaded_and_deleted(env):
    url, _, _, data = env
    (data / "planktocam" / "planktocam-old.jpg").write_bytes(JPEG)
    listed = j(call(f"{url}/api/sessions")[1])["sessions"]
    legacy = next(s for s in listed if s["id"] == "planktocam")
    assert legacy["kind"] == "legacy" and legacy["files"] == 1
    names = zipfile.ZipFile(io.BytesIO(call(f"{url}/api/sessions/planktocam/download")[1]))
    assert names.namelist() == ["planktocam/planktocam-old.jpg"]
    assert call(f"{url}/api/sessions/planktocam", "DELETE")[0] == 200
    assert (data / "planktocam").is_dir() and not list((data / "planktocam").iterdir())
    assert all(s["id"] != "planktocam" for s in j(call(f"{url}/api/sessions")[1])["sessions"])


def test_bad_ids_and_paths(env):
    url, *_ = env
    assert call(f"{url}/api/sessions/..%2Fx/download")[0] in (400, 404)
    assert call(f"{url}/api/sessions/nope/download")[0] == 404
    assert call(f"{url}/api/nothing")[0] == 404
    assert call(f"{url}/api/sessions/stop", "POST")[0] == 409


def test_disk_watchdog_stops_the_recording(env, monkeypatch):
    url, manager, _, data = env
    sid = j(call(f"{url}/api/sessions/start", "POST")[1])["active"]["id"]
    monkeypatch.setattr(sm, "MIN_FREE_BYTES", 10**18)
    manager.watchdog()
    assert manager.active is None
    meta = json.loads((data / "sessions" / sid / store.SESSION_JSON).read_text())
    assert meta["stop_reason"].startswith("disk almost full")
    assert call(f"{url}/api/sessions/start", "POST")[0] == 409  # refused while the disk is full


def test_interrupted_session_is_listed_as_incomplete(tmp_path):
    root = tmp_path / "sessions"
    (root / "rec-x").mkdir(parents=True)
    store.write_json(
        root / "rec-x" / store.SESSION_JSON, {"status": "recording", "kind": "recording"}
    )
    manager = SessionManager(root, tmp_path, "http://127.0.0.1:9", lambda p, t: {})
    [entry] = manager.sessions()["sessions"]
    assert entry["status"] == "incomplete"


# --------------------------------------------------------------------------- MQTT path


class RecordingClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Any, Any]] = []

    async def publish(
        self,
        topic: str,
        payload: Any = None,
        qos: int = 0,
        retain: bool = False,
        properties: Any = None,
    ) -> None:
        self.sent.append((topic, payload, properties))


async def test_request_waits_for_the_matching_reply(tmp_path):
    service = SessionService(SessionManager(tmp_path, tmp_path, "http://x", lambda p, t: {}))
    client = RecordingClient()
    service.client = client  # type: ignore[assignment]
    task = asyncio.create_task(service.request("sensor/spectrometer", {"action": "record-stop"}, 2))
    await asyncio.sleep(0.01)
    [(topic, payload, props)] = client.sent
    assert topic == "sensor/spectrometer" and json.loads(payload) == {"action": "record-stop"}
    assert props.ResponseTopic.startswith(service.reply_prefix + "/")
    await service.handle_message("session/reply/other/zzz", {"result": {}})  # not ours
    await service.handle_message(props.ResponseTopic, {"result": {"rows": 5}})
    assert await task == {"rows": 5}

    task = asyncio.create_task(service.request("sensor/spectrometer", {"action": "x"}, 2))
    await asyncio.sleep(0.01)
    await service.handle_message(client.sent[-1][2].ResponseTopic, {"error": {"message": "nope"}})
    with pytest.raises(RuntimeError, match="nope"):
        await task
    with pytest.raises(RuntimeError, match="no reply"):
        await service.request("sensor/spectrometer", {"action": "x"}, 0.05)
    assert not service._pending


async def test_session_commands_validate_against_the_contract(tmp_path):
    service = SessionService(SessionManager(tmp_path, tmp_path, "http://x", lambda p, t: {}))
    reply = await service.dispatch("sensor/session", {"action": "status"})
    assert reply["result"]["active"] is None
    reply = await service.dispatch("sensor/session", {"action": "explode"})
    assert "error" in reply
