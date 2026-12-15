# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Retention: keep ``SPECTRA_DIR`` within size / age limits and never fill the disk.

Order of deletion:

1. anything older than ``max_age_s``,
2. while over ``max_bytes`` or below ``min_free_bytes`` of free disk: the oldest **raw** chunks
   (``.bin`` + sidecar together), then the oldest **measurement** files.

The newest file of each kind in ``references/`` (``reference_*``, ``dark_*``) is never deleted. Leftover temp
files older than an hour (from a crash mid-write) are removed. If the limits still cannot be met,
``raw_paused`` is set so the service stops writing raw frames. ``warning`` is set from
``warn_fraction`` of ``max_bytes`` (or when raw is paused); the service publishes it.
"""

import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from .atomic import TMP_SUFFIX

DiskUsage = Callable[[Path], tuple[int, int, int]]  # (total, used, free), like shutil


def _shutil_disk_usage(path: Path) -> tuple[int, int, int]:
    usage = shutil.disk_usage(path)
    return usage.total, usage.used, usage.free


@dataclass(frozen=True)
class RetentionPolicy:
    max_bytes: int | None = 50 * 1024**3
    max_age_s: float | None = 30 * 86400.0
    min_free_bytes: int | None = 5 * 1024**3
    warn_fraction: float = 0.9

    def __post_init__(self) -> None:
        if not 0 < self.warn_fraction <= 1:
            raise ValueError("warn_fraction must be in (0, 1]")


@dataclass
class RetentionReport:
    used_bytes: int = 0
    max_bytes: int | None = None
    free_bytes: int = 0
    deleted_files: int = 0
    deleted_bytes: int = 0
    warning: bool = False
    raw_paused: bool = False
    messages: list[str] = field(default_factory=list)

    @property
    def used_fraction(self) -> float:
        return self.used_bytes / self.max_bytes if self.max_bytes else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "storage_used_bytes": self.used_bytes,
            "storage_used_fraction": round(self.used_fraction, 4),
            "storage_free_bytes": self.free_bytes,
            "storage_warning": self.warning,
            "raw_paused": self.raw_paused,
        }


@dataclass
class _Item:
    paths: list[Path]
    size: int
    mtime: float
    category: str  # raw | measurements | references | other


class RetentionManager:
    def __init__(
        self,
        root: str | Path,
        policy: RetentionPolicy,
        disk_usage: DiskUsage | None = None,
    ) -> None:
        self.root = Path(root)
        self.policy = policy
        self._disk_usage: DiskUsage = disk_usage or _shutil_disk_usage

    def _scan(self, now: float) -> list[_Item]:
        if not self.root.exists():
            return []
        groups: dict[Path, _Item] = {}
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            try:
                st = path.stat()
            except FileNotFoundError:
                continue
            if path.name.endswith(TMP_SUFFIX):
                if now - st.st_mtime > 3600:
                    path.unlink(missing_ok=True)
                continue
            rel = path.relative_to(self.root).parts
            category = rel[0] if rel[0] in ("raw", "measurements", "references") else "other"
            # A raw chunk and its sidecar are one item.
            key = path.with_suffix("") if category == "raw" else path
            item = groups.get(key)
            if item is None:
                groups[key] = _Item([path], st.st_size, st.st_mtime, category)
            else:
                item.paths.append(path)
                item.size += st.st_size
                item.mtime = min(item.mtime, st.st_mtime)
        return sorted(groups.values(), key=lambda i: i.mtime)

    def enforce(self, now: float | None = None) -> RetentionReport:
        now = time.time() if now is None else now
        p = self.policy
        items = self._scan(now)
        # The newest reference / dark capture of each kind is needed to measure: keep it.
        newest: dict[str, _Item] = {}
        for item in items:  # sorted oldest first
            if item.category == "references":
                newest[item.paths[0].name.split("_", 1)[0]] = item
        protected = {id(i) for i in newest.values()}
        report = RetentionReport(max_bytes=p.max_bytes)

        def delete(item: _Item, why: str) -> None:
            for path in item.paths:
                path.unlink(missing_ok=True)
            report.deleted_files += len(item.paths)
            report.deleted_bytes += item.size
            items.remove(item)
            logger.info(f"retention: deleted {item.paths[0].name} ({why})")

        if p.max_age_s is not None:
            for item in [i for i in items if now - i.mtime > p.max_age_s]:
                if id(item) not in protected:
                    delete(item, "age")

        def used() -> int:
            return sum(i.size for i in items)

        def free() -> int:
            return int(self._disk_usage(self.root if self.root.exists() else self.root.parent)[2])

        def over() -> bool:
            too_big = p.max_bytes is not None and used() > p.max_bytes
            too_full = p.min_free_bytes is not None and free() < p.min_free_bytes
            return too_big or too_full

        for category in ("raw", "measurements"):
            for item in [i for i in items if i.category == category]:
                if not over():
                    break
                delete(item, "size / free space limit")

        report.used_bytes = used()
        report.free_bytes = free()
        report.raw_paused = over()
        warn_size = p.max_bytes is not None and report.used_bytes >= p.warn_fraction * p.max_bytes
        report.warning = warn_size or report.raw_paused
        if report.raw_paused:
            report.messages.append("storage limits cannot be met: raw frame writing paused")
        elif warn_size:
            report.messages.append(f"storage at {report.used_fraction:.0%} of its limit")
        return report
