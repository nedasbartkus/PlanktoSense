# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer service: Hamamatsu S11639-01 via Red Pitaya -> chlorophyll-a.

Topics (docs/services/spectrometer.md):

* in   ``sensor/spectrometer``: start, stop, status, calibrate, get-configuration,
  set-configuration, measure, capture-dark, capture-reference
* out  ``status/spectrometer`` (retained), ``health/spectrometer`` (Last Will)
* out  ``data/spectrometer/spectrum``     an averaged spectrum was stored (metadata + paths)
* out  ``data/spectrometer/chlorophyll``  result per method, with quality flags
* out  ``data/spectrometer/preview``      <= 256 points, rate-limited
* out  ``data/spectrometer/stats``        link + storage health
* out  ``data/spectrometer/chunk``        a raw chunk file was written (raw storage only)

``record-start`` / ``record-stop`` (sent by the session service) stream with the sample
settings and write averaged spectra at 10 rows/s to ``spectrometer.csv`` in a session folder
(``session_record.py``); ``record-start`` with ``snapshot`` writes one row and returns. No
measurement runs while a recording does.

Bulk data rule: frames (~19 MB/s) never go over MQTT. They are averaged in memory and stored
under ``SPECTRA_DIR``; MQTT carries metadata, results and a small preview.

``start`` runs the configured measurement sequence every ``measure_interval`` s until ``stop``.
``measure`` runs one now. Measurements run in a worker thread; one at a time.

With ``SPECTROMETER_SOURCE=gaudi`` (the Gaudi Labs USB camera kit) ``main()`` runs the
``GaudiSpectrometerService`` subclass instead (``gaudi_service.py``): live camera view,
wavelength calibration from the UI, stored settings, no chlorophyll estimate.
"""

import asyncio
import json
import math
import os
import threading
import time
import uuid
from concurrent.futures import TimeoutError as FutureTimeoutError
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import aiomqtt
from loguru import logger

from planktosense_analysis.chlorophyll import ChlorophyllCalibration, ChlorophyllResult, get_method
from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.processing import process_measurement
from planktosense_analysis.spectrum import (
    AcquisitionSettings,
    AveragedSpectrum,
    PhaseRole,
    Spectrum,
)
from planktosense_analysis.wavelength import WavelengthCalibration, default_calibration
from planktosense_common import SensorService, ServiceState

from .averager import FrameAverager, GroupKey
from .config import SpectrometerConfig, load_config
from .hal import FrameSource, SourceError, select_source
from .measurement import MeasurementCancelled, MeasurementController, MeasurementSequence, Phase
from .session_record import SpectrumCsvRecorder, iso_utc
from .simulator import SCENARIOS
from .storage import (
    MeasurementRecord,
    NpzStore,
    RetentionManager,
    RetentionReport,
    SpectrumStore,
    StoredFile,
    make_stores,
    new_measurement_id,
)
from .storage.raw import RawChunkStore

#: Maximum number of points in data/spectrometer/preview.
PREVIEW_POINTS = 256
T = TypeVar("T")

#: Light channel used while recording a session. TODO(led): the spectroscopy LED is not
#: switched for recordings yet (0 = all off); choose the channel and switch it through the
#: STEMlab like a measurement phase once the LED integration is decided.
RECORD_LIGHT_CHANNEL = 0
#: How long record-start waits for the source to run with the recording settings. A camera
#: that was idle (Gaudi) is opened first, which can take seconds on the Rock.
RECORD_APPLY_TIMEOUT_S = 15.0
#: Longest a spectrometer snapshot (``record-start`` with ``snapshot``) waits for its frames.
SNAPSHOT_TIMEOUT_S = 60.0


def downsample(values: list[float] | np.ndarray, points: int = PREVIEW_POINTS) -> list[float]:
    """Average consecutive bins down to at most ``points`` values."""
    arr = np.asarray(values, dtype=np.float64)
    if len(arr) <= points:
        return [float(v) for v in arr]
    edges = (np.arange(points + 1) * len(arr) / points).astype(int)
    return [float(arr[a:b].mean()) for a, b in zip(edges[:-1], edges[1:], strict=True)]


def _finite(value: float, digits: int = 6) -> float | None:
    return round(float(value), digits) if math.isfinite(value) else None


@dataclass
class RecordingRun:
    """One ``record-start`` .. ``record-stop`` (or one snapshot)."""

    writer: SpectrumCsvRecorder
    settings: AcquisitionSettings
    snapshot: bool
    started: float
    stop: threading.Event
    task: "asyncio.Task[None] | None" = None
    reapply: bool = False
    error: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            **self.writer.summary(),
            "snapshot": self.snapshot,
            "started_utc": iso_utc(self.started),
            "duration_s": round(time.time() - self.started, 3),
            "integration_time_us": self.settings.integration_time_us,
            "light_channel": self.settings.light_channel,
            "error": self.error or None,
        }


@dataclass
class Capture:
    """A stored reference or dark capture kept in memory."""

    measurement_id: str
    time: float
    processed: dict[str, Spectrum]
    averaged: list[AveragedSpectrum]


class SpectrometerService(SensorService):
    name = "spectrometer"
    data_subtopics = ("chunk", "preview", "spectrum", "chlorophyll", "stats")
    subscriptions = ("status/stemlab-fpga/+/light",)
    default_sample_interval = 0.5

    hal: FrameSource

    def __init__(self, source: FrameSource, config: SpectrometerConfig | None = None) -> None:
        super().__init__(source)
        self.config = config or load_config()
        self.spectra_dir = Path(self.config.storage.spectra_dir)
        self.stores: list[SpectrumStore] = make_stores(
            self.config.storage.stores,
            self.spectra_dir,
            raw_chunk_frames=self.config.storage.raw_chunk_frames,
            source=source.kind,
        )
        #: References / darks are always kept as npz too: they are needed to measure.
        self._capture_store = NpzStore(self.spectra_dir)
        self.retention = RetentionManager(self.spectra_dir, self.config.storage.retention)
        self.retention_report = RetentionReport()
        self.wavelength_cal: WavelengthCalibration | None = None
        self.chlorophyll_cals: dict[str, ChlorophyllCalibration] = {}
        self.reference: Capture | None = None
        self.dark: Capture | None = None
        self.measurements = 0
        self.last_measurement_id = ""
        self._source_lock = asyncio.Lock()
        self._cancel = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._next_measurement = 0.0
        self._last_preview = 0.0
        self._last_stats = 0.0
        self._last_retention = 0.0
        self._live_key: GroupKey | None = None
        self._live_averager: FrameAverager | None = None
        self._recording: RecordingRun | None = None
        #: Session folders must be inside this directory (the data volume).
        self.record_root = Path(os.environ.get("PLANKTOSENSE_DATA_PATH", "/data"))
        self._warning = ""
        self._light_control_enabled = os.environ.get(
            "SPECTROMETER_LIGHT_CONTROL", "0"
        ).strip().lower() in {"1", "true", "yes", "on"}
        self._stemlab_device_id = os.environ.get("STEMLAB_FPGA_DEVICE_ID", "demo").strip()
        self._light_ack_timeout_s = float(os.environ.get("STEMLAB_LED_ACK_TIMEOUT_S", "5"))
        if self._light_control_enabled:
            if not self._stemlab_device_id or any(
                char in self._stemlab_device_id for char in "/+#"
            ):
                raise ValueError("STEMLAB_FPGA_DEVICE_ID must be one topic segment")
            if not math.isfinite(self._light_ack_timeout_s) or self._light_ack_timeout_s <= 0:
                raise ValueError("STEMLAB_LED_ACK_TIMEOUT_S must be positive")
        self._pending_light_commands: dict[str, asyncio.Future[dict[str, Any]]] = {}
        scenario = getattr(source, "scenario", "")
        self._drop_roles = SCENARIOS[scenario].drop_roles if scenario in SCENARIOS else frozenset()

    # ------------------------------------------------------------ startup

    async def on_startup(self) -> None:
        self._loop = asyncio.get_running_loop()
        for path in self.config.calibration.chlorophyll:
            try:
                await self._load_calibration("chlorophyll", path)
            except (OSError, ValueError, KeyError) as e:
                logger.error(f"chlorophyll calibration {path} not loaded: {e}")
                self._warning = f"chlorophyll calibration {path} not loaded"
        await asyncio.to_thread(self._load_latest_captures)
        self.retention_report = await asyncio.to_thread(self.retention.enforce)

    def _load_latest_captures(self) -> None:
        folder = self.spectra_dir / "references"
        for kind in ("reference", "dark"):
            files = sorted(folder.glob(f"{kind}_*.npz"))
            if not files:
                continue
            try:
                loaded = self._capture_store.read_measurement(files[-1])
            except (OSError, ValueError, KeyError) as e:
                logger.warning(f"could not load {files[-1]}: {e}")
                continue
            capture = Capture(
                loaded.measurement_id, files[-1].stat().st_mtime, loaded.processed, loaded.averaged
            )
            setattr(self, kind, capture)
            logger.info(f"loaded {kind} {capture.measurement_id}")

    def get_wavelength_cal(self) -> WavelengthCalibration:
        """Calibration file > device INFO > simulator default (TODO(spectrometer-hw): calibrate)."""
        info = self.hal.info()
        if self.wavelength_cal is not None and self.wavelength_cal.n_pixels == info.n_pixels:
            return self.wavelength_cal
        if self.config.calibration.wavelength:
            cal = WavelengthCalibration.load(self.config.calibration.wavelength)
        elif info.wavelength_calibration:
            cal = WavelengthCalibration.from_dict(info.wavelength_calibration)
        else:
            cal = default_calibration(info.n_pixels)
            if self.hal.kind == "redpitaya":
                logger.warning(f"no wavelength calibration: using {cal.version}")
        self.wavelength_cal = cal
        for store in self.stores:
            if isinstance(store, RawChunkStore):
                store.wavelength_cal_version = cal.version
        return cal

    async def _load_calibration(self, kind: str, path: str) -> str:
        if kind == "wavelength":
            cal = await asyncio.to_thread(WavelengthCalibration.load, path)
            if cal.n_pixels != self.hal.info().n_pixels:
                raise ValueError(f"{path} is for {cal.n_pixels} pixels")
            self.wavelength_cal = cal
            return cal.version
        chl = await asyncio.to_thread(ChlorophyllCalibration.load, path)
        method = get_method(chl.method)
        chl.check_compatible(method.name, method.relative_unit)
        self.chlorophyll_cals[chl.method] = chl
        return chl.version

    # -------------------------------------------------------- acquisition

    async def handle_start(self, payload: dict[str, Any]) -> Any:
        self._next_measurement = 0.0  # first measurement right away
        return await super().handle_start(payload)

    async def handle_stop(self, payload: dict[str, Any]) -> Any:
        self._cancel.set()
        result = await super().handle_stop(payload)
        async with self._source_lock:
            try:
                await self._safe_state()
            except SourceError as exc:
                raise ValueError(f"spectrometer: {exc}") from None
        return result

    async def on_shutdown(self) -> None:
        if self._recording is not None:
            await self.handle_record_stop({})
        await self.handle_stop({})
        for store in self.stores:
            await asyncio.to_thread(store.close)

    async def _safe_state(self) -> None:
        """Stream off, LEDs off (the stream stays on while a session is recorded)."""
        self._live_key = None
        if self._recording is not None:
            return
        try:
            if self._light_control_enabled:
                await self._set_stemlab_light(0)
        finally:
            try:
                await asyncio.to_thread(self.hal.stop_stream, 2.0)
            except (SourceError, OSError, NotImplementedError) as e:
                logger.debug(f"stop_stream: {e}")

    @property
    def _light_command_topic(self) -> str:
        return f"actuator/stemlab-fpga/{self._stemlab_device_id}/light"

    @property
    def _light_ack_topic(self) -> str:
        return f"status/stemlab-fpga/{self._stemlab_device_id}/light"

    async def _set_stemlab_light(self, channel: int) -> None:
        if not self._light_control_enabled:
            return
        if self.client is None:
            raise SourceError("STEMlab MQTT connection is unavailable")
        request_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        reply: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_light_commands[request_id] = reply
        try:
            try:
                await self.client.publish(
                    self._light_command_topic,
                    json.dumps({"request_id": request_id, "light_channel": channel}),
                    qos=1,
                    retain=False,
                )
            except aiomqtt.MqttError as exc:
                raise SourceError(f"could not send STEMlab LED command: {exc}") from exc
            try:
                response = await asyncio.wait_for(reply, self._light_ack_timeout_s)
            except asyncio.TimeoutError:
                raise SourceError(
                    f"no STEMlab acknowledgement for light channel {channel}"
                ) from None
            if response.get("ok") is not True:
                raise SourceError(
                    f"STEMlab rejected light channel {channel}: "
                    f"{response.get('error', 'unknown error')}"
                )
            ack_channel = response.get("light_channel")
            if (
                isinstance(ack_channel, bool)
                or not isinstance(ack_channel, int)
                or ack_channel != channel
            ):
                raise SourceError("STEMlab acknowledged a different light channel")
        finally:
            self._pending_light_commands.pop(request_id, None)

    def _set_stemlab_light_from_worker(self, channel: int) -> None:
        if not self._light_control_enabled:
            return
        if self._loop is None or self._loop.is_closed():
            raise SourceError("spectrometer MQTT loop is unavailable")
        future = asyncio.run_coroutine_threadsafe(self._set_stemlab_light(channel), self._loop)
        try:
            future.result(timeout=self._light_ack_timeout_s + 2.0)
        except FutureTimeoutError:
            future.cancel()
            raise SourceError(f"timed out setting STEMlab light channel {channel}") from None

    async def handle_message(self, topic: str, payload: Any) -> None:
        if topic != self._light_ack_topic or not isinstance(payload, dict):
            return
        request_id = payload.get("request_id")
        if not isinstance(request_id, str):
            return
        reply = self._pending_light_commands.get(request_id)
        if reply is not None and not reply.done():
            reply.set_result(payload)

    async def acquire_once(self) -> None:
        """One tick of the ``start`` loop (every ``sample_interval`` s)."""
        now = time.monotonic()
        if self._recording is not None:
            pass  # a session recording owns the stream; measurements wait until it stops
        elif now >= self._next_measurement:
            self._next_measurement = now + self.config.schedule.measure_interval_s
            try:
                await self.run_measurement("measurement")
            except SourceError as e:
                # Link problems are expected (cable, Red Pitaya reboot): report and retry.
                logger.warning(f"measurement failed: {e}")
                await self.publish_status(ServiceState.ERROR, f"measurement failed: {e}")
                self._next_measurement = now + max(5.0, self.config.schedule.measure_interval_s)
        elif self.config.schedule.idle_mode == "live":
            await self._live_step()
        await self.periodic()

    async def _blocking(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn`` in a thread; on cancellation stop it and wait, so the source is free."""
        task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self._cancel.set()
            await asyncio.wait({task})
            raise

    async def run_measurement(self, kind: str, sequence: str | None = None) -> dict[str, Any]:
        """Run one sequence (``measurement``, ``reference`` or ``dark``) and publish it."""
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        if self._recording is not None:
            raise ValueError("a session is being recorded: stop it first")
        async with self._source_lock:
            self._live_key = None
            self._cancel.clear()
            state = ServiceState.RUNNING if self.running else ServiceState.IDLE
            record, files = await self._blocking(self._measure_blocking, kind, sequence, state)
        await self._publish_record(record, files)
        await self.publish_status(state, self._summary_detail(record))
        return {
            "measurement_id": record.measurement_id,
            "kind": record.kind,
            "sequence": record.sequence,
            "files": [f.path for f in files],
            "results": [
                {
                    "method": r.method,
                    "value": r.value,
                    "unit": r.unit,
                    "ok": r.ok,
                    "flags": r.sorted_flags(),
                }
                for r in record.results
            ],
        }

    def _summary_detail(self, record: MeasurementRecord) -> str:
        if not record.results:
            return f"{record.kind} {record.measurement_id} stored"
        parts = []
        for r in record.results:
            value = "n/a" if r.value is None else f"{r.value:.4g} {r.unit}"
            parts.append(f"{r.method} {value}{'' if r.ok else ' (not ok)'}")
        detail = f"last {record.measurement_id}: " + ", ".join(parts)
        return f"{detail}; {self._warning}" if self._warning else detail

    def _sequence_for(self, kind: str, name: str | None) -> MeasurementSequence:
        if kind == "measurement":
            seq = self.config.measurement_sequence(name)
            if self._drop_roles:
                seq = seq.without_roles(self._drop_roles)
            return seq
        return self.config.get_sequence(kind)

    def _measure_blocking(
        self, kind: str, sequence: str | None, state: ServiceState
    ) -> tuple[MeasurementRecord, list[StoredFile]]:
        """Worker thread: acquire, process, estimate, store."""
        seq = self._sequence_for(kind, sequence)
        mid = new_measurement_id()
        raw_stores = [s for s in self.stores if isinstance(s, RawChunkStore)]

        def on_frames(batch: Any, phase: Phase) -> None:
            for store in raw_stores:
                store.write_frames(batch, mid, phase.name)

        def on_phase(phase: Phase, index: int, total: int) -> None:
            detail = f"{kind} {mid}: {phase.name} ({index + 1}/{total})"
            if self._loop is not None:
                asyncio.run_coroutine_threadsafe(self.publish_status(state, detail), self._loop)

        controller = MeasurementController(
            self.hal,
            self.config.acquisition,
            on_frames=on_frames,
            on_phase=on_phase,
            on_light_channel=(
                self._set_stemlab_light_from_worker if self._light_control_enabled else None
            ),
        )
        averaged = controller.run(seq, self._cancel, stop_after=True)
        for store in raw_stores:
            store.flush()
        wl = self.get_wavelength_cal()
        processed = process_measurement(averaged, wl, self._fallback_darks())
        results = self._estimate(processed) if kind == "measurement" else []
        record = MeasurementRecord(
            measurement_id=mid,
            kind=kind,
            sequence=seq.name,
            t_start=averaged[0].t_start,
            t_end=averaged[-1].t_end,
            averaged=averaged,
            processed=processed,
            results=results,
            wavelength_cal=wl,
            metadata={
                "source": self.hal.get_configuration(),
                "device": self.hal.info().to_dict(),
                "reference_id": self.reference.measurement_id if self.reference else None,
                "acquisition": {
                    "n_average": self.config.acquisition.n_average,
                    "settle_frames": self.config.acquisition.settle_frames,
                    "saturation_threshold": self.config.acquisition.saturation_threshold,
                    "saturation_policy": self.config.acquisition.saturation_policy,
                },
                **self._extra_metadata(kind, averaged),
            },
        )
        files: list[StoredFile] = []
        for store in self.stores:
            files += store.write_measurement(record)
        if kind != "measurement":
            if not any(isinstance(s, NpzStore) for s in self.stores):
                files += self._capture_store.write_measurement(record)
            setattr(self, kind, Capture(mid, time.time(), processed, averaged))
        else:
            self.measurements += 1
            self.last_measurement_id = mid
        return record, files

    def _extra_metadata(self, kind: str, averaged: list[AveragedSpectrum]) -> dict[str, Any]:
        """Source-specific metadata stored with a record (hook for subclasses)."""
        return {}

    def _fallback_darks(self) -> list[AveragedSpectrum]:
        dark = self.dark
        if dark is None or time.time() - dark.time > self.config.schedule.dark_max_age_h * 3600:
            return []
        return [a for a in dark.averaged if a.role is PhaseRole.DARK]

    def _estimate(self, processed: dict[str, Spectrum]) -> list[ChlorophyllResult]:
        reference = self.reference
        spectra = dict(processed)
        stale = False
        if reference is not None:
            for name, spec in reference.processed.items():
                spectra.setdefault(name, spec)
            age_h = (time.time() - reference.time) / 3600
            stale = age_h > self.config.schedule.reference_max_age_h
        results = []
        for name in self.config.methods:
            method = get_method(name)
            cfg = self.config.fluorescence if name == "fluorescence" else self.config.absorbance
            needed = (
                {c.sample_phase for c in self.config.absorbance.channels}
                if name == "absorbance"
                else {self.config.fluorescence.sample_phase}
            )
            missing = needed - set(spectra)
            if missing:
                raise ValueError(
                    f"{name} needs phases {sorted(missing)}; check the measurement sequence"
                )
            result = method.estimate(spectra, cfg, self.chlorophyll_cals.get(name))
            uses_reference = name == "absorbance" or bool(self.config.fluorescence.blank_phase)
            if stale and uses_reference:
                result.flags.add(QualityFlag.STALE_REFERENCE)
            results.append(result)
        return results

    # ------------------------------------------------------------ publish

    async def _publish_record(self, record: MeasurementRecord, files: list[StoredFile]) -> None:
        paths = [f.path for f in files]
        for a in record.averaged:
            await self.publish_data(
                {
                    "measurement_id": record.measurement_id,
                    "kind": record.kind,
                    "phase": a.phase,
                    "role": str(a.role),
                    "n_averaged": a.n_averaged,
                    "integration_time_us": a.settings.integration_time_us,
                    "light_channel": a.settings.light_channel,
                    "settings_id": a.settings_id,
                    "t_start": a.t_start,
                    "t_end": a.t_end,
                    "saturated_frames": a.n_saturated_frames,
                    "dropped_frames": a.n_dropped_frames,
                    "paths": paths,
                    "wavelength_cal_version": record.wavelength_cal.version,
                },
                {"integration_time_us": "us"},
                subtopic="spectrum",
            )
        for r in record.results:
            values, unit = self.chlorophyll_payload(r, record.measurement_id)
            await self.publish_data(values, unit, subtopic="chlorophyll")
        samples = [s for s in record.processed.values() if s.role is PhaseRole.SAMPLE]
        if samples:
            await self._publish_preview(samples[0].wavelength_nm, samples[0].values, "counts/ms",
                                        samples[0].phase, force=True)  # fmt: skip
        await self._publish_chunks()

    @staticmethod
    def chlorophyll_payload(
        r: ChlorophyllResult, measurement_id: str
    ) -> tuple[dict[str, Any], dict[str, str]]:
        values: dict[str, Any] = {
            "ok": r.ok,
            "flags": r.sorted_flags(),
            "method": r.method,
            "measurement_id": measurement_id,
            "relative_unit": r.relative_unit,
            "calibration_version": r.calibration_version or "",
            "wavelength_cal_version": r.wavelength_cal_version,
            "placeholder_coefficients": r.placeholder_coefficients,
        }
        unit = {"chlorophyll": r.unit, "relative_value": r.relative_unit}
        if r.value is not None and (v := _finite(r.value)) is not None:
            values["chlorophyll"] = v
        if r.relative_value is not None and (v := _finite(r.relative_value)) is not None:
            values["relative_value"] = v
        for key, value in r.diagnostics.items():
            if (v := _finite(value)) is not None:
                values[key] = v
        if "peak_nm" in values:
            unit["peak_nm"] = "nm"
        return values, unit

    async def _publish_preview(
        self, wavelength: np.ndarray, values: np.ndarray, unit: str, phase: str, force: bool = False
    ) -> None:
        now = time.monotonic()
        if not force and now - self._last_preview < self.config.publish.preview_interval_s:
            return
        self._last_preview = now
        points = min(self.config.publish.preview_points, PREVIEW_POINTS)
        await self.publish_data(
            {
                "wavelength_nm": [round(w, 2) for w in downsample(wavelength, points)],
                "counts": [round(c, 2) for c in downsample(values, points)],
                "phase": phase,
            },
            {"wavelength_nm": "nm", "counts": unit},
            subtopic="preview",
        )

    async def _publish_chunks(self) -> None:
        for store in self.stores:
            for chunk in store.completed_chunks():
                await self.publish(
                    self.data_topic("chunk"),
                    {
                        "path": chunk.path,
                        "t_start": chunk.t_start,
                        "t_end": chunk.t_end,
                        "n_spectra": chunk.n_spectra,
                    },
                )

    async def periodic(self, force: bool = False) -> None:
        """Stats, retention and raw-chunk announcements (rate-limited)."""
        now = time.monotonic()
        await self._publish_chunks()
        if force or now - self._last_retention >= self.config.storage.retention_interval_s:
            self._last_retention = now
            report = await asyncio.to_thread(self.retention.enforce)
            self.retention_report = report
            for store in self.stores:
                if isinstance(store, RawChunkStore):
                    store.paused = report.raw_paused
            warning = "; ".join(report.messages)
            if warning != self._warning and (warning or self._warning):
                self._warning = warning
                state = ServiceState.RUNNING if self.running else ServiceState.IDLE
                await self.publish_status(state, warning or "storage ok")
        if force or now - self._last_stats >= self.config.publish.stats_interval_s:
            self._last_stats = now
            await self.publish_data(self.stats_values(), self.stats_units(), subtopic="stats")

    def stats_values(self) -> dict[str, Any]:
        raw_dropped = sum(s.dropped_chunks for s in self.stores if isinstance(s, RawChunkStore))
        return {
            "source": self.hal.kind,
            **self.hal.stats().to_dict(),
            "measurements": self.measurements,
            "last_measurement_id": self.last_measurement_id,
            "raw_chunks_dropped": raw_dropped,
            **self.retention_report.to_dict(),
        }

    @staticmethod
    def stats_units() -> dict[str, str]:
        return {
            "frame_rate_hz": "Hz",
            "storage_used_bytes": "B",
            "storage_free_bytes": "B",
        }

    # --------------------------------------------------------------- live

    async def _live_step(self) -> None:
        if self._source_lock.locked() or self._recording is not None:
            return
        async with self._source_lock:
            await self._blocking(self._live_blocking)
        averager, key = self._live_averager, self._live_key
        if averager is None or key is None or averager.count(key) == 0:
            return
        result = averager.result(key, PhaseRole.SAMPLE)
        wl = await asyncio.to_thread(self.get_wavelength_cal)
        values, wavelength = result.mean, wl.wavelengths()
        if not wl.ascending:
            values, wavelength = values[::-1], wavelength[::-1]
        await self._publish_preview(wavelength, values, "counts", "live")
        if averager.count(key) >= self.config.acquisition.n_average:
            self._live_averager = None  # start a fresh rolling window

    def _live_blocking(self) -> None:
        """Stream with the sample settings and average frames for the preview."""
        seq = self.config.measurement_sequence()
        phase = next((p for p in seq.phases if p.role is PhaseRole.SAMPLE), seq.phases[0])
        info = self.hal.info()
        if self._live_key is None or self._live_key.light_channel != phase.light_channel:
            if self._light_control_enabled:
                self._set_stemlab_light_from_worker(phase.light_channel)
            self.hal.start_stream()
            sid = self.hal.apply_settings(phase.settings)
            self._live_key = GroupKey("live", sid, phase.integration_time_us, phase.light_channel)
            self._live_averager = None
        if self._live_averager is None:
            self._live_averager = FrameAverager(
                info.n_pixels,
                self.config.acquisition.saturation_threshold,
                settle_frames=self.config.acquisition.settle_frames,
            )
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline and not self._cancel.is_set():
            self._live_averager.add(self.hal.read_frames(512, 0.1), "live")

    # ------------------------------------------------------------ commands

    async def handle_measure(self, payload: dict[str, Any]) -> Any:
        return await self._command_measurement("measurement", payload.get("sequence"))

    async def handle_capture_dark(self, payload: dict[str, Any]) -> Any:
        return await self._command_measurement("dark", None)

    async def handle_capture_reference(self, payload: dict[str, Any]) -> Any:
        return await self._command_measurement("reference", None)

    async def _command_measurement(self, kind: str, sequence: str | None) -> Any:
        try:
            return await self.run_measurement(kind, sequence)
        except MeasurementCancelled:
            raise ValueError("measurement cancelled") from None
        except SourceError as e:
            raise ValueError(f"spectrometer: {e}") from None

    async def handle_calibrate(self, payload: dict[str, Any]) -> Any:
        kind, path = str(payload["kind"]), str(payload["path"])
        try:
            version = await self._load_calibration(kind, path)
        except OSError as e:
            raise ValueError(f"cannot read {path}: {e}") from None
        logger.info(f"loaded {kind} calibration {version} from {path}")
        return {"kind": kind, "version": version, **self.calibration_versions()}

    def calibration_versions(self) -> dict[str, Any]:
        return {
            "wavelength_calibration": self.wavelength_cal.version if self.wavelength_cal else None,
            "chlorophyll_calibrations": {k: v.version for k, v in self.chlorophyll_cals.items()},
        }

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        info = await asyncio.to_thread(self.hal.info)
        return {
            "sample_interval": self.sample_interval,
            **self.config.to_dict(),
            "source": self.hal.get_configuration(),
            "device": info.to_dict(),
            **self.calibration_versions(),
            "reference": None
            if self.reference is None
            else {
                "measurement_id": self.reference.measurement_id,
                "age_h": round((time.time() - self.reference.time) / 3600, 3),
            },
            "stats": self.stats_values(),
            "recording": None if self._recording is None else self._recording.summary(),
        }

    async def handle_set_configuration(self, payload: dict[str, Any]) -> Any:
        updates = {k: v for k, v in payload.items() if k != "action"}
        if "sample_interval" in updates:
            interval = float(updates.pop("sample_interval"))
            if interval <= 0:
                raise ValueError("sample_interval must be > 0")
            self.sample_interval = interval
        if updates:
            self.config = self.config.with_updates(updates)
            self._live_key = None
            if self._recording is not None:
                self._recording.reapply = True
        if "measure_interval" in updates:
            self._next_measurement = min(
                self._next_measurement, time.monotonic() + self.config.schedule.measure_interval_s
            )
        return await self.handle_get_configuration({})

    # ------------------------------------------------------------ recording

    def _record_settings(self) -> AcquisitionSettings:
        """Settings of the sample phase, with the recording light channel."""
        seq = self._sequence_for("measurement", None)
        phase = next((p for p in seq.phases if p.role is PhaseRole.SAMPLE), seq.phases[-1])
        return AcquisitionSettings(phase.integration_time_us, RECORD_LIGHT_CHANNEL)

    def _record_pixels(self, n_pixels: int) -> tuple[int, int]:
        """Pixel columns written to the CSV: [first, last)."""
        return 0, n_pixels

    def _record_wavelengths(self) -> np.ndarray | None:
        return self.get_wavelength_cal().wavelengths()

    def _record_meta(self, settings: AcquisitionSettings, snapshot: bool) -> dict[str, Any]:
        cal = self.get_wavelength_cal()
        return {
            "source": self.hal.get_configuration(),
            "device": self.hal.info().to_dict(),
            "kind": "snapshot" if snapshot else "recording",
            "values": "raw mean counts per bin (not dark-subtracted, not per ms)",
            "integration_time_us": settings.integration_time_us,
            "light_channel": settings.light_channel,
            "led": "not switched during recordings yet (placeholder: channel 0)",
            "wavelength_calibration": {
                "version": cal.version,
                "coefficients": list(cal.coefficients),
            },
            "dark_id": None if self.dark is None else self.dark.measurement_id,
            "n_average": self.config.acquisition.n_average,
        }

    def _record_folder(self, value: Any) -> Path:
        root = self.record_root.resolve()
        folder = Path(str(value))
        folder = (folder if folder.is_absolute() else root / folder).resolve()
        if folder != root and root not in folder.parents:
            raise ValueError(f"dir must be inside {root}")
        return folder

    def _record_apply(self, settings: AcquisitionSettings) -> int:
        self.hal.start_stream()
        return self.hal.apply_settings(settings, RECORD_APPLY_TIMEOUT_S)

    def _record_blocking(self, run: RecordingRun) -> None:
        """Worker thread: read frames into the CSV until stopped (or the snapshot is done)."""
        last_frame = time.monotonic()
        while not run.stop.is_set() and not run.writer.done:
            try:
                if run.reapply:
                    run.reapply = False
                    run.settings = self._record_settings()
                    self.hal.apply_settings(run.settings)
                batch = self.hal.read_frames(1024, 0.1)
            except SourceError as e:
                if run.error != str(e):
                    logger.warning(f"recording: {e}")
                run.error = str(e)
                run.stop.wait(0.5)
                continue
            if len(batch):
                last_frame = time.monotonic()
                run.error = ""
            elif time.monotonic() - last_frame > 2.0:
                # Someone stopped the stream (or the source restarted): ask for it again.
                last_frame = time.monotonic()
                try:
                    self.hal.start_stream()
                except SourceError as e:
                    run.error = str(e)
            if len(batch) or batch.gaps:
                run.writer.add(batch)

    async def _record_task(self, run: RecordingRun) -> None:
        try:
            await asyncio.to_thread(self._record_blocking, run)
        finally:
            await asyncio.to_thread(run.writer.close)

    async def _record_release(self) -> None:
        """After a recording: stop the stream unless something else uses it."""
        self._live_key = None  # the live preview re-applies its own settings
        if self.running or self._source_lock.locked():
            return
        try:
            await asyncio.to_thread(self.hal.stop_stream, 2.0)
        except (SourceError, OSError, NotImplementedError) as e:
            logger.debug(f"stop_stream: {e}")

    async def handle_record_start(self, payload: dict[str, Any]) -> Any:
        """Record averaged spectra into ``<dir>/spectrometer.csv`` until ``record-stop``.

        ``snapshot``: one row of ``n_average`` frames instead; the reply comes when it is
        written. ``interval_s``: bin length (default 0.1 s). ``t0``: session start (Unix s)
        for the ``t_rel_s`` column.
        """
        if self._recording is not None:
            raise ValueError(f"already recording to {self._recording.writer.folder}")
        if self._source_lock.locked():
            raise ValueError("a measurement is running: try again when it is done")
        folder = self._record_folder(payload["dir"])
        snapshot = bool(payload.get("snapshot", False))
        interval = float(payload.get("interval_s", 0.1))
        t0 = float(payload.get("t0") or time.time())
        settings = self._record_settings()
        info = await asyncio.to_thread(self.hal.info)
        first, last = self._record_pixels(info.n_pixels)
        n_average = max(1, int(self.config.acquisition.n_average))
        writer = await asyncio.to_thread(
            lambda: SpectrumCsvRecorder(
                folder,
                t0=t0,
                pixels=(first, last),
                wavelengths=self._record_wavelengths(),
                interval_s=interval,
                frames_per_row=n_average if snapshot else None,
                max_rows=1 if snapshot else None,
                meta=self._record_meta(settings, snapshot),
            )
        )
        run = RecordingRun(writer, settings, snapshot, time.time(), threading.Event())
        self._recording = run
        try:
            async with self._source_lock:
                await asyncio.to_thread(self._record_apply, settings)
        except SourceError as e:
            self._recording = None
            await asyncio.to_thread(writer.close)
            await self._record_release()
            raise ValueError(f"spectrometer: {e}") from None
        run.task = self.spawn(self._record_task(run))
        if snapshot:
            return await self._finish_snapshot(run)
        state = ServiceState.RUNNING if self.running else ServiceState.IDLE
        await self.publish_status(state, f"recording to {folder}")
        logger.info(f"recording spectra to {writer.path}")
        return {"recording": True, **run.summary()}

    async def _finish_snapshot(self, run: RecordingRun) -> Any:
        assert run.task is not None
        try:
            await asyncio.wait_for(asyncio.shield(run.task), SNAPSHOT_TIMEOUT_S)
        except TimeoutError:
            run.stop.set()
            await run.task
        finally:
            self._recording = None
            await self._record_release()
        if run.writer.rows == 0:
            detail = run.error or f"fewer than {run.writer.frames_per_row} frames in time"
            raise ValueError(f"spectrometer snapshot failed: {detail}")
        logger.info(f"spectrometer snapshot saved to {run.writer.path}")
        return {"recording": False, **run.summary()}

    async def handle_record_stop(self, payload: dict[str, Any]) -> Any:
        run = self._recording
        if run is None:
            raise ValueError("not recording")
        run.stop.set()
        if run.task is not None:
            await asyncio.shield(run.task)
        self._recording = None
        await self._record_release()
        summary = run.summary()
        state = ServiceState.RUNNING if self.running else ServiceState.IDLE
        await self.publish_status(state, f"recording saved: {summary['rows']} rows")
        logger.info(f"recording saved: {summary}")
        return {"recording": False, **summary}


def main() -> None:
    source = select_source()
    if source.kind == "gaudi":
        from .gaudi_service import GaudiSpectrometerService

        GaudiSpectrometerService(source).run()  # type: ignore[arg-type]
    else:
        SpectrometerService(source).run()


if __name__ == "__main__":
    main()
