"""Load CSV / Excel files into the project's DuckDB database as raw all-text tables.

- CSV: encoding + delimiter detection, transcoding to UTF-8 when needed (streamed, so
  file size is not limited by memory), then loaded by DuckDB's CSV reader.
- Excel (.xlsx / .xls): every non-empty sheet becomes a table.

Every raw table gets a `__row_id` column (1-based position in the source) so any issue
can be traced back to its original row.
"""

from __future__ import annotations

import duckdb

import codecs
import csv
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from charset_normalizer import from_bytes

from app.engine.db import qi, raw_table
from app.engine.storage import Project

SAMPLE_BYTES = 1 << 20  # 1 MiB
CSV_EXT = {".csv", ".txt", ".tsv"}
EXCEL_EXT = {".xlsx", ".xlsm", ".xls"}
SQLITE_EXT = {".db", ".sqlite", ".sqlite3"}


class IngestError(ValueError):
    pass


@dataclass
class TableSource:
    table: str
    file: str
    sheet: str | None
    encoding: str | None
    delimiter: str | None
    rows: int
    columns: list[str]


# ------------------------------------------------------------------ detection


def detect_encoding(path: Path) -> str:
    raw = path.open("rb").read(SAMPLE_BYTES)
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    try:
        codecs.getincrementaldecoder("utf-8")().decode(raw, final=False)
        return "utf-8"
    except UnicodeDecodeError:
        pass
    # Arabic legacy files are almost always Windows-1256.
    try:
        text = raw.decode("cp1256")
        arabic = sum("؀" <= ch <= "ۿ" for ch in text)
        letters = sum(ch.isalpha() for ch in text) or 1
        if arabic / letters > 0.2:
            return "cp1256"
    except UnicodeDecodeError:
        pass
    best = from_bytes(raw).best()
    if best is None:
        raise IngestError("could not detect the file's text encoding")
    return best.encoding


def detect_delimiter(sample: str) -> str:
    lines = [ln for ln in sample.splitlines()[:50] if ln.strip()]
    if not lines:
        raise IngestError("the file is empty")
    try:
        return csv.Sniffer().sniff("\n".join(lines), delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: sum(ln.count(d) for ln in lines) for d in ",;\t|"}
        return max(counts, key=counts.get) if max(counts.values()) else ","


# ---------------------------------------------------------------------- names


def safe_table_name(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^\w]+", "_", name.strip(), flags=re.UNICODE).strip("_").lower() or "table"
    if base[0].isdigit():
        base = "t_" + base
    candidate, i = base, 2
    while candidate in taken:
        candidate, i = f"{base}_{i}", i + 1
    taken.add(candidate)
    return candidate


def _clean_headers(cols: list) -> list[str]:
    out, seen = [], set()
    for i, c in enumerate(cols, 1):
        name = re.sub(r"\s+", " ", str(c if c is not None else "")).strip()
        if not name or name.lower().startswith("unnamed:"):
            name = f"column_{i}"
        base, k = name, 2
        while name in seen or name == "__row_id":
            name, k = f"{base}_{k}", k + 1
        seen.add(name)
        out.append(name)
    return out


# ---------------------------------------------------------------------- loaders


def _load_csv(con, project: Project, path: Path, table: str) -> TableSource:
    encoding = detect_encoding(path)
    with path.open("r", encoding=encoding, errors="strict", newline="") as f:
        sample = f.read(SAMPLE_BYTES // 2)
    delimiter = detect_delimiter(sample)

    target = project.work_dir / f"{table}.utf8.csv"
    if encoding == "utf-8":
        shutil.copyfile(path, target)
    else:  # stream-transcode to UTF-8 without loading the file in memory
        with path.open("r", encoding=encoding, newline="") as src, target.open("w", encoding="utf-8", newline="") as dst:
            shutil.copyfileobj(src, dst, length=SAMPLE_BYTES)

    path_lit = str(target).replace("'", "''")
    opts = (f"all_varchar = true, header = true, delim = '{delimiter}', quote = '\"', escape = '\"', "
            f"null_padding = true, strict_mode = false, normalize_names = false")
    sql = f"CREATE OR REPLACE TABLE {qi(raw_table(table))} AS SELECT row_number() OVER () AS __row_id, * FROM read_csv('{path_lit}', {{}})"
    try:
        con.execute(sql.format(opts))
    except duckdb.Error as exc:  # e.g. quoted values spanning several lines: needs the sequential reader
        if "parallel" not in str(exc):
            raise
        con.execute(sql.format(opts + ", parallel = false"))
    _normalize_columns(con, raw_table(table))
    return _describe(con, table, path.name, None, encoding, delimiter)


def _cell_to_text(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _load_excel(con, path: Path, taken: set[str], many_files: bool) -> list[TableSource]:
    try:
        sheets = pd.read_excel(path, sheet_name=None, dtype=object, header=0)
    except Exception as exc:  # corrupt / password-protected / macro files
        raise IngestError(f"could not read Excel file {path.name}: {exc}") from None
    out = []
    for sheet, df in sheets.items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.empty:
            continue
        df.columns = _clean_headers(list(df.columns))
        df = df.map(_cell_to_text).astype(object)
        # One sheet -> named after the file; several sheets -> named after each sheet
        # (prefixed with the file name when several files are uploaded together).
        if len(sheets) == 1:
            name = path.stem
        else:
            name = f"{path.stem}_{sheet}" if many_files else str(sheet)
        table = safe_table_name(name, taken)
        con.register("__xl", df)
        cols = ", ".join(f"CAST({qi(c)} AS VARCHAR) AS {qi(c)}" for c in df.columns)
        con.execute(
            f"CREATE OR REPLACE TABLE {qi(raw_table(table))} AS "
            f"SELECT row_number() OVER () AS __row_id, {cols} FROM __xl"
        )
        con.unregister("__xl")
        out.append(_describe(con, table, path.name, str(sheet), None, None))
    if not out:
        raise IngestError(f"{path.name} has no data")
    return out


def _normalize_columns(con, table: str) -> None:
    cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
        [table]).fetchall()][1:]
    for old, new in zip(cols, _clean_headers(cols)):
        if old != new:
            con.execute(f"ALTER TABLE {qi(table)} RENAME COLUMN {qi(old)} TO {qi(new)}")


def _describe(con, table, file, sheet, encoding, delimiter) -> TableSource:
    rows = con.execute(f"SELECT count(*) FROM {qi(raw_table(table))}").fetchone()[0]
    cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
        [raw_table(table)]).fetchall() if r[0] != "__row_id"]
    if rows == 0:
        raise IngestError(f"{file}{' / ' + sheet if sheet else ''} has no data rows")
    return TableSource(table, file, sheet, encoding, delimiter, rows, cols)


def _load_sqlite(con, project: Project, path: Path, taken: set[str]) -> list[TableSource]:
    """A SQLite database file (an export of an application's data): every table becomes a table here. The file
    is opened read-only, each table is streamed to a CSV next to it and loaded like any CSV (same typing rules)."""
    import csv
    import sqlite3
    try:
        db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                          "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    except sqlite3.DatabaseError as exc:
        raise IngestError(f"{path.name} is not a readable SQLite database: {exc}") from None
    out = []
    try:
        for name in names:
            cur = db.execute(f'SELECT * FROM "{name.replace(chr(34), chr(34) * 2)}"')
            header = [d[0] for d in cur.description]
            tmp = path.parent / f"{path.stem}__{safe_table_name(name, set())}.csv"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(header)
                n = 0
                while rows := cur.fetchmany(50000):
                    w.writerows([[_cell_to_text(v) if v is not None else "" for v in r] for r in rows])
                    n += len(rows)
            if n == 0:
                tmp.unlink(missing_ok=True)
                continue
            src = _load_csv(con, project, tmp, safe_table_name(name, taken))
            out.append(TableSource(src.table, path.name, name, src.encoding, src.delimiter, src.rows, src.columns))
    finally:
        db.close()
    if not out:
        raise IngestError(f"{path.name} has no tables with data")
    return out


def ingest_files(con, project: Project, paths: list[Path]) -> list[TableSource]:
    taken: set[str] = set()
    sources: list[TableSource] = []
    for path in map(Path, paths):
        ext = path.suffix.lower()
        if ext in CSV_EXT:
            sources.append(_load_csv(con, project, path, safe_table_name(path.stem, taken)))
        elif ext in EXCEL_EXT:
            if ext == ".xlsm":
                raise IngestError(f"{path.name}: macro-enabled Excel files are not accepted")
            sources.extend(_load_excel(con, path, taken, many_files=len(paths) > 1))
        elif ext in SQLITE_EXT:
            sources.extend(_load_sqlite(con, project, path, taken))
        else:
            raise IngestError(f"{path.name}: unsupported file type (use CSV, Excel or a SQLite database)")
    return sources


def sources_to_dict(sources: list[TableSource]) -> list[dict]:
    return [asdict(s) for s in sources]
