"""Charts as inline SVG (crisp in the PDF, small in the zip)."""

from __future__ import annotations

import io
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from report_worker.reports.physical_risk.analysis import Series

plt.rcParams.update(
    {
        "font.family": ["Lato", "DejaVu Sans", "sans-serif"],
        "font.size": 8,
        "axes.titlesize": 9,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "svg.fonttype": "path",
    }
)

# Baseline grey, then low -> high emission scenarios (the old engine's colours).
SERIES_COLORS = ["#DAF7A6", "#FFC300", "#FF5733", "#C70039", "#900C3F"]
BASELINE_COLOR = "#B0B7C3"


def _color(label: str, index: int) -> str:
    if label == "Baseline":
        return BASELINE_COLOR
    return SERIES_COLORS[index % len(SERIES_COLORS)]


def render_series(series: Series, width_in: float = 3.4, height_in: float = 2.3) -> str:
    labels = list(series.values)
    groups = series.groups
    n = max(1, len(labels))
    x = np.arange(len(groups))
    bar_w = 0.8 / n

    fig, ax = plt.subplots(figsize=(width_in, height_in))
    color_index = 0
    for i, label in enumerate(labels):
        vals = series.values[label]
        p5 = np.array([vals.get(g, (math.nan,) * 3)[0] for g in groups], dtype=float)
        p50 = np.array([vals.get(g, (math.nan,) * 3)[1] for g in groups], dtype=float)
        p95 = np.array([vals.get(g, (math.nan,) * 3)[2] for g in groups], dtype=float)
        color = _color(label, color_index)
        if label != "Baseline":
            color_index += 1
        pos = x - 0.4 + bar_w * (i + 0.5)
        if series.kind == "change":
            # floating bar from the 5th to the 95th percentile, line at the median
            ax.bar(
                pos, p95 - p5, bottom=p5, width=bar_w * 0.85, color=color, edgecolor="#555", linewidth=0.5, label=label
            )
            ax.hlines(p50, pos - bar_w * 0.42, pos + bar_w * 0.42, color="#333", linewidth=1)
        else:
            lower = np.clip(p50 - p5, 0, None)
            upper = np.clip(p95 - p50, 0, None)
            ax.bar(pos, p50, width=bar_w * 0.85, color=color, edgecolor="#555", linewidth=0.5, label=label)
            ax.errorbar(pos, p50, yerr=[lower, upper], fmt="none", ecolor="#444", elinewidth=0.7, capsize=1.5)

    ax.set_xticks(x)
    ax.set_xticklabels(groups, rotation=0)
    ax.set_title(series.title)
    ax.set_xlabel(series.xlabel)
    ax.set_ylabel(series.ylabel)
    ax.grid(axis="y", linestyle="--", linewidth=0.4, alpha=0.7)
    ax.set_axisbelow(True)
    if series.kind == "change":
        ax.axhline(0, color="#777", linewidth=0.6)
    ax.legend(
        fontsize=6.5,
        ncol=min(n, 4),
        loc="upper center",
        bbox_to_anchor=(0.5, -0.25),
        frameon=False,
    )
    fig.tight_layout()

    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    plt.close(fig)
    svg = buf.getvalue()
    return svg[svg.find("<svg") :]
