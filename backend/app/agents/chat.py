"""Agent 6 - Chat assistant (Arabic / English questions about the data).

The LLM never computes or types a number:
1. Plan (LLM): the question becomes a declarative plan - a KPI spec (same grammar as the
   analyst), named periods, or a forecast request. It may ask for clarification or say the data
   cannot answer. As a last resort it may write one read-only SELECT.
2. Check (code): periods are turned into exact dates (relative ones anchored to the end of the
   data, the assumption is stated); every category value in a filter must exist in the data -
   close spellings are corrected or offered as options, never guessed.
3. Compute + verify (code): DuckDB SQL and an independent pandas computation must agree, and so
   must the record counts. Free SQL is verified by a second, independently written query.
   Forecasts reuse the forecasting agent's backtested models.
4. Answer (LLM): a short sentence in the language of the question citing facts as {F3}
   placeholders; a typed digit rejects the text and a plain template is used instead.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import unicodedata
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from app.agents.analyst import load_resolver
from app.agents.forecaster import HORIZON, MIN_POINTS, GOOD_HISTORY, _period_complete, forecast_series, next_keys
from app.agents.insights import FactSheet, _pct_change, render_text, text_problems
from app.agents.periods import PeriodError, resolve_period
from app.engine.db import UnsafeSQLError, assert_safe_select, clean_view, qi, safe_conn
from app.engine.metric_spec import (Bindings, KPISpec, PandasEngine, Resolver, SpecError, _is_column_ref,
                                    _sql_filters, norm, run_sql, sort_groups)
from app.engine.storage import Project
from app.llm import LLMClient
from app.verification.checks import same, verify

FORMATS = ("currency", "number", "integer", "percent", "days", "score")
MAX_PERIODS = 4
MAX_VALUES_LISTED = 60
SHOW_ITEMS = 15
SQL_ROW_LIMIT = 200
_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


class PlanError(ValueError):
    """The plan cannot be executed as written (sent back to the LLM once for repair)."""


class Reply(Exception):
    """Stop and answer with a message instead of a number (no data, value not found, ...)."""

    def __init__(self, kind: str, text: dict, options: list[dict] | None = None):
        super().__init__(text.get("en"))
        self.kind, self.text, self.options = kind, text, options or []


def detect_lang(text: str) -> str:
    ar, la = len(_ARABIC.findall(text)), len(_LATIN.findall(text))
    return "ar" if ar and ar * 3 >= la else "en"


# ===================================================================== context


def _concretize(obj, table: str, r: Resolver):
    """Rewrite a library spec (slots like {revenue}, $doctor_role) with real names and values."""
    if isinstance(obj, dict):
        t = r.b.table(obj["table"]) if isinstance(obj.get("table"), str) else table
        return {k: (t if k == "table" else _concretize(v, t, r)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_concretize(v, table, r) for v in obj]
    if isinstance(obj, str):
        if obj.startswith("$"):
            return r.value(obj)
        return _PLACEHOLDER.sub(lambda m: "{" + r.column(m.group(1), table) + "}", obj)
    return obj


def build_context(project: Project) -> dict:
    """Everything the planner may know about the data: schema, category values, ranges, KPIs."""
    semantic, metrics = project.load("semantic_model"), project.load("metrics")
    quality = project.load("quality_report")
    forecast = project.load("forecast") if project.has("forecast") else {"series": []}
    resolver = load_resolver(project)
    plan = project.load("kpi_plan")
    bound = [tuple(v) for v in plan["bindings"]["columns"].values()]
    tables = []
    with safe_conn(project) as con:
        for t in semantic["tables"]:
            view = qi(clean_view(t["name"]))
            cols = []
            for c in t["columns"]:
                q = qi(c["name"])
                info = {"name": c["name"], "type": c["type"], "role": c["role"],
                        "display": c["display_name"], "meaning": c["description"]["en"]}
                if c["type"] == "text" and not c.get("is_pii"):
                    n = con.execute(f"SELECT count(DISTINCT {q}) FROM {view}").fetchone()[0]
                    vals = [v for v, in con.execute(
                        f"SELECT {q} FROM {view} WHERE {q} IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT "
                        f"{MAX_VALUES_LISTED}").fetchall()]
                    info.update(distinct=n, values=vals if n <= MAX_VALUES_LISTED else vals[:15])
                elif c["type"] == "text":
                    info["pii"] = True
                elif c["type"] in ("integer", "float", "date", "timestamp"):
                    lo, hi = con.execute(f"SELECT min({q}), max({q}) FROM {view}").fetchone()
                    info.update(min=norm(lo), max=norm(hi))
                cols.append(info)
            rows = con.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
            dates = [c for c in cols if c["type"] in ("date", "timestamp") and c.get("min")]
            dates.sort(key=lambda c: (t["name"], c["name"]) not in bound)  # columns bound to KPI slots first
            tables.append({"name": t["name"], "description": t["description"]["en"], "grain": t["grain"]["en"],
                           "rows": rows, "columns": cols, "default_date": dates[0]["name"] if dates else None})

    kpis = []
    for m in metrics["kpis"]:
        if m["verification"]["status"] != "verified":
            continue
        try:
            spec = _concretize(m["spec"], m["table"], resolver)
        except SpecError:
            continue
        kpis.append({"id": m["id"], "name": m["name"], "format": m["format"], "spec": spec})
    return {
        "domain": semantic["domain"], "summary": semantic["summary"]["en"], "tables": tables, "kpis": kpis,
        "forecasts": [{"kpi_id": s["kpi_id"], "grain": s["grain"], "last_actual": s["history"][-1]["key"]}
                      for s in forecast.get("series", []) if s["verification"]["status"] == "verified"],
        "quality": quality,
        "table_columns": {t["name"]: [c["name"] for c in t["columns"]] for t in semantic["tables"]},
        "types": {t["name"]: {c["name"]: c["type"] for c in t["columns"]} for t in semantic["tables"]},
    }


def _planner_context(ctx: dict) -> str:
    tables = []
    for t in ctx["tables"]:
        cols = []
        for c in t["columns"]:
            d = {k: c[k] for k in ("name", "type", "role") if k in c}
            d["display"] = f"{c['display']['ar']} / {c['display']['en']}"
            d["meaning"] = c["meaning"]
            for k in ("min", "max", "distinct", "pii"):
                if k in c:
                    d[k] = c[k]
            if "values" in c:
                d["values" if c["distinct"] <= MAX_VALUES_LISTED else "examples"] = c["values"]
            cols.append(d)
        tables.append({"table": t["name"], "description": t["description"], "one_row_is": t["grain"],
                       "rows": t["rows"], "default_date_column": t["default_date"], "columns": cols})
    kpis = [{"id": k["id"], "name": k["name"]["en"], "format": k["format"], "spec": k["spec"]} for k in ctx["kpis"]]
    return ("DATASET (domain: " + ctx["domain"] + "): " + ctx["summary"] + "\n\nTABLES:\n"
            + json.dumps(tables, ensure_ascii=False, default=str)
            + "\n\nVERIFIED KPI CATALOG (reuse these specs when they fit):\n" + json.dumps(kpis, ensure_ascii=False)
            + "\n\nFORECASTS AVAILABLE FOR: " + json.dumps(ctx["forecasts"], ensure_ascii=False))


# ===================================================================== planner

PLANNER = """You are the planning step of a bilingual (Arabic/English) data chat assistant.
You NEVER compute numbers. You turn the user's question into a JSON plan that code executes
on the data and verifies. Return ONE JSON object:
{
  "intent": "metric" | "forecast" | "advise" | "clarify" | "unsupported",
  "advice": {"topic": <topic>, "items": ["exact item names"], "days": 3, "margin": 15,
             "discount": null, "price": null, "change_pct": 5,
             "branch": null},                                     // advise only ("branch": exact branch / store name)
  "metric_name": {"ar": "...", "en": "..."},      // short name of what is measured
  "format": "currency|number|integer|percent|days|score",
  "spec": <spec>,                                  // metric and forecast
  "periods": [<period>, ...],                      // metric: 0-4 periods; 2+ = a comparison
  "date_column": "{column}",                       // optional: date column the periods apply to
  "horizon": 1,                                    // forecast: number of future periods (1-3)
  "target": "YYYY-MM",                             // forecast: or the future period asked about
  "sql": "SELECT ...",                             // ONLY if the spec grammar cannot express it
  "message": {"ar": "...", "en": "..."},           // clarify: the question to ask; unsupported: why
  "options": [{"ar": "...", "en": "..."}],         // clarify: 2-4 possible meanings
  "assumptions": [{"ar": "...", "en": "..."}]      // interpretations you chose (e.g. "sales = line total")
}

<spec> (real table names; columns written as {exact column name}):
  {"shape": "scalar", "table": T, "measure": M, "filters": [F]}
  {"shape": "breakdown", "table": T, "group_by": "{col}", "measure": M, "filters": [F], "sort": "desc|asc", "limit": N}
  {"shape": "timeseries", "table": T, "time": {"column": "{date col}", "grain": "day|week|month|quarter|year|hour|weekday"}, "measure": M, "filters": [F]}
     ("hour" = hour of the day, "weekday" = day of the week: for "busiest hour", "which day of the week")
  {"shape": "rank", "table": T, "rank": {"columns": ["{col}", ...], "order_by": "{col or arithmetic}", "direction": "desc|asc", "limit": N}, "filters": [F]}
  a ratio instead of a measure: "ratio": {"numerator": M, "denominator": M, "scale": 100}
  a difference instead of a measure: "difference": {"left": M, "right": M}  e.g. net profit = sum of amount
     where type = revenue MINUS sum of amount where type = expense; net stock = units in - units out
     (a ratio part may use another table: M + "table": T2, "group_by": "{col of T2}" to match the groups)
  M = {"agg": "sum|avg|count|count_distinct|min|max|median", "expr": "{col} or arithmetic of columns", "filters": [F]}
      count of rows: {"agg": "count"} without expr
  F = {"column": "{col}", "op": "=|!=|>|>=|<|<=|in|not_null|is_null", "value": <literal, list for in, or "{other col}">}
  Expressions may only contain columns, numbers and + - * / ( ).

<period> (code turns these into exact dates; NEVER compute dates yourself for relative expressions):
  {"kind": "all"}                                         whole data (default when no period is mentioned)
  {"kind": "year", "year": 2025} | {"kind": "quarter", "year": 2025, "quarter": 2} | {"kind": "month", "year": 2025, "month": 3}
  {"kind": "range", "from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}   explicit dates given by the user
  {"kind": "latest", "unit": "day|week|month|quarter|year", "count": 1, "skip": 0}
        relative expressions: "last month" / "الشهر الماضي" = latest month; "last 3 months" = count 3;
        "the month before last" = skip 1; "last year" / "السنة الماضية" = latest year.
        They are anchored to the END OF THE DATA (not today's date); code states this assumption.
  {"kind": "current", "unit": "month|quarter|year"}   "this year" / "هذا العام" = period containing the last data date

<topic> for intent "advise": questions asking WHAT TO DO (suggest, recommend, how to increase, should I...) AND
diagnostic questions that look for problems, gaps, risks or opportunities ("is there a pay gap", "are any rents
below the market", "who is at risk of leaving", "where can I save", "what should I reorder", "which items to
promote"). For these, prefer "advise" over "metric": the advisor checks them in depth (per department, per peer
group...) and returns verified numbers. Topics:
  offer (a promotion / bundle / discount; items optional - the advisor picks them when empty), pricing (prices,
  margins, products sold at a loss), price_change (what if the regular price changes for good: change_pct; a special
  price for some days, in one branch or under a minimum margin is an "offer" with price), cross_sell (products bought
  together), menu (which items to promote / drop), stock (what / when to reorder, overstock), expiry, staffing
  (move staff / workload), churn (customers at risk), pay (salary gaps), attrition, rent (rent levels), carriers
  (shipping companies), subjects (weak subjects), expenses (where to save), growth (what is rising / falling),
  timing (best days / hours), goal (the user wants to REACH a level and asks if it is realistic or how: "I want
  Jeddah's orders to reach Riyadh's current level", «كيف أوصل طلبات جدة لمستوى الرياض», «أبغى الهامش 20%»,
  "raise sales 30% this quarter" - always this topic when a target level, another group's level or a % change
  to reach is stated; ALSO "how do I raise / increase / improve / reduce <a measure> [of a group]" with no number:
  «كيف أرفع عدد طلبات الدمام», «كيف أقلل التأخير في الرياض», "how to grow sales in branch X"),
  performance (weakest branches / departments), targets (who met / missed the targets
  the user set: "who did not reach their target", "which products are below their target margin", «من لم يحقق
  هدفه», «الأهداف»), overview (general advice).
  Copy days / margin / discount / price / change_pct / branch only when the user states them (price = the offer price asked for).

Rules:
- Never count one thing in place of another: with no customer / patient / employee id column, "how many
  customers" is unsupported - invoices, orders or rows are NOT customers (you may mention what IS available).
- Counting words: Arabic «صنف / أصناف» (and "items" / "products" / "lines" of an order) means distinct items or
  order lines - count the lines (rows) or distinct products, NOT the sum of a quantity column. Units sold are
  «وحدات / قطع / حبات / الكمية» ("units", "pieces", "quantity") - only then sum the quantity.
- Map business words to columns using the column meanings and roles; copy filter values EXACTLY
  from the column's listed values (spelling, case, language). If the user names a value that is not
  listed, still put the user's wording in the filter: code will check it against the data.
- "how many X": count rows when one row = one X, count_distinct of the X id column when X repeats.
- "top/best/most N" -> breakdown sort desc limit N; "least/lowest/worst" -> sort asc. "which X has the
  highest Y" -> breakdown sort desc limit 1. "by month / trend / monthly" -> timeseries.
- "share / percentage of" -> ratio with scale 100 and format percent.
- Comparisons between periods ("2025 vs 2024", "this year compared to last year") -> the same spec
  with 2 periods.
- A quarter or month named WITHOUT a year ("الربع الأول مقارنة بالربع الثاني", "March vs April") = that
  period in the LATEST year of the data that contains it (a quarter: the latest year with that whole quarter).
  Do not ask which year: answer, and state the year used in "assumptions". Comparisons between categories -> breakdown with an "in" filter.
- Reuse a catalog spec when it matches the meaning, then add filters / change grouping as needed.
- Follow-up questions ("and in 2024?", "what about cardiology?", "وماذا عن ...") modify the previous
  plan in the conversation: keep everything the user did not change.
- forecast: spec must be a timeseries of a sum or count with grain month, week or day (use month unless
  the user asks otherwise). "next month" = horizon 1, "next 3 months" / "next quarter" = horizon 3.
  Forecasts cover at most 3 future periods.
- Ask before answering (intent "clarify") when the question can reasonably mean different things that give
  materially different numbers and nothing in the question or the conversation settles it. Typical cases:
    * a comparison or a gap between groups of TOTALS (orders, sales, visits) with "now / current / الحالي" or
      no period at all: per month (the last complete month) or the whole period? - unless "total / إجمالي /
      since the start" or a month / year is named;
    * "best / worst / top performer" with no criterion (by sales? by count? by rating?);
    * "performance", "growth", "efficiency" with several possible measures;
    * a name that matches several values (two branches in one city) when the user did not say which.
  Answer directly, WITHOUT asking, when the question is fully clear (a measure, a group and a period, or a
  standard meaning: sales = line total, "last month" = the last month of the data) - and state any standard
  meaning you used in "assumptions". Never ask about something the question already says.
  A clarification has "message" (the short question, in both languages, no numbers) and 2-4 "options"; each
  option is a COMPLETE question the user can send as is, e.g. «كم الفرق بين عدد طلبات جدة والرياض في آخر شهر؟»
  and «كم الفرق بين إجمالي عدد طلبات جدة والرياض في كل الفترة؟».
- unsupported: the data has no column for the concept (e.g. profit when there is no cost, customer
  satisfaction when not recorded), or the question is not about this data. Explain briefly in
  "message", mentioning what the data does contain.
- Use "sql" only when the grammar truly cannot express the question (e.g. an aggregate of an aggregate, or a
  filter on a column of another table such as the order date for order lines). When you write "sql", it is the
  answer: do not also give a "spec". Never drop a condition the user asked for (a period, a category) because
  the grammar cannot express it - use "sql" or say it is unsupported.
  It must be one read-only SELECT on the clean views named "clean__<table>", in DuckDB SQL.
- Never type numbers in message/assumptions/options except years and dates.
- "assumptions" are only about meaning (which column/measure you chose). Do not restate the period:
  code adds the exact dates itself.
"""


def _history_messages(history: list[dict] | None) -> list[dict]:
    out = []
    for turn in (history or [])[-4:]:
        if not turn.get("question"):
            continue
        out.append({"role": "user", "content": turn["question"]})
        out.append({"role": "assistant", "content": json.dumps(turn.get("plan") or {}, ensure_ascii=False)})
    return out


def answer_question(project: Project, question: str, history: list[dict] | None = None,
                    llm: LLMClient | None = None, ctx: dict | None = None) -> dict:
    """Answer one question. `history`: previous turns [{question, plan}] of this conversation."""
    lang = detect_lang(question)
    llm = llm or LLMClient()
    ctx = ctx or build_context(project)
    messages = [{"role": "system", "content": PLANNER + "\n\n" + _planner_context(ctx)},
                *_history_messages(history),
                {"role": "user", "content": question}]
    plan = llm.chat_json(messages, reasoning=True, max_tokens=8000, purpose="chat_plan")
    for attempt in range(2):
        try:
            out = _execute(project, ctx, question, lang, plan, llm)
            break
        except PlanError as exc:
            if attempt:
                out = _message(lang, "error", {
                    "ar": "لم أتمكن من تحويل السؤال إلى استعلام صحيح. حاول صياغته بطريقة أخرى.",
                    "en": "I could not turn this question into a valid query. Please try rephrasing it."},
                    detail=str(exc))
                break
            messages += [{"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)},
                         {"role": "user", "content": f"The plan failed validation: {exc}\nReturn the corrected JSON plan."}]
            plan = llm.chat_json(messages, reasoning=True, max_tokens=8000, purpose="chat_plan_repair")
        except Reply as r:
            out = _message(lang, r.kind, r.text, options=r.options)
            break
    out.update(question=question, lang=lang, plan=plan)
    return out


# ==================================================================== execution


def _execute(project, ctx, question, lang, plan, llm) -> dict:
    intent = plan.get("intent")
    if intent in ("clarify", "unsupported"):
        default = {"clarify": {"ar": "السؤال يحتمل أكثر من معنى. هل يمكنك توضيح المقصود؟",
                               "en": "The question can mean several things. Could you clarify what you mean?"},
                   "unsupported": {"ar": "لا أستطيع الإجابة عن هذا السؤال من البيانات المتاحة.",
                                   "en": "I can't answer this question from the available data."}}[intent]
        names = _context_names(ctx)
        text = _safe_text(plan.get("message"), names) or default
        options = [o for o in (plan.get("options") or []) if isinstance(o, dict) and _safe_text(o, names)]
        return _message(lang, "clarification" if intent == "clarify" else "unsupported", text, options=options)
    if intent == "advise":
        adv_ = plan.get("advice") or {}
        # a goal, or "grow / improve X" for one named group: the scoped goal analysis, never the general cards
        if adv_.get("topic") == "goal" or (adv_.get("topic") in ("growth", "performance", "overview") and adv_.get("branch")):
            return _goal_answer(project, ctx, question, lang, llm)
        return _advice_answer(project, ctx, lang, plan)
    if intent not in ("metric", "forecast"):
        raise PlanError(f"unknown intent {intent!r}")
    # a SQL query is only written when the spec grammar cannot express the question (e.g. a period that lives
    # in another table): then the spec, if any, is an incomplete approximation and must not be answered
    if intent == "metric" and plan.get("sql"):
        return _sql_answer(project, ctx, question, lang, plan, llm)

    r = Resolver(Bindings({}, {}, {}), ctx["table_columns"], ctx["types"])
    notes: list[dict] = []
    with safe_conn(project) as con:
        spec = _prepare_spec(plan.get("spec"), ctx, r, con, notes)
        if intent == "forecast":
            return _forecast_answer(con, ctx, question, lang, plan, spec, r, llm, notes)
        return _metric_answer(con, ctx, question, lang, plan, spec, r, llm, notes)


def _prepare_spec(raw, ctx, r: Resolver, con, notes) -> KPISpec:
    if not isinstance(raw, dict):
        raise PlanError("a 'spec' object is required for this intent")
    raw = json.loads(json.dumps(raw))
    table = str(raw.get("table", "")).strip("{}")
    if table.startswith("clean__"):
        table = table[len("clean__"):]
    if table not in ctx["table_columns"]:
        raise PlanError(f"unknown table {raw.get('table')!r}; tables: {list(ctx['table_columns'])}")
    raw["table"] = table
    _fix_filters(raw, table, ctx, con, notes)
    try:
        spec = KPISpec.model_validate(raw)
        r.required(spec)
    except (ValidationError, SpecError) as exc:
        raise PlanError(str(exc).splitlines()[0][:400]) from None
    return spec


def _measure_parts(raw: dict, table: str):
    """(filter list, table) pairs of a raw spec."""
    yield raw.setdefault("filters", []), table
    for m in [raw.get("measure")] + ([raw["ratio"].get("numerator"), raw["ratio"].get("denominator")]
                                     if isinstance(raw.get("ratio"), dict) else []) + (
            [raw["difference"].get("left"), raw["difference"].get("right")]
            if isinstance(raw.get("difference"), dict) else []):
        if isinstance(m, dict):
            t = str(m.get("table") or table).strip("{}")
            if m.get("table"):
                m["table"] = t
            yield m.setdefault("filters", []), t


def _fix_filters(raw: dict, table: str, ctx, con, notes) -> None:
    for filters, t in _measure_parts(raw, table):
        if not isinstance(filters, list):
            raise PlanError("filters must be a list")
        types = ctx["types"].get(t, {})
        for f in filters:
            if not isinstance(f, dict) or "column" not in f:
                raise PlanError(f"bad filter {f!r}")
            col = str(f["column"]).strip().strip("{}")
            ctype, op, val = types.get(col), f.get("op", "="), f.get("value")
            if ctype is None or op in ("not_null", "is_null") or _is_column_ref(val):
                continue
            if ctype in ("integer", "float"):
                f["value"] = _to_number(val)
            elif ctype == "text" and op in ("=", "!=", "in"):
                vals = val if isinstance(val, list) else [val]
                fixed = [_match_value(con, t, col, v, notes) for v in vals]
                f["value"] = fixed if isinstance(val, list) else fixed[0]


def _to_number(v):
    if isinstance(v, list):
        return [_to_number(x) for x in v]
    if isinstance(v, str):
        s = v.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).replace(",", "").replace("٬", "").strip()
        try:
            f = float(s)
            return int(f) if f.is_integer() else f
        except ValueError:
            raise PlanError(f"{v!r} is not a number") from None
    return v


def _canon(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).casefold().strip()
    s = re.sub("[ً-ْـ]", "", s)  # harakat, tatweel
    s = s.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي"}))
    s = re.sub(r"^ال(?=\S{3,})", "", s)
    return re.sub(r"[\s_\-]+", " ", s)


def _match_value(con, table, col, value, notes):
    """The value as it is stored, or a Reply asking the user (never a silent guess)."""
    if value is None:
        return None
    v = str(value)
    view, q = qi(clean_view(table)), qi(col)
    if con.execute(f"SELECT count(*) FROM {qi(table)} WHERE {q} = ?", [v]).fetchone()[0]:
        return v
    stored = [x for x, in con.execute(f"SELECT DISTINCT {q} FROM {qi(table)} WHERE {q} IS NOT NULL LIMIT 20001").fetchall()]
    canon = {}
    for x in stored:
        canon.setdefault(_canon(x), []).append(x)
    c = _canon(v)
    if len(canon.get(c, [])) == 1:
        real = canon[c][0]
        notes.append({"ar": f"استُخدمت القيمة \"{real}\" كما هي مكتوبة في البيانات.",
                      "en": f"Used the value \"{real}\" as it is written in the data."})
        return real
    contains = [x for k, xs in canon.items() for x in xs if c and (c in k or (len(k) >= 3 and k in c))]
    close = [x for k in difflib.get_close_matches(c, list(canon), n=4, cutoff=0.75) for x in canon[k]]
    options = list(dict.fromkeys(contains + close))[:6]
    if len(options) == 1 and options[0] in contains:
        notes.append({"ar": f"فُسّرت \"{v}\" على أنها \"{options[0]}\".",
                      "en": f"Interpreted \"{v}\" as \"{options[0]}\"."})
        return options[0]
    if options:
        raise Reply("clarification", {
            "ar": f"لم أجد \"{v}\" في عمود {col}. هل تقصد إحدى هذه القيم؟",
            "en": f"I couldn't find \"{v}\" in the {col} column. Did you mean one of these?"},
            options=[{"ar": o, "en": o} for o in options])
    sample = [x for x, in con.execute(f"SELECT {q} FROM {view} WHERE {q} IS NOT NULL GROUP BY 1 ORDER BY count(*) DESC LIMIT 8").fetchall()]
    raise Reply("no_data", {
        "ar": f"القيمة \"{v}\" غير موجودة في عمود {col}. أمثلة على القيم الموجودة: {'، '.join(map(str, sample))}.",
        "en": f"\"{v}\" does not occur in the {col} column. Examples of existing values: {', '.join(map(str, sample))}."})


# ------------------------------------------------------------------ periods


def _date_column(plan, spec: KPISpec, ctx, r: Resolver) -> str | None:
    table = spec.table
    if spec.time is not None:
        return r.column(spec.time.column, table)
    if plan.get("date_column"):
        col = str(plan["date_column"]).strip("{}")
        if ctx["types"][table].get(col) in ("date", "timestamp"):
            return col
        raise PlanError(f"date_column {col!r} is not a date column of {table}")
    return next(t["default_date"] for t in ctx["tables"] if t["name"] == table)


def _date_range(con, table, col) -> tuple[date, date]:
    lo, hi = con.execute(f"SELECT min(CAST({qi(col)} AS DATE)), max(CAST({qi(col)} AS DATE)) "
                         f"FROM {qi(clean_view(table))}").fetchone()
    return lo, hi


def _periods(plan, spec, ctx, r, con) -> tuple[list[dict | None], str | None, tuple]:
    raw = [p for p in (plan.get("periods") or []) if isinstance(p, dict) and p.get("kind", "all") != "all"]
    if len(raw) > MAX_PERIODS:
        raise PlanError(f"at most {MAX_PERIODS} periods")
    if not raw:
        return [None], None, (None, None)
    col = _date_column(plan, spec, ctx, r)
    if col is None:
        raise Reply("unsupported", {"ar": f"الجدول {spec.table} لا يحتوي على عمود تاريخ، فلا يمكن حساب النتيجة لفترة محددة.",
                                    "en": f"The {spec.table} table has no date column, so results cannot be limited to a period."})
    dmin, dmax = _date_range(con, spec.table, col)
    try:
        periods = [resolve_period(p, dmin, dmax) for p in raw]
    except PeriodError as exc:
        raise PlanError(str(exc)) from None
    if all(p["covered"] == "none" for p in periods):
        lbl = periods[0]["label"]
        raise Reply("no_data", {
            "ar": f"لا توجد بيانات للفترة {lbl['ar']}. البيانات تغطي الفترة من {dmin} إلى {dmax}.",
            "en": f"There is no data for {lbl['en']}. The data covers {dmin} to {dmax}."})
    periods.sort(key=lambda p: p["start"])
    return periods, col, (dmin, dmax)


def _with_period(spec: KPISpec, period: dict | None, col: str | None) -> KPISpec:
    if period is None:
        return spec
    end = (date.fromisoformat(period["end"]) + timedelta(days=1)).isoformat()
    extra = [{"column": "{" + col + "}", "op": ">=", "value": period["start"]},
             {"column": "{" + col + "}", "op": "<", "value": end}]
    raw = spec.model_dump(exclude_none=True)
    raw["filters"] = list(raw.get("filters", [])) + extra
    return KPISpec.model_validate(raw)


def _overall_spec(spec: KPISpec, r: Resolver) -> tuple[KPISpec | None, list]:
    """When a breakdown is limited to chosen groups (e.g. only Dammam and Khobar), the same measure over ALL
    groups, as a scalar, plus the chosen values - so a share can be stated against the real total too."""
    if spec.shape != "breakdown" or not spec.group_by or spec.measure is None or spec.measure.agg not in ("sum", "count"):
        return None, []
    try:
        gcol = r.column(spec.group_by, spec.table)
    except Exception:
        return None, []
    raw = spec.model_dump(exclude_none=True)
    keep, chosen = [], []
    for f in raw.get("filters", []):
        try:
            same = r.column(f["column"], spec.table) == gcol
        except Exception:
            same = False
        if same and f.get("op") in ("=", "in"):
            chosen += f["value"] if isinstance(f["value"], list) else [f["value"]]
        else:
            keep.append(f)
    if not chosen:
        return None, []
    raw.update({"shape": "scalar", "filters": keep})
    for k in ("group_by", "sort", "limit"):
        raw.pop(k, None)
    return KPISpec.model_validate(raw), chosen


# ----------------------------------------------------------------- compute


def _compute(con, engine: PandasEngine, r: Resolver, spec: KPISpec) -> dict:
    sql_res = run_sql(con, spec, r)
    pd_res = engine.run(spec)
    check = verify(spec, sql_res, pd_res)
    t = r.b.table(spec.table)
    where = _sql_filters(spec.filters, t, r)
    count_sql = f"SELECT count(*) FROM {qi(clean_view(t))}" + (f" WHERE {' AND '.join(where)}" if where else "")
    n_sql = con.execute(count_sql).fetchone()[0]
    df = engine.df(t)
    n_pd = int(engine._mask(df, spec.filters, t).sum())
    check["checks"].append({"check": "record_counts_agree", "passed": n_sql == n_pd, "detail": f"sql={n_sql} pandas={n_pd}"})
    if n_sql != n_pd:
        check["status"] = "failed"
    out = {"spec": spec.model_dump(exclude_none=True), "sql": sql_res["sql"], "rows_used": n_sql, "verification": check}
    if spec.shape == "scalar":
        out["value"] = sql_res["value"]
    elif spec.shape == "rank":
        out["columns"] = [r.column(c, t) for c in spec.rank.columns] + ["value"]
        out["rows"] = sql_res["rows"]
    else:
        items = sort_groups(sql_res["groups"], spec)
        out.update(items=items, groups_count=len(sql_res["groups"]), total=sql_res.get("total"))
    return out


def _format(plan, spec: KPISpec, ctx) -> str:
    fmt = plan.get("format")
    if fmt in FORMATS:
        return fmt
    if spec.ratio is not None:
        return "percent" if spec.ratio.scale == 100 else "number"
    m = spec.measure or (spec.rank and None)
    if m and m.agg in ("count", "count_distinct"):
        return "integer"
    return "number"


def _drop_unknown_groups(con, spec: KPISpec, r: Resolver, notes) -> KPISpec:
    """Rankings by category leave out records whose category is empty (said in the answer)."""
    if spec.shape != "breakdown" or not spec.group_by:
        return spec
    t = r.b.table(spec.table)
    col = r.column(spec.group_by, t)
    where = _sql_filters(spec.filters, t, r) + [f"{qi(col)} IS NULL"]
    n = con.execute(f"SELECT count(*) FROM {qi(clean_view(t))} WHERE {' AND '.join(where)}").fetchone()[0]
    if not n:
        return spec
    notes.append({"ar": f"استُبعد {n:,} سجل لا يحتوي على قيمة في عمود {col}.",
                  "en": f"{n:,} records with no value in {col} were left out."})
    raw = spec.model_dump(exclude_none=True)
    raw["filters"] = list(raw.get("filters", [])) + [{"column": "{" + col + "}", "op": "not_null"}]
    return KPISpec.model_validate(raw)


def _metric_answer(con, ctx, question, lang, plan, spec, r, llm, notes) -> dict:
    periods, date_col, (dmin, dmax) = _periods(plan, spec, ctx, r, con)
    engine = PandasEngine(con, r)
    fmt = _format(plan, spec, ctx)
    name = _name(plan, spec)
    spec = _drop_unknown_groups(con, spec, r, notes)
    results = []
    overall, chosen = _overall_spec(spec, r)
    for p in periods:
        res = _compute(con, engine, r, _with_period(spec, p, date_col))
        res["period"] = p
        if overall is not None:  # shares among the chosen groups AND against the real total
            whole = _compute(con, engine, r, _with_period(overall, p, date_col))
            if whole["verification"]["status"] != "failed" and whole.get("value"):
                res["overall_total"], res["chosen"] = whole["value"], [str(c) for c in chosen]
        results.append(res)

    if any(x["verification"]["status"] == "failed" for x in results):
        return _message(lang, "error", {
            "ar": "تعذّر التحقق من النتيجة (الحسابان المستقلان لم يتطابقا)، لذلك لن أعرض رقماً غير مؤكد.",
            "en": "The result could not be verified (the two independent computations disagree), so no number is shown."},
            details={"results": results})
    counting = spec.shape == "scalar" and spec.measure is not None and spec.measure.agg in ("count", "count_distinct")
    if all(x["rows_used"] == 0 for x in results) and not counting:  # "how many ...?" -> 0 is a real answer
        span = {"ar": f" البيانات تغطي من {dmin} إلى {dmax}." if dmin else "", "en": f" The data covers {dmin} to {dmax}." if dmin else ""}
        return _message(lang, "no_data", {"ar": "لا توجد سجلات تطابق هذا السؤال." + span["ar"],
                                          "en": "No records match this question." + span["en"]},
                        details={"results": results})

    fs = FactSheet()
    _names_from_spec(fs, spec)
    for res in results:
        _result_facts(fs, res, spec, name, fmt, multi=len(results) > 1)
    if len(results) > 1 and spec.shape == "scalar":
        for a, b in zip(results, results[1:]):
            ch = _pct_change(b["value"], a["value"])
            if ch is not None:
                fs.add("chat", f"التغير في {name['ar']}: {b['period']['label']['ar']} مقارنة بـ {a['period']['label']['ar']}",
                       f"Change in {name['en']}: {b['period']['label']['en']} vs {a['period']['label']['en']}", ch, "change")
    assumptions = list(notes) + [p["assumption"] for p in periods if p and p.get("assumption")]
    assumptions += [a for a in (plan.get("assumptions") or []) if isinstance(a, dict) and _safe_text(a, _context_names(ctx))]
    warnings = _warnings(ctx, spec, results, periods, dmin, dmax)
    text, sections = _write_answer(llm, question, lang, fs, assumptions)
    return {
        "type": "answer", "text": text, "sections": sections, "facts": fs.facts,
        "assumptions": [a[lang] for a in assumptions], "warnings": [w[lang] for w in warnings],
        "source": _source_line(ctx, spec.table, results, lang),
        "details": {"kind": "comparison" if len(results) > 1 else spec.shape, "metric": name, "format": fmt,
                    "results": [{k: v for k, v in x.items() if k not in ("verification", "spec")} for x in results]},
        "queries": [x["sql"] for x in results],
        "verification": {"status": "verified", "method": "sql_and_pandas",
                         "checks": [c for x in results for c in x["verification"]["checks"]]},
    }


def _name(plan, spec) -> dict:
    n = plan.get("metric_name")
    if isinstance(n, dict) and n.get("ar") and n.get("en"):
        return {"ar": str(n["ar"]), "en": str(n["en"])}
    return {"ar": "النتيجة", "en": "Result"}


def _names_from_spec(fs: FactSheet, spec: KPISpec) -> None:
    """Values the user typed in filters (e.g. 'salary above 10000', product E1001) may be repeated."""
    for f in json.loads(spec.model_dump_json())["filters"] + [
            f for m in (spec.measure, spec.ratio and spec.ratio.numerator, spec.ratio and spec.ratio.denominator,
                        spec.difference and spec.difference.left, spec.difference and spec.difference.right) if m
            for f in json.loads(m.model_dump_json())["filters"]]:
        for v in (f["value"] if isinstance(f["value"], list) else [f["value"]]):
            if v is not None and not _is_column_ref(v):
                fs.add_name(v)
                if isinstance(v, (int, float)):
                    fs.add_name(f"{v:,}")
    if spec.limit:
        fs.add_name(spec.limit)
    if spec.rank:
        fs.add_name(spec.rank.limit)


def _result_facts(fs: FactSheet, res: dict, spec: KPISpec, name: dict, fmt: str, multi: bool) -> None:
    p = res.get("period")
    if p:
        fs.add_name(p["start"]), fs.add_name(p["end"]), fs.add_name(p["label"]["en"]), fs.add_name(p["label"]["ar"])
    sfx = {"ar": f" ({p['label']['ar']})" if p else "", "en": f" ({p['label']['en']})" if p else ""}
    n_ar, n_en = name["ar"] + sfx["ar"], name["en"] + sfx["en"]
    additive = spec.measure is not None and spec.measure.agg in ("sum", "count")
    if spec.shape == "scalar":
        fs.add("chat", n_ar, n_en, res["value"], fmt)
    elif spec.shape == "rank":
        for i, row in enumerate(res["rows"][:SHOW_ITEMS], 1):
            lbl = " / ".join(str(x) for x in row[:-1] if x is not None)
            fs.add("chat", f"{n_ar} - {i}: {lbl}", f"{n_en} - #{i}: {lbl}", row[-1], fmt, lbl)
            for x in row[:-1]:
                if x is not None:
                    fs.add_name(x)
    else:
        items = [i for i in res["items"] if i["value"] is not None]
        if spec.shape == "timeseries":
            shown = items if len(items) <= 36 else items[:1] + items[-12:]
            for i in shown:
                fs.add("chat", f"{n_ar} - {i['key']}", f"{n_en} - {i['key']}", i["value"], fmt, i["key"])
            if len(items) > 1:
                hi, lo = max(items, key=lambda i: i["value"]), min(items, key=lambda i: i["value"])
                fs.add("chat", f"{n_ar} - أعلى فترة: {hi['key']}", f"{n_en} - highest period: {hi['key']}", hi["value"], fmt, hi["key"])
                fs.add("chat", f"{n_ar} - أدنى فترة: {lo['key']}", f"{n_en} - lowest period: {lo['key']}", lo["value"], fmt, lo["key"])
        else:
            for rank, i in enumerate(items[:SHOW_ITEMS], 1):
                key = "غير محدد" if i["key"] is None else i["key"]
                key_en = "unspecified" if i["key"] is None else i["key"]
                fs.add("chat", f"{n_ar} - المرتبة {rank}: {key}", f"{n_en} - #{rank}: {key_en}", i["value"], fmt, i["key"])
                if additive and res.get("total") and rank <= 3:
                    if res.get("overall_total"):  # limited to chosen groups: say so, and give the real share too
                        sel = "، ".join(res["chosen"])
                        sel_en = ", ".join(res["chosen"])
                        fs.add("chat", f"حصة {key} من مجموع ({sel}) فقط - {n_ar}", f"Share of {key_en} in the sum of ({sel_en}) only - {n_en}",
                               i["value"] / res["total"] * 100, "percent", i["key"])
                        fs.add("chat", f"حصة {key} من إجمالي {n_ar} لكل الفئات", f"Share of {key_en} in the overall total {n_en} (all groups)",
                               i["value"] / res["overall_total"] * 100, "percent", i["key"])
                    else:
                        fs.add("chat", f"حصة {key} من إجمالي {n_ar}", f"Share of {key_en} in total {n_en}",
                               i["value"] / res["total"] * 100, "percent", i["key"])
            fs.add("chat", f"عدد الفئات في {n_ar}", f"Number of groups in {n_en}", res["groups_count"], "integer")
        if additive and res.get("total") is not None and (spec.shape == "timeseries" or len(items) > 1):
            if res.get("overall_total"):
                fs.add("chat", f"مجموع ({'، '.join(res['chosen'])}) فقط - {n_ar}", f"Sum of ({', '.join(res['chosen'])}) only - {n_en}",
                       res["total"], fmt)
                fs.add("chat", f"الإجمالي الكلي لكل الفئات - {n_ar}", f"Overall total, all groups - {n_en}", res["overall_total"], fmt)
            else:
                fs.add("chat", f"الإجمالي - {n_ar}", f"Total - {n_en}", res["total"], fmt)
    if spec.ratio is None:  # a ratio's parts filter rows themselves, so a single record count would mislead
        fs.add("chat", f"عدد السجلات المستخدمة{sfx['ar']}", f"Records used{sfx['en']}", res["rows_used"], "integer")


# ----------------------------------------------------------------- forecast


def _forecast_answer(con, ctx, question, lang, plan, spec: KPISpec, r, llm, notes) -> dict:
    if spec.shape != "timeseries" or spec.time is None or spec.time.grain not in ("month", "week", "day") \
            or spec.measure is None or spec.measure.agg not in ("sum", "count"):
        raise PlanError("a forecast needs a timeseries spec of a sum or count with grain month, week or day")
    engine = PandasEngine(con, r)
    res = _compute(con, engine, r, spec)
    if res["verification"]["status"] != "verified":
        return _message(lang, "error", {"ar": "تعذّر التحقق من البيانات التاريخية للتوقع.",
                                        "en": "The history used for the forecast could not be verified."})
    grain = spec.time.grain
    items = [i for i in res["items"] if i["key"] is not None]
    keys, values = [i["key"] for i in items], [float(i["value"] or 0) for i in items]
    date_col = r.column(spec.time.column, spec.table)
    _, dmax = _date_range(con, spec.table, date_col)
    warnings = []
    if keys and dmax and not _period_complete(keys[-1], grain, dmax):
        warnings.append({"ar": f"الفترة الأخيرة ({keys[-1]}) غير مكتملة في البيانات، فاستُبعدت من التوقع.",
                         "en": f"The last period ({keys[-1]}) is incomplete in the data and was left out."})
        keys, values = keys[:-1], values[:-1]
    from app.agents.forecaster import MAX_MAPE, period_activity, trim_immature, immature_warning, trim_sparse
    keys, values, unripe = trim_immature(keys, values, period_activity(con, spec.table, date_col, grain))
    if unripe:
        w = immature_warning(unripe)
        warnings.append({"ar": w["ar"], "en": w["en"]})
    keys, values, trimmed = trim_sparse(keys, values)
    if trimmed:
        warnings.append({"ar": f"استُبعدت فترات شبه فارغة في بداية البيانات أو نهايتها: {', '.join(trimmed)}.",
                         "en": f"Nearly empty periods at the start or end of the data were left out: {', '.join(trimmed)}."})
    if len(keys) < MIN_POINTS:
        return _message(lang, "unsupported", {
            "ar": "البيانات التاريخية قصيرة جداً لتوقع موثوق.",
            "en": "There is not enough history for a reliable forecast."}, details={"history_points": len(keys)})
    steps = _steps(plan, keys[-1], grain)
    fc = forecast_series(keys, values, grain)
    if len(keys) < GOOD_HISTORY:
        warnings.append({"ar": "السلسلة التاريخية قصيرة، فالتوقع أقل موثوقية.",
                         "en": "The history is short, so the forecast is less reliable."})
    mape = fc["accuracy"]["mape"]
    if mape is not None and mape > MAX_MAPE:
        return _message(lang, "unsupported", {
            "ar": "لا أستطيع تقديم توقع موثوق لهذه السلسلة: النماذج أخطأت كثيراً عند اختبارها على الفترات السابقة.",
            "en": "I can't give a reliable forecast for this series: the models missed past periods by a wide margin."},
            details={"past_error_pct": mape})
    if mape is not None and mape > 20:
        warnings.append({"ar": "دقة النموذج على الفترات السابقة منخفضة؛ استخدم التوقع بحذر.",
                         "en": "The model was not very accurate on past periods; use this forecast with care."})
    points = [{k: (v if k == "key" else float(v)) for k, v in p.items()} for p in fc["forecast"][:steps]]
    ok = all(math.isfinite(p[k]) for p in points for k in ("value", "lo80", "hi80", "lo95", "hi95")) and \
        all(p["lo95"] <= p["lo80"] <= p["value"] <= p["hi80"] <= p["hi95"] for p in points)
    if not ok:
        return _message(lang, "error", {"ar": "تعذّر التحقق من نتيجة التوقع.", "en": "The forecast could not be verified."})

    fmt = _format(plan, spec, ctx)
    name = _name(plan, spec)
    fs = FactSheet()
    _names_from_spec(fs, spec)
    for p in points:
        fs.add("forecast", f"توقع {name['ar']} للفترة {p['key']}", f"Forecast of {name['en']} for {p['key']}", p["value"], fmt, p["key"])
        fs.add("forecast", f"الحد الأدنى المرجح (80%) للفترة {p['key']}", f"Likely low (80%) for {p['key']}", p["lo80"], fmt)
        fs.add("forecast", f"الحد الأعلى المرجح (80%) للفترة {p['key']}", f"Likely high (80%) for {p['key']}", p["hi80"], fmt)
    if len(points) > 1:
        fs.add("forecast", f"مجموع التوقعات للفترات من {points[0]['key']} إلى {points[-1]['key']}",
               f"Sum of the forecasts from {points[0]['key']} to {points[-1]['key']}", sum(p["value"] for p in points), fmt)
    fs.add("forecast", f"آخر قيمة فعلية ({keys[-1]})", f"Last actual value ({keys[-1]})", values[-1], fmt, keys[-1])
    fs.add("forecast", f"التغير المتوقع في {points[0]['key']} مقارنة بآخر قيمة فعلية",
           f"Expected change in {points[0]['key']} vs the last actual value", _pct_change(points[0]["value"], values[-1]), "change")
    if fc["accuracy"]["accuracy_pct"] is not None:
        fs.add("forecast", "دقة النموذج على الفترات السابقة", "Model accuracy on past periods", fc["accuracy"]["accuracy_pct"], "percent")
    fs.add_name("80"), fs.add_name("95")
    assumptions = list(notes) + [a for a in (plan.get("assumptions") or []) if isinstance(a, dict) and _safe_text(a, _context_names(ctx))]
    assumptions.append({"ar": f"النموذج المختار: {fc['model_name']['ar']}، بناءً على {len(keys)} فترة سابقة حتى {keys[-1]}.",
                        "en": f"Model: {fc['model_name']['en']}, trained on {len(keys)} past periods up to {keys[-1]}."})
    text, sections = _write_answer(llm, question, lang, fs, assumptions)
    return {
        "type": "answer", "text": text, "sections": sections, "facts": fs.facts,
        "assumptions": [a[lang] for a in assumptions], "warnings": [w[lang] for w in warnings],
        "source": _source_line(ctx, spec.table, [res], lang),
        "details": {"kind": "forecast", "metric": name, "format": fmt, "grain": grain,
                    "history": [{"key": k, "value": v} for k, v in zip(keys, values)],
                    "forecast": points, "model": fc["model"], "model_name": fc["model_name"], "accuracy": fc["accuracy"]},
        "queries": [res["sql"]],
        "verification": {"status": "verified", "method": "sql_and_pandas_history + backtest",
                         "checks": res["verification"]["checks"]},
    }


def _steps(plan, last_key: str, grain: str) -> int:
    target = plan.get("target")
    if target:
        future = next_keys(last_key, grain, 24)
        t = str(target)
        if grain == "month":
            t = t[:7]
        if t <= last_key:
            raise Reply("unsupported", {
                "ar": f"الفترة {t} موجودة في البيانات الفعلية (آخر فترة {last_key})، فاسأل عن قيمتها الفعلية بدلاً من التوقع.",
                "en": f"{t} is already in the actual data (last period {last_key}); ask for its actual value instead."})
        if t not in future:
            raise PlanError(f"target {target!r} is not a valid {grain} key after {last_key}")
        steps = future.index(t) + 1
    else:
        try:
            steps = int(plan.get("horizon") or 1)
        except (TypeError, ValueError):
            steps = 1
    if steps > HORIZON:
        raise Reply("unsupported", {
            "ar": f"التوقع متاح لثلاث فترات قادمة فقط بعد آخر فترة مكتملة ({last_key})، لأن الدقة تنخفض كثيراً بعد ذلك.",
            "en": f"Forecasts cover only the next three periods after the last complete one ({last_key}); accuracy drops sharply beyond that."})
    return max(1, steps)


# ===================================================================== free SQL

SQL_ONLY = """You write ONE read-only DuckDB SELECT that answers the user's question on the data below.
Use only the clean views named "clean__<table>" (quote names with double quotes). Relative periods
("last month", "last year") mean the latest complete period in the data. Return JSON: {"sql": "SELECT ..."}"""


def _check_sql(sql: str, ctx) -> str:
    sql = str(sql or "").strip().rstrip(";")
    try:
        assert_safe_select(sql)
    except UnsafeSQLError as exc:
        raise PlanError(f"unsafe SQL: {exc}") from None
    stripped = re.sub(r'"clean__[^"]+"|clean__\w+', "", sql)
    for t in ctx["table_columns"]:
        if re.search(r'"raw__|"' + re.escape(t) + r'"|\b(from|join)\s+' + re.escape(t) + r"\b", stripped, re.I):
            raise PlanError(f"query the clean view \"clean__{t}\", not the table {t}")
    return sql


def _run_sql_text(con, sql: str) -> tuple[list[str], list[list]]:
    try:
        cur = con.execute(f"SELECT * FROM ({sql}) LIMIT {SQL_ROW_LIMIT + 1}")
    except Exception as exc:  # syntax / binder errors go back to the planner
        raise PlanError(f"SQL error: {str(exc).splitlines()[0][:300]}") from None
    return [d[0] for d in cur.description], [[norm(v) for v in row] for row in cur.fetchall()]


def _same_rows(a: list[list], b: list[list]) -> bool:
    if len(a) != len(b) or any(len(x) != len(y) for x, y in zip(a, b)):
        return False

    def key(row):
        return [("n", round(v, 6)) if isinstance(v, (int, float)) and not isinstance(v, bool) else ("s", str(v)) for v in row]
    sa, sb = sorted(a, key=lambda r: str(key(r))), sorted(b, key=lambda r: str(key(r)))
    return all(same(p, q) if isinstance(p, (int, float)) and isinstance(q, (int, float)) else p == q
               for x, y in zip(sa, sb) for p, q in zip(x, y))


def _sql_answer(project, ctx, question, lang, plan, llm) -> dict:
    sql1 = _check_sql(plan["sql"], ctx)
    second = llm.chat_json([{"role": "system", "content": SQL_ONLY + "\n\n" + _planner_context(ctx)},
                            {"role": "user", "content": question}], reasoning=True, max_tokens=6000, purpose="chat_sql_check")
    with safe_conn(project) as con:
        cols, rows = _run_sql_text(con, sql1)
        try:
            sql2 = _check_sql(second.get("sql"), ctx)
            _, rows2 = _run_sql_text(con, sql2)
            agree = _same_rows(rows, rows2)
        except PlanError:
            sql2, agree = second.get("sql"), False
    if not agree:
        return _message(lang, "error", {
            "ar": "لم أتمكن من التحقق من الإجابة: استعلامان مستقلان أعطيا نتيجتين مختلفتين، لذلك لن أعرض رقماً غير مؤكد. حاول صياغة السؤال بشكل أدق.",
            "en": "I couldn't verify the answer: two independent queries gave different results, so no number is shown. Try asking more precisely."},
            details={"queries": [sql1, sql2]})
    if not rows:
        return _message(lang, "no_data", {"ar": "لا توجد سجلات تطابق هذا السؤال.", "en": "No records match this question."})
    fmt = plan.get("format") if plan.get("format") in FORMATS else "number"
    name = _name(plan, None)
    fs = FactSheet()
    for row in rows[:SHOW_ITEMS]:
        nums = [i for i, v in enumerate(row) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        labels = [str(v) for i, v in enumerate(row) if i not in nums and v is not None]
        for v in labels:
            fs.add_name(v)
        if not nums:
            continue
        lbl = " / ".join(labels)
        for i in nums:
            col_lbl = f"{lbl} - {cols[i]}" if lbl else cols[i]
            fs.add("chat", f"{name['ar']}: {col_lbl}", f"{name['en']}: {col_lbl}", row[i], fmt, lbl or None)
    assumptions = [a for a in (plan.get("assumptions") or []) if isinstance(a, dict) and _safe_text(a, _context_names(ctx))]
    text, sections = _write_answer(llm, question, lang, fs, assumptions)
    return {
        "type": "answer", "text": text, "sections": sections, "facts": fs.facts,
        "assumptions": [a[lang] for a in assumptions], "warnings": [],
        "source": "", "details": {"kind": "table", "metric": name, "format": fmt, "columns": cols,
                                  "rows": rows[:SQL_ROW_LIMIT], "truncated": len(rows) > SQL_ROW_LIMIT},
        "queries": [sql1],
        "verification": {"status": "verified", "method": "two_independent_queries",
                         "checks": [{"check": "independent_queries_agree", "passed": True, "detail": sql2}]},
    }


# ===================================================================== answer text

WRITER = """You write the answer of a data chat assistant, in {language}, for a busy manager.
You get the user's question and a list of VERIFIED FACTS (id | meaning | value).
Return JSON: {{"summary": "...", "points": ["...", "..."]}}
- summary: ONE short sentence that answers the question directly (the key number(s) and the period).
- points: 0 to 4 short lines, each adding ONE useful fact the summary did not say (comparison, share, change,
  runner-up, records used...). No point repeats the summary. Leave points empty when the summary is enough.
Cite every number as its placeholder, e.g. {{F3}}; NEVER type a digit yourself (names, years and dates that
appear in the facts are fine). Placeholders are ONLY for values. Names of products, departments, people and
periods (e.g. a month like 2025-03 shown in a fact's meaning) are written as words copied from the meaning,
never as a placeholder. Values are exact: never say "about" / "نحو" / "حوالي" except for forecasts.
When a share is "of the sum of (...) only", say so (e.g. "of the two cities combined"), never "of the total".
Use only the facts given; a table with all values is shown under the answer. No advice, causes or guesses."""


def _write_answer(llm, question, lang, fs: FactSheet, assumptions) -> tuple[str, dict]:
    """(plain text, sections) - the summary and points are written by the LLM with placeholders only, checked,
    then the verified values are put in; on any problem a plain template of the facts is used."""
    if not fs.facts:
        return "", {"blocks": []}
    sheet = "\n".join(f"{f['id']} | {f['label'][lang]} | {f['text'][lang]}" for f in fs.facts[:80])
    try:
        raw = llm.chat_json([
            {"role": "system", "content": WRITER.format(language="Arabic (Modern Standard)" if lang == "ar" else "English")},
            {"role": "user", "content": f"Question: {question}\n\nFACTS:\n{sheet}"}],
            reasoning=False, max_tokens=1200, purpose="chat_answer")
        summary = str(raw.get("summary") or raw.get("answer") or "").strip()
        points = [str(x).strip() for x in (raw.get("points") or []) if str(x).strip()][:4]
    except Exception:
        summary, points = "", []
    parts = [summary] + points
    if summary and re.search(r"\{F\d+\}", " ".join(parts)) and not any(text_problems(x, fs, "answer") for x in parts):
        block = {"tone": "info", "summary": render_text(summary, fs, lang),
                 "points": [render_text(x, fs, lang) for x in points], "action": None, "cautions": []}
    else:
        block = _template_block(fs, lang)
    sections = {"blocks": [block]}
    return sections_text(sections, lang), sections


def _template_block(fs: FactSheet, lang: str) -> dict:
    lines = [render_text(f"{f['label'][lang]}: {{{f['id']}}}", fs, lang) for f in fs.facts[:6]]
    return {"tone": "info", "summary": lines[0], "points": lines[1:], "action": None, "cautions": []}


def sections_text(sections: dict, lang: str) -> str:
    """Plain-text form of structured blocks (exports, reports, older clients)."""
    out = []
    for b in sections.get("blocks", []):
        lines = [b["summary"]] + [f"• {x}" for x in b.get("points", [])]
        if b.get("action"):
            lines.append(("← " if lang == "ar" else "→ ") + b["action"])
        lines += [f"⚠ {x}" for x in b.get("cautions", [])]
        out.append("\n".join(lines))
    return "\n\n".join(out)


def _template(fs: FactSheet, lang: str) -> str:
    lines = [f"{f['label'][lang]}: {{{f['id']}}}" for f in fs.facts[:6]]
    return render_text("\n".join(lines), fs, lang)


def _message(lang, kind, text: dict, options=None, details=None, detail=None) -> dict:
    out = {"type": kind, "text": text.get(lang) or text.get("en", ""), "facts": [], "assumptions": [], "warnings": [],
           "source": "", "details": details or {}, "queries": [], "verification": {"status": "not_applicable"},
           "options": [o.get(lang) or o.get("en") for o in (options or [])]}
    if detail:
        out["details"]["error"] = detail
    return out


def _context_names(ctx) -> FactSheet:
    fs = FactSheet()
    for q in ("Q1", "Q2", "Q3", "Q4", "H1", "H2"):     # period names, not figures
        fs.add_name(q)
    for t in ctx["tables"]:
        for c in t["columns"]:
            for k in ("min", "max"):
                if isinstance(c.get(k), str):
                    fs.add_name(c[k])
                    fs.add_name(c[k][:4])
            lo, hi = (str(c.get("min") or "")[:4], str(c.get("max") or "")[:4])
            if lo.isdigit() and hi.isdigit() and 1900 < int(lo) <= int(hi) < 2200:
                for y in range(int(lo), int(hi) + 1):    # every year the data spans, not only the first and last
                    fs.add_name(str(y))
            for v in c.get("values", []):
                fs.add_name(v)
    return fs


def _safe_text(t, names: FactSheet) -> dict | None:
    if not isinstance(t, dict) or not t.get("ar") or not t.get("en"):
        return None
    if any(text_problems(str(t[lang]), names, "msg") for lang in ("ar", "en")):
        return None
    return {"ar": str(t["ar"]), "en": str(t["en"])}


# ===================================================================== warnings


def _spec_columns(spec: KPISpec, table: str, r: Resolver) -> set[str]:
    out = set()
    for ref in _PLACEHOLDER.findall(spec.model_dump_json()):
        try:
            out.add(r.column(ref, table))
        except SpecError:
            pass
    return out


def _warnings(ctx, spec, results, periods, dmin, dmax) -> list[dict]:
    out = []
    for p in periods:
        if p and p["covered"] == "partial":
            out.append({"ar": f"البيانات تغطي جزءاً فقط من الفترة {p['label']['ar']} (البيانات من {dmin} إلى {dmax}).",
                        "en": f"The data covers only part of {p['label']['en']} (data runs from {dmin} to {dmax})."})
    used = _spec_columns(spec, spec.table, Resolver(Bindings({}, {}, {}), ctx["table_columns"], ctx["types"]))
    for i in ctx["quality"]["issues"]:
        if i["severity"] == "warning" and i["table"] == spec.table and set(i["columns"]) & used:
            out.append({"ar": "تنبيه جودة: " + i["message"]["ar"], "en": "Data quality: " + i["message"]["en"]})
    return out


def _source_line(ctx, table, results, lang) -> str:
    t = next((x for x in ctx["quality"]["summary"]["tables"] if x["table"] == table), None)
    used = sum(x["rows_used"] for x in results) if len(results) == 1 and not results[0]["spec"].get("ratio") else None
    if lang == "ar":
        s = f"المصدر: جدول {table}"
        if used is not None:
            s += f"، {used:,} سجل دخل في الحساب"
        if t and t["excluded_rows"]:
            s += f"، بعد استبعاد {t['excluded_rows']:,} سجل بأخطاء حرجة"
        return s + "."
    s = f"Source: table {table}"
    if used is not None:
        s += f", {used:,} records used"
    if t and t["excluded_rows"]:
        s += f", after excluding {t['excluded_rows']:,} records with critical errors"
    return s + "."


# ===================================================================== advice

ADVICE_TOOLS = {
    "offer": ["offer"], "pricing": ["margins", "what_if"], "price_change": ["what_if"], "cross_sell": ["baskets"],
    "menu": ["menu_engineering"], "stock": ["stock_plan"], "expiry": ["expiry_risk"], "staffing": ["workload", "staff_workload", "time_patterns"],
    "churn": ["churn_risk", "outcome_rates", "emerging"], "pay": ["pay_equity"], "attrition": ["attrition_hotspots", "outcome_rates"], "rent": ["rent_benchmark"],
    "carriers": ["carrier_choice"], "subjects": ["weak_subjects"], "expenses": ["expense_watch"], "growth": ["trend_drivers", "trends"],
    "timing": ["time_patterns"], "performance": ["peer_gaps", "performance_gaps", "outcome_rates", "emerging"],
}


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!؟?])\s+(?=\S)", text.strip())
    return [x.strip() for x in parts if x.strip()]


def _card_tone(c: dict) -> str:
    """good = a sound, profitable move; warn = possible but risky / needs a big rise; bad = loses money or breaks
    the minimum margin; info = a finding without a verdict."""
    p = c.get("params") or {}
    if c["tool"] == "offer":
        if p.get("chosen_margin") is not None and p.get("margin") is not None and p["chosen_margin"] < p["margin"] - 1e-9:
            return "bad"
        return "info"     # an offer that keeps the margin: the numbers speak, no verdict label
    if c["tool"] == "what_if":
        if "loss" in (c.get("tags") or []):
            return "warn"
        pct = p.get("change_pct") or 0
        return "good" if pct >= 0 else "warn"
    return "info"


def _card_block(c: dict, lang: str) -> dict:
    """One recommendation as a block: verdict line, the numbers, what to do, and what to watch."""
    finding = _sentences(c["finding"][lang])
    cautions = []
    if c.get("why"):
        why = c["why"][lang]
        if any(w in why for w in ("تنبيه", "Warning", "Note", "تحذير")):
            cautions.append(why)
        else:
            finding.append(why)
    points = finding + ([c["impact"]["text"][lang]] if c.get("impact") else [])
    return {"tone": _card_tone(c), "summary": c["title"][lang], "points": points,
            "action": c["action"][lang], "cautions": cautions}


def _advice_answer(project, ctx, lang, plan) -> dict:
    """Advisor recommendations: verified numbers + editable assumptions + scenarios (no LLM arithmetic)."""
    from app.advisor import tools as AT
    from app.advisor.core import AdvisorError, open_advisor
    from app.advisor.runner import advise

    a = plan.get("advice") if isinstance(plan.get("advice"), dict) else {}
    topic = a.get("topic") or "overview"
    if topic == "targets":
        return _targets_answer(project, lang)
    cards = []
    try:
        if topic in ("offer", "price_change") and (a.get("items") or a.get("days") or a.get("margin") or a.get("discount")
                                                   or a.get("change_pct") or a.get("price") or a.get("branch")):
            with open_advisor(project) as adv:
                s = adv.sales_table()
                if s is None:
                    raise Reply("unsupported", {"ar": "لا تحتوي البيانات على سعر بيع وتكلفة لكل منتج، فلا يمكن حساب عرض يحافظ على الهامش.",
                                                "en": "The data has no selling price and cost per product, so an offer that keeps a margin cannot be computed."})
                items = None
                if a.get("items"):
                    notes: list = []
                    items = [_match_value(adv.con, s.table, s.item, str(x), notes) for x in a["items"]][:3]
                branch = None
                if a.get("branch") and s.location:
                    branch = _match_value(adv.con, s.table, s.location, str(a["branch"]), [])
                # a price for a few days, in one branch or under a minimum margin is an offer, whatever the planner said;
                # what-if answers only a lasting change of the regular price, for the whole chain
                if topic == "price_change" and items and (a.get("days") or a.get("margin") or a.get("branch")
                                                          or a.get("discount")):
                    topic = "offer"
                if topic == "price_change" and items and a.get("price") is not None and a.get("change_pct") is None:
                    cur = AT._unit_stats(adv, s, items[0])["price"]   # "sell it at 41" -> the change from today's price
                    a = dict(a, change_pct=(_num(a["price"]) / cur - 1) * 100)
                if topic == "offer":
                    cards = AT.offer(adv, s, items=items, days=_num(a.get("days")), margin=_num(a.get("margin")),
                                     discount=_num(a.get("discount")), price=_num(a.get("price")) if items else None,
                                     branch=branch)
                else:
                    pct = _num(a.get("change_pct"))
                    cards = AT.what_if_price(adv, s, (items or [None])[0], 5.0 if pct is None else pct)
                cards = [c.to_dict() for c in cards]
        else:
            data = project.load("advisor") if project.has("advisor") else advise(project)
            wanted = ADVICE_TOOLS.get(topic)
            cards = [c for c in data["cards"] if wanted is None or c["tool"] in wanted][:3 if wanted is None else 2]
    except AdvisorError as exc:
        raise Reply("unsupported", {"ar": "تعذّر حساب هذه التوصية من البيانات: " + str(exc), "en": "This recommendation could not be computed: " + str(exc)})
    if not cards:
        return _missing_answer(project, lang, topic, a)
    blocks = [_card_block(c, lang) for c in cards]
    parts = []
    for c in cards:
        block = [c["title"][lang], c["finding"][lang], ("← " if lang == "ar" else "→ ") + c["action"][lang]]
        if c.get("why"):
            block.append(c["why"][lang])
        if c.get("impact"):
            block.append(c["impact"]["text"][lang])
        alts = (c.get("params") or {}).get("alternatives") or []
        if alts:
            from app.engine.formatting import fmt_number
            label = "بدائل أخرى: " if lang == "ar" else "Other options: "
            sep = "؛ " if lang == "ar" else "; "
            block.append(label + sep.join(
                (f"{' + '.join(x['items'])} بسعر {fmt_number(x['price'], 'currency', lang)} "
                 f"(يحتاج زيادة {fmt_number(x['break_even'], 'percent', lang)})" if lang == "ar" else
                 f"{' + '.join(x['items'])} at {fmt_number(x['price'], 'currency', lang)} "
                 f"(needs +{fmt_number(x['break_even'], 'percent', lang)})") for x in alts))
        if any(tb["title"]["en"] == "By branch" for tb in c.get("extra_tables") or []):
            block.append("التفصيل حسب كل فرع في صفحة «المستشار»، أو اسأل عن فرع محدد." if lang == "ar"
                         else "A per-branch breakdown is on the Advisor page, or ask about one branch.")
        parts.append("\n".join(block))
    assumptions = []
    for c in cards:
        for x in c.get("assumptions", []):
            assumptions.append(f"{x['label'][lang]}: {x['value']}{x.get('unit') or ''}")
    return {
        "type": "answer", "text": "\n\n".join(parts), "facts": [], "assumptions": assumptions,
        "warnings": [("التأثير على الكمية سيناريو وليس وعداً؛ الأسعار والتكاليف والكميات المعتادة محسوبة من البيانات."
                      if lang == "ar" else "Volume effects are scenarios, not promises; prices, costs and usual volumes come from the data.")]
        if any(c["tool"] == "what_if" for c in cards) else [],
        "sections": {"blocks": blocks},
        "source": "", "details": {"kind": "advice", "cards": cards}, "queries": [],
        "verification": {"status": "verified", "method": "advisor: every base number computed by SQL and pandas",
                         "checks": [x for c in cards for x in c.get("checks", [])]},
    }


def _goal_answer(project, ctx, question, lang, llm) -> dict:
    """A goal stated in the chat ("Jeddah's orders up to Riyadh's level"): the goal assistant's verified card -
    how it was understood, today's level, the other group's level, whether it is realistic, how to get there."""
    from app.goal_assistant import help_goal
    out = help_goal(project, question, ctx, llm)
    if out["status"] != "ok":
        raise Reply(out["status"] if out["status"] in ("clarification", "unsupported", "no_data") else "unsupported",
                    out["message"], options=out.get("options"))
    c = out["card"]
    tone = {"good": "good", "warn": "warn", "bad": "bad"}.get(c["verdict"]["tone"], "info")
    P = c.get("plan")
    ar = lang == "ar"
    blocks = []
    if P:
        steps = [f"{i}) {st['title'][lang]}: {st['detail'][lang]} ← {st['impact'][lang]}" for i, st in enumerate(P["steps"], 1)]
        blocks.append({"tone": tone, "summary": c["summary"][lang], "points_title": "الخطوات" if ar else "Steps",
                       "points": steps,
                       "action": (P.get("path_label", {}).get(lang, "المسار الشهري" if ar else "Monthly path") + ": "
                                  + ("، " if ar else ", ").join(m[lang] for m in P["milestones"])) if P["milestones"] else None,
                       "cautions": [P["note"][lang]]})
        blocks.append({"tone": "info", "summary": f"{c['verdict'][lang]} — " + ("كيف فهمت السؤال والأرقام" if ar else "how the question was read, and the numbers"),
                       "points_title": "الأرقام" if ar else "The numbers",
                       "points": [c["understood"][lang]] + [f[lang] for f in c["facts"]], "action": None,
                       "cautions": [n[lang] for n in c["notes"]]})
    else:
        blocks.append({"tone": tone, "summary": f"{c['verdict'][lang]}: {c['summary'][lang]}",
                       "points_title": "الأرقام" if ar else "The numbers",
                       "points": [c["understood"][lang]] + [f[lang] for f in c["facts"]],
                       "action": c["steps"][0][lang] if c["steps"] else None, "cautions": [n[lang] for n in c["notes"]]})
        if len(c["steps"]) > 1:
            blocks.append({"tone": "info", "summary": "الطريقة لتحقيقه" if ar else "How to reach it",
                           "points": [x[lang] for x in c["steps"][1:]], "action": None, "cautions": []})
    sections = {"blocks": blocks}
    return {"type": "answer", "text": sections_text(sections, lang), "facts": [], "assumptions": [], "warnings": [],
            "options": [o_[lang] for o_ in c.get("options") or []],
            "sections": sections, "source": "",
            "details": {"kind": "goal", "levers_table": c.get("levers_table"), "target": out.get("target")}, "queries": [],
            "verification": {"status": "verified", "method": "goal assistant: every number computed by SQL on the clean data",
                             "checks": ["current level, other group's level, best month, trend: SQL on the clean data"]}}


def _targets_answer(project, lang: str) -> dict:
    """Who met / missed the targets the user set (Targets page): computed by SQL, worded by code."""
    from app.engine.formatting import fmt_number
    from app.targets import evaluate, load_targets
    ar = lang == "ar"
    targets = [t for t in load_targets(project) if t.get("enabled", True)]
    if not targets:
        raise Reply("unsupported", {"ar": "لم تحدد أي أهداف بعد. أضفها من صفحة «الأهداف» (مثل هامش لكل منتج، أو متوسط انتظار لكل قسم) ثم اسأل من حققها.",
                                    "en": "No targets are set yet. Add them on the Targets page (e.g. a margin per product, a waiting time per department), then ask who met them."})
    fm = {"money": "currency", "integer": "integer", "percent": "percent"}
    blocks, parts, checks = [], [], []
    for t in targets[:4]:
        try:
            ev = evaluate(project, t)
        except Exception:
            continue
        f = fm.get(ev["fmt"], "number")
        sm = ev["summary"]
        name = t["name"] if ar else (t.get("name_en") or t["name"])
        missed = ev["missed"]
        summary = (f"هدف «{name}»: حققه {sm['met']} من {sm['judged']}، ولم يحققه {sm['missed']}." if ar else
                   f"Target «{name}»: {sm['met']} of {sm['judged']} met it, {sm['missed']} did not.")
        if ev.get("period"):
            summary += f" ({ev['period'][0]} – {ev['period'][1]})"
        points = []
        for x in missed[:5]:
            k = x["key"] if x["key"] is not None else ("الإجمالي" if ar else "Overall")
            points.append(f"«{k}»: {fmt_number(x['actual'], f, lang)} " + ("مقابل هدف " if ar else "vs a target of ")
                          + fmt_number(x["target"], f, lang))
        action = missed[0]["advice"][lang] if missed else ("كل العناصر حققت هدفها." if ar else "Every member met its target.")
        if missed:
            action = (f"«{missed[0]['key']}»: " if missed[0]["key"] is not None else "") + action
        more = (f"و{len(missed) - 5} آخرون في صفحة «الأهداف»." if ar else f"{len(missed) - 5} more on the Targets page.") if len(missed) > 5 else None
        if more:
            points.append(more)
        blocks.append({"tone": "bad" if missed else "good", "summary": summary, "points": points, "action": action,
                       "cautions": [], "points_title": ("لم يحققوا الهدف" if ar else "Missed the target") if missed else None})
        parts.append("\n".join([summary] + points + [("← " if ar else "→ ") + action]))
        checks.append(f"target {t['id']}: each member's value computed by SQL on the clean data")
    if not blocks:
        raise Reply("unsupported", {"ar": "تعذّر حساب الأهداف على البيانات الحالية.", "en": "The targets could not be computed on the current data."})
    return {"type": "answer", "text": "\n\n".join(parts), "facts": [], "assumptions": [], "warnings": [],
            "sections": {"blocks": blocks}, "source": "", "details": {"kind": "targets"}, "queries": [],
            "verification": {"status": "verified", "method": "targets: computed by SQL on the clean data", "checks": checks}}


# What each kind of recommendation needs, said plainly when it is missing from the data.
NEEDS = {
    "stock": ("رصيد المخزون الحالي لكل صنف (ملف أو ورقة فيها الصنف والكمية المتوفرة)",
              "the current stock on hand per item (a file or sheet with the item and the quantity available)"),
    "expiry": ("تاريخ انتهاء الصلاحية لكل دفعة من المخزون", "the expiry date of each stock batch"),
    "offer": ("سعر البيع وتكلفة الوحدة لكل منتج، مع تاريخ البيع", "the selling price and unit cost of each product, with the sale date"),
    "pricing": ("سعر البيع وتكلفة الوحدة لكل منتج", "the selling price and unit cost of each product"),
    "price_change": ("سعر البيع وتكلفة الوحدة لكل منتج", "the selling price and unit cost of each product"),
    "menu": ("سعر البيع وتكلفة الوحدة والكمية المباعة لكل صنف", "the selling price, unit cost and quantity sold of each item"),
    "cross_sell": ("رقم الفاتورة أو الطلب الذي يجمع المنتجات المشتراة معاً", "the invoice / order number that groups the items bought together"),
    "staffing": ("قائمة الموظفين أو الموارد مع القسم أو الفرع الذي يعملون فيه", "the list of staff / resources with the department or branch they work in"),
    "churn": ("رقم العميل مع تاريخ آخر شراء أو حالة الاشتراك", "the customer id with the last purchase date or the subscription status"),
    "pay": ("الرواتب مع المسمى أو القسم أو الخبرة", "salaries with the job title, department or experience"),
    "attrition": ("حالة كل موظف (على رأس العمل أو ترك) أو تاريخ الترك", "each employee's status (active / left) or leaving date"),
    "rent": ("قيمة الإيجار ونوع الوحدة وموقعها", "the rent, the unit type and its location"),
    "carriers": ("شركة الشحن مع تاريخ التسليم الموعود والفعلي", "the carrier with the promised and actual delivery dates"),
    "subjects": ("المواد ودرجات الطلاب فيها", "the subjects and the students' marks"),
    "expenses": ("المصروفات مصنفة حسب الحساب أو البند", "expenses classified by account or item"),
}
GENERAL_NEED = ("تاريخ لكل سجل وقيمة قابلة للجمع (مبلغ أو كمية)، مع عمود تصنيف مثل الفرع أو القسم",
                "a date on each record and a value that can be summed (amount or quantity), with a grouping column such as branch or department")


def _missing_answer(project, lang: str, topic: str, a: dict) -> dict:
    """A recommendation the data cannot support: say exactly what is missing, then give what CAN be computed
    from the data (verified): demand of the items asked about, its trend and where it sells most, or, with no
    item, the trend of the main activity."""
    from datetime import timedelta

    from app.advisor.core import open_advisor
    from app.engine.formatting import fmt_change, fmt_number
    need = NEEDS.get(topic, GENERAL_NEED)
    known, facts = [], []
    sep = "، " if lang == "ar" else ", "
    try:
        with open_advisor(project) as adv:
            r = adv.sales_table() or adv.main_table()
            if r.date:
                _, hi = adv.date_range(r.table, r.date)
                end = hi + timedelta(days=1)

                def win(d0, d1):
                    return [{"column": "{" + r.date + "}", "op": ">=", "value": d0.isoformat()},
                            {"column": "{" + r.date + "}", "op": "<", "value": d1.isoformat()}]
                agg, expr = ("sum", "{" + r.quantity + "}") if r.quantity else ("count", None)
                unit = ("وحدة", "units") if r.quantity else ("سجل", "records")
                items = []
                for x in (a.get("items") or [])[:3]:
                    if r.item:
                        try:
                            items.append(_match_value(adv.con, r.table, r.item, str(x), []))
                        except Reply:
                            pass
                targets = [(i, [{"column": "{" + r.item + "}", "op": "=", "value": i}]) for i in items] or [(None, [])]
                for name, flt in targets:
                    label = f"«{name}»" if name else ("إجمالي النشاط" if lang == "ar" else "Total activity")
                    w8 = adv.scalar(r.table, agg, expr, flt + win(hi - timedelta(days=55), end)) or 0
                    rec = adv.scalar(r.table, agg, expr, flt + win(hi - timedelta(days=90), end)) or 0
                    prev = adv.scalar(r.table, agg, expr, flt + win(hi - timedelta(days=181), hi - timedelta(days=90))) or 0
                    weekly = w8 / 8
                    ch = (rec - prev) / prev * 100 if prev else None
                    if lang == "ar":
                        line = f"{label}: نحو {fmt_number(weekly, 'number', lang)} {unit[0]} أسبوعياً (متوسط آخر 8 أسابيع)"
                    else:
                        line = f"{label}: about {fmt_number(weekly, 'number', lang)} {unit[1]} a week (average of the last 8 weeks)"
                    if ch is not None:
                        if lang == "ar":
                            trend = "مستقر" if abs(ch) < 5 else "يرتفع" if ch > 0 else "يتراجع"
                            line += f"، و{trend} ({fmt_change(ch, lang)} في آخر 3 أشهر مقارنة بالـ3 التي قبلها)"
                        else:
                            trend = "stable" if abs(ch) < 5 else "rising" if ch > 0 else "falling"
                            line += f", {trend} ({fmt_change(ch, lang)} in the last 3 months vs the 3 before)"
                    known.append(line)
                    facts.append({"label": label, "weekly": weekly, "change_pct": ch})
                    if r.location:
                        g = adv.groups(r.table, r.location, agg, expr, flt + win(hi - timedelta(days=55), end))
                        top = sorted(((k, v) for k, v in g.items() if v), key=lambda kv: -kv[1])[:3]
                        if top:
                            head = "الأعلى طلباً أسبوعياً: " if lang == "ar" else "Highest weekly demand: "
                            known.append("   " + head + sep.join(f"{k} ({fmt_number(v / 8, 'number', lang)})" for k, v in top))
    except Exception:  # what can be computed is a bonus; the missing-data message always stands
        pass
    if lang == "ar":
        out = [f"**الخلاصة:** لا أستطيع تقديم هذه التوصية بدقة، لأن البيانات لا تحتوي على: {need[0]}."]
        if known:
            out += ["", "**ما أستطيع حسابه من بياناتك:**"] + [k if k.startswith("   ") else f"• {k}" for k in known]
            if topic == "stock" and facts and facts[0]["change_pct"] is not None and facts[0]["change_pct"] <= -5:
                out.append("• الطلب يتراجع: لا تطلب بنفس الكميات السابقة، وقلّل كمية الطلب القادمة.")
        out += ["", f"**لإكمال التوصية:** ارفع ملفاً أو ورقة فيها {need[0]}، ثم أعد السؤال."]
    else:
        out = [f"**In short:** I can't give this recommendation reliably, because the data does not contain: {need[1]}."]
        if known:
            out += ["", "**What I can compute from your data:**"] + [k if k.startswith("   ") else f"• {k}" for k in known]
            if topic == "stock" and facts and facts[0]["change_pct"] is not None and facts[0]["change_pct"] <= -5:
                out.append("• Demand is falling: do not reorder the same quantities as before; reduce the next order.")
        out += ["", f"**To complete it:** upload a file or sheet with {need[1]}, then ask again."]
    block = {"tone": "warn",
             "summary": (f"لا أستطيع تقديم هذه التوصية بدقة، لأن البيانات لا تحتوي على: {need[0]}." if lang == "ar" else
                         f"I can't give this recommendation reliably, because the data does not contain: {need[1]}."),
             "points": [k.strip() for k in known] + ([("الطلب يتراجع: لا تطلب بنفس الكميات السابقة، وقلّل كمية الطلب القادمة."
                                                       if lang == "ar" else "Demand is falling: do not reorder the same quantities; reduce the next order.")]
                                                     if topic == "stock" and facts and facts[0]["change_pct"] is not None
                                                     and facts[0]["change_pct"] <= -5 else []),
             "action": (f"ارفع ملفاً أو ورقة فيها {need[0]}، ثم أعد السؤال." if lang == "ar" else
                        f"Upload a file or sheet with {need[1]}, then ask again."),
             "cautions": []}
    if known:
        block["points_title"] = {"ar": "ما أستطيع حسابه من بياناتك", "en": "What I can compute from your data"}[lang]
    sections = {"blocks": [block]}
    return {"type": "answer", "text": sections_text(sections, lang), "sections": sections, "facts": [], "assumptions": [],
            "warnings": [], "source": "",
            "details": {"kind": "missing_data", "missing": {"ar": need[0], "en": need[1]}, "computed": facts},
            "queries": [], "verification": {"status": "verified", "method": "advisor: SQL and pandas", "checks": []}}


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None
