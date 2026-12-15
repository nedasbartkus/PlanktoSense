# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""PNG plots (matplotlib, Agg backend: no display needed).

Colours: one series = blue; two = blue, orange; camera channels B, G, R = blue, green, red,
also told apart by line style (solid, dashed, dotted) and labelled at the line end, so
identity never depends on colour alone. More series go into small multiples. This palette
passes colour-blind separation checks on white. One y axis per chart.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

BLUE, ORANGE = "#257de0", "#f47230"
SERIES = (BLUE, ORANGE)
CHANNEL_COLORS = {"B": "#257de0", "G": "#008a17", "R": "#ec4647"}
CHANNEL_STYLES = {"B": "-", "G": "--", "R": ":"}
INK, INK2 = "#191919", "#666666"
GRID, AXIS = "#e7e7e7", "#c2c2c2"
MARKER = 5  # points: >= 8 px at savefig.dpi 120

plt.rcParams.update(
    {
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "axes.edgecolor": AXIS,
        "axes.labelcolor": INK2,
        "axes.titlecolor": INK,
        "axes.titlesize": 11,
        "axes.labelsize": 9,
        "axes.grid": True,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "legend.fontsize": 8,
        "legend.frameon": False,
        "lines.linewidth": 1.5,
        "savefig.dpi": 120,
    }
)


def figure(title: str, xlabel: str, ylabel: str, size: tuple[float, float] = (8, 4.5)) -> Any:
    fig, ax = plt.subplots(figsize=size, layout="constrained")
    ax.set_title(title, loc="left")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    return fig, ax


def save(fig: Any, path: Path) -> Path:
    fig.savefig(path)
    plt.close(fig)
    return path


def series_style(label: str, index: int) -> dict[str, Any]:
    if label in CHANNEL_COLORS:
        return {"color": CHANNEL_COLORS[label], "linestyle": CHANNEL_STYLES[label]}
    return {"color": SERIES[index % len(SERIES)]}


def end_labels(ax: Any, x: Sequence[float], series: Mapping[str, Sequence[float]]) -> None:
    """Name each line at its last finite point (text in ink, not the series colour)."""
    for label, y in series.items():
        ys = np.asarray(y, float)
        finite = np.flatnonzero(np.isfinite(ys))
        if finite.size:
            i = finite[-1]
            ax.annotate(f" {label}", (x[i], ys[i]), color=INK2, fontsize=8, va="center")


def lines(
    path: Path,
    x: Sequence[float],
    series: Mapping[str, Sequence[float]],
    title: str,
    xlabel: str,
    ylabel: str,
    *,
    markers: bool = False,
    logx: bool = False,
    logy: bool = False,
    hlines: Mapping[str, float] | None = None,
    vlines: Mapping[str, float] | None = None,
) -> Path:
    """Up to 3-4 series on one axis; more belong in :func:`small_multiples`."""
    fig, ax = figure(title, xlabel, ylabel)
    for i, (label, y) in enumerate(series.items()):
        style = series_style(label, i)
        if markers:
            style |= {"marker": "o", "markersize": MARKER}
        ax.plot(x, y, label=label, **style)
    if logx:
        ax.set_xscale("log", base=2)
    if logy:
        ax.set_yscale("log")
    for label, value in (hlines or {}).items():
        ax.axhline(value, color=INK2, linewidth=0.8, linestyle="--")
        ax.annotate(
            f"{label} ",
            (1, value),
            xycoords=("axes fraction", "data"),
            ha="right",
            va="bottom",
            color=INK2,
            fontsize=8,
        )
    for label, value in (vlines or {}).items():
        ax.axvline(value, color=INK2, linewidth=0.8, linestyle="--")
        ax.annotate(
            f" {label}",
            (value, 1),
            xycoords=("data", "axes fraction"),
            va="top",
            color=INK2,
            fontsize=8,
        )
    if len(series) > 1:
        ax.legend(loc="best")
        end_labels(ax, x, series)
    return save(fig, path)


def small_multiples(
    path: Path,
    x: Sequence[float],
    series: Mapping[str, Sequence[float]],
    title: str,
    xlabel: str,
    ylabel: str,
    cols: int = 2,
    sharey: bool = False,
) -> Path:
    n = len(series)
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(
        rows,
        cols,
        figsize=(8, 2.2 * rows),
        layout="constrained",
        sharex=True,
        sharey=sharey,
        squeeze=False,
    )
    fig.suptitle(title, x=0.01, ha="left", color=INK, fontsize=11)
    for ax, (label, y) in zip(axes.flat, series.items(), strict=False):
        ax.plot(x, y, color=BLUE)
        ax.set_title(label, loc="left", fontsize=9)
    for ax in axes.flat[n:]:
        ax.set_visible(False)
    for ax in axes[-1]:
        ax.set_xlabel(xlabel)
    for ax in axes[:, 0]:
        ax.set_ylabel(ylabel)
    return save(fig, path)


def bars(
    path: Path,
    labels: Sequence[str],
    values: Sequence[float],
    title: str,
    xlabel: str,
    groups: Sequence[str] | None = None,
    reference: float | None = None,
    reference_label: str = "",
) -> Path:
    """Horizontal bars (one per label), coloured by group (max two groups), values printed.

    The group must also be part of each label, so colour is never the only cue.
    """
    group_names = list(dict.fromkeys(groups or ["_"] * len(labels)))
    colors = {g: SERIES[i % len(SERIES)] for i, g in enumerate(group_names)}
    fig, ax = figure(title, xlabel, "", size=(8, 0.35 * len(labels) + 1.2))
    y = np.arange(len(labels))[::-1]
    for g in group_names:
        idx = [i for i, gg in enumerate(groups or ["_"] * len(labels)) if gg == g]
        ax.barh(
            y[idx],
            [values[i] for i in idx],
            color=colors[g],
            height=0.6,
            label=None if g == "_" else g,
        )
    for yi, v in zip(y, values, strict=True):
        if np.isfinite(v):
            ax.annotate(f" {v:.3g}", (v, yi), va="center", color=INK2, fontsize=8)
    ax.set_yticks(y, labels)
    ax.grid(axis="y", visible=False)
    ax.set_axisbelow(True)  # gridlines behind the bars
    if reference is not None:
        ax.axvline(reference, color=INK2, linewidth=0.8, linestyle="--")
        ax.annotate(
            f" {reference_label}",
            (reference, 0),
            xycoords=("data", "axes fraction"),
            xytext=(0, -24),
            textcoords="offset points",
            va="top",
            color=INK2,
            fontsize=8,
        )
    # No legend: callers put the group in the bar label (e.g. "YUYV 1280x800").
    return save(fig, path)


def image(
    path: Path, img: np.ndarray, title: str, hspans: Mapping[str, tuple[int, int]] | None = None
) -> Path:
    """A camera frame (BGR uint8 or 2-D), optionally with horizontal row bands marked."""
    h, w = img.shape[:2]
    fig, ax = plt.subplots(figsize=(8, 8 * h / w + 0.6), layout="constrained")
    ax.set_title(title, loc="left")
    shown = img[..., ::-1] if img.ndim == 3 else img
    ax.imshow(shown, cmap=None if img.ndim == 3 else "gray", interpolation="nearest")
    ax.grid(False)
    for label, (a, b) in (hspans or {}).items():
        for r in (a, b):
            ax.axhline(r - 0.5, color="white", linewidth=0.8, linestyle="--")
        ax.annotate(f" {label}", (0, a), color="white", fontsize=8, va="bottom")
    return save(fig, path)
