# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""RedPitayaFrameSource against FakeRedPitayaServer, one test per fault."""

import socket
from collections.abc import Iterator
from typing import Any
import threading
import time
from contextlib import contextmanager

import numpy as np
import pytest

from planktosense_analysis.spectrum import AcquisitionSettings
from spectrometer.fake_redpitaya import FakeRedPitayaServer, FaultConfig
from spectrometer.hal import LinkState, SourceError
from spectrometer.protocol import (
    FrameFlags,
    FrameHeader,
    MsgType,
    encode_frame,
    encode_json,
    encode_message,
)
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator
from spectrometer.sources.redpitaya import RedPitayaFrameSource

FAST = AcquisitionSettings(1000, 1)  # 1000 frames/s


@contextmanager
def rig(
    faults: str = "", queue_frames: int = 16384, connect: bool = True, **server_kw: Any
) -> Iterator[tuple[FakeRedPitayaServer, RedPitayaFrameSource]]:
    server = FakeRedPitayaServer(
        simulator=SpectrumSimulator(SimulatorConfig(seed=3)),
        faults=FaultConfig.parse(faults),
        seed=3,
        **server_kw,
    ).start()
    client = RedPitayaFrameSource(
        "127.0.0.1",
        server.port,
        queue_frames=queue_frames,
        backoff_min=0.05,
        backoff_max=0.2,
        peer_timeout_s=1.0,
        version_retry_s=0.3,
    )
    client.open()
    try:
        if connect:
            assert client.wait_connected(5), "client did not connect"
        yield server, client
    finally:
        client.close()
        server.stop()


def collect(
    client: RedPitayaFrameSource, n: int, timeout: float = 10.0
) -> tuple[np.ndarray, int, np.ndarray, np.ndarray]:
    counters: list[np.ndarray] = []
    sids: list[np.ndarray] = []
    flags: list[np.ndarray] = []
    gaps = 0
    deadline = time.monotonic() + timeout
    while sum(len(c) for c in counters) < n and time.monotonic() < deadline:
        batch = client.read_frames(512, 0.2)
        gaps += batch.gaps
        if len(batch):
            counters.append(batch.frame_counter.astype(np.int64))
            sids.append(batch.settings_id)
            flags.append(batch.flags)
    assert counters, "no frames"
    return np.concatenate(counters), gaps, np.concatenate(sids), np.concatenate(flags)


def start(client: RedPitayaFrameSource, settings: AcquisitionSettings = FAST) -> int:
    sid = client.apply_settings(settings)
    client.start_stream()
    return sid


def test_session_settings_and_stop():
    with rig() as (server, client):
        info = client.info()
        assert (
            info.connected and info.n_pixels == 2048 and info.light_channels[1].wavelength_nm == 450
        )
        sid = start(client)
        counters, gaps, sids, flags = collect(client, 300)
        assert gaps == 0
        assert np.all(np.diff(counters) == 1)
        assert set(sids.tolist()) == {sid}
        sid2 = client.apply_settings(AcquisitionSettings(1000, 2))
        assert sid2 == sid + 1
        counters, _, sids, flags = collect(client, 300)
        # Frames of the old settings may still be queued; new ones carry sid2.
        new = sids == sid2
        assert new.any()
        assert flags[new][0] & FrameFlags.SETTINGS_CHANGING
        client.stop_stream()
        time.sleep(0.2)
        client.read_frames(100000, 0.1)  # drain
        assert len(client.read_frames(10, 0.3)) == 0
        assert client.stats().link is LinkState.CONNECTED


def test_dropped_frames_are_counted_as_gaps():
    with rig("drop=0.05") as (server, client):
        start(client)
        counters, gaps, _, flags = collect(client, 1500)
        lost = int(counters[-1] - counters[0] + 1 - len(counters))
        assert lost > 20
        assert gaps == lost
        assert client.stats().frames_dropped == lost
        assert (flags & FrameFlags.OVERRUN).any()


@pytest.mark.parametrize("fault", ["garbage=0.05", "partial=0.05", "chunk=7"])
def test_garbage_partial_and_chunked_streams_lose_nothing(fault):
    with rig(fault) as (server, client):
        start(client)
        counters, gaps, _, _ = collect(client, 800)
        assert gaps == 0
        assert np.all(np.diff(counters) == 1)
        if fault != "chunk=7":
            assert client.stats().resyncs > 0


def test_crc_errors_drop_only_the_corrupted_frames():
    with rig("crc=0.05") as (server, client):
        start(client)
        counters, gaps, _, _ = collect(client, 1500)
        stats = client.stats()
        lost = int(counters[-1] - counters[0] + 1 - len(counters))
        assert stats.crc_errors >= lost > 20
        assert gaps == lost


def test_disconnect_reconnects_and_resumes_streaming():
    with rig("disconnect=300") as (server, client):
        sid = start(client)
        counters, gaps, sids, _ = collect(client, 1200)
        assert client.stats().reconnects >= 2
        assert server.stats.connections >= 3
        assert gaps >= 1  # the outage is reported
        # Settings were re-applied automatically: a newer settings_id appears.
        assert sids.max() > sid


def test_stalled_peer_is_detected():
    with rig("stall=100") as (server, client):
        start(client)
        collect(client, 100)
        deadline = time.monotonic() + 5
        while client.stats().reconnects == 0 and time.monotonic() < deadline:
            time.sleep(0.1)
        assert client.stats().reconnects >= 1


def test_slow_sender():
    with rig("slow=100000") as (server, client):  # ~24 frames/s instead of 1000
        start(client)
        t0 = time.monotonic()
        counters, gaps, _, _ = collect(client, 30)
        assert time.monotonic() - t0 > 0.5
        assert np.all(np.diff(counters) >= 1)


def test_version_mismatch():
    with rig("version=1", connect=False) as (server, client):
        deadline = time.monotonic() + 5
        while client.stats().link is not LinkState.VERSION_MISMATCH:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        with pytest.raises(SourceError, match="not connected"):
            client.apply_settings(FAST, timeout=0.2)
        assert not client.info().connected


def test_delayed_replies():
    with rig("reply_delay=0.3") as (server, client):
        t0 = time.monotonic()
        client.apply_settings(FAST, timeout=2)
        assert time.monotonic() - t0 >= 0.3
        with pytest.raises(SourceError, match="no reply"):
            client.apply_settings(FAST, timeout=0.1)


def test_failed_and_missing_replies():
    with rig("fail=set,noreply=start") as (server, client):
        with pytest.raises(SourceError, match="refused"):
            client.apply_settings(FAST)
        with pytest.raises(SourceError, match="no reply"):
            client.start_stream(timeout=0.3)


def test_queue_overflow_never_blocks_the_reader():
    with rig(queue_frames=50, realtime=False) as (server, client):
        start(client)
        time.sleep(0.5)  # do not read: the queue fills up
        stats = client.stats()
        assert stats.queue_overflows > 0
        batch = client.read_frames(1000, 0.5)
        assert len(batch) <= 50
        assert batch.gaps >= stats.queue_overflows


def test_server_down_then_up():
    probe = socket.create_server(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    client = RedPitayaFrameSource("127.0.0.1", port, backoff_min=0.05, backoff_max=0.1)
    client.open()
    try:
        time.sleep(0.2)
        assert client.stats().link in (LinkState.CONNECTING, LinkState.DISCONNECTED)
        with pytest.raises(SourceError):
            client.apply_settings(FAST, timeout=0.1)
        server = FakeRedPitayaServer(port=port).start()
        try:
            assert client.wait_connected(3)
        finally:
            server.stop()
    finally:
        client.close()


def test_unknown_message_and_malformed_frame_are_skipped():
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    def serve():
        conn, _ = listener.accept()
        conn.sendall(encode_json(MsgType.INFO, {"protocol_version": 0, "n_pixels": 4}))
        conn.sendall(encode_message(99, b"from the future"))
        bad = encode_message(MsgType.FRAME, FrameHeader(1, 0, 1000, 1, 4).pack() + b"\x00\x00")
        conn.sendall(bad)
        conn.sendall(encode_frame(FrameHeader(2, 0, 1000, 1, 4), np.arange(4, dtype=np.uint16)))
        time.sleep(1)
        conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client = RedPitayaFrameSource("127.0.0.1", port)
    client.open()
    try:
        batch = client.read_frames(10, 3)
        assert batch.frame_counter.tolist() == [2]
        stats = client.stats()
        assert stats.unknown_messages == 1 and stats.malformed == 1
    finally:
        client.close()
        listener.close()
