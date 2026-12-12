"""Infer each column's real type from the raw text and build the typed tables.

A column is given a type when >= 95% of its non-empty values parse as that type.
Values that do not parse become NULL in the typed table; the quality agent reports them
as `invalid_type` (raw text present but typed value NULL).

Supports Arabic-Indic digits (٠-٩), thousands separators (1,234.5) and common
day/month/year date formats.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app.engine.db import NULL_TOKENS, ql, qi, raw_table

THRESHOLD = 0.95
DATE_FORMATS = ["%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y"]


@dataclass
class ColumnType:
    name: str
    type: str  # integer | float | date | timestamp | text
    non_null: int
    null_like_text: int  # values such as "N/A", "null", "-"
    invalid: int  # non-empty values that do not parse as `type`
    date_format: str | None = None


def clean_value_expr(col: str, alias: str | None = None) -> str:
    """Raw text with surrounding spaces removed and null-like tokens ("N/A", "-", ...) as NULL."""
    ref = f"{alias}.{qi(col)}" if alias else qi(col)
    tokens = ", ".join(ql(t) for t in NULL_TOKENS)
    return f"CASE WHEN lower(trim({ref})) IN ({tokens}) THEN NULL ELSE trim({ref}) END"


_value = clean_value_expr


def _numeric_text(v: str) -> str:
    t = f"translate({v}, '٠١٢٣٤٥٦٧٨٩٫', '0123456789.')"
    return (f"CASE WHEN regexp_full_match({t}, '-?[0-9]{{1,3}}(,[0-9]{{3}})+(\\.[0-9]+)?') "
            f"THEN replace({t}, ',', '') ELSE {t} END")


def typed_expr(col: str, ctype: str, date_format: str | None) -> str:
    v = _value(col)
    if ctype == "integer":
        return f"TRY_CAST(TRY_CAST({_numeric_text(v)} AS DOUBLE) AS BIGINT)"
    if ctype == "float":
        return f"TRY_CAST({_numeric_text(v)} AS DOUBLE)"
    if ctype == "date":
        if date_format:
            return f"CAST(try_strptime({v}, {ql(date_format)}) AS DATE)"
        return f"TRY_CAST({v} AS DATE)"
    if ctype == "timestamp":
        return f"TRY_CAST({v} AS TIMESTAMP)"
    return v


def infer_column(con, table: str, col: str) -> ColumnType:
    raw = qi(raw_table(table))
    v = _value(col)
    num = f"TRY_CAST({_numeric_text('v')} AS DOUBLE)"  # applied to the cleaned value `v` below
    fmt_counts = ", ".join(f"count(try_strptime(v, {ql(f)}))" for f in DATE_FORMATS)
    row = con.execute(f"""
        WITH x AS (SELECT {v} AS v, {qi(col)} AS r FROM {raw})
        SELECT
          count(v),
          count(*) FILTER (WHERE r IS NOT NULL AND v IS NULL),
          count({num}),
          count(*) FILTER (WHERE {num} = floor({num})),
          count(*) FILTER (WHERE regexp_full_match(v, '0[0-9]+')),
          count(TRY_CAST(v AS DATE)),
          count(TRY_CAST(v AS TIMESTAMP)),
          count(*) FILTER (WHERE TRY_CAST(v AS TIMESTAMP) IS NOT NULL
                            AND TRY_CAST(v AS TIMESTAMP) <> CAST(TRY_CAST(v AS TIMESTAMP) AS DATE)),
          {fmt_counts}
        FROM x
    """).fetchone()
    nn, null_like, dbl_ok, int_ok, leading_zero, date_ok, ts_ok, ts_with_time = row[:8]
    fmt_ok = dict(zip(DATE_FORMATS, row[8:]))

    def enough(k: int) -> bool:
        return nn > 0 and k / nn >= THRESHOLD

    ctype, date_format, ok = "text", None, nn
    if ts_with_time and enough(ts_ok) and not enough(dbl_ok):  # values carry a time of day: keep it
        ctype, ok = "timestamp", ts_ok
    elif enough(date_ok) and not enough(dbl_ok):
        ctype, ok = "date", date_ok
    elif enough(ts_ok) and not enough(dbl_ok):
        ctype, ok = ("timestamp" if ts_with_time else "date"), ts_ok
    elif enough(dbl_ok) and leading_zero == 0:
        ctype, ok = ("integer", int_ok) if int_ok == dbl_ok else ("float", dbl_ok)
    else:
        best = max(fmt_ok, key=fmt_ok.get)
        if enough(fmt_ok[best]) and not enough(dbl_ok):
            ctype, date_format, ok = "date", best, fmt_ok[best]
    return ColumnType(col, ctype, nn, null_like, nn - ok, date_format)


def build_typed_table(con, table: str, columns: list[str]) -> list[ColumnType]:
    types = [infer_column(con, table, c) for c in columns]
    select = ", ".join(f"{typed_expr(t.name, t.type, t.date_format)} AS {qi(t.name)}" for t in types)
    con.execute(f"CREATE OR REPLACE TABLE {qi(table)} AS SELECT __row_id, {select} "
                f"FROM {qi(raw_table(table))} ORDER BY __row_id")
    return types


def types_to_dict(types: list[ColumnType]) -> list[dict]:
    return [asdict(t) for t in types]
