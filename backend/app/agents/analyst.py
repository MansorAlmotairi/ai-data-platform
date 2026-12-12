"""Agent 3 - Analyst (KPI planning + computation).

1. LLM: bind the domain library's slots to real columns/values, and propose a few extra
   KPIs specific to this dataset - always as declarative specs, never free SQL.
2. Code: validate every binding against the database (columns exist, types fit,
   category values really occur).
3. Compute every KPI twice (DuckDB + pandas) on the clean views and verify.
Output: kpi_plan.json + metrics.json.
"""

from __future__ import annotations

import json
import re

from pydantic import ValidationError

from app.engine.db import qi, safe_conn
from app.engine.metric_spec import (Bindings, KPISpec, PandasEngine, Resolver, SpecError, run_sql,
                                    sort_groups)
from app.engine.storage import Project
from app.kpi_library import generic_kpis, load_library
from app.llm import LLMClient
from app.verification.checks import verify

MAX_CUSTOM = 6
NUMBER_TYPES = {"integer", "float"}
DATE_TYPES = {"date", "timestamp"}

SYSTEM = """You are the Analyst agent of a data-analysis platform.
You receive (1) the semantic model of a dataset and (2) a KPI library with named slots.

Return ONE JSON object:
{
  "table_bindings":  {"<table slot>": "<real table name>"},
  "column_bindings": {"<column slot>": "<real column name>"},
  "value_bindings":  {"<value slot>": "<exact value as it appears in the data>"},
  "custom_kpis": [ ... up to 6 extra KPIs ... ]
}

Binding rules:
- Bind a slot ONLY when a column clearly has that meaning. Leave it out otherwise.
- A column slot must be bound to a column of the table bound to the slot's table.
- One column may serve several slots if appropriate.
- Value slots: copy the exact value from the column's top_values (same spelling and case).

Custom KPIs: valuable, dataset-specific KPIs that the library does not already cover.
Each must answer a question a manager would actually ask. Do NOT propose:
- KPIs whose answer is obvious from the profile (e.g. lines per invoice when invoice ids are
  unique per row, counts of something that cannot exist in this data);
- KPIs about returns/refunds/negative values: rows with impossible values are removed before
  analysis, so such KPIs would be empty;
- ratios whose meaning is unclear. Name every KPI so its number is self-explanatory
  (e.g. "female average salary as % of male average salary").
Each custom KPI:
{"id": "snake_case", "name": {"ar": "...", "en": "..."}, "description": {"ar": "...", "en": "..."},
 "format": "currency|number|integer|percent|days|score",
 "spec": <spec>}
<spec> grammar (use real table names; columns written as {exact column name}):
  {"shape": "scalar", "table": T, "measure": M, "filters": [F]}
  {"shape": "breakdown", "table": T, "group_by": "{col}", "measure": M, "sort": "desc|asc", "limit": N}
  {"shape": "timeseries", "table": T, "time": {"column": "{date col}", "grain": "month|quarter|year"}, "measure": M}
  {"shape": "rank", "table": T, "rank": {"columns": ["{col}", ...], "order_by": "{col}", "direction": "desc", "limit": 10}}
  ratio instead of measure: "ratio": {"numerator": M, "denominator": M, "scale": 100}
  difference instead of measure: "difference": {"left": M, "right": M}   (e.g. revenue minus expenses,
     units in minus units out: two measures of the same column with different filters)
  time grains: day | week | month | quarter | year, and "hour" (hour of day) / "weekday" (day of week)
  M = {"agg": "sum|avg|count|count_distinct|min|max|median", "expr": "{col} or arithmetic of columns", "filters": [F]}
      (count of rows: {"agg": "count"} without expr)
  F = {"column": "{col}", "op": "=|!=|>|>=|<|<=|in|not_null", "value": <literal>}
Expressions may only contain columns, numbers and + - * / ( ).
"""


def run_analyst(project: Project, llm: LLMClient, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    semantic = project.load("semantic_model")
    profile = project.load("profile")
    library = load_library(semantic["domain"])

    say("analyst", "planning the key performance indicators")
    answer = _ask_llm(semantic, profile, library, llm)

    with safe_conn(project) as con:
        table_cols = {t["name"]: [c["name"] for c in t["columns"]] for t in semantic["tables"]}
        table_types = {t["name"]: {c["name"]: c["type"] for c in t["columns"]} for t in semantic["tables"]}
        bindings, binding_notes = _validate_bindings(con, answer, library, semantic)
        resolver = Resolver(bindings, table_cols, table_types)

        planned, skipped = [], []
        candidates = []
        if library:
            candidates += [dict(k, source="library") for k in _with_derived(library)]
            # tables the library does not cover (a stock sheet next to sales, a leaves sheet...) still get KPIs
            covered = set(bindings.tables.values())
            rest = {"tables": [t for t in semantic["tables"] if t["name"] not in covered]}
            candidates += [dict(k, source="generic") for k in generic_kpis(rest)]
        else:
            candidates += [dict(k, source="generic") for k in generic_kpis(semantic)]
        for k in (answer.get("custom_kpis") or [])[:MAX_CUSTOM]:
            if isinstance(k, dict) and k.get("id") and k.get("spec"):
                candidates.append(dict(k, id=f"custom_{k['id']}", source="custom"))

        for k in candidates:
            spec, reason = _pick_spec(k, resolver, con)
            if spec is None:
                skipped.append({"id": k["id"], "source": k["source"], "reason": reason})
            else:
                planned.append((k, spec))

        say("analyst", f"computing and verifying {len(planned)} KPIs")
        engine = PandasEngine(con, resolver)
        metrics = []
        for k, spec in planned:
            m = _compute(con, engine, resolver, k, spec, semantic)
            if m["verification"]["status"] == "no_data":
                skipped.append({"id": k["id"], "source": k["source"], "reason": "no data after cleaning"})
            else:
                metrics.append(m)

    plan = {
        "domain": semantic["domain"],
        "library": bool(library),
        "bindings": {"tables": bindings.tables, "columns": {k: list(v) for k, v in bindings.columns.items()},
                     "values": bindings.values},
        "binding_notes": binding_notes,
        "planned": [k["id"] for k, _ in planned],
        "skipped": skipped,
    }
    project.save("kpi_plan", plan)
    result = {
        "kpis": metrics,
        "summary": {
            "computed": len(metrics),
            "verified": sum(m["verification"]["status"] == "verified" for m in metrics),
            "failed": sum(m["verification"]["status"] == "failed" for m in metrics),
            "no_data": sum(m["verification"]["status"] == "no_data" for m in metrics),
            "skipped": len(skipped),
        },
    }
    project.save("metrics", result)
    return result


# ----------------------------------------------------------------------- LLM call


def _ask_llm(semantic: dict, profile: dict, library: dict | None, llm: LLMClient) -> dict:
    top = {(t["table"], c["name"]): c.get("top_values") for t in profile["tables"] for c in t["columns"]}
    model = {
        "domain": semantic["domain"],
        "tables": [{
            "name": t["name"], "rows": t["rows"], "description": t["description"]["en"],
            "columns": [dict(
                {"name": c["name"], "type": c["type"], "role": c["role"], "meaning": c["description"]["en"]},
                **({"top_values": [v for v, _ in top[(t["name"], c["name"])][:10]]}
                   if top.get((t["name"], c["name"])) and c["type"] == "text" and not c["is_pii"] else {}))
                for c in t["columns"]],
        } for t in semantic["tables"]],
    }
    lib = {"slots": library["slots"], "kpis": [k["id"] for k in library["kpis"]]} if library else \
        {"slots": {"tables": {}, "columns": {}, "values": {}}, "kpis": [],
         "note": "No library for this domain: generic KPIs are added automatically. Focus on custom_kpis."}
    return llm.chat_json(
        [{"role": "system", "content": SYSTEM},
         {"role": "user", "content": "Semantic model:\n" + json.dumps(model, ensure_ascii=False, default=str)
          + "\n\nKPI library:\n" + json.dumps(lib, ensure_ascii=False)}],
        reasoning=True, max_tokens=12000, purpose="analyst",
    )


# --------------------------------------------------------------------- validation


def _validate_bindings(con, answer: dict, library: dict | None, semantic: dict) -> tuple[Bindings, list[str]]:
    notes: list[str] = []
    real = {t["name"]: {c["name"]: c for c in t["columns"]} for t in semantic["tables"]}
    tables, columns, values = {}, {}, {}
    if not library:
        return Bindings({}, {}, {}), notes
    slots = library["slots"]

    for slot, table in (answer.get("table_bindings") or {}).items():
        if slot in slots.get("tables", {}) and table in real:
            tables[slot] = table
        else:
            notes.append(f"table slot {slot} -> {table}: rejected (unknown slot or table)")

    for slot, col in (answer.get("column_bindings") or {}).items():
        spec = slots.get("columns", {}).get(slot)
        if not spec:
            notes.append(f"column slot {slot}: unknown slot")
            continue
        table = tables.get(spec["table"])
        if not table or col not in real[table]:
            notes.append(f"column slot {slot} -> {col}: rejected (not a column of the bound table)")
            continue
        ctype = real[table][col]["type"]
        if (spec["type"] == "number" and ctype not in NUMBER_TYPES) or (spec["type"] == "date" and ctype not in DATE_TYPES):
            notes.append(f"column slot {slot} -> {col}: rejected (type {ctype} does not fit {spec['type']})")
            continue
        columns[slot] = (table, col)

    for slot, val in (answer.get("value_bindings") or {}).items():
        spec = slots.get("values", {}).get(slot)
        if not spec or spec["column"] not in columns:
            notes.append(f"value slot {slot}: rejected (unknown slot or its column is not bound)")
            continue
        table, col = columns[spec["column"]]
        n = con.execute(f"SELECT count(*) FROM {qi(table)} WHERE {qi(col)} = ?", [val]).fetchone()[0]
        if n == 0:
            close = _closest_value(con, table, col, val)
            if close is None:
                notes.append(f"value slot {slot} = {val!r}: rejected (value does not occur in {col})")
                continue
            notes.append(f"value slot {slot} = {val!r}: matched to the data value {close!r}")
            val = close
        values[slot] = val
    return Bindings(tables, columns, values), notes


def _norm_value(v) -> str:
    """Spelling-insensitive form: case, spaces, Arabic article, hamza / ta marbuta / alef maqsura variants."""
    t = str(v).strip().lower()
    t = re.sub(r"[ً-ْـ]", "", t)                      # harakat, tatweel
    t = t.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"}))
    t = " ".join(w[2:] if w.startswith("ال") and len(w) > 4 else w for w in re.split(r"[\s_\-]+", t))
    return t.strip()


def _closest_value(con, table: str, col: str, val) -> str | None:
    """The one data value that is the same word as `val` spelled differently ('الإيرادات' vs 'إيرادات')."""
    rows = con.execute(f"SELECT DISTINCT CAST({qi(col)} AS VARCHAR) FROM {qi(table)} WHERE {qi(col)} IS NOT NULL LIMIT 500").fetchall()
    target = _norm_value(val)
    hits = [v for (v,) in rows if _norm_value(v) == target]
    return hits[0] if len(hits) == 1 else None


def _with_derived(library: dict) -> list[dict]:
    """Library KPIs, each also tried with derived slots spelled out (revenue -> quantity x unit_price)."""
    derived = library.get("derived") or {}
    out = []
    for k in library["kpis"]:
        alts = list(k.get("alternatives") or [])
        for slot, expr in derived.items():
            for raw in [k.get("spec"), *(k.get("alternatives") or [])]:
                text = json.dumps(raw, ensure_ascii=False) if raw else ""
                if "{" + slot + "}" in text:
                    alts.append(json.loads(text.replace("{" + slot + "}", "(" + expr + ")")))
        out.append(dict(k, alternatives=alts))
    return out


def _pick_spec(kpi: dict, r: Resolver, con=None) -> tuple[KPISpec | None, str]:
    reason = "no spec"
    for raw in [kpi.get("spec"), *(kpi.get("alternatives") or [])]:
        if not raw:
            continue
        try:
            spec = KPISpec.model_validate(raw)
            signed = raw.get("requires_signed") if isinstance(raw, dict) else None
            if signed and con is not None:
                # a "positive = income, negative = expense" reading only fits amounts that really have both signs;
                # on all-positive amounts it would silently sum everything
                col = r.column("{" + signed + "}", spec.table)
                neg = con.execute(f"SELECT count(*) FROM {qi('clean__' + r.b.table(spec.table))} WHERE {qi(col)} < 0").fetchone()[0]
                if not neg:
                    raise SpecError(f"{signed} has no negative values, so its sign cannot separate income from expenses")
            if r.b.table(spec.table) not in r.table_columns:
                raise SpecError(f"table not bound: {spec.table}")
            r.required(spec)
            return spec, ""
        except (ValidationError, SpecError) as exc:
            reason = str(exc).splitlines()[0][:300]
    return None, reason


# ------------------------------------------------------------------- computation


def _compute(con, engine: PandasEngine, r: Resolver, kpi: dict, spec: KPISpec, semantic: dict) -> dict:
    table = r.b.table(spec.table)
    base = {
        "id": kpi["id"],
        "source": kpi["source"],
        "name": kpi.get("name") or {"ar": kpi["id"], "en": kpi["id"]},
        "description": kpi.get("description"),
        "format": kpi.get("format", "number"),
        "shape": spec.shape,
        "table": table,
        "spec": spec.model_dump(exclude_none=True),
    }
    try:
        sql_res = run_sql(con, spec, r)
        pd_res = engine.run(spec)
    except Exception as exc:  # a KPI failing must never stop the others
        return dict(base, sql=None, verification={"status": "failed", "checks": [
            {"check": "execution", "passed": False, "detail": str(exc).splitlines()[0][:300]}]})

    check = verify(spec, sql_res, pd_res)
    rows_used = con.execute(f"SELECT count(*) FROM {qi('clean__' + table)}").fetchone()[0]
    out = dict(base, sql=sql_res["sql"], rows_used=rows_used, verification=check)
    if spec.shape == "scalar":
        out["value"] = sql_res["value"]
    elif spec.shape == "rank":
        cols = [r.column(c, table) for c in spec.rank.columns]
        out["columns"] = cols + [r.column(spec.rank.order_by, table) if spec.rank.order_by.count("{") == 1 else "value"]
        out["rows"] = sql_res["rows"]
    else:
        out["items"] = sort_groups(sql_res["groups"], spec)
        out["groups_count"] = len(sql_res["groups"])
        if "total" in sql_res:
            out["total"] = sql_res["total"]
    return out


def load_resolver(project: Project) -> Resolver:
    """Rebuild the slot resolver of a project that has already been analysed."""
    plan, semantic = project.load("kpi_plan"), project.load("semantic_model")
    b = plan["bindings"]
    bindings = Bindings(b["tables"], {k: tuple(v) for k, v in b["columns"].items()}, b["values"])
    return Resolver(bindings, {t["name"]: [c["name"] for c in t["columns"]] for t in semantic["tables"]},
                    {t["name"]: {c["name"]: c["type"] for c in t["columns"]} for t in semantic["tables"]})
