# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Benchmark: can the Rock-side client + averager sustain the full S11639 line rate?

Target: 4672 frames/s x 2048 px x 2 B (~19.4 MB/s on the wire). Not a unit test::

    python -m spectrometer.bench                  # 4672 frames/s for 10 s
    python -m spectrometer.bench --rate 0         # as fast as possible (headroom)
    python -m spectrometer.bench --seconds 30 --json

1. Stage micro-benchmarks (one thread): stream decoding, frame decoding + batching, averaging.
2. End to end: a fake Red Pitaya in a **separate process** (its CPU is not counted) streams
   pre-generated frames over loopback TCP; this process runs ``RedPitayaFrameSource`` (reader
   thread) + ``FrameAverager`` and reports frames/s, gaps, queue overflows and CPU.

Run it on the Rock 5B for real numbers (TODO(spectrometer-hw)); laptop numbers are an upper bound.
"""

import argparse
import json
import os
import platform
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from planktosense_analysis.spectrum import AcquisitionSettings

from .averager import FrameAverager
from .hal import FrameBatch
from .protocol import FrameHeader, StreamDecoder, decode_frame, encode_frame
from .simulator import SimulatorConfig, SpectrumSimulator
from .sources.redpitaya import RedPitayaFrameSource

TARGET_FPS = 4672
N_PIXELS = 2048


def _frames(n: int) -> list[bytes]:
    sim = SpectrumSimulator(SimulatorConfig(seed=1))
    pixels = sim.frames(AcquisitionSettings(100, 1), 64)
    return [
        encode_frame(FrameHeader(i, i * 214_000, 100, 1, N_PIXELS, 1), pixels[i % 64])
        for i in range(n)
    ]


def micro(n: int = 20_000) -> dict[str, float]:
    frames = _frames(n)
    stream = b"".join(frames)
    chunks = [stream[i : i + 65536] for i in range(0, len(stream), 65536)]

    t = time.perf_counter()
    decoder = StreamDecoder()
    messages = []
    for c in chunks:
        messages += decoder.feed(c)
    t_decode_stream = time.perf_counter() - t
    assert len(messages) == n

    t = time.perf_counter()
    decoded = [(*decode_frame(m.payload), 0.0) for m in messages]
    t_decode_frame = time.perf_counter() - t

    t = time.perf_counter()
    batches = [FrameBatch.from_frames(decoded[i : i + 512], N_PIXELS) for i in range(0, n, 512)]
    t_batch = time.perf_counter() - t

    averager = FrameAverager(N_PIXELS, 16383)
    t = time.perf_counter()
    for b in batches:
        averager.add(b, "bench")
    t_average = time.perf_counter() - t

    per = {
        "stream_decode": t_decode_stream,
        "frame_decode": t_decode_frame,
        "batching": t_batch,
        "averaging": t_average,
    }
    out = {f"{k}_frames_per_s": n / v for k, v in per.items()}
    total = sum(per.values())
    out["all_stages_frames_per_s"] = n / total
    out["all_stages_cpu_fraction_at_target"] = TARGET_FPS * total / n
    return out


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _proc_cpu_s(pid: int) -> float | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError):
        return None


def end_to_end(seconds: float, rate: float, batch: int) -> dict[str, Any]:
    port = _free_port()
    cmd = [sys.executable, "-m", "spectrometer.fake_redpitaya", "--host", "127.0.0.1",
           "--port", str(port), "--frame-pool", "64", "--seed", "1"]  # fmt: skip
    cmd += ["--no-realtime"] if rate <= 0 else ["--max-fps", str(rate)]
    server = subprocess.Popen(cmd, cwd=Path(__file__).resolve().parents[1],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    source = RedPitayaFrameSource("127.0.0.1", port, backoff_min=0.1)
    try:
        source.open()
        if not source.wait_connected(10):
            raise RuntimeError("fake Red Pitaya did not come up")
        # 10 µs integration: readout-limited, i.e. the sensor's maximum line rate.
        source.apply_settings(AcquisitionSettings(10, 1))
        source.start_stream()
        averager = FrameAverager(N_PIXELS, 16383)
        # Warm-up, then measure.
        warm = time.monotonic() + 1.0
        while time.monotonic() < warm:
            source.read_frames(batch, 0.1)
        stats0 = source.stats()
        cpu0, wall0 = time.process_time(), time.monotonic()
        srv0 = _proc_cpu_s(server.pid)
        frames = gaps = 0
        while time.monotonic() - wall0 < seconds:
            b = source.read_frames(batch, 0.1)
            frames += len(b)
            gaps += b.gaps
            averager.add(b, "bench")
        wall = time.monotonic() - wall0
        cpu = time.process_time() - cpu0
        srv1 = _proc_cpu_s(server.pid)
        stats = source.stats()
        result: dict[str, Any] = {
            "requested_rate": rate if rate > 0 else "max",
            "seconds": round(wall, 2),
            "frames": frames,
            "frames_per_s": round(frames / wall, 1),
            "mb_per_s": round(frames * (44 + 2 * N_PIXELS + 4) / wall / 1e6, 2),
            "gaps": gaps,
            "frames_dropped": stats.frames_dropped - stats0.frames_dropped,
            "queue_overflows": stats.queue_overflows - stats0.queue_overflows,
            "crc_errors": stats.crc_errors - stats0.crc_errors,
            "client_cpu_percent": round(100 * cpu / wall, 1),
        }
        if srv0 is not None and srv1 is not None:
            result["server_cpu_percent"] = round(100 * (srv1 - srv0) / wall, 1)
        if rate > 0:
            result["sustained"] = bool(
                frames / wall >= 0.98 * rate and result["queue_overflows"] == 0 and gaps == 0
            )
        return result
    finally:
        source.close()
        server.terminate()
        server.wait(timeout=10)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--rate", type=float, default=TARGET_FPS, help="frames/s, 0 = max")
    parser.add_argument("--batch", type=int, default=512, help="frames per read_frames()")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    machine = f"{platform.machine()} {platform.processor() or ''} ({os.cpu_count()} CPUs)"
    stages = {k: round(v, 3) for k, v in micro().items()}
    e2e = end_to_end(args.seconds, args.rate, args.batch)
    if args.json:
        report = {
            "machine": machine,
            "python": platform.python_version(),
            "numpy": np.__version__,
            "micro": stages,
            "end_to_end": e2e,
        }
        print(json.dumps(report, indent=2))
        return
    print(f"machine: {machine}, Python {platform.python_version()}, numpy {np.__version__}")
    print("stage micro-benchmarks (one thread, frames/s):")
    for key, value in stages.items():
        print(f"  {key:40s} {value:>14,.3f}")
    print("end to end (client + averager; fake Red Pitaya in another process):")
    for key, item in e2e.items():
        print(f"  {key:40s} {item}")


if __name__ == "__main__":
    main()
