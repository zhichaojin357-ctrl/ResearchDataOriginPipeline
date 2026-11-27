"""Shared constants, result models, and low-level helpers for Origin operations."""
from __future__ import annotations

import csv
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.origin.text_format import origin_chemical_subscripts


PLOT_TYPES = {
    "line": 200,
    "scatter": 201,
    "line+symbol": 202,
    "column": 203,
    "bar": 204,
    "area": 205,
    "histogram": 206,
    "box": 207,
    "contour": 208,
    "3d_scatter": 209,
    "3d_surface": 210,
    "pie": 212,
    "bubble": 228,
}

EXPORT_FORMATS = {
    "png": "png",
    "jpg": "jpg",
    "jpeg": "jpg",
    "tif": "tif",
    "tiff": "tif",
    "bmp": "bmp",
    "emf": "emf",
    "eps": "eps",
    "pdf": "pdf",
    "svg": "svg",
}

RASTER_EXPORT_FORMATS = frozenset({"bmp", "jpg", "png", "tif"})

MIN_EXPORT_DPI = 72

MAX_EXPORT_DPI = 1200

ORIGIN_XML_STYLE_CLIPBOARD_FORMAT = "Origin XML Style"

THEME_APPLY_PAGE = 2

COLOR_MAP = {
    "black": 1,
    "red": 2,
    "green": 3,
    "blue": 4,
    "cyan": 5,
    "magenta": 6,
    "yellow": 7,
    "orange": 19,
    "purple": 13,
    "gray": 8,
    "grey": 8,
}

SYMBOL_SHAPES = {
    1: 2,
    2: 3,
    3: 1,
    4: 4,
    5: 5,
    6: 6,
}

PLOT_FORMAT_OPTION_MAP = {
    "color": "c",
    "line_color": "cl",
    "line_width": "w",
    "line_style": "d",
    "connect": "l",
    "fill_enabled": "pf",
    "fill_mode": "pfv",
    "fill_above_color": "pfb",
    "fill_below_color": "p2fb",
    "fill_above_pattern_color": "pfc",
    "fill_below_pattern_color": "p2fc",
    "fill_above_pattern": "pfp",
    "fill_below_pattern": "p2fp",
    "fill_transparency": "paaf",
    "vertical_drop_lines": "lv",
    "vertical_drop_line_color": "lvc",
    "vertical_drop_line_style": "lvs",
    "vertical_drop_line_width": "lvw",
}

@dataclass(frozen=True)
class OperationResult:
    ok: bool
    message: str
    payload: dict[str, Any] = field(default_factory=dict)

def _plotxy_data_reference(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    *,
    y_error_col: int = 0,
    row_from: int = 0,
    row_to: int = 0,
) -> str:
    columns = [int(x_col), int(y_col)]
    if y_error_col > 0:
        columns.append(int(y_error_col))
    if row_from >= 1 and row_to >= row_from:
        body = ",".join(f"{column}[{row_from}:{row_to}]" for column in columns)
    else:
        body = ",".join(str(column) for column in columns)
    return f"[{data_book}]{data_sheet}!({body})"

def quote_labtalk(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')

def quote_origin_text(value: object) -> str:
    return quote_labtalk(origin_chemical_subscripts(value))

def quote_origin_markup(value: object) -> str:
    """Escape a LabTalk string without doubling Origin rich-text markup."""

    return str(value or "").replace('"', '\\"').replace("\r", " ").replace("\n", " ")

def to_origin_path(path: str | Path) -> str:
    return str(path).replace("\\", "/")

def safe_origin_name(value: str, default: str = "Page") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    if not cleaned:
        cleaned = default
    if cleaned[0].isdigit():
        cleaned = f"{default}_{cleaned}"
    return cleaned[:24]

def visible_origin_label(value: str | Path, default: str = "Data") -> str:
    text = str(value).replace("\\", "/").strip()
    if "/" in text:
        text = text.rstrip("/").split("/")[-1]
    return text or default

def normalize_export_path(file_path: str | Path, export_format: str = "png") -> tuple[Path, str]:
    output = Path(file_path)
    requested_format = (export_format or "png").strip().lower().lstrip(".")
    suffix_format = output.suffix.lower().lstrip(".")
    resolved_format = EXPORT_FORMATS.get(suffix_format) or EXPORT_FORMATS.get(requested_format)
    if resolved_format is None:
        supported = ", ".join(sorted(EXPORT_FORMATS))
        raise ValueError(f"Unsupported export format {export_format!r}. Supported: {supported}")
    if not output.suffix or EXPORT_FORMATS.get(suffix_format) != resolved_format:
        output = output.with_suffix(f".{resolved_format}")
    return output, resolved_format

def _parse_csv(path: Path, delimiter: str = ",") -> tuple[list[str], list[list[float]]]:
    actual_delimiter = "\t" if delimiter in {"\\t", "\t"} else delimiter
    if len(actual_delimiter) != 1:
        raise ValueError(f"delimiter must be a single character, got {delimiter!r}")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [row for row in csv.reader(handle, delimiter=actual_delimiter) if any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError(f"no data rows found in {path}")
    width = len(rows[0])
    if width == 0 or any(len(row) != width for row in rows):
        raise ValueError("ragged CSV rows are not supported")
    header: list[str] = []
    data_rows = rows
    try:
        [[float(cell) if cell.strip() else math.nan for cell in row] for row in rows]
    except ValueError:
        header = [cell.strip() for cell in rows[0]]
        data_rows = rows[1:]
    if not data_rows:
        raise ValueError(f"no numeric data rows found in {path}")
    numeric_rows = [[float(cell) if cell.strip() else math.nan for cell in row] for row in data_rows]
    columns = [[row[index] for row in numeric_rows] for index in range(width)]
    return header, columns

def _wait_for_file(path: Path, timeout_seconds: float = 8.0) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if path.exists() and path.stat().st_size > 0:
            return True
        time.sleep(0.25)
    return path.exists() and path.stat().st_size > 0

def _read_origin_xml_style_clipboard(timeout_seconds: float = 8.0) -> bytes | None:
    try:
        import win32clipboard
    except ImportError:
        return None

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        opened = False
        try:
            win32clipboard.OpenClipboard()
            opened = True
            fmt = 0
            while True:
                fmt = win32clipboard.EnumClipboardFormats(fmt)
                if fmt == 0:
                    break
                try:
                    name = win32clipboard.GetClipboardFormatName(fmt)
                except Exception:
                    continue
                if name != ORIGIN_XML_STYLE_CLIPBOARD_FORMAT:
                    continue
                data = win32clipboard.GetClipboardData(fmt)
                if isinstance(data, bytes):
                    return data
                if isinstance(data, str):
                    return data.encode("utf-8")
                return bytes(data)
        except Exception:
            time.sleep(0.2)
        finally:
            if opened:
                try:
                    win32clipboard.CloseClipboard()
                except Exception:
                    pass
    return None
