"""KPI specifications and their two independent execution engines.

A KPI is described by a small declarative spec (never free SQL), e.g.

    {"shape": "breakdown", "table": "sales", "group_by": "{product}",
     "measure": {"agg": "sum", "expr": "{quantity} * {unit_price}"},
     "sort": "desc", "limit": 10}

The same spec is compiled twice:
  * to DuckDB SQL     (the answer shown to the user, with its query)
  * to pandas code    (an independent re-computation used by the verification layer)
Both run on the clean__<table> views (rows with critical errors removed).

Placeholders `{name}` resolve to a bound slot (e.g. {revenue} -> the "الإجمالي" column)
or directly to a column of the table. `$name` in filter values resolves to a bound value.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from app.engine.db import clean_view, ql, qi

Agg = Literal["sum", "avg", "count", "count_distinct", "min", "max", "median"]
Op = Literal["=", "!=", ">", ">=", "<", "<=", "in", "not_null", "is_null"]
Grain = Literal["day", "week", "month", "quarter", "year", "hour", "weekday"]  # hour / weekday: of day / of week

_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
_SAFE_EXPR = re.compile(r"^[\sX0-9.+\-*/()]*$")


class SpecError(ValueError):
    pass


class Filter(BaseModel):
    column: str
    op: Op = "="
    value: Any = None


class Measure(BaseModel):
    agg: Agg
    expr: str | None = None  # None => count(*) rows
    table: str | None = None  # only for ratio parts; defaults to the spec table
    group_by: str | None = None  # only for ratio parts
    filters: list[Filter] = Field(default_factory=list)


class TimeBucket(BaseModel):
    column: str
    grain: Grain = "month"


class Ratio(BaseModel):
    numerator: Measure
    denominator: Measure
    scale: float = 1.0


class Difference(BaseModel):
    """left - right, e.g. revenue - expenses, units in - units out (missing side counts as 0)."""
    left: Measure
    right: Measure


class Rank(BaseModel):
    columns: list[str]
    order_by: str
    direction: Literal["asc", "desc"] = "desc"
    limit: int = 10


class KPISpec(BaseModel):
    shape: Literal["scalar", "breakdown", "timeseries", "rank"]
    table: str
    measure: Measure | None = None
    ratio: Ratio | None = None
    difference: Difference | None = None
    rank: Rank | None = None
    group_by: str | None = None
    time: TimeBucket | None = None
    filters: list[Filter] = Field(default_factory=list)
    sort: Literal["asc", "desc"] | None = None
    limit: int | None = None

    @field_validator("limit")
    @classmethod
    def _limit(cls, v):
        if v is not None and not 1 <= v <= 1000:
            raise ValueError("limit must be 1..1000")
        return v


# ------------------------------------------------------------------ resolution


@dataclass
class Bindings:
    """slot name -> (table, column) for columns, slot -> table for tables, value slots -> literal."""
    tables: dict[str, str]
    columns: dict[str, tuple[str, str]]
    values: dict[str, Any]

    def table(self, name: str) -> str:
        return self.tables.get(name.strip("{}"), name.strip("{}"))


class Resolver:
    def __init__(self, bindings: Bindings, table_columns: dict[str, list[str]],
                 table_types: dict[str, dict[str, str]] | None = None):
        self.b = bindings
        self.table_columns = table_columns
        self.table_types = table_types or {}

    def is_date(self, col: str, table: str) -> bool:
        return self.table_types.get(table, {}).get(col) in ("date", "timestamp")

    def column(self, ref: str, table: str) -> str:
        name = ref.strip()
        if name.startswith("{") and name.endswith("}"):
            name = name[1:-1]
        if name in self.b.columns and self.b.columns[name][0] == table:
            return self.b.columns[name][1]
        if name in self.table_columns.get(table, []):
            return name  # a real column of this table
        if name in self.b.columns:
            t = self.b.columns[name][0]
            raise SpecError(f"slot {{{name}}} belongs to table {t}, not {table}")
        raise SpecError(f"unknown column or unbound slot: {name}")

    def expr_columns(self, expr: str, table: str) -> list[str]:
        cols = [self.column(m, table) for m in _PLACEHOLDER.findall(expr)]
        if not _SAFE_EXPR.match(_PLACEHOLDER.sub("X", expr)):
            raise SpecError(f"expression may only use columns, numbers and + - * / ( ): {expr}")
        if not cols:
            raise SpecError(f"expression uses no column: {expr}")
        return cols

    def sql_expr(self, expr: str, table: str) -> str:
        self.expr_columns(expr, table)
        arithmetic = not _PLACEHOLDER.fullmatch(expr.strip())

        def col(m):
            c = self.column(m.group(1), table)
            # dates inside arithmetic count as whole days, so {delivered} - {shipped} is a number of days
            return f"(CAST({qi(c)} AS DATE) - DATE '1970-01-01')" if arithmetic and self.is_date(c, table) else qi(c)
        return _PLACEHOLDER.sub(col, expr)

    def pandas_expr(self, expr: str, table: str) -> str:
        self.expr_columns(expr, table)
        return _PLACEHOLDER.sub(lambda m: "`" + self.column(m.group(1), table) + "`", expr)

    def value(self, v: Any) -> Any:
        if isinstance(v, str) and v.startswith("$"):
            key = v[1:]
            if key not in self.b.values:
                raise SpecError(f"unbound value: {v}")
            return self.b.values[key]
        if isinstance(v, list):
            return [self.value(x) for x in v]
        return v

    def required(self, spec: KPISpec) -> None:
        """Raise SpecError if anything in the spec cannot be resolved."""
        compile_sql(spec, self)


# ------------------------------------------------------------------------- SQL


def _sql_filters(filters: list[Filter], table: str, r: Resolver) -> list[str]:
    out = []
    for f in filters:
        col = qi(r.column(f.column, table))
        val = r.value(f.value)
        if _is_column_ref(val):  # compare two columns, e.g. {unit_price} < {unit_cost}
            out.append(f"{col} {'<>' if f.op == '!=' else f.op} {qi(r.column(val, table))}")
            continue
        if f.op == "not_null":
            out.append(f"{col} IS NOT NULL")
        elif f.op == "is_null":
            out.append(f"{col} IS NULL")
        elif f.op == "in":
            vals = val if isinstance(val, list) else [val]
            out.append(f"{col} IN ({', '.join(ql(v) for v in vals)})")
        else:
            out.append(f"{col} {'<>' if f.op == '!=' else f.op} {ql(val)}")
    return out


def _sql_agg(m: Measure, table: str, r: Resolver) -> str:
    if m.expr is None:
        if m.agg != "count":
            raise SpecError("only count can be used without an expression")
        core = "count(*)"
    else:
        e = r.sql_expr(m.expr, table)
        core = {
            "sum": f"sum({e})", "avg": f"avg({e})", "count": f"count({e})",
            "count_distinct": f"count(DISTINCT {e})", "min": f"min({e})", "max": f"max({e})",
            "median": f"median({e})",
        }[m.agg]
    conds = _sql_filters(m.filters, table, r)
    return f"{core} FILTER (WHERE {' AND '.join(conds)})" if conds else core


def _sql_time(tb: TimeBucket, table: str, r: Resolver) -> str:
    c = qi(r.column(tb.column, table))
    return {
        "day": f"strftime({c}, '%Y-%m-%d')",
        "week": f"strftime({c}, '%G-W%V')",
        "month": f"strftime({c}, '%Y-%m')",
        "quarter": f"strftime({c}, '%Y') || '-Q' || CAST(quarter({c}) AS VARCHAR)",
        "year": f"strftime({c}, '%Y')",
        "hour": f"lpad(CAST(hour({c if r.is_date(r.column(tb.column, table), table) else f'TRY_CAST({c} AS TIME)'}) AS VARCHAR), 2, '0')",
        "weekday": f"CAST(isodow({c}) AS VARCHAR) || ' ' || dayname({c})",
    }[tb.grain]


def _sql_measure_query(m: Measure, table: str, key_sql: str | None, filters: list[Filter], r: Resolver) -> str:
    where = _sql_filters(filters, table, r)
    w = f" WHERE {' AND '.join(where)}" if where else ""
    agg = _sql_agg(m, table, r)
    src = qi(clean_view(table))
    if key_sql is None:
        return f"SELECT {agg} AS value FROM {src}{w}"
    return f"SELECT {key_sql} AS key, {agg} AS value FROM {src}{w} GROUP BY 1"


def _key_sql(spec: KPISpec, table: str, group_by: str | None, r: Resolver) -> str | None:
    if spec.time is not None:
        return _sql_time(spec.time, table, r)
    gb = group_by if group_by is not None else spec.group_by
    return qi(r.column(gb, table)) if gb else None


def compile_sql(spec: KPISpec, r: Resolver) -> dict[str, str]:
    """Returns the SQL queries for a spec: {'main': ..., 'num': ..., 'den': ..., 'total': ...}."""
    t = r.b.table(spec.table)
    if spec.shape == "rank":
        if not spec.rank:
            raise SpecError("rank shape needs a 'rank' section")
        cols = ", ".join(qi(r.column(c, t)) for c in spec.rank.columns)
        val = r.sql_expr(spec.rank.order_by, t)
        where = _sql_filters(spec.filters, t, r) + [f"({val}) IS NOT NULL"]
        return {"main": f"SELECT {cols}, {val} AS value FROM {qi(clean_view(t))} WHERE {' AND '.join(where)} "
                        f"ORDER BY value {spec.rank.direction.upper()}, __row_id LIMIT {spec.rank.limit}"}
    grouped = spec.shape in ("breakdown", "timeseries")
    if spec.shape == "timeseries" and spec.time is None:
        raise SpecError("timeseries shape needs a 'time' section")
    if spec.shape == "breakdown" and not spec.group_by and not (spec.ratio and spec.ratio.numerator.group_by) \
            and not (spec.difference and spec.difference.left.group_by):
        raise SpecError("breakdown shape needs 'group_by'")
    if spec.difference:
        parts = {}
        for name, m in (("left", spec.difference.left), ("right", spec.difference.right)):
            mt = r.b.table(m.table) if m.table else t
            key = _key_sql(spec, mt, m.group_by, r) if grouped else None
            parts[name] = _sql_measure_query(m, mt, key, spec.filters if mt == t else [], r)
        combine = ("CASE WHEN {a} IS NULL AND {b} IS NULL THEN NULL ELSE coalesce({a}, 0) - coalesce({b}, 0) END")
        if grouped:
            main = (f"SELECT coalesce(n.key, d.key) AS key, {combine.format(a='n.value', b='d.value')} AS value "
                    f"FROM ({parts['left']}) n FULL OUTER JOIN ({parts['right']}) d ON n.key IS NOT DISTINCT FROM d.key")
        else:
            main = f"SELECT {combine.format(a='(' + parts['left'] + ')', b='(' + parts['right'] + ')')} AS value"
        return {"main": _order(main, spec) if grouped else main, **parts}
    if spec.ratio:
        parts = {}
        for name, m in (("num", spec.ratio.numerator), ("den", spec.ratio.denominator)):
            mt = r.b.table(m.table) if m.table else t
            key = _key_sql(spec, mt, m.group_by, r) if grouped else None
            parts[name] = _sql_measure_query(m, mt, key, spec.filters if mt == t else [], r)
        if grouped:
            main = (f"SELECT n.key, n.value / NULLIF(d.value, 0) * {spec.ratio.scale} AS value "
                    f"FROM ({parts['num']}) n LEFT JOIN ({parts['den']}) d ON n.key IS NOT DISTINCT FROM d.key")
        else:
            main = (f"SELECT ({parts['num']}) / NULLIF(({parts['den']}), 0) * {spec.ratio.scale} AS value")
        return {"main": _order(main, spec) if grouped else main, **parts}
    if not spec.measure:
        raise SpecError("spec needs a 'measure' or a 'ratio'")
    key = _key_sql(spec, t, None, r) if grouped else None
    q = _sql_measure_query(spec.measure, t, key, spec.filters, r)
    out = {"main": _order(q, spec) if grouped else q}
    if grouped:
        out["total"] = _sql_measure_query(spec.measure, t, None, spec.filters, r)
    return out


def _order(q: str, spec: KPISpec) -> str:
    if spec.shape == "timeseries":
        return f"{q} ORDER BY key NULLS LAST"
    direction = (spec.sort or "desc").upper()
    lim = f" LIMIT {spec.limit}" if spec.limit else ""
    return f"SELECT * FROM ({q}) ORDER BY value {direction} NULLS LAST, key NULLS LAST{lim}"


def run_sql(con, spec: KPISpec, r: Resolver) -> dict:
    """Full (un-limited) result computed by DuckDB, plus the SQL shown to the user."""
    queries = compile_sql(spec, r)
    if spec.shape == "rank":
        cur = con.execute(queries["main"])
        names = [d[0] for d in cur.description]
        return {"rows": [[norm(v) for v in row] for row in cur.fetchall()], "columns": names, "sql": queries["main"]}
    if spec.shape == "scalar":
        return {"value": norm(con.execute(queries["main"]).fetchone()[0]), "sql": queries["main"]}
    full = re.sub(r" LIMIT \d+$", "", queries["main"])
    groups = {norm(k): norm(v) for k, v in con.execute(full).fetchall()}
    out = {"groups": groups, "sql": queries["main"]}
    if "total" in queries:
        out["total"] = norm(con.execute(queries["total"]).fetchone()[0])
    return out


# ---------------------------------------------------------------------- pandas


class PandasEngine:
    """Independent re-computation of a spec with pandas (used only for verification)."""

    def __init__(self, con, r: Resolver):
        self.con, self.r, self._cache = con, r, {}

    def df(self, table: str) -> pd.DataFrame:
        if table not in self._cache:
            self._cache[table] = self.con.execute(f"SELECT * FROM {qi(clean_view(table))}").df()
        return self._cache[table]

    def _mask(self, df, filters, table):
        mask = pd.Series(True, index=df.index)
        for f in filters:
            s = df[self.r.column(f.column, table)]
            v = self.r.value(f.value)
            if _is_column_ref(v):
                v = df[self.r.column(v, table)]
            if (pd.api.types.is_datetime64_any_dtype(s) and v is not None and not isinstance(v, pd.Series)
                    and f.op not in ("not_null", "is_null")):
                v = pd.Timestamp(v) if not isinstance(v, list) else [pd.Timestamp(x) for x in v]
            m = {
                "=": lambda: s == v, "!=": lambda: s.ne(v) & s.notna(), ">": lambda: s > v,
                ">=": lambda: s >= v, "<": lambda: s < v, "<=": lambda: s <= v,
                "in": lambda: s.isin(v if isinstance(v, list) else [v]),
                "not_null": lambda: s.notna(), "is_null": lambda: s.isna(),
            }[f.op]()
            mask &= m.fillna(False).astype(bool)
        return mask

    def _values(self, df, m: Measure, table):
        if m.expr is None:
            return None
        cols = self.r.expr_columns(m.expr, table)
        if _PLACEHOLDER.fullmatch(m.expr.strip()):
            return pd.to_numeric(df[cols[0]], errors="coerce") if m.agg not in ("count", "count_distinct") \
                else df[cols[0]]
        num = df[list(dict.fromkeys(cols))].copy()  # only the columns the expression uses (large tables)
        for c in set(cols):
            num[c] = _as_number(num[c])
        return num.eval(self.r.pandas_expr(m.expr, table))

    @staticmethod
    def _agg(values: pd.Series | None, agg: str, n_rows: int):
        if values is None:
            return n_rows
        if agg == "count":
            return int(values.notna().sum())
        if agg == "count_distinct":
            return int(values.dropna().nunique())
        v = values.dropna().astype("float64")
        if v.empty:
            return None if agg != "sum" else None
        return {"sum": v.sum, "avg": v.mean, "min": v.min, "max": v.max, "median": v.median}[agg]()

    def _keys(self, df, spec: KPISpec, table, group_by):
        if spec.time is not None:
            s = pd.to_datetime(df[self.r.column(spec.time.column, table)])
            g = spec.time.grain
            if g == "quarter":
                k = s.dt.year.astype("Int64").astype(str) + "-Q" + s.dt.quarter.astype("Int64").astype(str)
                return k.where(s.notna(), None)
            if g == "weekday":
                k = (s.dt.day_of_week + 1).astype("Int64").astype(str) + " " + s.dt.day_name()
                return k.where(s.notna(), None)
            fmt = {"day": "%Y-%m-%d", "week": "%G-W%V", "month": "%Y-%m", "year": "%Y", "hour": "%H"}[g]
            return s.dt.strftime(fmt).where(s.notna(), None)
        gb = group_by if group_by is not None else spec.group_by
        return df[self.r.column(gb, table)]

    def _measure(self, m: Measure, table, spec, grouped, group_by, apply_spec_filters) -> Any:
        df = self.df(table)
        flt = list(spec.filters) if apply_spec_filters else []
        df = df[self._mask(df, flt, table)]
        mm = self._mask(df, m.filters, table)
        vals = self._values(df, m, table)
        if not grouped:
            sub = None if vals is None else vals[mm]
            return norm(self._agg(sub, m.agg, int(mm.sum())))
        keys = self._keys(df, spec, table, group_by)
        # one vectorised pass per group (not a Python loop over thousands of groups); every group of the
        # (spec-filtered) rows is kept, like SQL FILTER: count = 0 and other aggregates NULL when nothing matches
        g = mm.astype("int64").groupby(keys, dropna=False)
        if vals is None:
            res = g.sum()
        else:
            v = vals.where(mm)
            if m.agg == "count":
                res = v.notna().astype("int64").groupby(keys, dropna=False).sum()
            elif m.agg == "count_distinct":
                res = v.groupby(keys, dropna=False).nunique(dropna=True)
            else:
                f = pd.to_numeric(v, errors="coerce").astype("float64").groupby(keys, dropna=False)
                res = f.sum(min_count=1) if m.agg == "sum" else getattr(f, {"avg": "mean"}.get(m.agg, m.agg))()
        return {norm(k): norm(x) for k, x in res.items()}

    def run(self, spec: KPISpec) -> dict:
        t = self.r.b.table(spec.table)
        if spec.shape == "rank":
            df = self.df(t)
            df = df[self._mask(df, spec.filters, t)].copy()
            cols = self.r.expr_columns(spec.rank.order_by, t)
            for c in set(cols):
                df[c] = _as_number(df[c])
            df["__value"] = df.eval(self.r.pandas_expr(spec.rank.order_by, t))
            df = df[df["__value"].notna()].sort_values(
                ["__value", "__row_id"], ascending=[spec.rank.direction == "asc", True], kind="mergesort")
            df = df.head(spec.rank.limit)
            names = [self.r.column(c, t) for c in spec.rank.columns]
            return {"rows": [[norm(v) for v in row] for row in df[names + ["__value"]].itertuples(index=False)]}
        grouped = spec.shape in ("breakdown", "timeseries")
        if spec.difference:
            res = {}
            for name, m in (("left", spec.difference.left), ("right", spec.difference.right)):
                mt = self.r.b.table(m.table) if m.table else t
                res[name] = self._measure(m, mt, spec, grouped, m.group_by, apply_spec_filters=(mt == t))
            if not grouped:
                return {"value": _sub(res["left"], res["right"])}
            keys = set(res["left"]) | set(res["right"])
            return {"groups": {k: _sub(res["left"].get(k), res["right"].get(k)) for k in keys}}
        if spec.ratio:
            res = {}
            for name, m in (("num", spec.ratio.numerator), ("den", spec.ratio.denominator)):
                mt = self.r.b.table(m.table) if m.table else t
                res[name] = self._measure(m, mt, spec, grouped, m.group_by, apply_spec_filters=(mt == t))
            if not grouped:
                return {"value": _div(res["num"], res["den"], spec.ratio.scale)}
            return {"groups": {k: _div(v, res["den"].get(k), spec.ratio.scale) for k, v in res["num"].items()}}
        val = self._measure(spec.measure, t, spec, grouped, None, apply_spec_filters=True)
        if not grouped:
            return {"value": val}
        total = self._measure(spec.measure, t, spec, False, None, apply_spec_filters=True)
        return {"groups": val, "total": total}


# ---------------------------------------------------------------------- helpers


def norm(v):
    """Normalise values from DuckDB / pandas / numpy into plain comparable Python values."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if v is pd.NaT:
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):  # numpy scalars
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return int(v) if v.is_integer() and abs(v) < 2**53 else v
    if isinstance(v, (int, str, bool)):
        return v
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return float(v) if isinstance(v, (int, float)) else str(v)


def _is_column_ref(v) -> bool:
    return isinstance(v, str) and len(v) > 2 and v.startswith("{") and v.endswith("}") and "{" not in v[1:]


def _as_number(s: pd.Series) -> pd.Series:
    """Numbers as float; dates as whole days since 1970-01-01 (same convention as the SQL engine)."""
    if pd.api.types.is_datetime64_any_dtype(s):
        return ((s.dt.normalize() - pd.Timestamp("1970-01-01")).dt.days).astype("float64")
    return pd.to_numeric(s, errors="coerce").astype("float64")


def _sub(a, b):
    if a is None and b is None:
        return None
    return norm((a or 0) - (b or 0))


def _div(a, b, scale):
    if a is None or b in (None, 0):
        return None
    return norm(a / b * scale)


def sort_groups(groups: dict, spec: KPISpec) -> list[dict]:
    items = list(groups.items())
    if spec.shape == "timeseries":
        items.sort(key=lambda kv: (kv[0] is None, str(kv[0])))
    else:
        desc = (spec.sort or "desc") == "desc"
        items.sort(key=lambda kv: (kv[1] is None, -(kv[1] or 0) if desc else (kv[1] or 0),
                                   kv[0] is None, str(kv[0])))
        if spec.limit:
            items = items[: spec.limit]
    return [{"key": k, "value": v} for k, v in items]
