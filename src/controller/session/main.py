# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Session service: one Record button for the camera and the spectrometer, plus downloads.

Records camera frames (from the camviewer) and spectrometer spectra (the spectrometer writes
them on ``record-start``) side by side into ``/data/sessions/<id>``, or takes one snapshot of
both. See ``manager.py`` for the recording and ``store.py`` for the folder layout.

HTTP (port ``SESSION_PORT``, behind the proxy at ``/sessions/``; docs/services/session.md):

  GET    /api/status                      the running session (counters) + disk space
  GET    /api/sessions                    every session, newest first, + disk space
  POST   /api/sessions/start              {"note"?} start recording
  POST   /api/sessions/stop
  POST   /api/sessions/snapshot           {"note"?} camera full-resolution + spectrometer row
  GET    /api/sessions/<id>/download[?include=camera,spectrometer]   one zip
  DELETE /api/sessions/<id>               remove it from the Rock
  GET    /healthz

MQTT: ``sensor/session`` (start, stop, snapshot, status) for Node-RED and scripts,
``status/session``, ``health/session``. The spectrometer is asked over MQTT v5
request/response (``sensor/spectrometer``, replies on ``session/reply/<instance>/<id>``).
"""

import asyncio
import http.server
import json
import os
import threading
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

from loguru import logger
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from planktosense_common import Service, ServiceState

from . import store
from .manager import SessionManager

Json = dict[str, Any]

DATA_ROOT = Path(os.environ.get("PLANKTOSENSE_DATA_PATH", "/data"))
SESSIONS_DIR = Path(os.environ.get("SESSIONS_DIR", str(DATA_ROOT / "sessions")))
CAMVIEWER_URL = os.environ.get("CAMVIEWER_URL", "http://camviewer:8080")
PORT = int(os.environ.get("SESSION_PORT", "8090"))
#: Snapshots saved before sessions existed (camviewer /save-frame default folder): listed as
#: one entry so they can be downloaded and deleted too.
LEGACY = {"planktocam": Path(os.environ.get("CAMVIEWER_SAVE_DIR", str(DATA_ROOT / "planktocam")))}
WATCHDOG_S = 5.0


class SessionService(Service):
    name = "session"
    command_family = "sensor"

    def __init__(self, manager: SessionManager | None = None) -> None:
        super().__init__()
        self.instance = uuid.uuid4().hex[:8]
        self.reply_prefix = f"session/reply/{self.instance}"
        self.subscriptions = (f"{self.reply_prefix}/+",)  # type: ignore[misc]
        self._pending: dict[str, asyncio.Future[Json]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.manager = manager or SessionManager(
            SESSIONS_DIR, DATA_ROOT, CAMVIEWER_URL, self.spectro_blocking, LEGACY
        )
        self.manager.on_change = self._on_change
        self.http: http.server.ThreadingHTTPServer | None = None

    # ------------------------------------------------------------- spectrometer

    async def request(self, topic: str, payload: Json, timeout: float) -> Json:
        """MQTT v5 request/response; the result, or RuntimeError with the service's error."""
        if self.client is None:
            raise RuntimeError("MQTT broker not connected")
        rid = uuid.uuid4().hex
        future: asyncio.Future[Json] = asyncio.get_running_loop().create_future()
        self._pending[rid] = future
        props = Properties(PacketTypes.PUBLISH)
        props.ResponseTopic = f"{self.reply_prefix}/{rid}"
        props.CorrelationData = rid.encode()
        try:
            await self.client.publish(topic, json.dumps(payload), qos=1, properties=props)
            reply = await asyncio.wait_for(future, timeout)
        except TimeoutError:
            raise RuntimeError(f"no reply from {topic} in {timeout:.0f} s") from None
        finally:
            self._pending.pop(rid, None)
        if "error" in reply:
            raise RuntimeError(str((reply["error"] or {}).get("message", reply["error"])))
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    def spectro_blocking(self, payload: Json, timeout: float) -> Json:
        """For the manager (HTTP threads): ask the spectrometer and wait."""
        if self._loop is None:
            raise RuntimeError("session service not started")
        future = asyncio.run_coroutine_threadsafe(
            self.request("sensor/spectrometer", payload, timeout), self._loop
        )
        return future.result(timeout + 2.0)

    async def handle_message(self, topic: str, payload: Any) -> None:
        if not topic.startswith(self.reply_prefix + "/"):
            return
        future = self._pending.get(topic.rsplit("/", 1)[1])
        if future is not None and not future.done() and isinstance(payload, dict):
            future.set_result(payload)

    # --------------------------------------------------------------- lifecycle

    def _on_change(self, state: str, detail: str) -> None:
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self.publish_status(state, detail), self._loop)

    async def on_startup(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.http = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(self.manager))
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, name="http", daemon=True).start()
        self.spawn(self._watchdog())
        logger.info(
            f"session service on :{PORT}, sessions in {SESSIONS_DIR}, camera via {CAMVIEWER_URL}"
        )

    async def on_connected(self) -> None:
        state = ServiceState.RUNNING if self.manager.active else ServiceState.IDLE
        await self.publish_status(state)

    async def on_shutdown(self) -> None:
        if self.manager.active is not None:
            await asyncio.to_thread(self.manager.stop, "service stopped")
        if self.http is not None:
            self.http.shutdown()

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(WATCHDOG_S)
            await asyncio.to_thread(self.manager.watchdog)

    # ----------------------------------------------------------------- commands

    async def handle_start(self, payload: Json) -> Any:
        return await asyncio.to_thread(self.manager.start, str(payload.get("note") or ""))

    async def handle_stop(self, payload: Json) -> Any:
        return await asyncio.to_thread(self.manager.stop)

    async def handle_snapshot(self, payload: Json) -> Any:
        try:
            return await asyncio.to_thread(self.manager.snapshot, str(payload.get("note") or ""))
        except RuntimeError as e:
            raise ValueError(str(e)) from None

    async def handle_status(self, payload: Json) -> Any:
        return await asyncio.to_thread(self.manager.status)


# --------------------------------------------------------------------------- HTTP


def make_handler(manager: SessionManager) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # the pages poll; keep the log readable

        def end_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            super().end_headers()

        def send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def body(self) -> Json:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def route(self) -> tuple[list[str], dict[str, str]]:
            url = urllib.parse.urlsplit(self.path)
            parts = [urllib.parse.unquote(p) for p in url.path.split("/") if p]
            return parts, dict(urllib.parse.parse_qsl(url.query))

        def run(self, fn: Any, *args: Any) -> None:
            try:
                self.send_json(200, fn(*args))
            except FileNotFoundError as e:
                self.send_json(404, {"error": str(e)})
            except ValueError as e:
                self.send_json(409, {"error": str(e)})
            except Exception as e:
                logger.exception("request failed")
                self.send_json(500, {"error": str(e)})

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parts, query = self.route()
            if parts == ["healthz"]:
                self.send_json(200, {"ok": True})
            elif parts == ["api", "status"]:
                self.run(manager.status)
            elif parts == ["api", "sessions"]:
                self.run(manager.sessions)
            elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "download":
                self.download(parts[2], query.get("include"))
            else:
                self.send_json(404, {"error": f"not found: {self.path}"})

        def do_POST(self) -> None:
            parts, _ = self.route()
            try:
                note = str(self.body().get("note") or "")[:500]
            except (ValueError, TypeError) as e:
                self.send_json(400, {"error": str(e)})
                return
            if parts == ["api", "sessions", "start"]:
                self.run(manager.start, note)
            elif parts == ["api", "sessions", "stop"]:
                self.run(manager.stop)
            elif parts == ["api", "sessions", "snapshot"]:
                self.run(manager.snapshot, note)
            elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "delete":
                self.run(manager.delete, parts[2])
            else:
                self.send_json(404, {"error": f"not found: {self.path}"})

        def do_DELETE(self) -> None:
            parts, _ = self.route()
            if len(parts) == 3 and parts[:2] == ["api", "sessions"]:
                self.run(manager.delete, parts[2])
            else:
                self.send_json(404, {"error": f"not found: {self.path}"})

        def download(self, session_id: str, include: str | None) -> None:
            try:
                folder, legacy = manager.folder(session_id)
                groups = [g for g in (include or ",".join(store.GROUPS)).split(",") if g]
                members = store.zip_members(folder, groups, legacy=legacy)
            except FileNotFoundError as e:
                self.send_json(404, {"error": str(e)})
                return
            except ValueError as e:
                self.send_json(400, {"error": str(e)})
                return
            suffix = "" if legacy or set(groups) == set(store.GROUPS) else "-" + "-".join(groups)
            name = f"{session_id}{suffix}.zip"
            # Size unknown up front (streamed): HTTP/1.0 style, the end of the body is the close.
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                store.write_zip(self.wfile, folder, members, session_id)
            except (BrokenPipeError, ConnectionResetError):
                logger.info(f"download of {session_id} cancelled by the browser")

    return Handler


def main() -> None:
    SessionService().run()


if __name__ == "__main__":
    main()
