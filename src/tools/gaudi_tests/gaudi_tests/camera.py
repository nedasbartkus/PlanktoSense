# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""V4L2 camera access for the Gaudi Labs spectrometer: the only module that touches hardware.

Self-contained (numpy, OpenCV, ``v4l2-ctl`` through subprocess; nothing else from this package)
so it can move into ``spectrometer.sources.gaudi.GaudiLabsFrameSource`` later.

* Controls are set and read back with ``v4l2-ctl`` (v4l-utils). A control that cannot be set,
  or reads back another value, raises :class:`ControlError`: never continue silently.
* Frames come from OpenCV with ``cv2.CAP_V4L2``. Cameras are opened by path (preferably
  ``/dev/v4l/by-id/...``), never by a bare index.
* YUYV frames are captured raw and converted here, so :meth:`Camera.grab` returns both the
  uint8 BGR image (what OpenCV would give) and the luma plane Y.
* ``exposure_time_absolute`` is in 100 us units (UVC): integration time in us = value x 100.
"""

import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

#: UVC unit of ``exposure_time_absolute``.
EXPOSURE_UNIT_US = 100


class CameraError(Exception):
    """The camera cannot be opened, refuses a format, or delivers no frames."""


class ControlError(CameraError):
    """A V4L2 control could not be set or does not read back the value that was set."""

    def __init__(self, message: str, results: Sequence["ControlResult"] = ()) -> None:
        super().__init__(message)
        self.results = list(results)


# --------------------------------------------------------------------------- v4l2-ctl parsing


@dataclass(frozen=True)
class ControlInfo:
    name: str
    id: int
    type: str  # int, bool, menu, intmenu, button, rect, bitmask, ...
    value: int | str | None
    default: int | None = None
    min: int | None = None
    max: int | None = None
    step: int | None = None
    flags: tuple[str, ...] = ()
    menu: dict[int, str] = field(default_factory=dict)

    @property
    def inactive(self) -> bool:
        return "inactive" in self.flags

    @property
    def read_only(self) -> bool:
        return "read-only" in self.flags

    @property
    def settable(self) -> bool:
        return not self.read_only and self.type in ("int", "bool", "menu", "intmenu")

    def range_text(self) -> str:
        if self.menu:
            return ", ".join(f"{k}={v}" for k, v in self.menu.items())
        if self.type == "bool":
            return "0..1"
        if self.min is None or self.max is None:
            return ""
        step = f" step {self.step}" if self.step not in (None, 1) else ""
        return f"{self.min}..{self.max}{step}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["flags"] = list(self.flags)
        d["menu"] = {str(k): v for k, v in self.menu.items()}
        return d


_CTRL_RE = re.compile(r"^\s*(\w+)\s+0x([0-9a-fA-F]+)\s+\((\w+)\)\s*:\s*(.*)$")
_MENU_RE = re.compile(r"^\s+(-?\d+):\s+(.*?)\s*$")


def _int_or_str(text: str) -> int | str:
    try:
        return int(text)
    except ValueError:
        return text


def parse_controls(text: str) -> dict[str, ControlInfo]:
    """Parse ``v4l2-ctl -L`` (controls with menus). Section headers are ignored."""
    controls: dict[str, ControlInfo] = {}
    current: dict[str, Any] | None = None

    def finish() -> None:
        if current is not None:
            controls[current["name"]] = ControlInfo(**current)

    for line in text.splitlines():
        m = _CTRL_RE.match(line)
        if m:
            finish()
            name, cid, ctype, rest = m.groups()
            flags: tuple[str, ...] = ()
            if " flags=" in f" {rest}":
                rest, _, flag_text = f" {rest}".partition(" flags=")
                flags = tuple(f.strip() for f in flag_text.split(",") if f.strip())
            kv: dict[str, int | str] = {}
            for token in rest.split():
                key, sep, val = token.partition("=")
                if sep:
                    kv[key] = _int_or_str(val)
            current = {
                "name": name,
                "id": int(cid, 16),
                "type": ctype,
                "value": kv.get("value"),
                "default": _opt_int(kv.get("default")),
                "min": _opt_int(kv.get("min")),
                "max": _opt_int(kv.get("max")),
                "step": _opt_int(kv.get("step")),
                "flags": flags,
                "menu": {},
            }
            if ctype == "bool":
                current["min"], current["max"], current["step"] = 0, 1, 1
            continue
        m = _MENU_RE.match(line)
        if m and current is not None and current["type"] in ("menu", "intmenu"):
            current["menu"][int(m.group(1))] = m.group(2)
    finish()
    return controls


def _opt_int(v: int | str | None) -> int | None:
    return v if isinstance(v, int) else None


@dataclass(frozen=True)
class FormatMode:
    fourcc: str
    width: int
    height: int
    fps: tuple[float, ...]
    description: str = ""

    @property
    def max_fps(self) -> float:
        return max(self.fps) if self.fps else 0.0

    @property
    def size(self) -> str:
        return f"{self.width}x{self.height}"

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "fps": list(self.fps)}


_FMT_RE = re.compile(r"^\s*\[\d+\]:\s+'(\w{1,4})\s*'\s*\((.*)\)\s*$")
_SIZE_RE = re.compile(r"^\s*Size:\s+Discrete\s+(\d+)x(\d+)")
_INTERVAL_RE = re.compile(r"^\s*Interval:\s+Discrete\s+[\d.]+s\s+\(([\d.]+)\s+fps\)")


def parse_formats(text: str) -> list[FormatMode]:
    """Parse ``v4l2-ctl --list-formats-ext`` (discrete sizes and intervals)."""
    modes: list[FormatMode] = []
    fourcc = desc = ""
    size: tuple[int, int] | None = None
    fps: list[float] = []

    def finish() -> None:
        if fourcc and size is not None:
            modes.append(FormatMode(fourcc, size[0], size[1], tuple(fps), desc))

    for line in text.splitlines():
        if m := _FMT_RE.match(line):
            finish()
            fourcc, desc, size, fps = m.group(1), m.group(2), None, []
        elif m := _SIZE_RE.match(line):
            finish()
            size, fps = (int(m.group(1)), int(m.group(2))), []
        elif m := _INTERVAL_RE.match(line):
            fps.append(float(m.group(1)))
    finish()
    return modes


@dataclass(frozen=True)
class DeviceIdentity:
    driver: str = ""
    card: str = ""
    bus_info: str = ""
    capabilities: tuple[str, ...] = ()
    device_caps: tuple[str, ...] = ()

    @property
    def is_capture(self) -> bool:
        return "Video Capture" in self.device_caps


def parse_info(text: str) -> DeviceIdentity:
    """Parse the ``Driver Info`` block of ``v4l2-ctl --info``."""
    values: dict[str, str] = {}
    lists: dict[str, list[str]] = {"Capabilities": [], "Device Caps": []}
    current_list: str | None = None
    in_driver_info = False
    for line in text.splitlines():
        if not line.startswith("\t"):
            in_driver_info = line.strip() == "Driver Info:"
            current_list = None
            continue
        if not in_driver_info:
            continue
        if line.startswith("\t\t"):
            if current_list is not None:
                lists[current_list].append(line.strip())
            continue
        key, _, val = line.strip().partition(":")
        key = key.strip()
        current_list = key if key in lists else None
        values.setdefault(key, val.strip())
    return DeviceIdentity(
        driver=values.get("Driver name", ""),
        card=values.get("Card type", ""),
        bus_info=values.get("Bus info", ""),
        capabilities=tuple(lists["Capabilities"]),
        device_caps=tuple(lists["Device Caps"]),
    )


def parse_get_controls(text: str) -> dict[str, int]:
    """Parse ``v4l2-ctl -C a,b`` output (``name: value [(menu label)]``)."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep:
            continue
        token = rest.strip().split(" ", 1)[0]
        try:
            out[name.strip()] = int(token)
        except ValueError:
            continue
    return out


def parse_fmt_video(text: str) -> tuple[str, int, int]:
    """Parse ``v4l2-ctl --get-fmt-video`` into ``(fourcc, width, height)``."""
    size = re.search(r"Width/Height\s*:\s*(\d+)/(\d+)", text)
    fmt = re.search(r"Pixel Format\s*:\s*'(\w{1,4})\s*'", text)
    if not size or not fmt:
        raise CameraError(f"cannot parse v4l2-ctl --get-fmt-video output: {text!r}")
    return fmt.group(1), int(size.group(1)), int(size.group(2))


# ------------------------------------------------------------------------------- v4l2-ctl

Runner = Callable[[list[str]], tuple[int, str, str]]


def subprocess_runner(argv: list[str]) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        raise CameraError(
            f"{argv[0]} not found: install v4l-utils (Arch: pacman -S v4l-utils)"
        ) from None
    except subprocess.TimeoutExpired:
        raise CameraError(f"{' '.join(argv)} timed out") from None
    return p.returncode, p.stdout, p.stderr


class V4L2Ctl:
    """Thin wrapper around ``v4l2-ctl -d <device> ...``."""

    def __init__(self, device: str | Path, runner: Runner = subprocess_runner) -> None:
        self.device = str(device)
        self._run = runner

    def raw(self, *args: str) -> str:
        code, out, err = self._run(["v4l2-ctl", "-d", self.device, *args])
        if code != 0:
            raise CameraError(f"v4l2-ctl {' '.join(args)} on {self.device}: {err.strip() or out}")
        return out

    def info(self) -> DeviceIdentity:
        return parse_info(self.raw("--info"))

    def controls(self) -> dict[str, ControlInfo]:
        return parse_controls(self.raw("-L"))

    def formats(self) -> list[FormatMode]:
        return parse_formats(self.raw("--list-formats-ext"))

    def get_format(self) -> tuple[str, int, int]:
        return parse_fmt_video(self.raw("--get-fmt-video"))

    def get(self, names: Sequence[str]) -> dict[str, int]:
        if not names:
            return {}
        return parse_get_controls(self.raw("-C", ",".join(names)))

    def set(self, name: str, value: int) -> None:
        """Set one control (one call each, so a failure names its control)."""
        code, out, err = self._run(["v4l2-ctl", "-d", self.device, "-c", f"{name}={value}"])
        if code != 0 or "failed" in err.lower():
            raise ControlError(f"{name}={value}: {err.strip() or out.strip() or 'failed'}")


# --------------------------------------------------------------------------- locking policy


@dataclass(frozen=True)
class ControlTarget:
    name: str
    value: int
    reason: str


@dataclass(frozen=True)
class LockPlan:
    """Ordered controls to set (auto switches first) and expected-but-absent controls."""

    targets: tuple[ControlTarget, ...]
    #: name -> "fail" (manual operation impossible) or "warn" (cannot be locked, absent).
    missing: dict[str, str]
    #: controls the camera has that the plan leaves alone.
    unmanaged: tuple[str, ...]


def _menu_key(info: ControlInfo, word: str) -> int | None:
    for key, label in info.menu.items():
        if word in label.lower():
            return key
    return None


def _clamp(info: ControlInfo, value: int) -> int:
    lo = info.min if info.min is not None else value
    hi = info.max if info.max is not None else value
    return int(min(max(value, lo), hi))


def lock_plan(
    controls: dict[str, ControlInfo],
    exposure: int,
    wb_temperature: int | None = None,
    gamma: int | None = None,
    brightness: int | None = None,
    overrides: dict[str, int] | None = None,
) -> LockPlan:
    """Controls for a manual, linear-as-possible camera.

    Auto exposure/gain/white balance off, exposure_dynamic_framerate off, fixed exposure, fixed
    gain (its default), fixed WB temperature, lowest gamma, no sharpening, no backlight
    compensation, no anti-flicker, no digital zoom/pan/tilt, colour saturation 0 (grey: no
    chroma clipping); contrast/hue at their defaults. ``overrides`` (``controls --set``) replace any of these values or set another
    existing control. Raises ``ValueError`` if a requested value is out of range or a control
    to override does not exist.
    """
    targets: list[ControlTarget] = []
    missing: dict[str, str] = {}
    managed: set[str] = set()

    def add(name: str, value: int | None, reason: str) -> None:
        managed.add(name)
        if value is not None:
            targets.append(ControlTarget(name, int(value), reason))

    def need(name: str, severity: str) -> ControlInfo | None:
        info = controls.get(name)
        if info is None:
            missing[name] = severity
        return info

    def check_range(info: ControlInfo, value: int) -> int:
        if info.min is not None and info.max is not None and not info.min <= value <= info.max:
            raise ValueError(f"{info.name}={value} outside {info.min}..{info.max}")
        return value

    # 1. Automatic modes off (before the values they hide; inactive controls cannot be set).
    if info := need("auto_exposure", "fail"):
        manual = _menu_key(info, "manual")
        if manual is None:
            missing["auto_exposure (manual mode)"] = "fail"
        add(info.name, manual, "manual exposure")
    if info := controls.get("exposure_dynamic_framerate"):
        add(info.name, 0, "fixed frame rate (no exposure-driven fps changes)")
    for name in ("gain_automatic", "autogain"):
        if info := controls.get(name):
            add(name, 0, "auto gain off")
    if info := need("white_balance_automatic", "warn"):
        add(info.name, 0, "auto white balance off")
    if info := controls.get("focus_automatic_continuous"):
        add(info.name, 0, "auto focus off")
    if info := need("backlight_compensation", "warn"):
        add(info.name, _clamp(info, 0), "backlight compensation off")
    if info := controls.get("power_line_frequency"):
        disabled = _menu_key(info, "disabled")
        add(info.name, disabled, "no anti-flicker exposure limits")

    # 2. Fixed values.
    if info := need("exposure_time_absolute", "fail"):
        add(info.name, check_range(info, exposure), "fixed exposure (100 us units)")
    if info := need("gain", "warn"):
        add(info.name, info.default, "fixed gain (default)")
    if info := controls.get("white_balance_temperature"):
        value = wb_temperature if wb_temperature is not None else info.default
        add(info.name, check_range(info, value) if value is not None else None, "fixed WB")
    if info := need("gamma", "warn"):
        value = gamma if gamma is not None else info.min
        add(info.name, check_range(info, value) if value is not None else None, "lowest gamma")
    if info := need("sharpness", "warn"):
        add(info.name, _clamp(info, 0), "no sharpening")
    for name in ("zoom_absolute", "pan_absolute", "tilt_absolute", "focus_absolute"):
        if info := controls.get(name):
            value = info.min if name == "zoom_absolute" else info.default
            add(name, value, "no digital zoom/pan/tilt" if name != "focus_absolute" else "fixed")
    if info := controls.get("saturation"):
        # measured on the Gaudi camera: colour saturation (default 64) pushes the weaker
        # channels below black (clipped at 0) and B / R hit the chroma limit below 255
        add(info.name, _clamp(info, 0), "no colour processing (R = G = B = luma)")
    for name in ("contrast", "hue"):
        if info := controls.get(name):
            add(name, info.default, "locked at default")
    if info := controls.get("brightness"):
        value = brightness if brightness is not None else info.default
        add("brightness", check_range(info, value) if value is not None else None, "black level")

    for name, value in (overrides or {}).items():
        if name not in controls:
            raise ValueError(f"--set {name}: no such control")
        check_range(controls[name], value)
        targets = [t for t in targets if t.name != name]
        add(name, value, "--set")

    unmanaged = tuple(n for n in controls if n not in managed)
    return LockPlan(tuple(targets), missing, unmanaged)


#: Switches that hide or override other controls: always set these first.
AUTO_SWITCHES = (
    "auto_exposure",
    "exposure_dynamic_framerate",
    "gain_automatic",
    "autogain",
    "white_balance_automatic",
    "focus_automatic_continuous",
    "backlight_compensation",
    "power_line_frequency",
)


def ordered_targets(values: dict[str, int], reason: str = "saved setting") -> list[ControlTarget]:
    """Saved control values as targets, automatic switches first (e.g. re-applying
    ``camera_settings.json``)."""
    autos = [n for n in AUTO_SWITCHES if n in values]
    rest = [n for n in values if n not in AUTO_SWITCHES]
    return [ControlTarget(n, int(values[n]), reason) for n in autos + rest]


# ------------------------------------------------------------------------------ device path


def resolve_device(device: str | Path) -> tuple[Path, Path]:
    """``(path as given, /dev/videoN node)``. Refuses bare indexes and missing paths."""
    text = str(device).strip()
    if re.fullmatch(r"-?\d+", text):
        raise CameraError(
            f"refusing bare camera index {text!r}: pass a path, e.g. /dev/v4l/by-id/..."
        )
    path = Path(text)
    if not path.exists():
        raise CameraError(f"camera path {path} does not exist")
    node = Path(os.path.realpath(path))
    if not re.fullmatch(r"video\d+", node.name):
        raise CameraError(f"{path} resolves to {node}, not a /dev/videoN node")
    return path, node


# ------------------------------------------------------------------------------------ frames


@dataclass
class Frames:
    """``bgr``: (n, H, W, 3) uint8. ``y``: (n, H, W) uint8 luma (YUYV only). ``t``: seconds."""

    bgr: NDArray[np.uint8]
    t: NDArray[np.float64]
    y: NDArray[np.uint8] | None = None

    def __len__(self) -> int:
        return int(self.bgr.shape[0])

    @property
    def fps(self) -> float:
        if len(self.t) < 2 or self.t[-1] <= self.t[0]:
            return 0.0
        return float((len(self.t) - 1) / (self.t[-1] - self.t[0]))


@dataclass
class ControlResult:
    name: str
    requested: int
    readback: int | None
    ok: bool
    error: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CameraSettings:
    """Everything needed to reproduce a capture (``camera_settings.json``)."""

    device: str
    node: str
    card: str
    fourcc: str
    width: int
    height: int
    fps: float
    controls: dict[str, int] = field(default_factory=dict)

    @property
    def exposure(self) -> int | None:
        return self.controls.get("exposure_time_absolute")

    @property
    def integration_time_us(self) -> int | None:
        e = self.exposure
        return None if e is None else e * EXPOSURE_UNIT_US

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "integration_time_us": self.integration_time_us}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CameraSettings":
        return cls(
            device=str(d["device"]),
            node=str(d.get("node", "")),
            card=str(d.get("card", "")),
            fourcc=str(d["fourcc"]),
            width=int(d["width"]),
            height=int(d["height"]),
            fps=float(d["fps"]),
            controls={str(k): int(v) for k, v in d.get("controls", {}).items()},
        )

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n")

    @classmethod
    def load(cls, path: str | Path) -> "CameraSettings":
        return cls.from_dict(json.loads(Path(path).read_text()))


def _cv2() -> Any:
    import cv2  # imported lazily: unit tests and listing do not need OpenCV

    return cv2


class Camera:
    """One V4L2 camera, opened by path. Use as a context manager."""

    def __init__(
        self,
        device: str | Path,
        ctl: V4L2Ctl | None = None,
        capture_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.path, self.node = resolve_device(device)
        self.ctl = ctl or V4L2Ctl(self.node)
        self._factory = capture_factory
        self._cap: Any = None
        self.fourcc = ""
        self.width = self.height = 0
        self.fps = 0.0
        self._raw_yuyv = False

    # ----------------------------------------------------------------- open/close

    def open(
        self, fourcc: str = "YUYV", width: int = 1280, height: int = 800, fps: float = 10.0
    ) -> None:
        """Open the stream and force format, size and fps; read them back (CameraError)."""
        self.close()
        cv2 = _cv2()
        cap = (self._factory or (lambda p: cv2.VideoCapture(p, cv2.CAP_V4L2)))(str(self.node))
        if not cap.isOpened():
            raise CameraError(
                f"cannot open {self.path} ({self.node}) with V4L2: is another program using "
                "the camera, or was it just plugged in (wait a few seconds)? A loose cable "
                "shows as 'USB disconnect' in `journalctl -k`; `devices` lists what is connected"
            )
        self._cap = cap
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, fps)
        self._raw_yuyv = fourcc == "YUYV"
        cap.set(cv2.CAP_PROP_CONVERT_RGB, 0 if self._raw_yuyv else 1)

        got_fourcc = (
            int(cap.get(cv2.CAP_PROP_FOURCC))
            .to_bytes(4, "little")
            .decode("ascii", "replace")
            .strip("\x00 ")
        )
        got = (
            got_fourcc,
            int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        )
        if got != (fourcc, width, height):
            self.close()
            raise CameraError(f"asked for {fourcc} {width}x{height}, camera gives {got}")
        driver_fmt = self.ctl.get_format()
        if driver_fmt != (fourcc, width, height):
            self.close()
            raise CameraError(f"driver reports {driver_fmt}, expected {(fourcc, width, height)}")
        got_fps = float(cap.get(cv2.CAP_PROP_FPS))
        if abs(got_fps - fps) > 0.01 * fps:
            self.close()
            raise CameraError(f"asked for {fps} fps, camera set {got_fps}")
        self.fourcc, self.width, self.height, self.fps = fourcc, width, height, got_fps

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    @property
    def is_open(self) -> bool:
        return self._cap is not None

    def __enter__(self) -> "Camera":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -------------------------------------------------------------------- controls

    def read_controls(self, names: Sequence[str] | None = None) -> dict[str, int]:
        if names is None:
            names = [n for n, c in self.ctl.controls().items() if c.settable]
        return self.ctl.get(list(names))

    def set_controls(
        self, targets: Sequence[ControlTarget] | dict[str, int], check: bool = True
    ) -> list[ControlResult]:
        """Set controls in order, reading each back immediately.

        With ``check`` (default) a control that fails or reads back another value raises
        :class:`ControlError` (after trying all of them, so the error lists every problem).
        """
        if isinstance(targets, dict):
            targets = [ControlTarget(n, v, "") for n, v in targets.items()]
        results: list[ControlResult] = []
        for t in targets:
            error = ""
            try:
                self.ctl.set(t.name, t.value)
            except CameraError as e:
                error = str(e)
            try:
                readback: int | None = self.ctl.get([t.name]).get(t.name)
            except CameraError as e:
                readback, error = None, error or str(e)
            ok = not error and readback == t.value
            if not ok and not error:
                error = f"reads back {readback}"
            results.append(ControlResult(t.name, t.value, readback, ok, error, t.reason))
        bad = [r for r in results if not r.ok]
        if check and bad:
            detail = "; ".join(f"{r.name}={r.requested}: {r.error}" for r in bad)
            raise ControlError(f"controls not applied on {self.path}: {detail}", results)
        return results

    def verify_controls(self, expected: dict[str, int]) -> dict[str, tuple[int, int | None]]:
        """Controls whose current value differs: ``name -> (expected, actual)``."""
        actual = self.ctl.get(list(expected))
        return {n: (v, actual.get(n)) for n, v in expected.items() if actual.get(n) != v}

    def settings(self, controls: dict[str, int] | None = None) -> CameraSettings:
        if controls is None:
            controls = self.read_controls()
        return CameraSettings(
            device=str(self.path),
            node=str(self.node),
            card=self.ctl.info().card,
            fourcc=self.fourcc,
            width=self.width,
            height=self.height,
            fps=self.fps,
            controls=dict(controls),
        )

    # ---------------------------------------------------------------------- frames

    def _require_open(self) -> Any:
        if self._cap is None:
            raise CameraError("camera is not open")
        return self._cap

    def flush(self, n: int) -> None:
        """Drop ``n`` frames (stale driver buffers after a change)."""
        cap = self._require_open()
        for _ in range(n):
            if not cap.grab():
                raise CameraError(f"{self.path}: no frame while flushing")

    def read_one(
        self, timeout: float = 5.0
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint8] | None, float]:
        """One frame: ``(bgr (H, W, 3), y (H, W) or None, monotonic time)``."""
        cap = self._require_open()
        deadline = time.monotonic() + timeout
        while True:
            ok, frame = cap.read()
            t = time.monotonic()
            if ok and frame is not None:
                break
            if t > deadline:
                raise CameraError(f"{self.path}: no frame within {timeout} s")
        return self._convert(frame) + (t,)

    def _convert(
        self, frame: NDArray[np.uint8]
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint8] | None]:
        if self._raw_yuyv:
            raw = np.asarray(frame, dtype=np.uint8).reshape(self.height, self.width, 2)
            bgr = _cv2().cvtColor(raw, _cv2().COLOR_YUV2BGR_YUYV)
            return np.ascontiguousarray(bgr, dtype=np.uint8), np.ascontiguousarray(raw[..., 0])
        bgr = np.asarray(frame, dtype=np.uint8)
        if bgr.shape != (self.height, self.width, 3):
            raise CameraError(f"unexpected frame shape {bgr.shape}")
        return bgr, None

    def grab(self, n: int, timeout: float = 5.0, rows: tuple[int, int] | None = None) -> Frames:
        """``n`` consecutive frames as uint8 BGR (+ Y for YUYV).

        ``rows=(start, end)`` keeps only those rows of each frame (row index ``start``
        becomes 0), so long recordings of the spectrum band fit in memory.
        """
        self._require_open()
        if n < 1:
            raise ValueError("n must be >= 1")
        a, b = rows if rows is not None else (0, self.height)
        if not 0 <= a < b <= self.height:
            raise ValueError(f"rows {a}:{b} outside the {self.height}-row frame")
        bgr = np.empty((n, b - a, self.width, 3), np.uint8)
        y = np.empty((n, b - a, self.width), np.uint8) if self._raw_yuyv else None
        t = np.empty(n, np.float64)
        for i in range(n):
            frame, yy, t[i] = self.read_one(timeout)
            bgr[i] = frame[a:b]
            if y is not None and yy is not None:
                y[i] = yy[a:b]
        return Frames(bgr, t, y)
