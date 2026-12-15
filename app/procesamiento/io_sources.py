from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any

from .rules import EXPECTED_HEADERS, TEXT_COLUMNS, normalize_key


def _numeric_to_operational_text(value: Any) -> str:
    """Fast lossless-enough text conversion for General-format operational cells.

    For integer-looking Excel doubles within the exact integer range, avoid the
    trailing `.0`. Non-integers use Python's shortest round-trip representation.
    Fixed-width identifiers are padded from the workbook's number format.
    """
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return str(int(value))
        return str(value)
    return str(value)


def _find_header_index(data: list[list[Any]]) -> int:
    expected = {normalize_key(h) for h in EXPECTED_HEADERS}
    best_idx = None
    best_score = -1
    for idx, row in enumerate(data[:10]):
        keys = {normalize_key(v) for v in row if v not in (None, "")}
        score = len(keys & expected)
        if score > best_score:
            best_score = score
            best_idx = idx
    if best_idx is None or best_score < 4:
        raise ValueError("No pude identificar de forma confiable la fila de encabezados.")
    return best_idx


def _read_text_with_fallbacks(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="latin1", errors="replace")


def read_csv_file(path: Path) -> tuple[list[str], list[list[Any]]]:
    text = _read_text_with_fallbacks(path)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
        dialect = type("D", (csv.excel,), {"delimiter": delimiter})
    rows = list(csv.reader(io.StringIO(text, newline=""), dialect=dialect))
    return _find_header_and_rows(rows)


def _find_header_and_rows(data: list[list[Any]]) -> tuple[list[str], list[list[Any]]]:
    best_idx = _find_header_index(data)
    headers = [str(v).strip() if v is not None else "" for v in data[best_idx]]
    rows = data[best_idx + 1 :]
    # Ignore completely empty trailing rows.
    while rows and all(v in (None, "") for v in rows[-1]):
        rows.pop()
    return headers, rows


def read_spreadsheet_portable(path: Path) -> tuple[list[str], list[list[Any]]]:
    """Read XLS/XLSX locally without Excel, retaining operational text."""
    import re
    if path.suffix.lower() == '.xls':
        import xlrd
        book = xlrd.open_workbook(str(path), formatting_info=True)
        try:
            sheet = book.sheet_by_index(0)
            data, formats = [], []
            for i in range(sheet.nrows):
                row, fmts = [], []
                for cell in sheet.row(i):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, book.datemode)
                    row.append(value)
                    xf = book.xf_list[cell.xf_index] if cell.xf_index is not None else None
                    fmt = book.format_map.get(xf.format_key) if xf else None
                    fmts.append(fmt.format_str if fmt else '')
                data.append(row); formats.append(fmts)
        finally:
            book.release_resources()
    else:
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            data, formats = [], []
            for row in book.worksheets[0].iter_rows():
                data.append([cell.value for cell in row]); formats.append([getattr(cell, 'number_format', '') for cell in row])
        finally:
            book.close()
    header_idx = _find_header_index(data)
    text_keys = {normalize_key(h) for h in TEXT_COLUMNS | {'Remito'}}
    for c, name in enumerate(data[header_idx]):
        if normalize_key(name) not in text_keys:
            continue
        for i in range(header_idx + 1, len(data)):
            value = data[i][c]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                text = _numeric_to_operational_text(value)
                fmt = formats[i][c] or ''
                if re.fullmatch(r'0+', fmt) and text.isdigit():
                    text = text.zfill(len(fmt))
                data[i][c] = text
    return _find_header_and_rows(data)


def rows_to_dicts(headers: list[str], rows: list[list[Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    normalized_source: dict[str, int] = {}
    duplicates: list[str] = []
    for i, h in enumerate(headers):
        k = normalize_key(h)
        if not k:
            continue
        if k in normalized_source:
            duplicates.append(h)
        else:
            normalized_source[k] = i

    # Los encabezados no cambian entre filas de este archivo.
    column_map = [(expected, normalized_source.get(normalize_key(expected))) for expected in EXPECTED_HEADERS]
    mapped: list[dict[str, Any]] = []
    for raw in rows:
        if all(v in (None, "") for v in raw):
            continue
        item = {}
        for expected, idx in column_map:
            item[expected] = raw[idx] if idx is not None and idx < len(raw) else None
        mapped.append(item)
    return mapped, duplicates
