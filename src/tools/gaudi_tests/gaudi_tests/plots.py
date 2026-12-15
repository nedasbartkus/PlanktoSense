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
import matplotlib.ticker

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


def _minor_log_label(v: float, _pos: int) -> str:
    """Plain label for the 2 and 5 minor ticks of a log axis, none for the others."""
    if v <= 0:
        return ""
    lead = round(v / 10 ** np.floor(np.log10(v)))
    return f"{v:g}" if lead in (2, 5) else ""


def _log_y(ax: Any) -> None:
    """Log y axis, unless nothing positive is plotted (e.g. every point saturated)."""
    ys = [np.asarray(line.get_ydata(), float) for line in ax.get_lines()]
    if any(np.any(np.isfinite(y) & (y > 0)) for y in ys):
        ax.set_yscale("log")
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _p: f"{v:g}"))
        ax.yaxis.set_minor_formatter(matplotlib.ticker.FuncFormatter(_minor_log_label))


def end_labels(ax: Any, x: Sequence[float], series: Mapping[str, Sequence[float]]) -> None:
    """Name each line at its last finite point (text in ink, not the series colour), nudged
    apart vertically so that labels of lines ending close together do not overlap."""
    ax.autoscale_view()
    to_axes = ax.transAxes.inverted()
    ends = []
    for label, y in series.items():
        ys = np.asarray(y, float)
        finite = np.flatnonzero(np.isfinite(ys))
        if finite.size:
            i = finite[-1]
            _, fy = to_axes.transform(ax.transData.transform((x[i], ys[i])))
            ends.append([fy, label, x[i]])
    ends.sort()
    for k in range(1, len(ends)):  # at least 5 % of the axes height between labels
        ends[k][0] = max(ends[k][0], ends[k - 1][0] + 0.05)
    for fy, label, xi in ends:
        ax.annotate(
            f" {label}",
            (xi, fy),
            xycoords=("data", "axes fraction"),
            color=INK2,
            fontsize=8,
            va="center",
        )


def _log_x(ax: Any, x: Sequence[float]) -> None:
    """Log2 x axis labelled with the actual x values (e.g. exposures), not 2^n."""
    ax.set_xscale("log", base=2)
    xs = sorted({float(v) for v in x if np.isfinite(v) and v > 0})
    if 0 < len(xs) <= 12:
        ax.set_xticks(xs, [f"{v:g}" for v in xs])
        ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())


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
        _log_x(ax, x)
    if logy:
        _log_y(ax)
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
    for k, (label, value) in enumerate((vlines or {}).items()):
        ax.axvline(value, color=INK2, linewidth=0.8, linestyle="--")
        ax.annotate(  # staggered so that neighbouring labels do not collide
            f" {label}",
            (value, 1 - 0.06 * k),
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
    panels: Mapping[str, Sequence[float] | Mapping[str, Sequence[float]]],
    title: str,
    xlabel: str,
    ylabel: str,
    cols: int = 2,
    sharey: bool = False,
    logx: bool = False,
    logy: bool = False,
    markers: bool = False,
    span: tuple[float, float] | None = None,
) -> Path:
    """One panel per entry; a panel is one series or a mapping of up to 3 series (e.g. the
    B, G, R channels, told apart by colour, line style and an end label). ``span`` shades an
    x range in every panel."""
    n = len(panels)
    cols = min(cols, n)
    rows = (n + cols - 1) // cols
    fig, axes = plt.subplots(
        rows,
        cols,
        figsize=(8, 2.4 * rows + 0.5),
        layout="constrained",
        sharex=True,
        sharey=sharey,
        squeeze=False,
    )
    fig.suptitle(title, x=0.01, ha="left", color=INK, fontsize=11)
    for ax, (label, content) in zip(axes.flat, panels.items(), strict=False):
        series = content if isinstance(content, Mapping) else {"": content}
        for i, (name, y) in enumerate(series.items()):
            style = series_style(name, i) if name else {"color": BLUE}
            if markers:
                style |= {"marker": "o", "markersize": MARKER}
            ax.plot(x, y, label=name or None, **style)
        if span is not None:
            ax.axvspan(*span, color=GRID, alpha=0.6, linewidth=0)
        if logx:
            _log_x(ax, x)
        if logy:
            _log_y(ax)
        if len(series) > 1:
            end_labels(ax, x, series)  # after the scales: positions are in axes fractions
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


def calibration(
    path: Path,
    x: Sequence[float],
    fit: Sequence[float],
    points: Sequence[tuple[float, float, str]],
    title: str,
    xlabel: str,
    ylabel: str,
    span: tuple[float, float] | None = None,
) -> Path:
    """A fitted curve (line) with the points it was fitted to (markers, labelled in ink);
    ``span`` shades a range of x (e.g. the main spectrum columns)."""
    fig, ax = figure(title, xlabel, ylabel)
    if span is not None:
        ax.axvspan(*span, color=GRID, alpha=0.6, lw=0, label="main spectrum")
    ax.plot(x, fit, color=BLUE, label="fit")
    px = [p[0] for p in points]
    nm = [p[1] for p in points]
    ax.plot(
        px,
        nm,
        "o",
        color=ORANGE,
        markersize=MARKER + 1,
        markeredgecolor="white",
        markeredgewidth=1.5,
        label="points",
    )
    for p, w, label in points:
        ax.annotate(
            label, (p, w), textcoords="offset points", xytext=(6, -10), fontsize=8, color=INK2
        )
    ax.legend(loc="upper left")
    return save(fig, path)
