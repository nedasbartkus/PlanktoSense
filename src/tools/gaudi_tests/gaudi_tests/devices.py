# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Find video devices and guess which one is the Gaudi Labs camera.

Built-in cameras (USB ``removable`` = ``fixed`` in sysfs, or a name like "WebCam") are never
opened, not even by ``v4l2-ctl --info``: they are identified from sysfs only and refused.
"""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .camera import (
    CameraError,
    ControlInfo,
    DeviceIdentity,
    FormatMode,
    V4L2Ctl,
    parse_controls,
    parse_formats,
    parse_info,
)

#: Words in a camera name or by-id link that suggest the laptop's built-in camera.
BUILTIN_HINTS = ("webcam", "integrated", "internal", "facetime", "ir camera")


@dataclass
class VideoDevice:
    node: Path
    identity: DeviceIdentity
    by_id: list[Path] = field(default_factory=list)
    removable: str = "unknown"  # sysfs: removable / fixed / unknown
    usb_id: str = ""  # vendor:product
    formats: list[FormatMode] = field(default_factory=list)
    controls: dict[str, ControlInfo] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)  # v4l2-ctl output, for the run folder
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    #: Built into the laptop: listed from sysfs, never opened.
    builtin: bool = False

    @property
    def path(self) -> Path:
        """Preferred path: the by-id link if there is one, else the node."""
        return self.by_id[0] if self.by_id else self.node

    @property
    def name(self) -> str:
        return self.identity.card

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": str(self.node),
            "path": str(self.path),
            "by_id": [str(p) for p in self.by_id],
            "card": self.identity.card,
            "driver": self.identity.driver,
            "bus_info": self.identity.bus_info,
            "capture": self.identity.is_capture,
            "builtin": self.builtin,
            "removable": self.removable,
            "usb_id": self.usb_id,
            "score": self.score,
            "reasons": self.reasons,
            "formats": [f.to_dict() for f in self.formats],
            "controls": {n: c.to_dict() for n, c in self.controls.items()},
        }


def _node_number(p: Path) -> int:
    m = re.search(r"(\d+)$", p.name)
    return int(m.group(1)) if m else 1 << 30


def by_id_links(dev_root: Path = Path("/dev")) -> dict[Path, list[Path]]:
    """``/dev/videoN -> [/dev/v4l/by-id/...]``, ``-video-index0`` links first."""
    links: dict[Path, list[Path]] = {}
    by_id = dev_root / "v4l" / "by-id"
    if not by_id.is_dir():
        return links
    for link in sorted(by_id.iterdir()):
        target = Path(os.path.realpath(link))
        links.setdefault(dev_root / target.name, []).append(link)
    for paths in links.values():
        paths.sort(key=lambda p: (not p.name.endswith("-video-index0"), p.name))
    return links


def usb_info(node: Path, sys_root: Path = Path("/sys")) -> tuple[str, str]:
    """``(removable, "vendor:product")`` of the USB device behind ``/dev/videoN``."""
    dev = sys_root / "class" / "video4linux" / node.name / "device"
    try:
        interface = Path(os.path.realpath(dev))
    except OSError:
        return "unknown", ""
    usb = interface.parent
    removable = _read(usb / "removable") or "unknown"
    vendor, product = _read(usb / "idVendor"), _read(usb / "idProduct")
    return removable, f"{vendor}:{product}" if vendor and product else ""


def _read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def is_builtin(removable: str, names: list[str]) -> bool:
    """A camera built into the laptop: fixed USB port, or a webcam-like name."""
    text = " ".join(names).lower()
    return removable == "fixed" or any(h in text for h in BUILTIN_HINTS)


def score_device(dev: VideoDevice) -> tuple[int, list[str]]:
    """Heuristic "is this the Gaudi camera?" score with the reasons (higher = more likely)."""
    if dev.builtin:
        return -100, ["built-in camera: not opened (only USB cameras are used)"]
    if not dev.identity.is_capture:
        return -100, ["not a video capture node"]
    score, reasons = 0, []
    if dev.removable == "removable":
        score, reasons = score + 3, reasons + ["removable USB device (plugged in)"]
    elif dev.removable == "fixed":
        score, reasons = score - 3, reasons + ["fixed USB device (built into the laptop)"]
    names = " ".join([dev.identity.card, *(p.name for p in dev.by_id)]).lower()
    hints = [h for h in BUILTIN_HINTS if h in names]
    if hints:
        score, reasons = score - 2, reasons + [f"name suggests a built-in camera ({hints[0]})"]
    if dev.by_id:
        score, reasons = score + 1, reasons + ["has a stable /dev/v4l/by-id path"]
    auto = dev.controls.get("auto_exposure")
    if (
        "exposure_time_absolute" in dev.controls
        and auto
        and any("manual" in label.lower() for label in auto.menu.values())
    ):
        score, reasons = score + 1, reasons + ["manual exposure available"]
    if any(f.fourcc == "YUYV" for f in dev.formats):
        score, reasons = score + 1, reasons + ["uncompressed YUYV available"]
    return score, reasons


def scan(
    dev_root: Path = Path("/dev"),
    sys_root: Path = Path("/sys"),
    ctl_factory: Callable[[Path], V4L2Ctl] = V4L2Ctl,
) -> list[VideoDevice]:
    """All ``/dev/videoN`` nodes; identity, formats and controls of non-built-in cameras."""
    links = by_id_links(dev_root)
    devices: list[VideoDevice] = []
    for node in sorted(dev_root.glob("video[0-9]*"), key=_node_number):
        removable, usb_id = usb_info(node, sys_root)
        sys_name = _read(sys_root / "class" / "video4linux" / node.name / "name")
        by_id = links.get(node, [])
        if is_builtin(removable, [sys_name, *(p.name for p in by_id)]):
            dev = VideoDevice(node, DeviceIdentity(card=sys_name), by_id, removable, usb_id)
            dev.builtin = True
            dev.score, dev.reasons = score_device(dev)
            devices.append(dev)
            continue
        ctl = ctl_factory(node)
        try:
            info_text = ctl.raw("--info")
        except CameraError:
            continue
        dev = VideoDevice(node, parse_info(info_text), by_id, removable, usb_id)
        dev.raw["info"] = info_text
        if dev.identity.is_capture:
            dev.raw["formats"] = ctl.raw("--list-formats-ext")
            dev.raw["controls"] = ctl.raw("-L")
            dev.formats = parse_formats(dev.raw["formats"])
            dev.controls = parse_controls(dev.raw["controls"])
        dev.score, dev.reasons = score_device(dev)
        devices.append(dev)
    return devices


def pick_gaudi(devices: list[VideoDevice]) -> VideoDevice | None:
    """The single most likely Gaudi camera, or None if there is none or it is a tie."""
    candidates = sorted(
        (d for d in devices if d.identity.is_capture and d.score > 0),
        key=lambda d: d.score,
        reverse=True,
    )
    if not candidates:
        return None
    if len(candidates) > 1 and candidates[1].score == candidates[0].score:
        return None
    return candidates[0]


def find_node(devices: list[VideoDevice], node: Path) -> VideoDevice | None:
    return next((d for d in devices if d.node == node), None)
