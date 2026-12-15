# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""One test run: the ``results/<UTC timestamp>/`` folder, ``report.md`` and ``summary.json``.

Every command adds a *section* (status + Markdown body + machine-readable data) and may set
*recommended* values (``GAUDI_ROWS``, working exposure, ...). ``report.md`` is re-rendered from
``summary.json`` after every change, so an interrupted run still leaves a consistent report.

Values from earlier runs (e.g. the band rows found by ``locate``) are found with
:meth:`Run.lookup`: first in this run, then in ``--from RUN`` or the newest earlier run that has
the key.
"""

import csv
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import numpy as np

SUMMARY = "summary.json"
REPORT = "report.md"
SCHEMA_VERSION = 1


class Status(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    INFO = "INFO"

    @staticmethod
    def worst(statuses: Iterable["Status"]) -> "Status":
        order = [Status.INFO, Status.PASS, Status.WARN, Status.FAIL]
        worst = Status.INFO
        for s in statuses:
            if order.index(s) > order.index(worst):
                worst = s
        return worst


def to_jsonable(obj: Any) -> Any:
    """Convert numpy scalars/arrays, paths, tuples and dataclasses for ``json.dump``."""
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return to_jsonable(obj.tolist())
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating | float):
        f = float(obj)
        return f if np.isfinite(f) else None
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, StrEnum):
        return str(obj)
    if hasattr(obj, "to_dict"):
        return to_jsonable(obj.to_dict())
    return obj


def utc_stamp(now: datetime | None = None) -> str:
    """Filesystem-friendly UTC timestamp, e.g. ``2026-12-15T14-24-00Z``."""
    now = now or datetime.now(UTC)
    return now.astimezone(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")


@dataclass
class Recommendation:
    key: str
    value: Any
    source: str
    note: str = ""


#: Order and labels of recommended values in the report's config table.
RECOMMENDED_LABELS: dict[str, str] = {
    "GAUDI_DEVICE": "Camera device path",
    "format": "Pixel format / resolution / fps",
    "camera_settings": "Locked V4L2 controls file",
    "GAUDI_ROWS": "Spectrum band rows (start:end, end exclusive)",
    "orientation": "Blue end of the spectrum",
    "spectrum_extent": "Columns with signal (start:end)",
    "brightness": "Black level (brightness control)",
    "exposure": "Working exposure (exposure_time_absolute, 100 us units)",
    "integration_time_us": "Working integration time (us)",
    "n_rows": "Rows summed",
    "n_average": "Frames averaged",
    "GAUDI_CHANNELS": "Channel mode",
    "saturation_threshold": "Saturation threshold (raw uint8, any channel)",
    "settle_frames": "Frames to discard after a change",
    "flush_frames": "Buffer flush count",
    "wavelength_calibration": "Wavelength calibration file (PROVISIONAL)",
}


class Run:
    def __init__(self, root: Path, previous: Path | None = None, now: datetime | None = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = utc_stamp(now)
        path = self.root / stamp
        n = 1
        while path.exists():
            n += 1
            path = self.root / f"{stamp}-{n}"
        path.mkdir()
        self.dir = path
        self.previous = Path(previous) if previous else None
        #: In-memory state shared by the commands of one run (e.g. the confirmed camera).
        self.state: dict[str, Any] = {}
        self.summary: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "run": path.name,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
            "commands": {},
            "recommended": {},
            "sections": [],
        }
        self._save()

    # ------------------------------------------------------------------ files

    def path(self, name: str) -> Path:
        return self.dir / name

    def write_json(self, name: str, obj: Any) -> Path:
        p = self.path(name)
        p.write_text(json.dumps(to_jsonable(obj), indent=2) + "\n")
        return p

    def write_csv(self, name: str, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> Path:
        p = self.path(name)
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            for row in rows:
                w.writerow([_fmt_cell(v) for v in row])
        return p

    def save_npz(self, name: str, **arrays: Any) -> Path:
        p = self.path(name)
        np.savez_compressed(p, **arrays)
        return p

    # ---------------------------------------------------------------- results

    def section(
        self,
        command: str,
        title: str,
        status: Status,
        body: str | Sequence[str],
        data: dict[str, Any] | None = None,
    ) -> None:
        """Add (or replace) the report section of ``command`` and its summary data."""
        text = body if isinstance(body, str) else "\n".join(body)
        self.summary["sections"] = [
            s for s in self.summary["sections"] if s["command"] != command
        ] + [{"command": command, "title": title, "status": str(status), "body": text}]
        self.summary["commands"][command] = {"status": str(status), **to_jsonable(data or {})}
        self._save()

    def recommend(self, key: str, value: Any, source: str, note: str = "") -> None:
        self.summary["recommended"][key] = {
            "value": to_jsonable(value),
            "from": source,
            "note": note,
        }
        self._save()

    def status(self) -> Status:
        return Status.worst(Status(s["status"]) for s in self.summary["sections"])

    # ---------------------------------------------------------------- lookup

    def lookup(self, key: str) -> tuple[Any, str] | None:
        """A recommended value from this run or an earlier one: ``(value, where)`` or None."""
        rec = self.summary["recommended"].get(key)
        if rec is not None:
            return rec["value"], f"this run ({rec['from']})"
        for run_dir in self._earlier_runs():
            summary = load_summary(run_dir)
            if summary is None:
                continue
            rec = summary.get("recommended", {}).get(key)
            if rec is not None:
                return rec["value"], f"{run_dir.name} ({rec['from']})"
        return None

    def lookup_file(self, name: str) -> Path | None:
        """A file written by this run or an earlier one (e.g. ``camera_settings.json``)."""
        if self.path(name).exists():
            return self.path(name)
        for run_dir in self._earlier_runs():
            if (run_dir / name).exists():
                return run_dir / name
        return None

    def _earlier_runs(self) -> list[Path]:
        if self.previous is not None:
            return [self.previous]
        runs = [p for p in self.root.iterdir() if p.is_dir() and p != self.dir]
        return sorted(runs, key=lambda p: p.name, reverse=True)

    # ---------------------------------------------------------------- render

    def _save(self) -> None:
        self.summary["status"] = str(self.status()) if self.summary["sections"] else None
        self.path(SUMMARY).write_text(json.dumps(to_jsonable(self.summary), indent=2) + "\n")
        self.path(REPORT).write_text(render_report(self.summary))


def load_summary(run_dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((Path(run_dir) / SUMMARY).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def render_report(summary: dict[str, Any]) -> str:
    lines = [
        f"# Gaudi Labs spectrometer test run {summary['run']}",
        "",
        f"Started {summary['started']} (UTC).",
        "",
    ]
    sections = summary["sections"]
    if sections:
        lines += ["| Test | Result |", "|---|---|"]
        lines += [f"| [{s['title']}](#{s['command']}) | **{s['status']}** |" for s in sections]
        lines.append("")
    rec = summary["recommended"]
    if rec:
        lines += [
            "## Recommended GaudiLabsFrameSource values",
            "",
            "| Setting | Value | From | Note |",
            "|---|---|---|---|",
        ]
        keys = [k for k in RECOMMENDED_LABELS if k in rec] + sorted(
            k for k in rec if k not in RECOMMENDED_LABELS
        )
        for k in keys:
            r = rec[k]
            label = RECOMMENDED_LABELS.get(k, k)
            lines.append(
                f"| {label} (`{k}`) | `{_fmt_value(r['value'])}` | {r['from']} | "
                f"{r.get('note', '')} |"
            )
        lines.append("")
    for s in sections:
        lines += [
            f'<a id="{s["command"]}"></a>',
            f"## {s['title']}: {s['status']}",
            "",
            s["body"].rstrip(),
            "",
        ]
    return "\n".join(lines)


def _fmt_value(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, dict):
        return ", ".join(f"{k}={_fmt_value(x)}" for k, x in v.items())
    if isinstance(v, list):
        return "[" + ", ".join(_fmt_value(x) for x in v) + "]"
    return str(v)


def _fmt_cell(v: Any) -> Any:
    if isinstance(v, float | np.floating):
        return f"{float(v):.6g}"
    return v


def md_table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    """Markdown table lines; floats are shown with 4 significant digits."""
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for row in rows:
        out.append("| " + " | ".join(_fmt_value(to_jsonable(v)) for v in row) + " |")
    return out
