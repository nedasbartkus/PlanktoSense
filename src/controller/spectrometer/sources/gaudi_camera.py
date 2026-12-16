# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""V4L2 camera access for the Gaudi Labs spectrometer kit (USB camera behind a grating).

Copied from ``tools/gaudi_tests/gaudi_tests/camera.py`` (the manual characterisation tool), cut
down to what the service needs. The service never imports the tool at runtime.

* Controls are set and read back with ``v4l2-ctl`` (v4l-utils). A control that cannot be set,
  or reads back another value, raises :class:`ControlError`: never continue silently.
* Frames come from OpenCV with ``cv2.CAP_V4L2`` (imported lazily, ``gaudi`` dependency group).
  Cameras are opened by path (``/dev/v4l/by-id/...``), never by a bare index.
* YUYV frames are captured raw: :meth:`Camera.read` returns the luma plane Y and, on request,
  the uint8 BGR image OpenCV would give.
* ``exposure_time_absolute`` is in 100 us units (UVC): integration time in us = value x 100.
"""

import json
import os
import re
import stat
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

    def controls(self) -> dict[str, ControlInfo]:
        return parse_controls(self.raw("-L"))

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
    if not (re.fullmatch(r"video\d+", node.name) or _is_v4l_device(node)):
        raise CameraError(f"{path} resolves to {node}, not a /dev/videoN node")
    return path, node


#: Character-device major number of video4linux nodes (/dev/videoN).
V4L_MAJOR = 81


def _is_v4l_device(path: Path) -> bool:
    """A V4L2 device node under another name, e.g. the by-id path Docker creates in a container."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISCHR(st.st_mode) and os.major(st.st_rdev) == V4L_MAJOR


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


BUSY_HINT = (
    "is another program using the camera (for example the gaudi_tests CLI), or was it just "
    "plugged in (wait a few seconds)? A loose cable shows as 'USB disconnect' in `journalctl -k`"
)


class Camera:
    """One V4L2 camera, opened by path."""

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
            raise CameraError(f"cannot open {self.path} ({self.node}) with V4L2: {BUSY_HINT}")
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
            raise CameraError(
                f"asked for {fourcc} {width}x{height}, camera gives {got}: a format that cannot "
                f"be changed usually means the device is busy; {BUSY_HINT}"
            )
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
            try:
                self._cap.release()
            finally:
                self._cap = None

    @property
    def is_open(self) -> bool:
        return self._cap is not None

    # -------------------------------------------------------------------- controls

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

    def read(
        self, timeout: float = 2.0, want_bgr: bool = False
    ) -> tuple[NDArray[np.uint8] | None, NDArray[np.uint8] | None]:
        """One frame: ``(y (H, W) or None, bgr (H, W, 3) or None)``.

        YUYV gives the raw luma plane; BGR is converted only when ``want_bgr`` (or when the
        format is not YUYV). Raises :class:`CameraError` when no frame arrives in ``timeout`` s
        (unplugged camera, or another program took the stream).
        """
        cap = self._require_open()
        deadline = time.monotonic() + timeout
        while True:
            ok, frame = cap.read()
            if ok and frame is not None:
                break
            if time.monotonic() > deadline:
                raise CameraError(f"{self.path}: no frame within {timeout:g} s; {BUSY_HINT}")
            time.sleep(0.02)
        if self._raw_yuyv:
            raw = np.asarray(frame, dtype=np.uint8).reshape(self.height, self.width, 2)
            y = np.ascontiguousarray(raw[..., 0])
            if not want_bgr:
                return y, None
            bgr = _cv2().cvtColor(raw, _cv2().COLOR_YUV2BGR_YUYV)
            return y, np.ascontiguousarray(bgr, dtype=np.uint8)
        bgr = np.asarray(frame, dtype=np.uint8)
        if bgr.shape != (self.height, self.width, 3):
            raise CameraError(f"unexpected frame shape {bgr.shape}")
        return None, bgr
