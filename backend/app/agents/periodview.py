"""KPIs for a chosen period (month, quarter, year or custom range), used by the dashboard filter,
period PDF reports and the HTML export.

Every verified KPI is recomputed with the same declarative spec plus a date filter on its table's
analysis date column, by both engines (DuckDB SQL + pandas) and verified again - nothing is
pro-rated or estimated. Tables without a date column (e.g. a staff list) are not filtered, and the
response says so. Results are cached per period until the analysis changes.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

from app.agents.analyst import _compute, load_resolver
from app.agents.periods import AR_MONTHS, EN_MONTHS, label
from app.engine.db import qi, safe_conn
from app.engine.metric_spec import KPISpec, PandasEngine
from app.engine.storage import Project


class PeriodError(ValueError):
    pass


def analysis_dates(project: Project) -> dict[str, str]:
    """table -> the date column of its monthly / weekly / daily trend KPIs: the date of the events the
    table records (a sale, a visit). Tables without such a trend (a staff list, an employee snapshot) are
    not period-filtered: filtering them by e.g. hire date would silently change what their KPIs mean."""
    metrics = project.load("metrics")
    slots = project.load("kpi_plan")["bindings"]["columns"]
    out: dict[str, str] = {}
    for m in metrics["kpis"]:
        time = m["spec"].get("time") or {}
        ref = time.get("column", "").strip("{}")
        if ref and time.get("grain") in ("day", "week", "month") and m["verification"]["status"] == "verified":
            t, c = slots.get(ref, (m["table"], ref))
            out.setdefault(t, c)
    return out


def available_periods(project: Project) -> dict:
    """The data range and the years / quarters / months that have data, for the period picker."""
    cols = analysis_dates(project)
    keys = {"years": set(), "quarters": set(), "months": set()}
    lo = hi = None
    with safe_conn(project) as con:
        for table, col in cols.items():
            c = f"CAST({qi(col)} AS DATE)"
            for y, q, m in con.execute(f"SELECT DISTINCT year({c}), quarter({c}), month({c}) "
                                       f"FROM {qi('clean__' + table)} WHERE {qi(col)} IS NOT NULL").fetchall():
                keys["years"].add(y)
                keys["quarters"].add((y, q))
                keys["months"].add((y, m))
            a, b = con.execute(f"SELECT min({c}), max({c}) FROM {qi('clean__' + table)}").fetchone()
            if a:
                lo, hi = (a if lo is None else min(lo, a)), (b if hi is None else max(hi, b))
    if lo is None:
        return {"available": False}
    return {
        "available": True, "start": lo.isoformat(), "end": hi.isoformat(), "date_columns": cols,
        "years": [{"key": str(y), "start": f"{y}-01-01", "end": f"{y}-12-31"} for y in sorted(keys["years"])],
        "quarters": [{"key": f"{y}-Q{q}", "label": {"ar": f"الربع {q} من {y}", "en": f"Q{q} {y}"},
                      "start": date(y, 3 * q - 2, 1).isoformat(), "end": _month_end(y, 3 * q).isoformat()}
                     for y, q in sorted(keys["quarters"])],
        "months": [{"key": f"{y}-{m:02d}", "label": {"ar": f"{AR_MONTHS[m - 1]} {y}", "en": f"{EN_MONTHS[m - 1]} {y}"},
                    "start": date(y, m, 1).isoformat(), "end": _month_end(y, m).isoformat()}
                   for y, m in sorted(keys["months"])],
    }


def _month_end(y: int, m: int) -> date:
    return date(y + (m == 12), 1 if m == 12 else m + 1, 1) - timedelta(days=1)


def parse_period(start: str | None, end: str | None) -> tuple[date, date] | None:
    if not start and not end:
        return None
    try:
        a, b = date.fromisoformat(str(start)[:10]), date.fromisoformat(str(end)[:10])
    except (TypeError, ValueError):
        raise PeriodError("start and end must be dates (YYYY-MM-DD)") from None
    if b < a:
        raise PeriodError("end is before start")
    return a, b


def period_metrics(project: Project, start: date, end: date) -> dict:
    """metrics.json recomputed for [start, end] (cached)."""
    stamp = project.artifact_path("metrics").stat().st_mtime_ns
    key = hashlib.sha256(f"{start}|{end}|{stamp}".encode()).hexdigest()[:16]
    cache = project.root / "periods" / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))

    metrics, semantic = project.load("metrics"), project.load("semantic_model")
    cols = analysis_dates(project)
    resolver = load_resolver(project)
    nxt = (end + timedelta(days=1)).isoformat()
    out, unfiltered, skipped = [], set(), []
    with safe_conn(project) as con:
        engine = PandasEngine(con, resolver)
        for m in metrics["kpis"]:
            if m["verification"]["status"] != "verified":
                continue
            raw = json.loads(json.dumps(m["spec"]))
            table = m["table"]
            col = cols.get(table)
            if col:
                raw["filters"] = list(raw.get("filters", [])) + [
                    {"column": "{" + col + "}", "op": ">=", "value": start.isoformat()},
                    {"column": "{" + col + "}", "op": "<", "value": nxt}]
            else:
                unfiltered.add(table)
            spec = KPISpec.model_validate(raw)
            res = _compute(con, engine, resolver, m, spec, semantic)
            if col:
                res["rows_used"] = con.execute(
                    f"SELECT count(*) FROM {qi('clean__' + table)} WHERE CAST({qi(col)} AS DATE) BETWEEN ? AND ?",
                    [start, end]).fetchone()[0]
            res["spec"] = m["spec"]  # definitions in the appendix stay the library ones
            if res["verification"]["status"] == "verified":
                out.append(res)
            else:
                skipped.append(m["id"])
    result = {"kpis": out, "period": {"start": start.isoformat(), "end": end.isoformat(), "label": label(start, end)},
              "unfiltered_tables": sorted(unfiltered), "no_data": skipped}
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    return result
