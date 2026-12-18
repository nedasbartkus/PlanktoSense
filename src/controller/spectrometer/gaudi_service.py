# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer service for the Gaudi Labs fiber kit (``SPECTROMETER_SOURCE=gaudi``).

Everything the Red Pitaya path does not need lives here, so ``main.py`` stays as it is:

* **Live preview** (never stored): ``start-live`` starts the camera stream and publishes
  ``data/spectrometer/live`` (the full-resolution line, EMA-filtered) and, on request,
  ``data/spectrometer/frame`` (a JPEG crop around the band). The stream stops
  ``live_timeout_s`` after the last ``start-live``, so an abandoned browser tab does not keep
  the camera busy. The preview reads the newest frame of the one camera stream; a running
  capture is not disturbed and the camera is never opened twice.
* **Stored captures**: only ``capture-dark`` and ``measure``. A capture is one phase with
  ``light_channel`` 0 (the kit has no LED control), averaged like every other measurement and
  written by the ordinary stores, with the camera settings, the dark used, the calibration
  version and an optional label in the metadata. No chlorophyll estimate is computed.
* **Settings**: ``set-configuration`` takes the band rows, extent, channel, orientation,
  exposure, frames averaged and the live filter; ``store-settings`` / ``reset-settings``
  persist them or go back to the defaults; ``auto-band`` finds the brightest band.
* **Wavelength calibration** from (pixel, nm) pairs (``calibrate`` with ``points``), saved as a
  versioned JSON and loaded again at startup.
* ``list-measurements`` and ``export-csv`` (CSV in the reply; the browser downloads it).
* **Session recording** (``record-start`` / ``record-stop``, from ``main.py``): only the band
  extent goes into the CSV, with wavelengths in the column names once calibrated. The live
  preview keeps running next to it; neither stops the camera while the other needs it.
"""

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger

from planktosense_analysis.chlorophyll import ChlorophyllResult
from planktosense_analysis.spectrum import (
    AcquisitionSettings,
    AveragedSpectrum,
    PhaseRole,
    Spectrum,
)
from planktosense_analysis.wavelength import WavelengthCalibration
from planktosense_common import ServiceState

from . import gaudi_settings as gs
from .averager import GroupKey
from .config import GaudiConfig, SpectrometerConfig, load_config
from .hal import LinkState, SourceError
from .main import SpectrometerService
from .measurement import MeasurementSequence, Phase
from .sources.gaudi import GaudiLabsFrameSource, Latest, band_of
from .sources.gaudi_band import auto_band, encode_jpeg, saturation_level, view_crop

LED_STATUS = "manual / embedded control not connected"
#: set-configuration keys handled here -> ``[gaudi]`` keys.
GAUDI_KEYS = {
    "gaudi_rows": "rows",
    "gaudi_extent": "extent",
    "gaudi_channel": "channel",
    "gaudi_orientation": "orientation",
    "live_filter": "live_filter",
    "integration_time_us": "integration_time_us",
    "n_average": "n_average",
    "settle_frames": "settle_frames",
}
MAX_LIVE_TIMEOUT_S = 120.0
MAX_LIST = 100


def with_gaudi(config: SpectrometerConfig, gaudi: GaudiConfig) -> SpectrometerConfig:
    """The config with ``gaudi`` and the generic acquisition values that follow from it.

    The saturation threshold of the summed line is unreachable on purpose: saturation comes
    from the raw pixels (frame flag), not from the sum.
    """
    return replace(
        config,
        gaudi=gaudi,
        integration_time_us=gaudi.integration_time_us,
        acquisition=replace(
            config.acquisition,
            n_average=gaudi.n_average,
            settle_frames=gaudi.settle_frames,
            saturation_threshold=65535,
        ),
    )


class GaudiSpectrometerService(SpectrometerService):
    data_subtopics = (  # type: ignore[assignment]
        *SpectrometerService.data_subtopics,
        "frame",
        "live",
    )

    hal: GaudiLabsFrameSource

    def __init__(
        self, source: GaudiLabsFrameSource, config: SpectrometerConfig | None = None
    ) -> None:
        config = config or load_config()
        super().__init__(source, with_gaudi(config, config.gaudi))
        if self._light_control_enabled:
            logger.warning("SPECTROMETER_LIGHT_CONTROL ignored: the Gaudi kit has no LED control")
        self._light_control_enabled = False
        self._cal_extra: dict[str, Any] = {}
        self._dark_band: tuple[Any, ...] | None = None
        self._label = ""
        self._capture_lock = asyncio.Lock()
        self._live_until = 0.0
        self._frames_wanted = False
        self._live_task: asyncio.Task[None] | None = None
        self._ema: np.ndarray | None = None
        self._ema_key: tuple[Any, ...] | None = None
        self._link_error = ""

    # ------------------------------------------------------------------ startup

    async def on_startup(self) -> None:
        await super().on_startup()
        g = self.config.gaudi
        path: str | Path | None = self.config.calibration.wavelength or None
        if path is None:
            path = await asyncio.to_thread(gs.latest_calibration, g.calibration_dir)
        if path:
            try:
                await self._activate_calibration_file(str(path))
                logger.info(f"wavelength calibration {self.get_wavelength_cal().version} loaded")
            except (OSError, ValueError, KeyError) as e:
                logger.error(f"wavelength calibration {path} not loaded: {e}")
                self._warning = f"wavelength calibration {path} not loaded"

    def _load_latest_captures(self) -> None:
        super()._load_latest_captures()
        self.reference = None  # no reference with this source
        dark = self.dark
        if dark is None:
            return
        n_pixels = self.hal.info().n_pixels
        if any(a.n_pixels != n_pixels for a in dark.averaged):
            logger.warning(f"dark {dark.measurement_id} is from another sensor: ignored")
            self.dark = None
            return
        try:
            path = gs.find_record(self.spectra_dir, dark.measurement_id)
            block = (gs.read_record(path)[0].get("metadata") or {}).get("gaudi") or {}
            self._dark_band = self._band_key(block)
        except (OSError, ValueError, KeyError):
            self._dark_band = None

    # -------------------------------------------------------------- calibration

    def get_wavelength_cal(self) -> WavelengthCalibration:
        """The loaded calibration, else "wavelength = pixel index" (never the simulator's)."""
        n_pixels = self.hal.info().n_pixels
        if self.wavelength_cal is None or self.wavelength_cal.n_pixels != n_pixels:
            self.wavelength_cal = gs.pixel_identity(n_pixels)
            self._cal_extra = {}
        return self.wavelength_cal

    async def _activate_calibration_file(self, path: str) -> None:
        cal, extra = await asyncio.to_thread(gs.load_calibration, path)
        if cal.n_pixels != self.hal.info().n_pixels:
            raise ValueError(f"{path} is for {cal.n_pixels} pixels")
        self.wavelength_cal, self._cal_extra = cal, extra

    def wavelength_info(self) -> dict[str, Any]:
        cal = self.get_wavelength_cal()
        calibrated = gs.is_calibrated(cal)
        g = self.config.gaudi
        warnings = gs.calibration_warnings(cal, g.extent) if calibrated else []
        made_with = self._cal_extra.get("orientation")
        if calibrated and made_with and made_with != g.orientation:
            warnings.append(
                f"calibrated with orientation {made_with}, now {g.orientation}: calibrate again"
            )
        return {
            "calibrated": calibrated,
            "version": cal.version,
            "created": cal.created,
            "n_pixels": cal.n_pixels,
            "coefficients": list(cal.coefficients) if calibrated else [],
            "points": [list(line) for line in cal.lines],
            "residuals_nm": [round(r, 3) for r in gs.residuals_nm(cal)] if calibrated else [],
            "rms_residual_nm": cal.rms_residual_nm,
            "degree": len(cal.coefficients) - 1 if calibrated else 0,
            "source": cal.source,
            "warnings": warnings,
        }

    async def handle_calibrate(self, payload: dict[str, Any]) -> Any:
        if "points" not in payload:
            result = await super().handle_calibrate(payload)
            if payload["kind"] == "wavelength":
                await self._activate_calibration_file(str(payload["path"]))
            return {**result, "wavelength": self.wavelength_info()}
        if payload.get("kind", "wavelength") != "wavelength":
            raise ValueError("points are for kind 'wavelength'")
        g = self.config.gaudi
        cal, degree = gs.fit_calibration(
            payload["points"],
            self.hal.info().n_pixels,
            source=str(payload.get("source") or "spectrometer page"),
            notes=str(payload.get("notes") or ""),
        )
        warnings = gs.calibration_warnings(cal, g.extent)
        try:
            path = await asyncio.to_thread(
                gs.save_calibration, g.calibration_dir, cal, g.orientation, warnings, degree
            )
        except OSError as e:
            raise ValueError(f"cannot save the calibration in {g.calibration_dir}: {e}") from None
        self.wavelength_cal = cal
        self._cal_extra = {"orientation": g.orientation, "degree": degree}
        logger.info(f"wavelength calibration {cal.version} saved to {path}")
        return {
            "kind": "wavelength",
            "version": cal.version,
            "path": str(path),
            **self.calibration_versions(),
            "wavelength": self.wavelength_info(),
        }

    # -------------------------------------------------------------- measurement

    def _sequence_for(self, kind: str, name: str | None) -> MeasurementSequence:
        integration = self.config.gaudi.integration_time_us
        if kind == "measurement":
            phase = Phase("sample", PhaseRole.SAMPLE, integration, 0)
            return MeasurementSequence("gaudi", (phase,))
        if kind == "dark":
            return MeasurementSequence("dark", (Phase("dark", PhaseRole.DARK, integration, 0),))
        raise ValueError(f"the Gaudi Labs source has no {kind} capture")

    def _estimate(self, processed: dict[str, Spectrum]) -> list[ChlorophyllResult]:
        return []  # RFU / chlorophyll is a later task

    def _band_key(self, block: dict[str, Any] | None = None) -> tuple[Any, ...]:
        """What must be equal between a dark and the capture it is subtracted from."""
        if block is None:
            g = self.config.gaudi
            return (tuple(g.rows), g.channel, g.orientation)
        return (tuple(block.get("rows") or ()), block.get("channel"), block.get("orientation"))

    def _fallback_darks(self) -> list[AveragedSpectrum]:
        if self._dark_band != self._band_key():
            return []  # taken with another band / channel / orientation: not comparable
        return super()._fallback_darks()

    def _matching_dark_id(self, integration_time_us: int) -> str | None:
        darks = self._fallback_darks()
        if self.dark is None or not any(
            d.settings.integration_time_us == integration_time_us for d in darks
        ):
            return None
        return self.dark.measurement_id

    def _extra_metadata(self, kind: str, averaged: list[AveragedSpectrum]) -> dict[str, Any]:
        g = self.config.gaudi
        band = self.hal.band
        latest = self.hal.latest()
        integration = averaged[-1].settings.integration_time_us
        return {
            "label": self._label,
            "source_kind": self.hal.kind,
            "dark_id": self._matching_dark_id(integration) if kind == "measurement" else None,
            "led": LED_STATUS,
            "gaudi": {
                "device": self.hal.backend.description,
                "rows": list(g.rows),
                "channel": g.channel,
                "orientation": g.orientation,
                "extent": list(g.extent),
                "integration_time_us": integration,
                "exposure_time_absolute": integration // 100,
                "n_average": g.n_average,
                "full_scale": band.full_scale,
                "pixel_saturation_level": saturation_level(band.channel),
                "saturated_frames": sum(a.n_saturated_frames for a in averaged),
                "max_pixel": latest.line.max_pixel if latest else None,
                "saturated_pct": round(latest.line.saturated_pct, 3) if latest else None,
            },
        }

    async def _capture(self, kind: str, payload: dict[str, Any]) -> Any:
        label = str(payload.get("label") or "").strip()
        async with self._capture_lock:
            self._label = label
            try:
                result = await self._command_measurement(kind, None)
            finally:
                self._label = ""
        if kind == "dark":
            self._dark_band = self._band_key()
        return {**result, "label": label}

    async def handle_measure(self, payload: dict[str, Any]) -> Any:
        return await self._capture("measurement", payload)

    async def handle_capture_dark(self, payload: dict[str, Any]) -> Any:
        return await self._capture("dark", payload)

    async def handle_capture_reference(self, payload: dict[str, Any]) -> Any:
        raise ValueError("the Gaudi Labs source has no reference capture")

    # --------------------------------------------------------------------- live

    @property
    def live(self) -> bool:
        return self._live_task is not None and not self._live_task.done()

    async def handle_start_live(self, payload: dict[str, Any]) -> Any:
        """Start the live preview, or keep it alive (the page re-sends this)."""
        timeout = float(payload.get("timeout_s", self.config.gaudi.live_timeout_s))
        timeout = min(max(timeout, 1.0), MAX_LIVE_TIMEOUT_S)
        self._live_until = time.monotonic() + timeout
        self._frames_wanted = bool(payload.get("frames", False))
        if not self.live:
            self._live_task = self.spawn(self._live_loop())
        return {"live": True, "frames": self._frames_wanted, "timeout_s": timeout}

    async def handle_stop_live(self, payload: dict[str, Any]) -> Any:
        self._live_until = 0.0
        return {"live": False}

    async def _live_loop(self) -> None:
        g = self.config.gaudi
        last_counter = -1
        last_live = last_frame = 0.0
        try:
            while time.monotonic() < self._live_until:
                g = self.config.gaudi
                await asyncio.to_thread(self.hal.start_stream)
                if self._live_key is None and not self._source_lock.locked():
                    if not await self._apply_live_settings():
                        await self.periodic()
                        await asyncio.sleep(0.5)
                        continue
                latest = await asyncio.to_thread(self.hal.wait_latest, 0.5, last_counter)
                await self._report_link()
                now = time.monotonic()
                if latest is not None:
                    last_counter = latest.frame_counter
                    self._filter(latest)
                    if now - last_live >= g.live_interval_s:
                        last_live = now
                        await self._publish_live(latest)
                    if self._frames_wanted and now - last_frame >= g.frame_interval_s:
                        last_frame = now
                        await self._publish_frame(latest)
                await self.periodic()
        finally:
            self._ema = self._ema_key = None
            if not self._source_lock.locked() and self._recording is None:
                self.hal.stop_stream()
                self._live_key = None
            logger.info("live preview stopped")

    async def _apply_live_settings(self) -> bool:
        integration = self.config.gaudi.integration_time_us
        async with self._source_lock:
            try:
                sid = await asyncio.to_thread(
                    self.hal.apply_settings, AcquisitionSettings(integration, 0), 3.0
                )
            except SourceError:
                await self._report_link()
                return False
            self._live_key = GroupKey("live", sid, integration, 0)
        return True

    async def _report_link(self) -> None:
        """Camera lost / back: say so once in ``status/spectrometer``."""
        stats = self.hal.stats()
        error = stats.last_error if stats.link is LinkState.DISCONNECTED else ""
        if error == self._link_error:
            return
        self._link_error = error
        if error:
            await self.publish_status(ServiceState.ERROR, f"camera: {error}")
        else:
            state = ServiceState.RUNNING if self.running else ServiceState.IDLE
            await self.publish_status(state, "camera connected")

    def _filter(self, latest: Latest) -> np.ndarray:
        """EMA over frames (Gaudi's "filter factor"); restarts when anything changes."""
        factor = self.config.gaudi.live_filter
        key = (latest.settings_id, latest.band, latest.integration_time_us)
        line = latest.line.counts.astype(np.float64)
        if factor <= 0 or self._ema is None or self._ema_key != key:
            self._ema = line
        else:
            self._ema = factor * self._ema + (1.0 - factor) * line
        self._ema_key = key
        return self._ema

    async def _publish_live(self, latest: Latest) -> None:
        line = self._ema if self._ema is not None else latest.line.counts
        band = latest.band
        filtered = self.config.gaudi.live_filter > 0
        counts = [round(float(v), 1) for v in line] if filtered else [int(v) for v in line]
        await self.publish_data(
            {
                "counts": counts,
                "frame_counter": latest.frame_counter,
                "integration_time_us": latest.integration_time_us,
                "full_scale": band.full_scale,
                "pixel_saturation_level": saturation_level(band.channel),
                "max_pixel": latest.line.max_pixel,
                "saturated_pixels": latest.line.saturated_pixels,
                "saturated_pct": round(latest.line.saturated_pct, 3),
                "saturated": latest.line.saturated,
                "rows": list(band.rows),
                "extent": list(band.extent),
                "filter": self.config.gaudi.live_filter,
                "measuring": self._source_lock.locked(),
                "wavelength_cal_version": self.get_wavelength_cal().version,
            },
            {"counts": "counts", "integration_time_us": "us", "saturated_pct": "%"},
            subtopic="live",
        )

    async def _publish_frame(self, latest: Latest) -> None:
        band = latest.band
        view = view_crop(latest.plane, band.rows, self.config.gaudi.frame_margin_rows)
        try:
            jpeg, scale = await asyncio.to_thread(encode_jpeg, view.image)
        except ValueError as e:
            logger.warning(f"camera view not published: {e}")
            return
        await self.publish_data(
            {
                "jpeg": jpeg,
                "scale": scale,
                "width": int(view.image[::scale, ::scale].shape[1]),
                "height": int(view.image[::scale, ::scale].shape[0]),
                "row0": view.row0,
                "frame_width": int(latest.plane.shape[1]),
                "frame_height": int(latest.plane.shape[0]),
                "rows": list(band.rows),
                "extent": list(band.extent),
                "orientation": "blue_right" if band.flip else "blue_left",
                "channel": band.channel,
                "frame_counter": latest.frame_counter,
                "integration_time_us": latest.integration_time_us,
                "max_pixel": latest.line.max_pixel,
                "saturated_pct": round(latest.line.saturated_pct, 3),
            },
            {"integration_time_us": "us", "saturated_pct": "%"},
            subtopic="frame",
        )

    # ----------------------------------------------------------------- settings

    async def _apply_gaudi(self, gaudi: GaudiConfig) -> None:
        """Validate against the camera, then switch (waits for a running capture)."""
        self.hal.exposure_for(gaudi.integration_time_us)
        band = band_of(gaudi)
        band.check(self.hal.backend.width, self.hal.backend.height)
        async with self._source_lock:
            self.hal.set_band(band)
            self.hal.config = gaudi
            self.config = with_gaudi(self.config, gaudi)
            self._live_key = None  # re-apply: new settings_id, the filter starts again
            if self._recording is not None:
                self._recording.reapply = True  # new settings_id: a new CSV row starts

    async def handle_set_configuration(self, payload: dict[str, Any]) -> Any:
        updates = {k: v for k, v in payload.items() if k != "action"}
        changes = {name: updates.pop(key) for key, name in GAUDI_KEYS.items() if key in updates}
        if changes:
            await self._apply_gaudi(GaudiConfig.from_dict(changes, self.config.gaudi))
        result = await super().handle_set_configuration(updates)
        if updates:  # the base class replaced the config: keep the acquisition values in step
            self.config = with_gaudi(self.config, self.config.gaudi)
            result = await self.handle_get_configuration({})
        return result

    async def handle_auto_band(self, payload: dict[str, Any]) -> Any:
        """Find the brightest horizontal band in the camera image and use it."""
        # Always a frame taken after the request: the last one may predate a camera release.
        previous = self.hal.latest()
        newer = previous.frame_counter if previous else -1
        await asyncio.to_thread(self.hal.start_stream)
        try:
            latest = await asyncio.to_thread(self.hal.wait_latest, 6.0, newer)
        finally:
            if not self.live and not self._source_lock.locked() and self._recording is None:
                self.hal.stop_stream()
        if latest is None:
            detail = self.hal.stats().last_error or "no frame from the camera"
            raise ValueError(f"auto band: {detail}")
        g = self.config.gaudi
        rows = auto_band(latest.plane, g.extent, g.channel)
        await self._apply_gaudi(replace(g, rows=rows))
        return {"rows": list(rows)}

    async def handle_store_settings(self, payload: dict[str, Any]) -> Any:
        g = self.config.gaudi
        try:
            path = await asyncio.to_thread(gs.store_settings, g.settings_file, g)
        except OSError as e:
            raise ValueError(f"cannot write {g.settings_file}: {e}") from None
        return {"path": str(path), "stored": {k: g.to_dict()[k] for k in gs.STORED_KEYS}}

    def _default_gaudi(self) -> GaudiConfig:
        """Defaults < TOML file < environment, without the stored settings."""
        return load_config(stored=False).gaudi

    async def handle_reset_settings(self, payload: dict[str, Any]) -> Any:
        g = self.config.gaudi
        try:
            removed = await asyncio.to_thread(gs.reset_settings, g.settings_file)
        except OSError as e:
            raise ValueError(f"cannot delete {g.settings_file}: {e}") from None
        defaults = self._default_gaudi().to_dict()
        fresh = GaudiConfig.from_dict({k: defaults[k] for k in gs.STORED_KEYS}, g)
        await self._apply_gaudi(fresh)
        return {"removed": removed, **(await self.handle_get_configuration({}))}

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        result = await super().handle_get_configuration(payload)
        g = self.config.gaudi
        band = self.hal.band
        lo, hi = self.hal.exposure_limits_us()
        result["gaudi"] = {
            **g.to_dict(),
            "width": self.hal.backend.width,
            "height": self.hal.backend.height,
            "fps": self.hal.backend.fps,
            "full_scale": band.full_scale,
            "pixel_saturation_level": saturation_level(band.channel),
            "integration_time_min_us": lo,
            "integration_time_max_us": hi,
            "live": self.live,
            "settings_stored": Path(g.settings_file).is_file(),
        }
        result["wavelength"] = self.wavelength_info()
        dark = self.dark
        result["dark"] = (
            None
            if dark is None
            else {
                "measurement_id": dark.measurement_id,
                "age_s": round(time.time() - dark.time, 1),
                "integration_time_us": dark.averaged[0].settings.integration_time_us,
                "usable": self._matching_dark_id(g.integration_time_us) is not None,
            }
        )
        result["led"] = LED_STATUS
        return result

    # ---------------------------------------------------------------- recording

    def _record_pixels(self, n_pixels: int) -> tuple[int, int]:
        x0, x1 = self.hal.band.extent
        return int(x0), int(x1)

    def _record_wavelengths(self) -> np.ndarray | None:
        cal = self.get_wavelength_cal()
        return cal.wavelengths() if gs.is_calibrated(cal) else None

    def _record_meta(self, settings: AcquisitionSettings, snapshot: bool) -> dict[str, Any]:
        meta = super()._record_meta(settings, snapshot)
        g = self.config.gaudi
        band = self.hal.band
        meta["led"] = LED_STATUS
        meta["wavelength_calibration"] = self.wavelength_info()
        meta["dark_id"] = self._matching_dark_id(settings.integration_time_us)
        meta["n_average"] = g.n_average
        meta["gaudi"] = {
            "device": self.hal.backend.description,
            "rows": list(g.rows),
            "extent": list(g.extent),
            "channel": g.channel,
            "orientation": g.orientation,
            "integration_time_us": settings.integration_time_us,
            "fps": self.hal.backend.fps,
            "full_scale": band.full_scale,
            "pixel_saturation_level": saturation_level(band.channel),
        }
        return meta

    async def _record_release(self) -> None:
        self._live_key = None
        if self.live or self._source_lock.locked():
            return  # the live preview still reads the camera
        self.hal.stop_stream()

    # ------------------------------------------------------------- stored data

    async def handle_list_measurements(self, payload: dict[str, Any]) -> Any:
        limit = min(max(int(payload.get("limit", 20)), 1), MAX_LIST)
        records = await asyncio.to_thread(gs.list_records, self.spectra_dir, limit)
        return {"measurements": records}

    async def handle_export_csv(self, payload: dict[str, Any]) -> Any:
        """CSV of a stored capture (``measurement_id``) or of the current live spectrum."""
        mid = payload.get("measurement_id")
        if mid:
            path = await asyncio.to_thread(gs.find_record, self.spectra_dir, str(mid))
            try:
                filename, text = await asyncio.to_thread(gs.record_csv, path)
            except OSError as e:
                raise ValueError(f"cannot read {path}: {e}") from None
            return {"measurement_id": mid, "filename": filename, "csv": text}
        filename, text = self._live_csv()
        return {"measurement_id": None, "filename": filename, "csv": text}

    def _live_csv(self) -> tuple[str, str]:
        latest = self.hal.latest()
        if latest is None or time.time() - latest.time_s > 5.0:
            raise ValueError("no current live spectrum: start the live view first")
        g = self.config.gaudi
        raw = (
            self._ema if self._ema is not None else latest.line.counts.astype(np.float64)
        ).astype(np.float64)
        integration = latest.integration_time_us
        t_ms = integration / 1000.0
        dark_id = self._matching_dark_id(integration)
        dark_sub = None
        if dark_id is not None and self.dark is not None:
            dark_sub = raw - self.dark.averaged[0].mean
        per_ms = (raw if dark_sub is None else dark_sub) / t_ms
        cal = self.get_wavelength_cal()
        x0, x1 = latest.band.extent
        sl = slice(x0, x1)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(latest.time_s))
        comments = [
            "live spectrum (not a stored capture)",
            f"t: {stamp}",
            f"integration_time_us: {integration}",
            f"live_filter: {g.live_filter}",
            f"saturated_pixels: {latest.line.saturated_pixels}",
            f"dark_id: {dark_id or 'none'}",
            f"wavelength_calibration: {cal.version}",
            f"rows: {list(latest.band.rows)}  channel: {latest.band.channel}  "
            f"orientation: {g.orientation}  extent: {[x0, x1]}",
            "counts_per_ms is dark-subtracted when dark_subtracted_counts is filled, raw otherwise",
        ]
        text = gs.spectrum_csv(
            np.arange(x0, x1),
            cal.wavelengths()[sl] if gs.is_calibrated(cal) else None,
            raw[sl],
            None if dark_sub is None else dark_sub[sl],
            per_ms[sl],
            comments,
        )
        return f"spectrum_live_{stamp}.csv", text
