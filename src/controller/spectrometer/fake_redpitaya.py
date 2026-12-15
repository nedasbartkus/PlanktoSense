# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Fake Red Pitaya: a PSF0 TCP server backed by the simulator, with fault injection.

Standalone::

    python -m spectrometer.fake_redpitaya --port 5555 --scenario normal
    python -m spectrometer.fake_redpitaya --faults drop=0.01,garbage=0.001,crc=0.001,disconnect=5000

then point the service at it (``SPECTROMETER_SOURCE=redpitaya REDPITAYA_HOST=localhost``).
Tests run it in a thread on port 0.

Faults (``--faults key=value,...``):

==================  ==============================================================
``drop``            probability a frame is dropped (counter still advances, OVERRUN)
``garbage``         probability random bytes are sent before a message
``partial``         probability a truncated copy of a frame is sent before it
``crc``             probability a frame is sent with one corrupted byte
``disconnect``      close the connection after this many frames (0 = never)
``stall``           stop sending anything after this many frames (dead peer)
``slow``            max bytes per second (0 = unlimited)
``chunk``           split every write into chunks of this many bytes
``version``         envelope version byte to speak (≠ 0 = version mismatch)
``reply_delay``     seconds before each REPLY
``fail``            ``+``-separated commands that reply ok=false (e.g. ``set+start``)
``noreply``         ``+``-separated commands that never get a REPLY
==================  ==============================================================
"""

import argparse
import random
import select
import socket
import threading
import time
from dataclasses import dataclass, field, fields
from typing import Any

import numpy as np
from loguru import logger

from planktosense_analysis.spectrum import AcquisitionSettings

from .protocol import (
    DEFAULT_PORT,
    HEARTBEAT_INTERVAL_S,
    PROTOCOL_VERSION,
    FrameFlags,
    FrameHeader,
    MsgType,
    ProtocolError,
    StreamDecoder,
    decode_json,
    encode_frame,
    encode_heartbeat,
    encode_json,
)
from .simulator import SCENARIOS, SpectrumSimulator, scenario_config


@dataclass
class FaultConfig:
    drop: float = 0.0
    garbage: float = 0.0
    partial: float = 0.0
    crc: float = 0.0
    disconnect: int = 0
    stall: int = 0
    slow: float = 0.0
    chunk: int = 0
    version: int = PROTOCOL_VERSION
    reply_delay: float = 0.0
    fail: frozenset[str] = frozenset()
    noreply: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, spec: str) -> "FaultConfig":
        cfg = cls()
        types = {f.name: f.type for f in fields(cls)}
        for item in filter(None, (s.strip() for s in spec.split(","))):
            key, _, value = item.partition("=")
            if key not in types:
                raise ValueError(f"unknown fault {key!r}; known: {sorted(types)}")
            current = getattr(cfg, key)
            if isinstance(current, frozenset):
                setattr(cfg, key, frozenset(filter(None, value.split("+"))))
            elif isinstance(current, int):
                setattr(cfg, key, int(value))
            else:
                setattr(cfg, key, float(value))
        return cfg


@dataclass
class ServerStats:
    connections: int = 0
    frames_sent: int = 0
    frames_dropped: int = 0
    commands: int = 0
    faults_injected: int = 0
    last_settings_id: int = 0


@dataclass
class _Connection:
    sock: socket.socket
    decoder: StreamDecoder = field(default_factory=StreamDecoder)
    frames: int = 0
    last_tx: float = 0.0
    pending: list[tuple[float, bytes]] = field(default_factory=list)


class FakeRedPitayaServer:
    """One client at a time; a new connection replaces the old one."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        simulator: SpectrumSimulator | None = None,
        faults: FaultConfig | None = None,
        realtime: bool = True,
        frame_pool: int = 0,
        max_fps: float = 0.0,
        seed: int | None = None,
        firmware: str = "fake-redpitaya-0.1",
    ) -> None:
        self.simulator = simulator or SpectrumSimulator()
        self.faults = faults or FaultConfig()
        #: realtime: pace frames like the sensor; otherwise send as fast as the socket allows.
        self.realtime = realtime
        #: >0: cycle through this many pre-generated frames per setting (benchmarks).
        self.frame_pool = frame_pool
        self.max_fps = max_fps
        self.firmware = firmware
        self.stats = ServerStats()
        self._rand = random.Random(seed)
        self._listen = socket.create_server((host, port), reuse_port=False)
        self._listen.settimeout(0.2)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # Device state survives reconnects, like the real FPGA.
        self.settings = AcquisitionSettings(10_000, 0)
        self.settings_id = 0
        self.streaming = False
        self.counter = 0
        self.sim_time = 0.0
        self._changing = False
        self._overrun = False
        self._pool: dict[AcquisitionSettings, list[bytes]] = {}

    @property
    def port(self) -> int:
        return int(self._listen.getsockname()[1])

    def start(self) -> "FakeRedPitayaServer":
        self._thread = threading.Thread(
            target=self._accept_loop, name="fake-redpitaya", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._listen.close()

    def __enter__(self) -> "FakeRedPitayaServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ------------------------------------------------------------- serving

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sock, addr = self._listen.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.stats.connections += 1
            logger.info(f"fake-redpitaya: client {addr} connected")
            try:
                self._serve(_Connection(sock))
            except (ConnectionError, OSError) as e:
                logger.info(f"fake-redpitaya: connection ended ({e!r})")
            finally:
                # Safe state on disconnect: stop streaming, LEDs off.
                self.streaming = False
                self.settings = AcquisitionSettings(self.settings.integration_time_us, 0)
                sock.close()

    def _serve(self, conn: _Connection) -> None:
        info = {"protocol_version": self.faults.version, **self.simulator.info(self.firmware)}
        self._send(conn, encode_json(MsgType.INFO, info, self.faults.version))
        next_frame = time.monotonic()
        stalled = False
        while not self._stop.is_set():
            now = time.monotonic()
            if self.streaming and not stalled:
                timeout = max(0.0, next_frame - now) if self.realtime else 0.0
            else:
                timeout = 0.05
            readable, _, _ = select.select([conn.sock], [], [], min(timeout, 0.05))
            if readable:
                data = conn.sock.recv(65536)
                if not data:
                    return
                for msg in conn.decoder.feed(data):
                    self._handle(conn, msg.msg_type, msg.version, msg.payload)
            now = time.monotonic()
            if stalled:
                continue
            for due, payload in list(conn.pending):
                if due <= now:
                    conn.pending.remove((due, payload))
                    self._send(conn, payload)
            if self.streaming and (not self.realtime or now >= next_frame):
                n = self._frames_due(now, next_frame)
                self._send_frames(conn, n)
                period = self._period()
                next_frame = (next_frame if self.realtime else now) + n * period
                if self.realtime and next_frame < now - 1.0:
                    next_frame = now  # fell far behind (e.g. slow sender): do not burst
                if self.faults.disconnect and conn.frames >= self.faults.disconnect:
                    logger.info("fake-redpitaya: injected disconnect")
                    self.stats.faults_injected += 1
                    return
                if self.faults.stall and conn.frames >= self.faults.stall:
                    logger.info("fake-redpitaya: injected stall")
                    self.stats.faults_injected += 1
                    stalled = True
            if now - conn.last_tx >= HEARTBEAT_INTERVAL_S:
                self._send(conn, encode_heartbeat(self.faults.version))

    def _period(self) -> float:
        period = self.simulator.frame_period_s(self.settings.integration_time_us)
        if self.max_fps > 0:
            period = max(period, 1.0 / self.max_fps)
        return period

    def _frames_due(self, now: float, next_frame: float) -> int:
        if not self.realtime:
            return 16
        return max(1, min(64, int((now - next_frame) / self._period()) + 1))

    # ------------------------------------------------------------ commands

    def _handle(self, conn: _Connection, msg_type: int, version: int, payload: bytes) -> None:
        if msg_type == MsgType.HEARTBEAT:
            return
        if msg_type != MsgType.COMMAND:
            logger.debug(f"fake-redpitaya: ignoring message type {msg_type}")
            return
        self.stats.commands += 1
        try:
            cmd = decode_json(payload)
        except ProtocolError as e:
            logger.warning(f"fake-redpitaya: bad command: {e}")
            return
        cmd_id = cmd.get("id", 0)
        name = str(cmd.get("cmd", ""))
        reply: dict[str, Any] = {"id": cmd_id, "ok": True}
        if version != self.faults.version:
            reply.update(ok=False, error=f"unsupported protocol version {version}")
        elif name in self.faults.fail:
            reply.update(ok=False, error=f"injected failure for {name}")
        else:
            try:
                reply.update(self._execute(name, cmd))
            except (ValueError, TypeError, KeyError) as e:
                reply.update(ok=False, error=str(e))
        if name in self.faults.noreply:
            return
        encoded = encode_json(MsgType.REPLY, reply, self.faults.version)
        if name == "set" and reply["ok"] and self.streaming:
            # Reply once the new settings are live: after the straddling frame.
            self._send_frames(conn, 1)
        delay = self.faults.reply_delay
        if delay > 0:
            conn.pending.append((time.monotonic() + delay, encoded))
        else:
            self._send(conn, encoded)
        if name == "get_info":
            info = {"protocol_version": self.faults.version, **self.simulator.info(self.firmware)}
            self._send(conn, encode_json(MsgType.INFO, info, self.faults.version))

    def _execute(self, name: str, cmd: dict[str, Any]) -> dict[str, Any]:
        if name == "set":
            settings = AcquisitionSettings(
                int(cmd.get("integration_time_us", self.settings.integration_time_us)),
                int(cmd.get("light_channel", self.settings.light_channel)),
            )
            self.simulator.validate(settings)
            with self._lock:
                self.settings = settings
                self.settings_id = (self.settings_id + 1) & 0xFFFF
                self._changing = self.streaming
                self.stats.last_settings_id = self.settings_id
            return {"settings_id": self.settings_id}
        if name == "start":
            self.streaming = True
            return {}
        if name == "stop":
            self.streaming = False
            self.settings = AcquisitionSettings(self.settings.integration_time_us, 0)
            return {}
        if name == "get_info":
            return {"protocol_version": self.faults.version, **self.simulator.info(self.firmware)}
        if name == "ping":
            return {}
        raise ValueError(f"unknown command {name!r}")

    # -------------------------------------------------------------- frames

    def _pixels(self, n: int) -> list[bytes]:
        if self.frame_pool <= 0:
            frames = self.simulator.frames(self.settings, n, self.sim_time)
            return [f.astype("<u2").tobytes() for f in frames]
        pool = self._pool.get(self.settings)
        if pool is None:
            frames = self.simulator.frames(self.settings, self.frame_pool, self.sim_time)
            pool = [f.astype("<u2").tobytes() for f in frames]
            self._pool[self.settings] = pool
        return [pool[(self.counter + i) % len(pool)] for i in range(n)]

    def _send_frames(self, conn: _Connection, n: int) -> None:
        f = self.faults
        chunks: list[bytes] = []
        period = self._period()
        for pixels in self._pixels(n):
            counter = self.counter
            self.counter = (self.counter + 1) % (1 << 32)
            self.sim_time += period
            if f.drop and self._rand.random() < f.drop:
                self.stats.frames_dropped += 1
                self._overrun = True
                continue
            flags = 0
            if self._overrun:
                flags |= FrameFlags.OVERRUN
                self._overrun = False
            if self._changing:
                flags |= FrameFlags.SETTINGS_CHANGING
                self._changing = False
            if self._has_full_scale(pixels):
                flags |= FrameFlags.SATURATED
            header = FrameHeader(
                frame_counter=counter,
                timestamp_ns=int(self.sim_time * 1e9),
                integration_time_us=self.settings.integration_time_us,
                settings_id=self.settings_id,
                n_pixels=self.simulator.config.n_pixels,
                light_channel=self.settings.light_channel,
                flags=flags,
            )
            msg = encode_frame(header, pixels, f.version)
            if f.garbage and self._rand.random() < f.garbage:
                chunks.append(self._rand.randbytes(self._rand.randint(1, 200)))
                self.stats.faults_injected += 1
            if f.partial and self._rand.random() < f.partial:
                chunks.append(msg[: self._rand.randint(1, len(msg) - 1)])
                self.stats.faults_injected += 1
            if f.crc and self._rand.random() < f.crc:
                corrupted = bytearray(msg)
                corrupted[self._rand.randrange(12, len(msg))] ^= 0x5A
                msg = bytes(corrupted)
                self.stats.faults_injected += 1
            chunks.append(msg)
            conn.frames += 1
            self.stats.frames_sent += 1
        if chunks:
            self._send(conn, b"".join(chunks))

    def _has_full_scale(self, pixels: bytes) -> bool:
        return bool(np.frombuffer(pixels, dtype="<u2").max() >= self.simulator.config.full_scale)

    def _send(self, conn: _Connection, data: bytes) -> None:
        f = self.faults
        if f.chunk <= 0 and f.slow <= 0:
            conn.sock.sendall(data)
        else:
            step = f.chunk if f.chunk > 0 else 4096
            for i in range(0, len(data), step):
                piece = data[i : i + step]
                conn.sock.sendall(piece)
                if f.slow > 0:
                    time.sleep(len(piece) / f.slow)
        conn.last_tx = time.monotonic()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Fake Red Pitaya PSF0 server (simulator + fault injection)."
    )
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--scenario", default="normal", choices=sorted(SCENARIOS))
    parser.add_argument("--concentration", type=float, default=None, help="chlorophyll µg/L")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--faults", default="", help="e.g. drop=0.01,crc=0.001,disconnect=5000")
    parser.add_argument("--no-realtime", action="store_true", help="send as fast as possible")
    parser.add_argument("--max-fps", type=float, default=0.0, help="cap the frame rate")
    parser.add_argument(
        "--frame-pool", type=int, default=0, help="cycle N pre-generated frames (benchmarks)"
    )
    args = parser.parse_args(argv)
    overrides: dict[str, Any] = {"seed": args.seed}
    if args.concentration is not None:
        overrides["chlorophyll_ug_per_l"] = args.concentration
    simulator = SpectrumSimulator(scenario_config(args.scenario, **overrides))
    server = FakeRedPitayaServer(
        args.host,
        args.port,
        simulator,
        FaultConfig.parse(args.faults),
        realtime=not args.no_realtime,
        frame_pool=args.frame_pool,
        max_fps=args.max_fps,
        seed=args.seed,
    )
    logger.info(f"fake-redpitaya listening on {args.host}:{server.port} (scenario {args.scenario})")
    server.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


if __name__ == "__main__":
    main()
