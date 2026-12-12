"""Benchmark framework: synthetic datasets with known errors, known KPI values and known chat answers.

A domain generator builds clean pandas tables, injects errors through `Errors` (which records the
truth), and declares:
  - facts:     numbers the analysis should compute (matched against the verified KPIs)
  - questions: chat questions with their expected answers (graded like scripts/chat_eval.py)
Every expected value is computed by hand in pandas on `clean()` = the data minus the rows the
platform's policy excludes (critical errors and duplicate copies), independent of the platform's
spec engine. Files are written in varied formats (encodings, separators, Excel sheets, date
formats, Arabic-Indic digits) to exercise ingestion.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

# same policy as the platform: an error in ONE column blanks that cell unless the column takes part in an
# identity / rule with other columns (then, like future dates and duplicates, the whole row is excluded)
CELL_LEVEL = {"negative_value", "non_positive_value", "invalid_type", "outlier", "out_of_range"}
CRITICAL = {"duplicate_row", "negative_value", "future_date", "invalid_type", "outlier", "calculation_mismatch",
            "out_of_range", "non_positive_value", "date_order"}
WARNING = {"missing_value", "duplicate_key"}
AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


@dataclass
class Table:
    name: str            # table name as the platform will see it (file stem or sheet name)
    df: pd.DataFrame     # final data written to disk (with errors)
    key: str             # a column that identifies rows (for grading)
    dup_rows: set = field(default_factory=set)  # positions of injected duplicate copies


@dataclass
class Dataset:
    name: str
    domain: list[str]                       # acceptable detected domains
    lang: str
    files: list[Path] = field(default_factory=list)
    tables: dict[str, Table] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    questions: list[tuple[Any, tuple]] = field(default_factory=list)
    advice: list[dict] = field(default_factory=list)   # planted opportunities the advisor must find
    notes: str = ""
    rule_cols: dict = field(default_factory=dict)   # table -> columns tied together by a real identity / date order

    # ------------------------------------------------------------------ truth
    def clean(self, table: str) -> pd.DataFrame:
        """What the platform should compute on: rows with row-level errors and duplicate copies removed,
        cells with single-column errors blanked."""
        t = self.tables[table]
        rules = self.rule_cols.get(table, set())
        df = t.df.copy()
        bad = set()
        for e in self.errors:
            if e["table"] != table or e["type"] not in CRITICAL:
                continue
            cols = [e["column"]] + list(e.get("also") or [])
            if e["type"] in CELL_LEVEL and not (set(cols) & rules):
                for c in cols:
                    df[c] = df[c].astype(object)
                    df.loc[e["rows"], c] = None
            else:
                bad |= set(e["rows"])
        keep = [i for i in range(len(df)) if i not in bad and i not in t.dup_rows]
        return df.iloc[keep].reset_index(drop=True)

    def fact(self, name: str, value, fmt: str = "number"):
        """A scalar the analysis should report, or a {group: value} breakdown."""
        self.facts.append({"name": name, "value": _plain(value), "format": fmt})

    def ask(self, question, expect: tuple):
        self.questions.append((question, tuple(_plain(x) if i else x for i, x in enumerate(expect))))

    def expect_advice(self, tool: str, *must: str):
        """A card from `tool` whose text / table mentions every string in `must` must be produced."""
        self.advice.append({"tool": tool, "must": list(must)})

    def truth(self) -> dict:
        return {"name": self.name, "domain": self.domain, "lang": self.lang, "files": [f.name for f in self.files],
                "keys": {t.name: t.key for t in self.tables.values()},
                "errors": [{k: v for k, v in e.items() if k != "rows"} for e in self.errors],
                "facts": self.facts, "questions": [[q, list(e)] for q, e in self.questions], "notes": self.notes,
                "advice": self.advice}


def _plain(v):
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    return v


# ===================================================================== errors


class Errors:
    """Injects errors into a table on disjoint random rows and records them as ground truth."""

    def __init__(self, ds: Dataset, table: Table, rng: np.random.Generator):
        self.ds, self.t, self.rng = ds, table, rng
        self.free = set(range(len(table.df)))

    def _take(self, k: int, where: Callable[[pd.DataFrame], pd.Series] | None = None) -> list[int]:
        pool = sorted(self.free if where is None else self.free & set(np.flatnonzero(where(self.t.df).to_numpy())))
        picks = sorted(int(x) for x in self.rng.choice(pool, size=k, replace=False))
        self.free -= set(picks)
        return picks

    def _record(self, kind: str, column: str | None, rows: list[int], also: list[str] | None = None):
        ids = [str(self.t.df.iloc[r][self.t.key]) for r in rows]
        self.ds.errors.append({"table": self.t.name, "type": kind, "column": column, "rows": rows, "ids": ids,
                               "severity": "critical" if kind in CRITICAL else "warning", "also": also or []})

    def _obj(self, col):
        if self.t.df[col].dtype != object:
            self.t.df[col] = self.t.df[col].astype(object)

    def missing(self, col: str, k: int):
        rows = self._take(k)
        self._obj(col)
        self.t.df.loc[rows, col] = None
        self._record("missing_value", col, rows)

    def negative(self, col: str, k: int, also: str | None = None):
        rows = self._take(k, where=lambda d: d[col].notna())
        for c in [col] + ([also] if also else []):
            self.t.df.loc[rows, c] = -self.t.df.loc[rows, c].abs()
        self._record("negative_value", col, rows, [also] if also else None)

    def future(self, col: str, k: int, year: int = 2099):
        rows = self._take(k)
        self._obj(col)
        for r in rows:
            d = self.t.df.at[r, col]
            self.t.df.at[r, col] = (d.replace(year=year) if hasattr(d, "replace") else d)
        self._record("future_date", col, rows)

    def text(self, col: str, k: int, values=("abc", "غير معروف", "??")):
        rows = self._take(k)
        self._obj(col)
        for i, r in enumerate(rows):
            self.t.df.at[r, col] = values[i % len(values)]
        self._record("invalid_type", col, rows)

    def outlier(self, col: str, k: int, factor: float = 100):
        rows = self._take(k)
        self.t.df.loc[rows, col] = self.t.df.loc[rows, col] * factor
        self._record("outlier", col, rows)

    def mismatch(self, col: str, k: int, delta: float = 37.0):
        """Break an arithmetic identity (e.g. total = qty x price) on k rows."""
        rows = self._take(k)
        self.t.df.loc[rows, col] = self.t.df.loc[rows, col] + delta
        self._record("calculation_mismatch", col, rows)

    def range_(self, col: str, k: int, value):
        rows = self._take(k)
        self.t.df.loc[rows, col] = value
        self._record("out_of_range", col, rows)

    def date_order(self, start: str, end: str, k: int, days: int = 5):
        rows = self._take(k)
        self._obj(end)
        for r in rows:
            self.t.df.at[r, end] = self.t.df.at[r, start] - timedelta(days=days)
        self._record("date_order", end, rows)

    def duplicates(self, k: int):
        """Exact copies of k rows appended right after their originals' block end (rows keep their id)."""
        rows = self._take(k)
        copies = self.t.df.iloc[rows].copy()
        n = len(self.t.df)
        self.t.df = pd.concat([self.t.df, copies], ignore_index=True)
        new = list(range(n, n + k))
        self.t.dup_rows |= set(new)
        ids = [str(self.t.df.iloc[r][self.t.key]) for r in new]
        self.ds.errors.append({"table": self.t.name, "type": "duplicate_row", "column": None, "rows": new,
                               "ids": ids, "severity": "critical"})


# ===================================================================== writing


def fmt_dates(s: pd.Series, style: str) -> pd.Series:
    fmt = {"iso": "%Y-%m-%d", "dmy": "%d/%m/%Y", "ymd_slash": "%Y/%m/%d", "dt": "%Y-%m-%d %H:%M"}[style]

    def one(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        if isinstance(v, (date, datetime, pd.Timestamp)):
            return pd.Timestamp(v).strftime(fmt)
        return v
    return s.map(one)


def write_csv(df: pd.DataFrame, path: Path, encoding="utf-8", sep=",", date_cols=(), date_style="iso",
              arabic_digits_cols=()):
    out = df.copy()
    for c in date_cols:
        out[c] = fmt_dates(out[c], date_style)
    for c in arabic_digits_cols:
        out[c] = out[c].map(lambda v: v if v is None or (isinstance(v, float) and np.isnan(v)) else str(v).translate(AR_DIGITS))
    out.to_csv(path, index=False, encoding=encoding, sep=sep)


def write_xlsx(sheets: dict[str, pd.DataFrame], path: Path, date_cols: dict[str, list[str]] | None = None):
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            out = df.copy()
            for c in (date_cols or {}).get(name, []):
                out[c] = out[c].map(lambda v: pd.Timestamp(v).to_pydatetime() if isinstance(v, (date, pd.Timestamp)) and not isinstance(v, str) else v)
            out.to_excel(xw, sheet_name=name, index=False)


def days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def save_truth(ds: Dataset, out_dir: Path):
    (out_dir / f"{ds.name}.truth.json").write_text(json.dumps(ds.truth(), ensure_ascii=False, indent=1, default=str),
                                                   encoding="utf-8")
