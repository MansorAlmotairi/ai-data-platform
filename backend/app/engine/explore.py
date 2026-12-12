"""Interactive dashboard engine ("explorer"): for any table of any project, the dimensions people filter and
slice by, the measures they read, and - for a set of filters - KPI cards with comparisons, a trend, breakdowns,
a weekday x hour heat map and a Pareto. Computed live in DuckDB on the clean data.

Trust: every KPI is computed directly AND re-derived from its parts (the sum of the trend periods and of each
breakdown must give back the KPI); a mismatch is reported, never hidden. The meaning of the columns (what is a
branch, a product, revenue...) comes from the verified semantic layer the rest of the platform uses."""

from __future__ import annotations

import math
from datetime import date, timedelta

from app.advisor.core import Advisor, Roles, open_advisor
from app.advisor.tools import _display
from app.engine.db import clean_view, qi
from app.engine.naming import count_label, rows_label, total_label
from app.engine.storage import Project

TOP = 12
AVG_ROLES = {"rating", "percentage", "age", "duration", "count", "price"}
MAX_DIMS = 8
GRAINS = {"day": "%Y-%m-%d", "week": "%G-W%V", "month": "%Y-%m", "quarter": None, "year": "%Y"}


class ExploreError(ValueError):
    pass


def _lit(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _table_name(adv: Advisor, table: str) -> dict:
    for t in adv.semantic["tables"]:
        if t["name"] == table:
            d = t.get("display_name")
            if isinstance(d, dict):
                return d
    return {"ar": table, "en": table}


# ------------------------------------------------------------------ what can be explored


def _measures(adv: Advisor, r: Roles) -> list[dict]:
    """KPI definitions as SQL aggregates over the clean rows. Each one is additive (sum / count) or a ratio of
    two additive parts, so it can be checked against its own breakdowns."""
    out = []
    expr = r.revenue_expr()
    if expr:
        sql = expr.replace("{", '"').replace("}", '"')
        sales = {"ar": "إجمالي المبيعات", "en": "Total sales"}
        name = total_label(_display(adv, r.table, r.revenue), bare=sales) if r.revenue else sales
        out.append({"id": "value", "label": name, "agg": f"sum({sql})", "fmt": "money", "additive": True, "main": True})
    elif r.measures:
        m = next((c for c in r.measures if r.roles.get(c) in ("amount", "cost", "salary")), r.measures[0])
        if r.roles.get(m) in AVG_ROLES:  # scores, ratings, ages, durations: an average, never a sum
            out.append({"id": "value", "label": {"ar": f"متوسط {_display(adv, r.table, m)['ar']}", "en": f"Average {_display(adv, r.table, m)['en']}"},
                        "agg": f"avg({qi(m)})", "weight": f"count({qi(m)})", "fmt": "number", "additive": False, "avg": True, "main": True,
                        "better": "down" if r.roles.get(m) == "duration" else "up"})
        else:
            out.append({"id": "value", "label": total_label(_display(adv, r.table, m)), "agg": f"sum({qi(m)})",
                        "fmt": "money" if r.roles.get(m) in ("amount", "cost", "salary", "price") else "number",
                        "additive": True, "main": True})
    # what the business manages besides totals: average durations and scores (waiting time, length of stay,
    # rating) - lower waiting is better - and the rates the user set targets on (no-show, rejection...)
    main_col = next((x for x in [r.revenue] + list(r.measures) if x and out and qi(x) in out[0]["agg"]), None)
    extra = [c for c in r.measures if c != main_col and r.roles.get(c) in ("duration", "rating")][:3]
    for c in extra:
        lab = _display(adv, r.table, c)
        out.append({"id": f"avg:{c}", "label": {"ar": f"متوسط {lab['ar']}", "en": f"Average {lab['en']}"}, "agg": f"avg({qi(c)})",
                    "weight": f"count({qi(c)})", "fmt": "number", "additive": False, "avg": True,
                    "better": "down" if r.roles.get(c) == "duration" else "up"})
    try:
        from app.targets import load_targets, metric_expr
        for t in load_targets(adv.project):
            if t.get("enabled", True) and t["table"] == r.table and t["agg"] == "share" and t.get("column") in r.types:
                mid = f"share:{t['column']}={t.get('value')}"
                if any(m["id"] == mid for m in out):
                    continue
                v = str(t.get("value") or "").replace("'", "''")
                out.append({"id": mid, "label": {"ar": f"نسبة «{t.get('value')}»", "en": f"Rate of «{t.get('value')}»"},
                            "agg": metric_expr(r, "share", t["column"], t.get("value")),
                            "fmt": "percent", "additive": False, "better": "down" if t["direction"] == "at_most" else "up"})
    except Exception:
        pass
    tn = _table_name(adv, r.table)
    sem = next((t for t in adv.semantic["tables"] if t["name"] == r.table), {})
    id_col = next((c["name"] for c in sem.get("columns", []) if c.get("role") == "id"), None)
    rl = rows_label(_display(adv, r.table, id_col) if id_col else None, tn, r.table, sem.get("grain"))
    out.append({"id": "rows", "label": rl, "agg": "count(*)",
                "fmt": "integer", "additive": True, "main": not out})
    if r.order and r.order != r.customer:  # an order / invoice number (a patient id is not an order)
        od = _display(adv, r.table, r.order)
        is_order = any(w in f"{r.order} {od['ar']} {od['en']}".lower() for w in ("invoice", "order", "receipt", "bill", "فاتور", "طلب", "إيصال", "ايصال"))
        ol = count_label(od) if not count_label(od)["ar"].startswith("عدد القيم") else \
            ({"ar": "عدد الفواتير / الطلبات", "en": "Orders"} if is_order else count_label(od))
        # one row per order: the order count IS the row count - kept for the average order value, not shown twice
        out.append({"id": "orders", "label": ol, "hidden": ol["ar"] == rl["ar"],
                    "agg": f"count(DISTINCT {qi(r.order)})", "fmt": "integer", "additive": False})
        if expr and is_order:
            out.append({"id": "avg_order", "label": {"ar": "متوسط قيمة الفاتورة", "en": "Average order value"},
                        "ratio": ("value", "orders"), "fmt": "money", "additive": False})
    if r.quantity and r.quantity not in (r.revenue,):
        out.append({"id": "qty", "label": total_label(_display(adv, r.table, r.quantity)), "agg": f"sum({qi(r.quantity)})",
                    "fmt": "integer", "additive": True})
    if expr and r.cost and r.quantity:
        out.append({"id": "cogs", "label": {"ar": "التكلفة", "en": "Cost"}, "hidden": True,
                    "agg": f"sum(CASE WHEN ({expr.replace('{', chr(34)).replace('}', chr(34))}) IS NOT NULL "
                           f"THEN {qi(r.quantity)} * {qi(r.cost)} END)", "fmt": "money", "additive": True})
        out.append({"id": "margin", "label": {"ar": "هامش الربح", "en": "Gross margin"}, "margin": ("value", "cogs"),
                    "fmt": "percent", "additive": False})
    if r.customer:
        cd = _display(adv, r.table, r.customer)
        out.append({"id": "customers", "label": count_label(cd),
                    "agg": f"count(DISTINCT {qi(r.customer)})", "fmt": "integer", "additive": False})
    # every other money column as a total (driver pay, commission, fees, discounts) - unit prices are never summed
    cols = {c["name"]: c for c in sem.get("columns", [])}
    taken = {main_col, r.revenue, r.price, r.cost, r.quantity}
    COSTLY = ("خصم", "discount", "تكلف", "cost", "مصروف", "expense", "غرام", "penalt", "رسوم استرداد", "refund", "خسار", "loss")
    for c, info in cols.items():
        if c in taken or c not in r.types or info.get("role") not in ("amount", "cost", "salary"):
            continue
        lab = _display(adv, r.table, c)
        costly = any(w in f"{c} {lab['ar']} {lab['en']}".lower() for w in COSTLY)
        out.append({"id": f"sum:{c}", "label": total_label(lab), "agg": f"sum({qi(c)})", "fmt": "money", "additive": True,
                    "better": "down" if costly else "up", "rank": 3})
    # how many drivers / restaurants / doctors / products the records involve (a name and its id counted once)
    seen = {m["label"]["ar"] for m in out}
    n_ent = 0
    for c, info in cols.items():
        if n_ent >= 3 or c in (r.customer, r.order, id_col) or c not in r.types or info.get("role") not in ("foreign_key", "entity_name"):
            continue
        cl = count_label(_display(adv, r.table, c))
        if cl["ar"].startswith("عدد القيم") or cl["ar"] in seen:
            continue
        seen.add(cl["ar"])
        n_ent += 1
        out.append({"id": f"count:{c}", "label": cl, "agg": f"count(DISTINCT {qi(c)})", "fmt": "integer", "additive": False, "rank": 4})
    # the order cards appear in: main total, counts, other money, entities, averages, the rest
    rank = {"value": 0, "rows": 1, "orders": 1, "customers": 4, "qty": 6, "avg_order": 6, "margin": 2}
    for i, m in enumerate(out):
        m.setdefault("rank", rank.get(m["id"], 5 if m["id"].startswith(("avg:", "share:")) else 7))
        m["_i"] = i
    out.sort(key=lambda m: (m["rank"], m["_i"]))
    for m in out:
        m.pop("_i", None)
    return out


def _dimensions(adv: Advisor, r: Roles) -> list[dict]:
    """Columns to filter and slice by: the business's own groupings first (branch, category, product), then
    the other categorical columns with a sensible number of values."""
    first = [c for c in (r.location, r.category, r.item) if c]
    cols = first + [c for c in r.entities if c not in first]
    out = []
    for c in cols:
        n = adv.con.execute(f"SELECT count(DISTINCT {qi(c)}) FROM {_src(r)}").fetchone()[0]
        if 2 <= n <= 20000:
            out.append({"column": c, "label": getattr(r, "_rel_labels", {}).get(c) or _display(adv, r.table, c), "values": n,
                        "role": "location" if c == r.location else "category" if c == r.category else
                                "item" if c == r.item else r.roles.get(c, "category")})
    return out[:MAX_DIMS + 4]


def meta(project: Project) -> dict:
    with open_advisor(project) as adv:
        tables = []
        biggest = max(adv.rows.values()) if adv.rows else 0
        for r in list(adv.tables.values()):
            # a short list (staff, products) is not an activity to explore - unless it is all the data there is
            if adv.rows[r.table] < 200 and adv.rows[r.table] < biggest:
                continue
            _attach_related(adv, r)
            lo, hi = adv.date_range(r.table, r.date) if r.date else (None, None)
            if r.date and not lo:
                lo = hi = None
            tables.append({
                "table": r.table, "label": _table_name(adv, r.table), "rows": adv.rows[r.table],
                "date": r.date if lo else None, "timestamp": bool(lo) and r.timestamp,
                "start": lo.isoformat() if lo else None, "end": hi.isoformat() if hi else None,
                "measures": [{k: m[k] for k in ("id", "label", "fmt")} for m in _measures(adv, r) if not m.get("hidden")],
                "dimensions": _dimensions(adv, r),
                "numeric": [c for c, ty in r.types.items() if ty in ("integer", "float")],
            })
        tables.sort(key=lambda t: (t["date"] is None, -(len(t["measures"])), -t["rows"]))
        return {"tables": tables}


def values(project: Project, table: str, column: str, q: str = "", limit: int = 50) -> list[dict]:
    with open_advisor(project) as adv:
        r = _roles(adv, table)
        if column not in r.types:
            raise ExploreError("unknown column")
        where = f"{qi(column)} IS NOT NULL" + (f" AND CAST({qi(column)} AS VARCHAR) ILIKE {_lit('%' + q + '%')}" if q else "")
        rows = adv.con.execute(f"SELECT CAST({qi(column)} AS VARCHAR) AS v, count(*) FROM {_src(r)} "
                               f"WHERE {where} GROUP BY 1 ORDER BY 2 DESC LIMIT {int(limit)}").fetchall()
        return [{"value": v, "count": n} for v, n in rows]


def _roles(adv: Advisor, table: str) -> Roles:
    r = adv.tables.get(table)
    if r is None:
        raise ExploreError("unknown table")
    _attach_related(adv, r)
    return r


def _src(r: Roles) -> str:
    return getattr(r, "_src", None) or qi(clean_view(r.table))


def _attach_related(adv: Advisor, r: Roles) -> None:
    """Groupings of the tables this one points to (a claim's visit -> its hospital and department; a sale's
    product -> its supplier), joined in so they can filter and slice this table too. Only many-to-one links
    whose key is unique on the other side are used, so no row is ever counted twice."""
    if hasattr(r, "_src"):
        return
    r._src, r._rel_labels = None, {}
    joins, cols = [], []
    for i, rel in enumerate(adv.semantic.get("relations", [])):
        if rel.get("from_table") != r.table or rel.get("to_table") not in adv.tables:
            continue
        other = adv.tables[rel["to_table"]]
        key = rel["to_column"]
        n, d = adv.con.execute(f"SELECT count({qi(key)}), count(DISTINCT {qi(key)}) FROM {qi(clean_view(other.table))}").fetchone()
        if not n or n != d:
            continue
        tname = None
        for t in adv.semantic["tables"]:
            if t["name"] == other.table and isinstance(t.get("display_name"), dict):
                tname = t["display_name"]
        added = False
        own = {c["name"] for t in adv.semantic["tables"] if t["name"] == other.table for c in t["columns"]}
        for c in other.entities:
            if c not in own or c in r.types or c == key:  # only the other table's own columns (no chains)
                continue
            alias = f"{c} ({other.table})"
            if alias in r.types:
                continue
            cols.append(f"y{i}.{qi(c)} AS {qi(alias)}")
            r.types[alias] = other.types.get(c, "text")
            r.roles[alias] = other.roles.get(c, "category")
            r.entities.append(alias)
            lab = _display(adv, other.table, c)
            tl = tname or {"ar": other.table, "en": other.table}
            r._rel_labels[alias] = {"ar": f"{lab['ar']} ({tl['ar']})", "en": f"{lab['en']} ({tl['en']})"}
            added = True
        if added:
            joins.append(f"LEFT JOIN {qi(clean_view(other.table))} y{i} ON CAST(x.{qi(rel['from_column'])} AS VARCHAR) = "
                         f"CAST(y{i}.{qi(key)} AS VARCHAR)")
    if cols:
        r._src = f"(SELECT x.*, {', '.join(cols)} FROM {qi(clean_view(r.table))} x {' '.join(joins)}) AS src"


# ------------------------------------------------------------------ the live query


def _where(r: Roles, filters: dict, start: date | None, end: date | None) -> str:
    parts = [f"{qi(r.date)} IS NOT NULL"] if (r.date and (start or end)) else ["TRUE"]
    for col, vals in (filters or {}).items():
        if col not in r.types:
            raise ExploreError(f"unknown column {col}")
        vals = [v for v in (vals or []) if v is not None]
        if vals:
            parts.append(f"CAST({qi(col)} AS VARCHAR) IN ({', '.join(_lit(v) for v in vals)})")
    if start and r.date:
        parts.append(f"CAST({qi(r.date)} AS DATE) >= {_lit(start.isoformat())}")
    if end and r.date:
        parts.append(f"CAST({qi(r.date)} AS DATE) <= {_lit(end.isoformat())}")
    return " AND ".join(parts)


def _shift_year(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February
        return d.replace(year=d.year + years, day=28)


def _agg_row(adv: Advisor, r: Roles, ms: list[dict], where: str) -> dict:
    plain = [m for m in ms if "agg" in m]
    row = adv.con.execute(f"SELECT {', '.join(m['agg'] for m in plain)} FROM {_src(r)} WHERE {where}").fetchone()
    vals = {m["id"]: (float(v) if v is not None else None) for m, v in zip(plain, row)}
    for m in ms:
        if "ratio" in m:
            a, b = (vals.get(x) for x in m["ratio"])
            vals[m["id"]] = a / b if a is not None and b else None
        if "margin" in m:
            a, b = (vals.get(x) for x in m["margin"])
            vals[m["id"]] = (a - b) / a * 100 if a and b is not None else None
    return vals


def _key_sql(r: Roles, grain: str) -> str:
    d = f"CAST({qi(r.date)} AS DATE)"
    if grain == "quarter":
        return f"strftime({d}, '%Y') || '-Q' || CAST(quarter({d}) AS VARCHAR)"
    return f"strftime({d}, '{GRAINS[grain]}')"


def _pct(a, b):
    return None if a is None or not b else (a - b) / abs(b) * 100


def explore(project: Project, table: str, filters: dict | None = None, start: str | None = None, end: str | None = None,
            grain: str | None = None, measure: str = "value", dims: list[str] | None = None) -> dict:
    with open_advisor(project) as adv:
        r = _roles(adv, table)
        ms = _measures(adv, r)
        by_id = {m["id"]: m for m in ms}
        main = by_id.get(measure) or next(m for m in ms if m.get("main"))
        if not (main.get("additive") or main.get("avg")):
            main = next(m for m in ms if m.get("main"))
        dated = bool(r.date) and adv.date_range(r.table, r.date)[0] is not None
        if not dated:
            return _explore_undated(adv, r, ms, main, filters or {}, dims)
        w = main.get("weight") or "count(*)"
        lo, hi = adv.date_range(r.table, r.date)
        s = date.fromisoformat(start) if start else lo
        e = date.fromisoformat(end) if end else hi
        if s > e:
            raise ExploreError("start after end")
        span = (e - s).days + 1
        grain = grain if grain in GRAINS else ("day" if span <= 62 else "week" if span <= 200 else "month")
        where = _where(r, filters or {}, s, e)
        prev_s, prev_e = s - timedelta(days=span), s - timedelta(days=1)
        yoy_s, yoy_e = _shift_year(s, -1), _shift_year(e, -1)
        cur = _agg_row(adv, r, ms, where)
        prev = _agg_row(adv, r, ms, _where(r, filters or {}, prev_s, prev_e)) if prev_s >= lo else {}
        yoy = _agg_row(adv, r, ms, _where(r, filters or {}, yoy_s, yoy_e)) if yoy_s >= lo else {}

        view = _src(r)
        # trend (current) and the same periods one year earlier
        key = _key_sql(r, grain)
        trend_rows = adv.con.execute(f"SELECT {key} AS k, {main['agg']}, {w} FROM {view} WHERE {where} GROUP BY 1 ORDER BY 1").fetchall()
        trend = [{"key": k, "value": float(v) if v is not None else None} for k, v, _ in trend_rows]
        # every KPI's own history over the same periods (rates and averages too: margin, average invoice,
        # waiting time), from one grouped query; a period without data stays empty, never a fake zero
        plain = [m for m in ms if "agg" in m]
        rows = adv.con.execute(f"SELECT {key} AS k, {', '.join(m['agg'] for m in plain)} FROM {view} WHERE {where} "
                               f"GROUP BY 1 ORDER BY 1").fetchall()
        spark_keys = [k for k, *_ in rows][-400:]
        per = []
        for k, *vals in rows[-400:]:
            v = {m["id"]: (float(x) if x is not None else None) for m, x in zip(plain, vals)}
            for m in ms:
                if "ratio" in m:
                    a, b = (v.get(x) for x in m["ratio"])
                    v[m["id"]] = a / b if a is not None and b else None
                if "margin" in m:
                    a, b = (v.get(x) for x in m["margin"])
                    v[m["id"]] = (a - b) / a * 100 if a and b is not None else None
            per.append(v)
        spark = {m["id"]: [x.get(m["id"]) for x in per] for m in ms if not m.get("hidden")}
        last_year = []
        if yoy_s >= lo:
            ly = dict(adv.con.execute(f"SELECT {key}, {main['agg']} FROM {view} WHERE "
                                      f"{_where(r, filters or {}, yoy_s, yoy_e)} GROUP BY 1").fetchall())
            for t in trend:
                k = t["key"]
                try:
                    lk = str(int(k[:4]) - 1) + k[4:]
                except ValueError:
                    lk = None
                last_year.append(float(ly[lk]) if lk in ly and ly[lk] is not None else None)

        # breakdowns by each dimension: value now, share, and change vs the previous period
        dlist = _dimensions(adv, r)
        wanted = [d for d in dlist if not dims or d["column"] in dims][:MAX_DIMS]
        breakdowns = []
        checks = []
        total = cur.get(main["id"]) or 0
        if trend_rows:
            checks.append({"check": "total = sum of trend periods" if not main.get("avg") else "average = weighted average of periods",
                           "passed": _combine_ok(main, [(v, n) for _, v, n in trend_rows], total)})
        pwhere = _where(r, filters or {}, prev_s, prev_e) if prev_s >= lo else "FALSE"
        for d in wanted:
            c = qi(d["column"])
            rows = adv.con.execute(f"""
                WITH cur AS (SELECT CAST({c} AS VARCHAR) AS k, {main['agg']} AS v, {w} AS n FROM {view} WHERE {where} GROUP BY 1),
                     prv AS (SELECT CAST({c} AS VARCHAR) AS k, {main['agg']} AS v FROM {view} WHERE {pwhere} GROUP BY 1)
                SELECT cur.k, cur.v, prv.v, cur.n FROM cur LEFT JOIN prv USING (k) ORDER BY cur.v DESC NULLS LAST""").fetchall()
            checks.append({"check": f"total = sum of {d['column']}", "passed": _combine_ok(main, [(v, n) for _, v, _, n in rows], total)})
            rows = [(k, v, pv) for k, v, pv, _ in rows]
            items = [{"key": k, "value": float(v) if v is not None else None, "prev": float(pv) if pv is not None else None,
                      "share": (float(v) / total * 100) if v is not None and total and not main.get("avg") else None,
                      "change": _pct(float(v) if v is not None else None, float(pv) if pv is not None else None)}
                     for k, v, pv in rows]
            gone = adv.con.execute(f"""
                WITH cur AS (SELECT DISTINCT CAST({c} AS VARCHAR) AS k FROM {view} WHERE {where})
                SELECT CAST({c} AS VARCHAR), {main['agg']} FROM {view} WHERE {pwhere}
                AND CAST({c} AS VARCHAR) NOT IN (SELECT k FROM cur WHERE k IS NOT NULL) GROUP BY 1""").fetchall()                 if not main.get("avg") else []
            top, rest = items[:TOP], items[TOP:]
            breakdowns.append({"column": d["column"], "label": d["label"], "role": d["role"], "count": len(items),
                               "items": top, "others": sum(x["value"] or 0 for x in rest) if rest else None,
                               "others_count": len(rest),
                               "lost": [{"key": k, "prev": float(v or 0)} for k, v in gone],
                               "pareto": _pareto(items, total) if len(items) >= 10 and not main.get("avg") else None,
                               "targets": _targets(adv, r, d["column"], [x["key"] for x in top], where)})

        heat = None
        if r.timestamp:
            rows = adv.con.execute(f"SELECT isodow({qi(r.date)}), hour({qi(r.date)}), {main['agg']} FROM {view} WHERE {where} "
                                   f"GROUP BY 1, 2").fetchall()
            heat = [[int(dw) - 1, int(h), float(v or 0)] for dw, h, v in rows]
        weekday = [[int(dw) - 1, float(v or 0)] for dw, v in adv.con.execute(
            f"SELECT isodow(CAST({qi(r.date)} AS DATE)), {main['agg']} FROM {view} WHERE {where} GROUP BY 1 ORDER BY 1").fetchall()]

        try:
            from app.targets import for_kpis
            kt = for_kpis(adv, r, ms, filters or {})
        except Exception:
            kt = {}
        kpis = []
        for m in ms:
            if m.get("hidden"):
                continue
            v = cur.get(m["id"])
            kpis.append({"id": m["id"], "label": m["label"], "fmt": m["fmt"], "value": v,
                         "prev": prev.get(m["id"]), "yoy": yoy.get(m["id"]),
                         "change": (v - prev[m["id"]]) if m["fmt"] == "percent" and v is not None and prev.get(m["id"]) is not None
                         else _pct(v, prev.get(m["id"])),
                         "change_yoy": (v - yoy[m["id"]]) if m["fmt"] == "percent" and v is not None and yoy.get(m["id"]) is not None
                         else _pct(v, yoy.get(m["id"])),
                         "points": m["fmt"] == "percent", "spark": spark.get(m["id"]), "better": m.get("better", "up"), "additive": bool(m.get("additive")),
                         "target": kt.get(m["id"])})
        # small multiples: the main measure over time for each branch / department / category (few members)
        multiples = None
        mdim = next((x for x in dlist if x["role"] == "location" and 2 <= x["values"] <= 12), None) or \
            next((x for x in dlist if x["role"] == "category" and 2 <= x["values"] <= 12), None)
        if mdim and len(trend) > 2:
            c = qi(mdim["column"])
            rows = adv.con.execute(f"SELECT CAST({c} AS VARCHAR), {key}, {main['agg']} FROM {view} WHERE {where} AND {c} IS NOT NULL "
                                   f"GROUP BY 1, 2").fetchall()
            keys = [t_["key"] for t_ in trend]
            series = {}
            for k_, p_, v_ in rows:
                series.setdefault(k_, {})[p_] = float(v_) if v_ is not None else None
            multiples = {"column": mdim["column"], "label": mdim["label"], "keys": keys,
                         "items": sorted(({"key": k_, "values": [s_.get(p_) for p_ in keys]} for k_, s_ in series.items()),
                                         key=lambda x: -(sum(v for v in x["values"] if v) if not main.get("avg") else
                                                         (x["values"][-1] or 0)))}
        tline = kt.get(main["id"]) if kt.get(main["id"], {}).get("monthly") and grain == "month" else None
        return {
            "multiples": multiples, "target_line": tline, "data_end": hi.isoformat(), "spark_keys": spark_keys,
            "table": r.table, "measure": {"id": main["id"], "label": main["label"], "fmt": main["fmt"], "better": main.get("better", "up")},
            "period": {"start": s.isoformat(), "end": e.isoformat(), "days": span},
            "previous": {"start": prev_s.isoformat(), "end": prev_e.isoformat()} if prev_s >= lo else None,
            "last_year": {"start": yoy_s.isoformat(), "end": yoy_e.isoformat()} if yoy_s >= lo else None,
            "grain": grain, "kpis": kpis, "trend": trend, "trend_last_year": last_year,
            "breakdowns": breakdowns, "heat": heat, "weekday": weekday,
            "verification": {"status": "verified" if all(c["passed"] for c in checks) else "failed", "checks": checks},
        }


def _targets(adv: Advisor, r: Roles, column: str, keys: list, where: str) -> list[dict]:
    """The user's targets for the members shown (Targets page), in the dashboard's own period and filters."""
    from app.targets import for_breakdown
    try:
        return for_breakdown(adv, r, column, [k for k in keys if k is not None], where)
    except Exception:
        return []


def _pareto(items: list[dict], total: float) -> dict:
    vals = sorted((x["value"] or 0 for x in items), reverse=True)
    if not total:
        return None
    n = len(vals)
    k = max(1, round(n * 0.2))
    acc, cum = 0.0, []
    step = max(1, n // 50)
    for i, v in enumerate(vals, 1):
        acc += v
        if i % step == 0 or i == n:
            cum.append([round(i / n * 100, 2), round(acc / total * 100, 2)])
    return {"top20_share": sum(vals[:k]) / total * 100, "items": n, "curve": cum}


def _explore_undated(adv: Advisor, r: Roles, ms: list[dict], main: dict, filters: dict, dims) -> dict:
    """Data without dates (a list of employees, students, customers...): KPIs and breakdowns, no time views."""
    where = _where(r, filters, None, None)
    cur = _agg_row(adv, r, ms, where)
    view = _src(r)
    total = cur.get(main["id"]) or 0
    breakdowns, checks = [], []
    for d in [d for d in _dimensions(adv, r) if not dims or d["column"] in dims][:MAX_DIMS]:
        c = qi(d["column"])
        rows = adv.con.execute(f"SELECT CAST({c} AS VARCHAR), {main['agg']} AS v, {main.get('weight') or 'count(*)'} FROM {view} "
                               f"WHERE {where} GROUP BY 1 ORDER BY 2 DESC NULLS LAST").fetchall()
        checks.append({"check": f"total = sum of {d['column']}", "passed": _combine_ok(main, [(v, n) for _, v, n in rows], total)})
        items = [{"key": k, "value": float(v) if v is not None else None,
                  "share": float(v) / total * 100 if v is not None and total and not main.get("avg") else None, "change": None}
                 for k, v, _ in rows]
        breakdowns.append({"column": d["column"], "label": d["label"], "role": d["role"], "count": len(items),
                           "items": items[:TOP], "others": sum(x["value"] or 0 for x in items[TOP:]) if len(items) > TOP else None,
                           "others_count": max(0, len(items) - TOP),
                           "pareto": _pareto(items, total) if len(items) >= 10 and not main.get("avg") else None,
                           "targets": _targets(adv, r, d["column"], [x["key"] for x in items[:TOP]], where)})
    try:
        from app.targets import for_kpis
        kt = for_kpis(adv, r, ms, filters)
    except Exception:
        kt = {}
    kpis = [{"id": m["id"], "label": m["label"], "fmt": m["fmt"], "value": cur.get(m["id"]), "prev": None, "yoy": None,
             "change": None, "change_yoy": None, "points": m["fmt"] == "percent", "spark": None, "better": m.get("better", "up"),
             "target": kt.get(m["id"])} for m in ms if not m.get("hidden")]
    return {"table": r.table, "measure": {"id": main["id"], "label": main["label"], "fmt": main["fmt"], "better": main.get("better", "up")},
            "multiples": None, "target_line": None, "data_end": None,
            "period": None, "previous": None, "last_year": None, "grain": None, "kpis": kpis, "trend": [],
            "trend_last_year": [], "breakdowns": breakdowns, "heat": None, "weekday": [],
            "verification": {"status": "verified" if all(c["passed"] for c in checks) else "failed", "checks": checks}}


def _combine_ok(main: dict, parts: list, total) -> bool:
    """A sum must equal the sum of its parts; an average must equal the weighted average of its parts."""
    total = total or 0
    if main.get("avg"):
        n = sum(int(w or 0) for _, w in parts)
        if not n:
            return True
        combined = sum(float(v or 0) * int(w or 0) for v, w in parts) / n
    else:
        combined = sum(float(v or 0) for v, _ in parts)
    return math.isclose(combined, total, rel_tol=1e-9, abs_tol=1e-6)
