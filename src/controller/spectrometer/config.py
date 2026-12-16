# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer configuration: built-in defaults < TOML file < environment variables.

* Defaults are below; ``default-configs/spectrometer.default.toml`` documents the same values
  (a test keeps them identical) and is the template for your own file.
* ``SPECTROMETER_CONFIG=/data/config/spectrometer.toml`` loads a file. It may contain only the
  keys you change. Unknown sections or keys are errors.
* Environment variables override single values (see ``ENV_VARS`` and
  docs/services/spectrometer.md).
* ``set-configuration`` changes apply at runtime only (not persisted).
* Gaudi Labs source only (``SPECTROMETER_SOURCE=gaudi``): ``store-settings`` writes the
  ``[gaudi]`` section to ``gaudi.settings_file``; that file is loaded after the TOML file and
  before the environment variables. ``reset-settings`` deletes it.
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from planktosense_analysis.chlorophyll import (
    AbsorbanceConfig,
    FluorescenceConfig,
)

from .measurement import AcquisitionOptions, MeasurementSequence
from .storage import STORE_NAMES, RetentionPolicy

METHODS = ("fluorescence", "absorbance", "both")
IDLE_MODES = ("off", "live")
GB = 1024**3

#: Light channels: driven by the Red Pitaya (see the protocol doc). Channel 0 = all off.
DEFAULT_LIGHT_CHANNELS: dict[int, dict[str, Any]] = {
    1: {"name": "excitation_450", "wavelength_nm": 450.0},
    2: {"name": "led_620", "wavelength_nm": 620.0},
    3: {"name": "led_645", "wavelength_nm": 645.0},
    4: {"name": "led_660", "wavelength_nm": 660.0},
}


def _phase(name: str, role: str, channel: int = 0) -> dict[str, Any]:
    return {"name": name, "role": role, "light_channel": channel}


DEFAULT_SEQUENCES: dict[str, list[dict[str, Any]]] = {
    "fluorescence": [
        _phase("dark", "dark"),
        _phase("sample", "sample", 1),
        _phase("sample_620", "sample", 2),
        _phase("sample_645", "sample", 3),
        _phase("sample_660", "sample", 4),
    ],
    "absorbance": [
        _phase("dark", "dark"),
        _phase("sample_620", "sample", 2),
        _phase("sample_645", "sample", 3),
        _phase("sample_660", "sample", 4),
    ],
    # capture-reference: run with clean (filtered) water in the cell.
    "reference": [
        _phase("dark", "dark"),
        _phase("blank", "reference", 1),
        _phase("reference_620", "reference", 2),
        _phase("reference_645", "reference", 3),
        _phase("reference_660", "reference", 4),
    ],
    "dark": [_phase("dark", "dark")],
}


@dataclass(frozen=True)
class ScheduleConfig:
    #: Seconds between measurement starts while running (0 = back to back).
    measure_interval_s: float = 60.0
    #: Between measurements: ``off`` (LEDs off) or ``live`` (stream + preview).
    idle_mode: str = "off"
    #: A reference older than this adds STALE_REFERENCE.
    reference_max_age_h: float = 24.0
    #: A ``capture-dark`` dark is used as fallback only while younger than this.
    dark_max_age_h: float = 24.0


@dataclass(frozen=True)
class StorageConfig:
    stores: tuple[str, ...] = ("npz",)
    spectra_dir: str = "/data/spectra"
    raw_chunk_frames: int = 1024
    retention: RetentionPolicy = field(default_factory=RetentionPolicy)
    retention_interval_s: float = 60.0


@dataclass(frozen=True)
class PublishConfig:
    preview_interval_s: float = 2.0
    stats_interval_s: float = 5.0
    preview_points: int = 256


@dataclass(frozen=True)
class CalibrationConfig:
    #: Wavelength calibration JSON; empty = device INFO, else the simulator default.
    wavelength: str = ""
    #: Chlorophyll calibration JSON files (one per method at most).
    chlorophyll: tuple[str, ...] = ()


GAUDI_CHANNELS = ("Y", "gray", "R", "G", "B", "sum")
GAUDI_ORIENTATIONS = ("blue_left", "blue_right")


def parse_span(value: Any, name: str) -> tuple[int, int]:
    """``"350:376"``, ``[350, 376]`` or ``(350, 376)`` -> ``(350, 376)`` (end exclusive)."""
    if isinstance(value, str):
        parts: list[Any] = value.split(":")
    else:
        parts = list(value)
    try:
        a, b = (int(x) for x in parts)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be start:end, got {value!r}") from None
    if not 0 <= a < b:
        raise ValueError(f"{name} must satisfy 0 <= start < end, got {a}:{b}")
    return a, b


@dataclass(frozen=True)
class GaudiConfig:
    """Gaudi Labs fiber spectrometer kit (USB camera). Defaults measured with gaudi_tests."""

    #: Always the /dev/v4l/by-id path (on the Rock /dev/video0 is rk_hdmirx).
    device: str = "/dev/v4l/by-id/usb-Suyin_HD_Camera_200910120001-video-index0"
    #: Rows of the spectrum band, end exclusive; summed to one line per frame.
    rows: tuple[int, int] = (350, 376)
    #: Which plane is summed: Y (raw YUYV luma), gray, R, G, B or sum.
    channel: str = "Y"
    #: Where the short-wavelength end is in the camera image; the line is flipped so that
    #: pixel index 0 is always the blue end.
    orientation: str = "blue_left"
    #: Columns (after the flip) that hold the spectrum: used for the plot, the CSV export and
    #: the saturation check. The stored line always has the full sensor width.
    extent: tuple[int, int] = (304, 1046)
    #: Locked camera controls (``camera_settings.json`` of ``gaudi_tests controls``);
    #: empty = the shipped default-configs/gaudi_camera_settings.json.
    camera_settings: str = ""
    #: A ``recording.npz`` of ``gaudi_tests record`` to play instead of opening the camera.
    replay: str = ""
    integration_time_us: int = 50_000
    n_average: int = 16
    settle_frames: int = 3
    #: Stale frames dropped after an exposure change (``gaudi_tests settle``).
    flush_frames: int = 2
    #: EMA factor of the live preview only (0 = off, at most 0.9). Never used for captures.
    live_filter: float = 0.0
    live_interval_s: float = 0.25
    frame_interval_s: float = 0.5
    #: Rows shown above and below the band in the live camera view.
    frame_margin_rows: int = 50
    #: The live stream stops this long after the last ``start-live`` (abandoned browser tab).
    live_timeout_s: float = 15.0
    settings_file: str = "/data/config/spectrometer.gaudi.toml"
    calibration_dir: str = "/data/config/calibration"

    def __post_init__(self) -> None:
        if self.channel not in GAUDI_CHANNELS:
            raise ValueError(f"gaudi channel must be one of {GAUDI_CHANNELS}, got {self.channel!r}")
        if self.orientation not in GAUDI_ORIENTATIONS:
            raise ValueError(f"gaudi orientation must be one of {GAUDI_ORIENTATIONS}")
        parse_span(self.rows, "gaudi rows")
        parse_span(self.extent, "gaudi extent")
        n_rows = self.rows[1] - self.rows[0]
        if 255 * n_rows * (3 if self.channel == "sum" else 1) > 65535:
            raise ValueError(f"gaudi rows: {n_rows} summed rows do not fit in 16 bits")
        if self.extent[1] - self.extent[0] < 2:
            raise ValueError("gaudi extent must span at least 2 columns")
        if self.integration_time_us < 1:
            raise ValueError("gaudi integration_time_us must be >= 1")
        if self.n_average < 1:
            raise ValueError("gaudi n_average must be >= 1")
        if self.settle_frames < 0 or self.flush_frames < 0:
            raise ValueError("gaudi settle_frames / flush_frames must be >= 0")
        if not 0.0 <= self.live_filter <= 0.9:
            raise ValueError("gaudi live_filter must be between 0 and 0.9")
        if self.live_interval_s <= 0 or self.frame_interval_s <= 0 or self.live_timeout_s <= 0:
            raise ValueError("gaudi intervals must be > 0")
        if self.frame_margin_rows < 0:
            raise ValueError("gaudi frame_margin_rows must be >= 0")

    @property
    def n_rows(self) -> int:
        return self.rows[1] - self.rows[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "rows": list(self.rows),
            "channel": self.channel,
            "orientation": self.orientation,
            "extent": list(self.extent),
            "camera_settings": self.camera_settings,
            "replay": self.replay,
            "integration_time_us": self.integration_time_us,
            "n_average": self.n_average,
            "settle_frames": self.settle_frames,
            "flush_frames": self.flush_frames,
            "live_filter": self.live_filter,
            "live_interval_s": self.live_interval_s,
            "frame_interval_s": self.frame_interval_s,
            "frame_margin_rows": self.frame_margin_rows,
            "live_timeout_s": self.live_timeout_s,
            "settings_file": self.settings_file,
            "calibration_dir": self.calibration_dir,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], base: "GaudiConfig | None" = None) -> "GaudiConfig":
        base = base or cls()
        known = set(base.to_dict())
        _check_keys("gaudi", data, known)
        values: dict[str, Any] = dict(data)
        for key in ("rows", "extent"):
            if key in values:
                values[key] = parse_span(values[key], f"gaudi {key}")
        for key in ("integration_time_us", "n_average", "settle_frames", "flush_frames",
                    "frame_margin_rows"):  # fmt: skip
            if key in values:
                values[key] = int(values[key])
        for key in ("live_filter", "live_interval_s", "frame_interval_s", "live_timeout_s"):
            if key in values:
                values[key] = float(values[key])
        return replace(base, **values)


@dataclass(frozen=True)
class SpectrometerConfig:
    integration_time_us: int = 10_000
    acquisition: AcquisitionOptions = field(default_factory=AcquisitionOptions)
    method: str = "fluorescence"
    #: Sequence used by measurements; empty = derived from ``method``.
    sequence: str = ""
    sequences: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {k: [dict(p) for p in v] for k, v in DEFAULT_SEQUENCES.items()}
    )
    light_channels: dict[int, dict[str, Any]] = field(
        default_factory=lambda: {k: dict(v) for k, v in DEFAULT_LIGHT_CHANNELS.items()}
    )
    fluorescence: FluorescenceConfig = field(default_factory=FluorescenceConfig)
    absorbance: AbsorbanceConfig = field(default_factory=AbsorbanceConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    publish: PublishConfig = field(default_factory=PublishConfig)
    calibration: CalibrationConfig = field(default_factory=CalibrationConfig)
    gaudi: GaudiConfig = field(default_factory=GaudiConfig)

    def __post_init__(self) -> None:
        if self.method not in METHODS:
            raise ValueError(f"method must be one of {METHODS}, got {self.method!r}")
        if self.schedule.idle_mode not in IDLE_MODES:
            raise ValueError(f"idle_mode must be one of {IDLE_MODES}")
        if self.schedule.measure_interval_s < 0:
            raise ValueError("measure_interval_s must be >= 0")
        for store in self.storage.stores:
            if store not in STORE_NAMES:
                raise ValueError(f"unknown store {store!r}; known: {STORE_NAMES}")
        if self.integration_time_us < 1:
            raise ValueError("integration_time_us must be >= 1")
        if self.sequence and self.sequence not in self.sequences:
            raise ValueError(f"unknown sequence {self.sequence!r}")
        for name in self.sequences:
            self.get_sequence(name)  # validates every sequence

    @property
    def methods(self) -> tuple[str, ...]:
        return ("fluorescence", "absorbance") if self.method == "both" else (self.method,)

    def get_sequence(self, name: str) -> MeasurementSequence:
        try:
            phases = self.sequences[name]
        except KeyError:
            raise ValueError(
                f"unknown sequence {name!r}; known: {sorted(self.sequences)}"
            ) from None
        return MeasurementSequence.from_dict(name, {"phases": phases}, self.integration_time_us)

    def measurement_sequence(self, name: str | None = None) -> MeasurementSequence:
        """The sequence a measurement runs: explicit name, ``sequence`` or from ``method``."""
        if name or self.sequence:
            return self.get_sequence(name or self.sequence)
        if self.method == "both":
            return self.get_sequence("fluorescence").merged_with(
                self.get_sequence("absorbance"), "both"
            )
        return self.get_sequence(self.method)

    # ------------------------------------------------------------ runtime

    def with_updates(self, updates: Mapping[str, Any]) -> "SpectrometerConfig":
        """Apply a ``set-configuration`` payload (already schema-validated)."""
        cfg = self
        acq: dict[str, Any] = {}
        sched: dict[str, Any] = {}
        for key, value in updates.items():
            if key == "integration_time_us":
                cfg = replace(cfg, integration_time_us=int(value))
            elif key in ("n_average", "settle_frames", "saturation_threshold"):
                acq[key] = int(value)
            elif key == "saturation_policy":
                acq[key] = str(value)
            elif key == "method":
                cfg = replace(cfg, method=str(value))
            elif key == "sequence":
                cfg = replace(cfg, sequence=str(value))
            elif key == "sequences":
                merged = {**cfg.sequences, **{k: list(v["phases"]) for k, v in value.items()}}
                cfg = replace(cfg, sequences=merged)
            elif key == "measure_interval":
                sched["measure_interval_s"] = float(value)
            elif key == "idle_mode":
                sched["idle_mode"] = str(value)
            else:
                raise ValueError(f"cannot set {key!r}")
        if acq:
            cfg = replace(cfg, acquisition=replace(cfg.acquisition, **acq))
        if sched:
            cfg = replace(cfg, schedule=replace(cfg.schedule, **sched))
        return replace(cfg)  # re-runs validation

    def to_dict(self) -> dict[str, Any]:
        r = self.storage.retention
        return {
            "integration_time_us": self.integration_time_us,
            "n_average": self.acquisition.n_average,
            "settle_frames": self.acquisition.settle_frames,
            "saturation_threshold": self.acquisition.saturation_threshold,
            "saturation_policy": self.acquisition.saturation_policy,
            "method": self.method,
            "sequence": self.measurement_sequence().name,
            "sequences": {name: {"phases": phases} for name, phases in self.sequences.items()},
            "light_channels": {str(k): v for k, v in sorted(self.light_channels.items())},
            "fluorescence": self.fluorescence.to_dict(),
            "absorbance": self.absorbance.to_dict(),
            "measure_interval": self.schedule.measure_interval_s,
            "idle_mode": self.schedule.idle_mode,
            "reference_max_age_h": self.schedule.reference_max_age_h,
            "dark_max_age_h": self.schedule.dark_max_age_h,
            "stores": list(self.storage.stores),
            "spectra_dir": self.storage.spectra_dir,
            "raw_chunk_frames": self.storage.raw_chunk_frames,
            "retention": {
                "max_gb": None if r.max_bytes is None else r.max_bytes / GB,
                "max_age_days": None if r.max_age_s is None else r.max_age_s / 86400,
                "min_free_gb": None if r.min_free_bytes is None else r.min_free_bytes / GB,
                "warn_fraction": r.warn_fraction,
            },
            "preview_interval": self.publish.preview_interval_s,
            "stats_interval": self.publish.stats_interval_s,
            "wavelength_calibration": self.calibration.wavelength,
            "chlorophyll_calibrations": list(self.calibration.chlorophyll),
            "gaudi": self.gaudi.to_dict(),
        }


# ----------------------------------------------------------------- loading

SECTIONS = {
    "acquisition",
    "method",
    "light_channels",
    "sequences",
    "fluorescence",
    "absorbance",
    "schedule",
    "storage",
    "retention",
    "publish",
    "calibration",
    "gaudi",
}


def _check_keys(section: str, data: Mapping[str, Any], allowed: set[str]) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"[{section}]: unknown keys {sorted(unknown)}")


def _gb(value: Any) -> int | None:
    return None if value is None or value == "" or float(value) <= 0 else int(float(value) * GB)


def from_toml_dict(
    data: Mapping[str, Any], base: SpectrometerConfig | None = None
) -> SpectrometerConfig:
    cfg = base or SpectrometerConfig()
    _check_keys("<root>", data, SECTIONS)

    if acq := data.get("acquisition"):
        _check_keys(
            "acquisition",
            acq,
            {"integration_time_us", "n_average", "settle_frames", "saturation_threshold",
             "saturation_policy", "settings_timeout_s"},
        )  # fmt: skip
        if "integration_time_us" in acq:
            cfg = replace(cfg, integration_time_us=int(acq["integration_time_us"]))
        rest = {k: v for k, v in acq.items() if k != "integration_time_us"}
        cfg = replace(cfg, acquisition=replace(cfg.acquisition, **rest))

    if method := data.get("method"):
        _check_keys("method", method, {"name", "sequence"})
        cfg = replace(
            cfg,
            method=str(method.get("name", cfg.method)),
            sequence=str(method.get("sequence", cfg.sequence)),
        )

    if channels := data.get("light_channels"):
        cfg = replace(cfg, light_channels={int(k): dict(v) for k, v in channels.items()})

    if sequences := data.get("sequences"):
        merged = dict(cfg.sequences)
        for name, spec in sequences.items():
            _check_keys(f"sequences.{name}", spec, {"phases"})
            merged[name] = [dict(p) for p in spec["phases"]]
        cfg = replace(cfg, sequences=merged)

    if fl := data.get("fluorescence"):
        cfg = replace(
            cfg, fluorescence=FluorescenceConfig.from_dict({**cfg.fluorescence.to_dict(), **fl})
        )
    if ab := data.get("absorbance"):
        cfg = replace(
            cfg, absorbance=AbsorbanceConfig.from_dict({**cfg.absorbance.to_dict(), **ab})
        )

    if sched := data.get("schedule"):
        _check_keys(
            "schedule",
            sched,
            {"measure_interval_s", "idle_mode", "reference_max_age_h", "dark_max_age_h"},
        )
        cfg = replace(cfg, schedule=replace(cfg.schedule, **sched))

    storage = cfg.storage
    if st := data.get("storage"):
        _check_keys(
            "storage", st, {"stores", "spectra_dir", "raw_chunk_frames", "retention_interval_s"}
        )
        storage = replace(
            storage,
            stores=tuple(st.get("stores", storage.stores)),
            spectra_dir=str(st.get("spectra_dir", storage.spectra_dir)),
            raw_chunk_frames=int(st.get("raw_chunk_frames", storage.raw_chunk_frames)),
            retention_interval_s=float(
                st.get("retention_interval_s", storage.retention_interval_s)
            ),
        )
    if ret := data.get("retention"):
        _check_keys("retention", ret, {"max_gb", "max_age_days", "min_free_gb", "warn_fraction"})
        r = storage.retention
        age = ret.get("max_age_days", None if r.max_age_s is None else r.max_age_s / 86400)
        storage = replace(
            storage,
            retention=RetentionPolicy(
                max_bytes=_gb(ret["max_gb"]) if "max_gb" in ret else r.max_bytes,
                max_age_s=None if not age or float(age) <= 0 else float(age) * 86400,
                min_free_bytes=_gb(ret["min_free_gb"])
                if "min_free_gb" in ret
                else r.min_free_bytes,
                warn_fraction=float(ret.get("warn_fraction", r.warn_fraction)),
            ),
        )
    cfg = replace(cfg, storage=storage)

    if pub := data.get("publish"):
        _check_keys("publish", pub, {"preview_interval_s", "stats_interval_s", "preview_points"})
        cfg = replace(cfg, publish=replace(cfg.publish, **pub))

    if cal := data.get("calibration"):
        _check_keys("calibration", cal, {"wavelength", "chlorophyll"})
        cfg = replace(
            cfg,
            calibration=CalibrationConfig(
                wavelength=str(cal.get("wavelength", cfg.calibration.wavelength)),
                chlorophyll=tuple(cal.get("chlorophyll", cfg.calibration.chlorophyll)),
            ),
        )
    if gaudi := data.get("gaudi"):
        cfg = replace(cfg, gaudi=GaudiConfig.from_dict(gaudi, cfg.gaudi))
    return replace(cfg)


#: Environment variable -> (TOML section, key). Documented in docs/services/spectrometer.md.
ENV_VARS: dict[str, tuple[str, str]] = {
    "INTEGRATION_TIME_US": ("acquisition", "integration_time_us"),
    "N_AVERAGE": ("acquisition", "n_average"),
    "SETTLE_FRAMES": ("acquisition", "settle_frames"),
    "SATURATION_THRESHOLD": ("acquisition", "saturation_threshold"),
    "SATURATION_POLICY": ("acquisition", "saturation_policy"),
    "CHLOROPHYLL_METHOD": ("method", "name"),
    "MEASUREMENT_SEQUENCE": ("method", "sequence"),
    "MEASURE_INTERVAL": ("schedule", "measure_interval_s"),
    "IDLE_MODE": ("schedule", "idle_mode"),
    "REFERENCE_MAX_AGE_H": ("schedule", "reference_max_age_h"),
    "SPECTRA_DIR": ("storage", "spectra_dir"),
    "SPECTRUM_STORE": ("storage", "stores"),
    "RAW_CHUNK_FRAMES": ("storage", "raw_chunk_frames"),
    "RETENTION_MAX_GB": ("retention", "max_gb"),
    "RETENTION_MAX_AGE_DAYS": ("retention", "max_age_days"),
    "RETENTION_MIN_FREE_GB": ("retention", "min_free_gb"),
    "PREVIEW_INTERVAL": ("publish", "preview_interval_s"),
    "STATS_INTERVAL": ("publish", "stats_interval_s"),
    "WAVELENGTH_CALIBRATION": ("calibration", "wavelength"),
    "CHLOROPHYLL_CALIBRATION": ("calibration", "chlorophyll"),
    "GAUDI_DEVICE": ("gaudi", "device"),
    "GAUDI_ROWS": ("gaudi", "rows"),
    "GAUDI_CHANNELS": ("gaudi", "channel"),
    "GAUDI_ORIENTATION": ("gaudi", "orientation"),
    "GAUDI_EXTENT": ("gaudi", "extent"),
    "GAUDI_CAMERA_SETTINGS": ("gaudi", "camera_settings"),
    "GAUDI_REPLAY": ("gaudi", "replay"),
    "GAUDI_INTEGRATION_TIME_US": ("gaudi", "integration_time_us"),
    "GAUDI_N_AVERAGE": ("gaudi", "n_average"),
    "GAUDI_SETTINGS_FILE": ("gaudi", "settings_file"),
    "GAUDI_CALIBRATION_DIR": ("gaudi", "calibration_dir"),
}
_INT_KEYS = {
    "integration_time_us",
    "n_average",
    "settle_frames",
    "saturation_threshold",
    "raw_chunk_frames",
}
_FLOAT_KEYS = {
    "measure_interval_s", "reference_max_age_h", "max_gb", "max_age_days", "min_free_gb",
    "preview_interval_s", "stats_interval_s",
}  # fmt: skip
_LIST_KEYS = {"stores", "chlorophyll"}


def env_overrides(env: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for var, (section, key) in ENV_VARS.items():
        raw = env.get(var, "").strip()
        if not raw:
            continue
        value: Any = raw
        if key in _INT_KEYS:
            value = int(raw)
        elif key in _FLOAT_KEYS:
            value = float(raw)
        elif key in _LIST_KEYS:
            value = [v.strip() for v in raw.split(",") if v.strip()]
        out.setdefault(section, {})[key] = value
    if "SPECTRA_DIR" not in env and env.get("PLANKTOSENSE_DATA_PATH"):
        spectra = os.path.join(env["PLANKTOSENSE_DATA_PATH"], "spectra")
        out.setdefault("storage", {}).setdefault("spectra_dir", spectra)
    if env.get("PLANKTOSENSE_DATA_PATH"):
        config_dir = os.path.join(env["PLANKTOSENSE_DATA_PATH"], "config")
        gaudi = out.setdefault("gaudi", {})
        gaudi.setdefault("settings_file", os.path.join(config_dir, "spectrometer.gaudi.toml"))
        gaudi.setdefault("calibration_dir", os.path.join(config_dir, "calibration"))
    return out


def default_config_file() -> Path | None:
    """The shipped TOML (``default-configs/spectrometer.default.toml``), if present."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "default-configs" / "spectrometer.default.toml"
        if candidate.is_file():
            return candidate
    return None


def load_config(
    path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    stored: bool = True,
) -> SpectrometerConfig:
    """Defaults < TOML file < stored Gaudi settings (``stored``) < environment."""
    env = os.environ if env is None else env
    cfg = SpectrometerConfig()
    file = path or env.get("SPECTROMETER_CONFIG", "").strip()
    if file:
        with open(file, "rb") as f:
            cfg = from_toml_dict(tomllib.load(f), cfg)
    overrides = env_overrides(env)
    if stored and env.get("SPECTROMETER_SOURCE", "").strip().lower() == "gaudi":
        # Settings stored from the UI (store-settings): above the TOML file, below the env.
        # Where they are is itself configurable, so resolve the path first.
        located = (
            from_toml_dict({"gaudi": overrides["gaudi"]}, cfg) if "gaudi" in overrides else cfg
        )
        settings_file = Path(located.gaudi.settings_file)
        if settings_file.is_file():
            with open(settings_file, "rb") as f:
                cfg = from_toml_dict(tomllib.load(f), cfg)
    if overrides:
        cfg = from_toml_dict(overrides, cfg)
    return cfg
