# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Rock-side TCP client for the Red Pitaya (protocol PSF0 v0, see ``protocol.py``).

A dedicated reader thread owns the socket: it reconnects with backoff, decodes and resyncs the
stream, validates frames, detects counter gaps, answers heartbeats and puts frames into a
bounded queue. It never waits for the consumer: when the queue is full the frame is dropped and
counted (``queue_overflows``), so a slow consumer can never stall the network.

Commands (``set`` / ``start`` / ``stop``) are sent from the caller's thread and wait for the
matching REPLY. After a reconnect the client re-applies the last settings and streaming state.
"""

import queue
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from loguru import logger
from numpy.typing import NDArray

from planktosense_analysis.spectrum import AcquisitionSettings

from ..hal import FrameBatch, FrameSource, LinkState, LinkStats, SourceError, SourceInfo
from ..protocol import (
    DEFAULT_PORT,
    HEARTBEAT_INTERVAL_S,
    PEER_TIMEOUT_S,
    PROTOCOL_VERSION,
    FrameHeader,
    Message,
    MsgType,
    ProtocolError,
    StreamDecoder,
    counter_gap,
    decode_frame,
    decode_json,
    encode_command,
    encode_heartbeat,
)

Frame = tuple[FrameHeader, NDArray[np.uint16], float]


@dataclass
class _Pending:
    event: threading.Event = field(default_factory=threading.Event)
    reply: dict[str, Any] | None = None


class _SessionEnd(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RedPitayaFrameSource(FrameSource):
    kind = "redpitaya"

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        queue_frames: int = 16384,
        connect_timeout: float = 3.0,
        backoff_min: float = 0.5,
        backoff_max: float = 10.0,
        version_retry_s: float = 60.0,
        peer_timeout_s: float = PEER_TIMEOUT_S,
        recv_buffer: int = 4 * 1024 * 1024,
    ) -> None:
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.backoff_min = backoff_min
        self.backoff_max = backoff_max
        self.version_retry_s = version_retry_s
        self.peer_timeout_s = peer_timeout_s
        self.recv_buffer = recv_buffer
        self._queue: queue.Queue[Frame] = queue.Queue(maxsize=queue_frames)
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._stats = LinkStats(link=LinkState.DISCONNECTED)
        self._gaps = 0
        self._sock: socket.socket | None = None
        self._connected = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending: dict[int, _Pending] = {}
        self._next_id = 1
        self._info: dict[str, Any] | None = None
        self._desired_settings: AcquisitionSettings | None = None
        self._desired_streaming = False
        self._last_tx = 0.0
        self._n_pixels = 2048
        # decoder counters of finished sessions (the decoder is per connection)
        self._base_crc = self._base_resyncs = 0

    # ------------------------------------------------------------ lifecycle

    def open(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="redpitaya-reader", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def wait_connected(self, timeout: float) -> bool:
        return self._connected.wait(timeout)

    # -------------------------------------------------------------- queries

    def info(self) -> SourceInfo:
        with self._lock:
            info = self._info
        if info is None:
            # Not connected yet: assume the S11639 defaults; refreshed once INFO arrives.
            return SourceInfo(kind=self.kind, device="redpitaya (not connected)", connected=False)
        return SourceInfo.from_info(self.kind, info, connected=self._connected.is_set())

    def stats(self) -> LinkStats:
        with self._lock:
            return LinkStats(**self._stats.__dict__)

    def get_configuration(self) -> dict[str, Any]:
        return {"source": self.kind, "host": self.host, "port": self.port}

    # ------------------------------------------------------------- commands

    def _command(self, cmd: str, timeout: float, **params: Any) -> dict[str, Any]:
        if not self._connected.wait(timeout):
            raise SourceError(f"Red Pitaya {self.host}:{self.port} not connected")
        with self._lock:
            cmd_id = self._next_id
            self._next_id += 1
            pending = _Pending()
            self._pending[cmd_id] = pending
        try:
            self._send(encode_command(cmd_id, cmd, **params))
            if not pending.event.wait(timeout):
                raise SourceError(f"no reply to {cmd!r} within {timeout} s")
        except OSError as e:
            raise SourceError(f"sending {cmd!r} failed: {e}") from None
        finally:
            with self._lock:
                self._pending.pop(cmd_id, None)
        reply = pending.reply or {}
        if not reply.get("ok"):
            raise SourceError(f"{cmd!r} refused: {reply.get('error', 'unknown error')}")
        return reply

    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        reply = self._command(
            "set",
            timeout,
            integration_time_us=settings.integration_time_us,
            light_channel=settings.light_channel,
        )
        self._desired_settings = settings
        try:
            return int(reply["settings_id"])
        except (KeyError, TypeError, ValueError):
            raise SourceError("set reply without a valid settings_id") from None

    def start_stream(self, timeout: float = 5.0) -> None:
        self._command("start", timeout)
        self._desired_streaming = True

    def stop_stream(self, timeout: float = 5.0) -> None:
        self._desired_streaming = False
        if self._desired_settings is not None:
            self._desired_settings = AcquisitionSettings(
                self._desired_settings.integration_time_us, 0
            )
        if self._connected.is_set():
            self._command("stop", timeout)

    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        frames: list[Frame] = []
        try:
            frames.append(self._queue.get(timeout=timeout))
            while len(frames) < max_frames:
                frames.append(self._queue.get_nowait())
        except queue.Empty:
            pass
        with self._lock:
            gaps, self._gaps = self._gaps, 0
        n_pixels = frames[0][0].n_pixels if frames else self._n_pixels
        return FrameBatch.from_frames(frames, n_pixels, gaps)

    # --------------------------------------------------------- reader thread

    def _send(self, data: bytes) -> None:
        with self._lock:
            sock = self._sock
        if sock is None:
            raise OSError("not connected")
        with self._send_lock:
            sock.sendall(data)
            self._last_tx = time.monotonic()

    def _set_link(self, state: LinkState) -> None:
        with self._lock:
            self._stats.link = state

    def _run(self) -> None:
        backoff = self.backoff_min
        while not self._stop.is_set():
            self._set_link(LinkState.CONNECTING)
            try:
                sock = socket.create_connection((self.host, self.port), self.connect_timeout)
            except OSError as e:
                logger.debug(f"redpitaya: connect to {self.host}:{self.port} failed: {e}")
                self._set_link(LinkState.DISCONNECTED)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, self.backoff_max)
                continue
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.recv_buffer)
            sock.settimeout(0.2)
            with self._lock:
                self._sock = sock
            reason = "stopped"
            started = time.monotonic()
            try:
                self._session(sock)
            except _SessionEnd as e:
                reason = e.reason
            finally:
                self._end_session(sock)
            if self._stop.is_set():
                break
            logger.warning(f"redpitaya: connection ended ({reason})")
            if reason == "version_mismatch":
                self._set_link(LinkState.VERSION_MISMATCH)
                self._stop.wait(self.version_retry_s)
                continue
            self._set_link(LinkState.DISCONNECTED)
            if time.monotonic() - started > 10.0:
                backoff = self.backoff_min  # it was a healthy session
            self._stop.wait(backoff)
            backoff = min(backoff * 2, self.backoff_max)

    def _end_session(self, sock: socket.socket) -> None:
        was_connected = self._connected.is_set()
        self._connected.clear()
        with self._lock:
            self._sock = None
            pending = list(self._pending.values())
            if was_connected:
                self._stats.reconnects += 1
                if self._desired_streaming:
                    self._gaps += 1  # frames were certainly lost while disconnected
        for p in pending:
            p.reply = {"ok": False, "error": "connection lost"}
            p.event.set()
        try:
            sock.close()
        except OSError:
            pass

    def _session(self, sock: socket.socket) -> None:
        decoder = StreamDecoder()
        last_rx = time.monotonic()
        self._last_tx = last_rx
        last_counter: int | None = None
        rate_start, rate_count = last_rx, 0
        try:
            while not self._stop.is_set():
                try:
                    data = sock.recv(262144)
                except TimeoutError:
                    data = None
                except OSError as e:
                    raise _SessionEnd(f"socket error: {e}") from None
                if data == b"":
                    raise _SessionEnd("closed by peer")
                now = time.monotonic()
                if data:
                    last_rx = now
                    received = time.time()
                    for msg in decoder.feed(data):
                        last_counter, n = self._handle(msg, last_counter, received)
                        rate_count += n
                    with self._lock:
                        self._stats.crc_errors = self._base_crc + decoder.crc_errors
                        self._stats.resyncs = self._base_resyncs + decoder.resyncs
                elif now - last_rx > self.peer_timeout_s:
                    raise _SessionEnd(f"no data for {self.peer_timeout_s:.0f} s")
                if now - rate_start >= 1.0:
                    with self._lock:
                        self._stats.frame_rate_hz = rate_count / (now - rate_start)
                    rate_start, rate_count = now, 0
                if now - self._last_tx >= HEARTBEAT_INTERVAL_S:
                    try:
                        self._send(encode_heartbeat())
                    except OSError as e:
                        raise _SessionEnd(f"heartbeat failed: {e}") from None
        finally:
            self._base_crc += decoder.crc_errors
            self._base_resyncs += decoder.resyncs
            with self._lock:
                self._stats.frame_rate_hz = 0.0

    def _handle(
        self, msg: Message, last_counter: int | None, received: float
    ) -> tuple[int | None, int]:
        """Handle one message; returns (last frame counter, frames queued)."""
        if msg.version != PROTOCOL_VERSION:
            logger.error(f"redpitaya: protocol version {msg.version}, expected {PROTOCOL_VERSION}")
            raise _SessionEnd("version_mismatch")
        if msg.msg_type == MsgType.FRAME:
            try:
                header, pixels = decode_frame(msg.payload)
            except ProtocolError as e:
                logger.debug(f"redpitaya: malformed frame: {e}")
                with self._lock:
                    self._stats.malformed += 1
                return last_counter, 0
            gap = 0 if last_counter is None else counter_gap(last_counter, header.frame_counter)
            self._n_pixels = header.n_pixels
            queued = 1
            try:
                self._queue.put_nowait((header, pixels, received))
            except queue.Full:
                queued = 0
            with self._lock:
                self._stats.frames_received += 1
                self._stats.frames_dropped += gap
                self._gaps += gap
                if not queued:
                    self._stats.queue_overflows += 1
                    self._gaps += 1
            return header.frame_counter, queued
        if msg.msg_type == MsgType.REPLY:
            try:
                reply = decode_json(msg.payload)
            except ProtocolError as e:
                logger.warning(f"redpitaya: bad reply: {e}")
                return last_counter, 0
            with self._lock:
                pending = self._pending.get(int(reply.get("id", -1)))
            if pending is not None:
                pending.reply = reply
                pending.event.set()
            elif not reply.get("ok", True):
                logger.warning(f"redpitaya: unsolicited error reply {reply}")
            return last_counter, 0
        if msg.msg_type == MsgType.INFO:
            self._on_info(msg.payload)
            return last_counter, 0
        if msg.msg_type == MsgType.HEARTBEAT:
            return last_counter, 0
        with self._lock:
            self._stats.unknown_messages += 1
        logger.debug(f"redpitaya: skipping unknown message type {msg.msg_type}")
        return last_counter, 0

    def _on_info(self, payload: bytes) -> None:
        try:
            info = decode_json(payload)
        except ProtocolError as e:
            logger.warning(f"redpitaya: bad INFO: {e}")
            return
        if info.get("protocol_version", PROTOCOL_VERSION) != PROTOCOL_VERSION:
            logger.error(f"redpitaya: INFO protocol_version {info.get('protocol_version')}")
            raise _SessionEnd("version_mismatch")
        with self._lock:
            self._info = info
            self._n_pixels = int(info.get("n_pixels", self._n_pixels))
        if self._connected.is_set():
            return
        self._connected.set()
        self._set_link(LinkState.CONNECTED)
        logger.success(f"redpitaya: connected to {self.host}:{self.port} ({info.get('firmware')})")
        # Re-apply what the service asked for before the connection dropped. Fire and forget:
        # the replies are matched (and ignored) by id in the reader thread.
        commands: list[tuple[str, dict[str, Any]]] = []
        if self._desired_settings is not None:
            commands.append(("set", self._desired_settings.to_dict()))
        if self._desired_streaming:
            commands.append(("start", {}))
        for cmd, params in commands:
            with self._lock:
                cmd_id = self._next_id
                self._next_id += 1
            self._send(encode_command(cmd_id, cmd, **params))
