"""Helpers for the PDF report (pdf_report_engine.py / pdf_generator.py); the
Word report uses the website's own word/jpkg.py.

- Section workbook (Physical_Risk_Report.xlsx): per-indicator report text.
  Each sheet is a building type. Each row is an indicator: its heading, a
  description, then "Impacts" and "Adaptation Options" lists, with markers where
  the engine puts its own tables and charts. The workbook stays the place where
  the business edits this text; the worker turns a row into a list of blocks the
  HTML template renders:

      ("heading", text) ("paragraph", text) ("label", text) ("bullets", [text])
      ("data", None)     annual / seasonal / monthly tables and charts
      ("score", None)    the indicator's risk score table
      ("index", None)    site information text (climate zone, elevation ...)
      ("page_break", None)

- Charts as inline SVG (crisp in the PDF, small in the zip).
- Satellite location maps from Esri World Imagery tiles. Replaces the old
  cartopy map: fetch the few 256 px tiles around the site, stitch them with
  Pillow and mark the site. Any failure returns None and the report is built
  without the map.
"""

from __future__ import annotations

import base64
import functools
import io
import logging
import math
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

if TYPE_CHECKING:
    from report_worker.engine.pdf_report_engine import Series

logger = logging.getLogger(__name__)


# ============================================================================
# Section workbook
# ============================================================================

ASSETS = Path(__file__).parent / "assets"
SECTION_WORKBOOK = ASSETS / "Physical_Risk_Report.xlsx"


def _is_set(value) -> bool:
    return str(value).strip() in ("1", "1.0", "True", "true")


@functools.lru_cache(maxsize=4)
def read_section_sheets(path: str = str(SECTION_WORKBOOK)) -> dict[str, dict[str, list[tuple[str, object]]]]:
    """{sheet: {indicator: [(column header, value), ...]}} without empty cells."""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheets: dict[str, dict[str, list[tuple[str, object]]]] = {}
    try:
        for ws in wb.worksheets:
            rows = ws.iter_rows(values_only=True)
            header = next(rows, None)
            if not header or header[0] != "Variable":
                continue
            table = {}
            for row in rows:
                if not row or not row[0]:
                    continue
                table[str(row[0]).strip()] = [
                    (str(header[i]), row[i])
                    for i in range(1, min(len(row), len(header)))
                    if header[i] is not None and row[i] not in (None, "")
                ]
            sheets[ws.title] = table
    finally:
        wb.close()
    return sheets


def building_types(path: str = str(SECTION_WORKBOOK)) -> list[str]:
    return list(read_section_sheets(path))


def section_items(building_type: str, path: str = str(SECTION_WORKBOOK)) -> dict[str, list[tuple[str, object]]]:
    """Rows for a building type. Sheet names are cut at 31 characters by Excel.

    An unknown building type gets the first sheet without its building-specific
    list items, so text written for one kind of building does not appear in
    another's report (same rule as the old engine).
    """
    sheets = read_section_sheets(path)
    if not sheets:
        return {}
    key = str(building_type).strip().lower()[:31]
    for name, table in sheets.items():
        if name.strip().lower() == key:
            return table

    generic = {}
    for vn, items in next(iter(sheets.values())).items():
        others = [t[vn] for t in sheets.values() if vn in t]
        kept = [it for it in items if "list" not in it[0].lower() or all(it in o for o in others)]
        out = []
        for i, (header, value) in enumerate(kept):
            if header == "Normal_bold":
                nxt = next((h for h, _ in kept[i + 1 :] if not h.startswith("%(")), None)
                if nxt in (None, "Normal_bold"):
                    continue
            out.append((header, value))
        generic[vn] = out
    return generic


def _lines(value) -> list[str]:
    return [line.strip() for line in str(value).replace("\r\n", "\n").split("\n") if line.strip()]


def section_blocks(
    indicator: str, items: list[tuple[str, object]] | None, keep_page_break: bool = False
) -> list[tuple[str, object]]:
    """Blocks for one indicator. Without workbook text, a plain data section.

    keep_page_break keeps a trailing page break (site information sections
    follow each other on the same pages, the Word report breaks after some)."""
    if not items:
        return [("heading", indicator), ("score", None), ("data", None)]

    blocks: list[tuple[str, object]] = []
    data_done = score_done = False
    for header, value in items:
        if header.startswith("%("):
            if not _is_set(value):
                continue
            name = header.split(" <<")[0][2:-2]
            if ".errorbar" in name or ".boxplot" in name:
                if not data_done:
                    blocks.append(("data", None))
                    data_done = True
            elif name.endswith((".score.table", ".score.text")):
                if not score_done:
                    blocks.append(("score", None))
                    score_done = True
            elif name == "placeholder.{vn}.text":
                blocks.append(("index", None))
            elif name == "placeholder.page_break":
                blocks.append(("page_break", None))
            continue
        if header.lower().startswith("heading"):
            blocks.append(("heading", str(value).strip()))
        elif header in ("icon", "png"):
            continue  # images referenced by the workbook are not shipped yet
        elif header == "Normal_bold":
            blocks.append(("label", str(value).strip()))
        elif "list" in header.lower():
            blocks.append(("bullets", _lines(value)))
        else:
            for line in _lines(value):
                blocks.append(("paragraph", line))

    if not any(kind == "heading" for kind, _ in blocks):
        blocks.insert(0, ("heading", indicator))
    # Drop a trailing page break: indicator sections already start on a new page.
    while not keep_page_break and blocks and blocks[-1][0] == "page_break":
        blocks.pop()
    return blocks


# ============================================================================
# Charts
# ============================================================================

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
            # Box plot of (p5, p50, p95) like the Word report (boxplot, whis=(0, 100)):
            # whiskers p5..p95, box between the quartiles of the three values.
            q1, q3 = (p5 + p50) / 2, (p50 + p95) / 2
            ax.vlines(pos, p5, p95, color="#444", linewidth=0.7, zorder=2)
            ax.hlines(p5, pos - bar_w * 0.2, pos + bar_w * 0.2, color="#444", linewidth=0.7, zorder=2)
            ax.hlines(p95, pos - bar_w * 0.2, pos + bar_w * 0.2, color="#444", linewidth=0.7, zorder=2)
            ax.bar(
                pos, q3 - q1, bottom=q1, width=bar_w * 0.75, color=color, edgecolor="#555", linewidth=0.5,
                label=label, zorder=3,
            )
            ax.hlines(p50, pos - bar_w * 0.37, pos + bar_w * 0.37, color="#333", linewidth=0.9, zorder=4)
        else:
            lower = np.clip(p50 - p5, 0, None)
            upper = np.clip(p95 - p50, 0, None)
            ax.bar(pos, p50, width=bar_w * 0.85, color=color, edgecolor="#555", linewidth=0.5, label=label)
            ax.errorbar(pos, p50, yerr=[lower, upper], fmt="none", ecolor="#444", elinewidth=0.7, capsize=1.5)

    ax.set_xticks(x)
    # 12 months need a smaller font to stay apart (as in the Word charts).
    ax.set_xticklabels(groups, rotation=0, fontsize=6 if len(groups) > 6 else None)
    ax.set_title(series.title)
    ax.set_xlabel(series.xlabel)
    ax.set_ylabel(series.ylabel)
    ax.grid(axis="y", linestyle="--", linewidth=0.4, alpha=0.7)
    ax.set_axisbelow(True)
    if series.kind == "change":
        ax.axhline(0, color="#777", linewidth=0.6)
    else:
        # Like the Word report: zoom in on the values instead of starting at 0.
        lows, highs = [], []
        for vals in series.values.values():
            for p5_, p50_, p95_ in vals.values():
                lows += [p5_, p50_]
                highs += [p95_, p50_]
        lo, hi = np.nanmin(lows) if lows else np.nan, np.nanmax(highs) if highs else np.nan
        if np.isfinite(lo) and np.isfinite(hi) and hi > lo and lo > 0:
            pad = (hi - lo) * 0.15
            ax.set_ylim(max(0, lo - pad), hi + pad)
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


# ============================================================================
# Satellite maps
# ============================================================================

TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
TILE = 256


def _pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    lat = max(min(lat, 85.0511), -85.0511)
    n = TILE * 2**zoom
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def satellite_map(
    lat: float,
    lon: float,
    zoom: int,
    width: int = 520,
    height: int = 360,
    client: httpx.Client | None = None,
) -> str | None:
    """PNG data URI of a width x height map centred on the site, or None."""
    try:
        from PIL import Image, ImageDraw

        cx, cy = _pixel(lat, lon, zoom)
        left, top = cx - width / 2, cy - height / 2
        tx0, ty0 = int(left // TILE), int(top // TILE)
        tx1, ty1 = int((left + width) // TILE), int((top + height) // TILE)
        n = 2**zoom
        canvas = Image.new("RGB", ((tx1 - tx0 + 1) * TILE, (ty1 - ty0 + 1) * TILE), "#E8EEF2")
        own_client = client is None
        client = client or httpx.Client(timeout=15, headers={"User-Agent": "report-worker"})
        try:
            for tx in range(tx0, tx1 + 1):
                for ty in range(ty0, ty1 + 1):
                    if not 0 <= ty < n:
                        continue
                    r = client.get(TILE_URL.format(z=zoom, y=ty, x=tx % n))
                    r.raise_for_status()
                    tile = Image.open(io.BytesIO(r.content)).convert("RGB")
                    canvas.paste(tile, ((tx - tx0) * TILE, (ty - ty0) * TILE))
        finally:
            if own_client:
                client.close()

        ox, oy = left - tx0 * TILE, top - ty0 * TILE
        img = canvas.crop((int(ox), int(oy), int(ox) + width, int(oy) + height))
        draw = ImageDraw.Draw(img)
        r = 9
        draw.ellipse(
            (width / 2 - r, height / 2 - r, width / 2 + r, height / 2 + r), fill="#E53935", outline="white", width=3
        )
        out = io.BytesIO()
        img.save(out, format="PNG")
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    except Exception as exc:
        logger.warning("Base map unavailable for %s,%s (zoom %s): %s", lat, lon, zoom, exc)
        return None
