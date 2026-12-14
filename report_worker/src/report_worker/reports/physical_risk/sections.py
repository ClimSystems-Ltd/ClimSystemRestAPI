"""Per-indicator report text from the section workbook (Physical_Risk_Report.xlsx).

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
"""

from __future__ import annotations

import functools
from pathlib import Path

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


def section_blocks(indicator: str, items: list[tuple[str, object]] | None) -> list[tuple[str, object]]:
    """Blocks for one indicator. Without workbook text, a plain data section."""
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
    # Drop a trailing page break: sections already start on a new page.
    while blocks and blocks[-1][0] == "page_break":
        blocks.pop()
    return blocks
