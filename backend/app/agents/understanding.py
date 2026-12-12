"""Agent 1 - Data Understanding.

Deterministic part: ingest files, infer types, profile tables, detect relations.
LLM part: decide the domain and the meaning (role) of every column, propose
validation rules that hold *by definition*, and name things in Arabic and English.
Output: profile.json + semantic_model.json (the semantic layer used by every later agent).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.config import get_settings
from app.engine.db import qi, raw_table, write_conn
from app.engine.infer import build_typed_table, types_to_dict
from app.engine.ingest import ingest_files, sources_to_dict
from app.engine.profile import detect_relations, profile_table
from app.engine.storage import Project
from app.llm import LLMClient

PROMPT_VERSION = 5  # bump when SYSTEM changes, so cached answers are not reused

DOMAINS = ["retail", "healthcare", "hr", "inventory", "finance", "education", "logistics", "real_estate",
           "subscriptions", "other"]
ROLES = ["id", "foreign_key", "date", "datetime", "amount", "price", "cost", "quantity", "count",
         "percentage", "rating", "age", "duration", "salary", "category", "entity_name",
         "person_name", "contact", "geo", "boolean", "text", "other"]
RULE_TYPES = ["calculation_mismatch", "date_order", "consistency"]
DUP_JUDGMENTS = ["duplicate", "legitimate", "uncertain"]
DUP_POLICIES = ["auto", "keep", "exclude"]

SYSTEM = f"""You are the Data Understanding agent of a data-analysis platform.
You receive a statistical profile of one or more tables (column names, inferred types,
statistics, percentiles and a few example values). You never see full data.

Return ONE JSON object:
{{
  "domain": one of {DOMAINS},
  "domain_confidence": 0..1,
  "summary": {{"ar": "...", "en": "..."}},
  "tables": [{{
    "name": "<table name exactly as given>",
    "description": {{"ar": "...", "en": "..."}},
    "grain": {{"ar": "what one row represents", "en": "..."}},
    "primary_key": "<column that uniquely identifies a row, or null>",
    "identical_rows": {{"judgment": "duplicate" | "legitimate" | "uncertain",
                       "reason": {{"ar": "...", "en": "..."}}}},
    "columns": [{{
      "name": "<exact column name>",
      "role": one of {ROLES},
      "display_name": {{"ar": "...", "en": "..."}},
      "description": {{"ar": "...", "en": "..."}},
      "unit": "currency" | "days" | "years" | "count" | "percent" | "score" | null,
      "non_negative": true/false,       // value can never be below 0 by definition
      "must_be_positive": true/false,   // value must be > 0 by definition (e.g. salary, unit price)
      "valid_min": number or null,      // only when the valid range is certain from the domain
      "valid_max": number or null,
      "can_be_future": true/false,      // see guidelines below
      "is_pii": true/false              // personal data: person names, phones, emails, national ids
    }}],
    "rules": [{{
      "id": "short_snake_case",
      "type": one of {RULE_TYPES},
      "description": {{"ar": "...", "en": "..."}},
      "condition_sql": "DuckDB boolean expression every VALID row satisfies",
      "columns": ["columns used"]
    }}]
  }}]
}}

Guidelines:
- Every column of every table must appear exactly once, with its exact name.
- valid_min / valid_max ONLY for naturally bounded measures: ages, ratings/scores,
  percentages, probabilities. Examples: patient age 0-120; employee age 18-70; a rating
  whose p01..p99 lie within 1..5 has scale 1-5; percentages 0-100. Data may contain errors,
  so use percentiles (p01/p99), not min/max, to recognise a rating scale.
  NEVER set a range for quantities, amounts, prices, costs, salaries, counts or durations
  (they have no natural upper bound); use non_negative / must_be_positive for them.
- Rules must hold BY DEFINITION (arithmetic identities, logical date order), never by
  business assumption. Good: total = quantity * unit_price; discharge_date >= admission_date;
  length_of_stay = days between admission and discharge. Bad (never propose): price must
  exceed cost, sales must be above zero, emergency stays must be short.
  Selling below cost, low sales or high costs are business facts, not data errors.
- can_be_future: false for every date that records an event that already happened
  (sale, order, transaction, admission, discharge, visit, hiring, birth, payment, creation).
  true ONLY for dates that point forward by nature (due date, expiry, scheduled / planned
  date, appointment, contract end, delivery estimate). Never set it to true because the
  profile shows future values: future values in an event-date column are data errors.
- Rules are only for relationships between TWO OR MORE columns. Single-column checks
  (positivity, ranges, missing values) are already covered by the column fields: do not
  repeat them as rules. Do not add "IS NULL OR" guards: rows with NULLs are skipped anyway.
- Only propose a rule if all its columns exist. For money arithmetic allow a tolerance:
  abs(a - b * c) <= 0.01. Quote column names with double quotes. DuckDB date difference:
  date_diff('day', "start_col", "end_col"). Use only column references, numbers,
  arithmetic, comparison, abs(), round(), coalesce(), date_diff().
- primary_key: only a column whose value is different on EVERY row (a line / visit / employee id).
  An invoice or order number shared by several lines of the same invoice is NOT a primary key.
- identical_rows: can two rows with exactly the same values in every column both be real?
  "legitimate": a row is a transaction line or event without its own unique id, so the same purchase
  (same product, price, quantity, date) can genuinely happen twice. "duplicate": a row describes a unique
  thing (one row per employee, per product, per patient visit with an id), so an identical copy is an error.
  "uncertain": cannot tell. Explain the reason in one short sentence based on what one row represents.
- Write Arabic text in clear Modern Standard Arabic.
"""


def run_understanding(project: Project, paths: list[Path], llm: LLMClient, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    with write_conn(project) as con:
        say("understanding", "reading files")
        sources = ingest_files(con, project, paths)
        say("understanding", "inferring column types and profiling")
        profiles = []
        for s in sources:
            types = types_to_dict(build_typed_table(con, s.table, s.columns))
            profiles.append(profile_table(con, s.table, types))
        relations = detect_relations(con, profiles) if len(profiles) > 1 else []

    profile = {"sources": sources_to_dict(sources), "tables": profiles, "relations": relations}
    project.save("profile", profile)

    say("understanding", "understanding the meaning of the data")
    semantic = _semantic_model(profile, llm)
    semantic["detected_domain"] = semantic["domain"]  # kept even if the user changes the domain later
    retyped = _identifiers_as_text(project, profile, semantic)
    if retyped:
        project.save("profile", profile)
    project.save("semantic_model", semantic)
    return semantic


ID_ROLES = {"id", "foreign_key"}


def _identifiers_as_text(project: Project, profile: dict, semantic: dict) -> list[str]:
    """Identifiers are labels, not quantities: an id column that looked numeric but also holds codes
    (e.g. invoice "C489449" for a cancellation) is re-typed as text, so those rows are not 'invalid'."""
    from app.engine.infer import typed_expr
    changed = []
    with write_conn(project) as con:
        for t in semantic["tables"]:
            pt = next(p for p in profile["tables"] if p["table"] == t["name"])
            fix = [c for c in t["columns"] if c["role"] in ID_ROLES and c["type"] in ("integer", "float")
                   and next(pc for pc in pt["columns"] if pc["name"] == c["name"]).get("invalid_count", 0) > 0]
            if not fix:
                continue
            names = {c["name"] for c in fix}
            cols = [c["name"] for c in t["columns"]]
            select = ", ".join(f"{typed_expr(n, 'text', None)} AS {qi(n)}" if n in names else qi(n) for n in cols)
            con.execute(f"CREATE OR REPLACE TABLE {qi(t['name'])} AS SELECT __row_id, {select} FROM "
                        f"(SELECT t.__row_id, " + ", ".join(
                            f"r.{qi(n)}" if n in names else f"t.{qi(n)}" for n in cols)
                        + f" FROM {qi(t['name'])} t JOIN {qi(raw_table(t['name']))} r USING (__row_id)) ORDER BY __row_id")
            for c in fix:
                c["type"] = "text"
                pc = next(p for p in pt["columns"] if p["name"] == c["name"])
                pc.update(type="text", invalid_count=0)
                changed.append(f"{t['name']}.{c['name']}")
    return changed


# --------------------------------------------------------------------- LLM call


def _semantic_model(profile: dict, llm: LLMClient) -> dict:
    compact = compact_profile(profile)
    payload = json.dumps(compact, ensure_ascii=False, default=str)
    cache = get_settings().data_dir / "cache" / f"semantic_{hashlib.sha256(f"{PROMPT_VERSION}|{payload}".encode()).hexdigest()[:24]}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))

    raw = llm.chat_json(
        [{"role": "system", "content": SYSTEM},
         {"role": "user", "content": "Data profile:\n" + payload}],
        reasoning=True, max_tokens=16000, purpose="understanding",
    )
    semantic = validate_semantic(raw, profile)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(semantic, ensure_ascii=False, indent=2), encoding="utf-8")
    return semantic


def compact_profile(profile: dict) -> dict:
    """What the LLM sees: statistics and masked examples only, never raw rows."""
    tables = []
    for t in profile["tables"]:
        cols = []
        for c in t["columns"]:
            item = {k: c[k] for k in ("name", "type", "null_pct", "distinct", "uniqueness") if k in c}
            for k in ("min", "max", "median", "mean", "p01", "p99", "negatives", "zeros", "invalid_count"):
                if c.get(k) not in (None, 0) or k in ("min", "max"):
                    if k in c:
                        item[k] = c[k]
            if "top_values" in c:
                if c["type"] == "text" and c["uniqueness"] > 0.5:
                    item["examples"] = [mask(v) for v, _ in c["top_values"][:3]]
                else:
                    item["top_values"] = c["top_values"][:8]
            cols.append(item)
        tables.append({"name": t["table"], "rows": t["rows"], "columns": cols})
    return {"tables": tables, "relations": profile.get("relations", [])}


def mask(value) -> str:
    """Hide personal data in examples: keep the shape, not the content."""
    s = str(value)
    if re.fullmatch(r"[A-Za-z]{0,4}[-_]?\d+", s):  # codes like INV-000123, E1001: not personal
        return s
    if re.fullmatch(r"[\d\s+\-()]{7,}", s):  # phone / national id
        return re.sub(r"\d(?=\d{2})", "•", s)
    if "@" in s:
        return s[0] + "•••@" + s.split("@")[-1]
    return " ".join(w[0] + "•" * min(len(w) - 1, 4) for w in s.split())


# ------------------------------------------------------------------- validation


def validate_semantic(raw: dict, profile: dict) -> dict:
    """Make sure the LLM answer matches reality: every table/column exists, enums are valid."""
    domain = raw.get("domain") if raw.get("domain") in DOMAINS else "other"
    by_name = {t.get("name"): t for t in raw.get("tables", []) if isinstance(t, dict)}
    tables = []
    for pt in profile["tables"]:
        rt = by_name.get(pt["table"], {})
        given = {c.get("name"): c for c in rt.get("columns", []) if isinstance(c, dict)}
        cols = []
        for pc in pt["columns"]:
            c = given.get(pc["name"], {})
            role = c.get("role") if c.get("role") in ROLES else _fallback_role(pc)
            cols.append({
                "name": pc["name"],
                "type": pc["type"],
                "role": role,
                "display_name": _bi(c.get("display_name"), pc["name"]),
                "description": _bi(c.get("description"), ""),
                "unit": c.get("unit"),
                "non_negative": bool(c.get("non_negative", False)),
                "must_be_positive": bool(c.get("must_be_positive", False)),
                "valid_min": _num(c.get("valid_min")),
                "valid_max": _num(c.get("valid_max")),
                "can_be_future": bool(c.get("can_be_future", False)),
                "is_pii": bool(c.get("is_pii", False)),
            })
        names = {c["name"] for c in cols}
        pk = rt.get("primary_key") if rt.get("primary_key") in names else None
        if pk is None:  # fallback: an id column that is (almost) unique
            ids = [pc for pc in pt["columns"] if pc["uniqueness"] >= 0.98 and pc["null_pct"] <= 1
                   and next(c for c in cols if c["name"] == pc["name"])["role"] == "id"]
            pk = max(ids, key=lambda pc: pc["uniqueness"])["name"] if ids else None
        rules = []
        for r in rt.get("rules", []) or []:
            if not isinstance(r, dict) or not r.get("condition_sql"):
                continue
            used = [c for c in r.get("columns", []) if c in names]
            if len(used) < 2:  # single-column checks are handled by the column fields
                continue
            rules.append({
                "id": re.sub(r"\W+", "_", str(r.get("id") or f"rule_{len(rules) + 1}")).strip("_"),
                "type": r.get("type") if r.get("type") in RULE_TYPES else "consistency",
                "description": _bi(r.get("description"), r["condition_sql"]),
                "condition_sql": str(r["condition_sql"]),
                "columns": used,
            })
        dup_in = rt.get("duplicates") if isinstance(rt.get("duplicates"), dict) else (
            rt.get("identical_rows") if isinstance(rt.get("identical_rows"), dict) else {})
        tables.append({
            "name": pt["table"],
            "rows": pt["rows"],
            # how identical rows are treated: the agent's judgment + the user's choice (auto / keep / exclude)
            "duplicates": {
                "judgment": dup_in.get("judgment") if dup_in.get("judgment") in DUP_JUDGMENTS else "uncertain",
                "reason": _bi(dup_in.get("reason"), ""),
                "policy": dup_in.get("policy") if dup_in.get("policy") in DUP_POLICIES else "auto",
            },
            # fill missing values that can be computed exactly from other columns (e.g. total = qty x price)
            "fill_derivable": bool(rt.get("fill_derivable", True)),
            "description": _bi(rt.get("description"), pt["table"]),
            "grain": _bi(rt.get("grain"), ""),
            "primary_key": pk,
            "columns": cols,
            "rules": rules,
        })
    return {
        "domain": domain,
        "domain_confidence": _num(raw.get("domain_confidence")) or 0.0,
        "summary": _bi(raw.get("summary"), ""),
        "tables": tables,
        "relations": profile.get("relations", []),
    }


def _fallback_role(pc: dict) -> str:
    if pc["type"] in ("date", "timestamp"):
        return "date"
    if pc["type"] in ("integer", "float"):
        return "other"
    return "category" if pc["distinct"] <= 50 else "text"


def _bi(v, default: str) -> dict:
    if isinstance(v, dict):
        return {"ar": str(v.get("ar") or v.get("en") or default), "en": str(v.get("en") or v.get("ar") or default)}
    return {"ar": str(v or default), "en": str(v or default)}


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None
