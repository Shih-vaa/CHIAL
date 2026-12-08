"""Workbook access: formulas + cached values side by side, with an on-disk cache.

openpyxl needs two loads (data_only False/True) to see both the formula and the
value Excel last saved. That takes ~30-60 s on the dues workbook, so the parsed
cells are cached by file hash and a re-import of the same file is instant.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import pickle
import re
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter, column_index_from_string

CACHE_DIR = Path(os.environ.get("CHIAL_CACHE_DIR", Path(__file__).resolve().parents[2] / ".cache"))


@dataclass
class SheetData:
    name: str
    cells: dict  # (row, col) -> (raw, value)
    merged: list  # [(r0, c0, r1, c1)]
    max_row: int
    max_col: int
    state: str = "visible"
    _merge_index: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self._merge_index = {}
        for (r0, c0, r1, c1) in self.merged:
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    if (r, c) != (r0, c0):
                        self._merge_index[(r, c)] = (r0, c0)

    def raw(self, r, c):
        return self.cells.get((r, c), (None, None))[0]

    def val(self, r, c):
        return self.cells.get((r, c), (None, None))[1]

    def has(self, r, c):
        return (r, c) in self.cells

    def val_merged(self, r, c):
        """Value, resolving a cell hidden inside a merged range to the top-left cell."""
        if (r, c) in self.cells:
            return self.cells[(r, c)][1]
        tl = self._merge_index.get((r, c))
        return self.cells.get(tl, (None, None))[1] if tl else None

    def is_merge_child(self, r, c):
        return (r, c) in self._merge_index

    def addr(self, r, c):
        return f"{get_column_letter(c)}{r}"


def file_sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_sheets(path, include_hidden: bool = False, use_cache: bool = True) -> dict[str, SheetData]:
    """Load every visible sheet (formula + cached value per cell)."""
    path = Path(path)
    sha = file_sha256(path)
    cache_file = CACHE_DIR / f"{sha}{'-all' if include_hidden else ''}.pkl"
    if use_cache and cache_file.exists():
        with open(cache_file, "rb") as fh:
            return pickle.load(fh)

    wf = openpyxl.load_workbook(path, data_only=False)
    wv = openpyxl.load_workbook(path, data_only=True)
    out: dict[str, SheetData] = {}
    for ws in wf.worksheets:
        if ws.sheet_state != "visible" and not include_hidden:
            continue
        sv = wv[ws.title]
        cells = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None:
                    cells[(c.row, c.column)] = (c.value, sv.cell(c.row, c.column).value)
        merged = [(m.min_row, m.min_col, m.max_row, m.max_col) for m in ws.merged_cells.ranges]
        out[ws.title] = SheetData(ws.title, cells, merged, ws.max_row, ws.max_column, ws.sheet_state)
    wf.close(); wv.close()
    if use_cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(cache_file, "wb") as fh:
            pickle.dump(out, fh)
    return out


# ----------------------------------------------------------------- value helpers

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_PATTERNS = [
    (re.compile(r"^\s*(\d{1,2})[-/. ]([A-Za-z]{3,9})[-/. ,]+(\d{4})\s*$"), "dMy"),
    (re.compile(r"^\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s*$"), "dmy"),
    (re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})"), "ymd"),
]


def to_date(v):
    """Return (date | None, was_text). Handles datetimes, Excel serials and text dates."""
    if v is None or v == "":
        return None, False
    if isinstance(v, dt.datetime):
        return v.date(), False
    if isinstance(v, dt.date):
        return v, False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 20000 < v < 80000:
            return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))), False
        return None, False
    if isinstance(v, str):
        for pat, kind in _DATE_PATTERNS:
            m = pat.match(v)
            if not m:
                continue
            try:
                if kind == "dMy":
                    mon = _MONTHS.get(m.group(2)[:3].lower())
                    if mon:
                        return dt.date(int(m.group(3)), mon, int(m.group(1))), True
                elif kind == "dmy":
                    return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))), True
                else:
                    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
            except ValueError:
                return None, True
    return None, False


def to_num(v):
    """Numeric value or None. Strings that look like numbers are accepted."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.replace(",", "").strip()
        if re.fullmatch(r"-?\d+(\.\d+)?", s):
            return float(s)
    return None


def is_formula(raw) -> bool:
    return isinstance(raw, str) and raw.startswith("=")


def norm_label(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower() if s is not None else ""


def norm_name(s: str) -> str:
    """Normalised party/alias key: upper-case, punctuation and company suffix noise removed."""
    s = re.sub(r"&amp;", "&", str(s or ""))
    s = re.sub(r"\bM\s*/+\s*S\b\.?", " ", s, flags=re.I)          # 'M/s', 'M//s'
    s = re.sub(r"[^A-Za-z0-9& ]+", " ", s).upper()
    s = re.sub(r"\b(PRIVATE|PVT|LIMITED|LTD|THE|M/S|MS|CO|COMPANY|CORPORATION|CORP)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def col_idx(letter: str) -> int:
    return column_index_from_string(letter)


def col_letter(idx: int) -> str:
    return get_column_letter(idx)
