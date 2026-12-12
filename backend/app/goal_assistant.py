"""Goal assistant: the user writes a goal in their own words ("raise the dairy margin to 20% in 3 months",
"cut the emergency waiting time to 10 minutes", "Khobar sales +30% this quarter") and gets back:

  1. how the goal was understood (measure, scope, value, deadline) - to confirm,
  2. whether it is realistic: today's level, the best level reached before, where the peers are, where the trend
     leads by the deadline -> a verdict (already met / realistic / ambitious / very hard) and a realistic value,
  3. how to reach it: the members (products, doctors, branches...) that close most of the gap, with numbers,
  4. notes: anything wrong or risky about the goal.

Same principle as the rest of the platform: the LLM only turns the text into a structured goal and words a short
summary with placeholders; every number is computed here by SQL on the clean data."""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.engine.db import qi
from app.engine.storage import Project
from app.targets import TargetError, _f, _label, _lit, _src, fmt_of, load_targets, metric_expr

YES = {"نعم", "yes", "true", "1", "y", "صح", "متأخر"}
RATIOS = ("avg", "margin", "share", "min", "max")
MIN_MONTH_ROWS = 20
DEFAULT_MONTHS = 3


class GoalError(ValueError):
    def __init__(self, kind: str, text: dict, options: list | None = None):
        super().__init__(text.get("en", ""))
        self.kind, self.text, self.options = kind, text, options or []


PARSER = """You turn a manager's GOAL, written in their own words (Arabic or English), into a structured target
on their data. You NEVER compute or estimate numbers about the data: code does that. Return ONE JSON object:
{
  "status": "ok" | "unclear" | "unsupported",
  "message": {"ar": "...", "en": "..."},         // unclear: the question to ask; unsupported: why (what the data has)
  "name": {"ar": "...", "en": "..."},            // short name of the goal, no numbers
  "table": "<table>",
  "agg": "margin" | "sales" | "avg" | "sum" | "count" | "share",
  "column": "<column>" | null,                    // avg / sum: the numeric column; share: the column holding the value
  "value": "<value>" | null,                      // share only: the value whose rate is meant (e.g. rejected, no-show)
  "scope": [{"column": "<column>", "values": ["..."]}],   // what the goal is about (a category, a branch, a department); [] = everything
  "per": "<column>" | null,                       // the goal applies to EACH member of this column (each doctor, each product)
  "target": {"kind": "value" | "change_pct" | "points" | "match" | "improve", "number": 20,
             "of": [{"column": "<column>", "values": ["..."]}]},
       // value = reach this level; change_pct = change by this % of today's level; points = percentage points;
       // match = reach the CURRENT level of another group ("as many orders as Riyadh has now", "the margin of
       // the best branch"): "of" names that group, "number" is null - code reads its level from the data;
       // improve = the user only wants it higher (or lower) - "how do I raise Dammam's orders", «كيف أقلل الإلغاء» -
       // with no level: "number" null, code proposes a realistic level from the data
  "basis": "month" | "total" | null,             // totals only (sales, counts, sums): per month, or the whole period?
                                                  // null when the user did not say - «الحالي» / "now" alone does NOT say it
  "direction": "at_least" | "at_most",           // at_least for margin / sales / scores; at_most for waiting / costs / rejections
  "deadline_months": 3 | null                     // months from the end of the data; "this quarter" = 3, "this year" = 12
}
Rules:
- margin = gross margin % (needs selling price and unit cost). share = % of records whose column = value.
- Sales / revenue of a shop (المبيعات، الإيرادات) = "sales" (code uses the line total or quantity x price; column null).
  NEVER sum a unit price. Other money or quantity totals (visit cost, claims paid, units) are "sum" of that column;
  numbers of records (visits, orders) are "count". "Increase sales by 30%" -> sales, change_pct 30, at_least.
- Place and group names: put the name in the column whose listed values contain it exactly (a city name in the
  city column, not in a branch column whose values only start with it).
- Copy scope values EXACTLY from the listed column values when they are listed; otherwise the user's wording.
- "points": "raise the margin by 3 points" or «3 نقاط». "by 5%" on a margin or a rate is ambiguous: use change_pct
  and the code will state it.
- A goal compared with another group (another city, branch, doctor, category): the goal's own group goes in
  "scope", the other group in target.of with kind "match". «عدد طلبات جدة يصل إلى عدد طلبات الرياض الحالي» ->
  count, scope المدينة=جدة, target {"kind": "match", "of": [{"column": "المدينة", "values": ["الرياض"]}]}.
- basis: "month" when the user says monthly / per month / «شهري» / «في الشهر»; "total" ONLY when the user names the
  whole period: "the whole period" / "since the start" / «كل الفترة» / «الفترة كاملة» / «منذ البداية» / «إجمالي الفترة».
  «إجمالي» in front of a measure («إجمالي قيمة الطلبات», "total sales") names the measure (a sum), NOT the period.
  Otherwise null (code then asks).
- unclear only when the measure itself cannot be told (e.g. "improve performance"); give 2-4 options in "message".
- unsupported when the data has no column for it (e.g. customer satisfaction not recorded).
"""


def _context(ctx: dict) -> str:
    from app.agents.chat import _planner_context
    return _planner_context(ctx)


def parse_goal(text: str, ctx: dict, llm) -> dict:
    raw = llm.chat_json([{"role": "system", "content": PARSER + "\n\n" + _context(ctx)},
                         {"role": "user", "content": text}], reasoning=True, max_tokens=4000, purpose="goal_parse")
    if not isinstance(raw, dict):
        raise GoalError("error", {"ar": "تعذّر فهم الهدف.", "en": "The goal could not be understood."})
    st = raw.get("status")
    if st in ("unclear", "unsupported"):
        msg = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        raise GoalError("clarification" if st == "unclear" else "unsupported",
                        {"ar": str(msg.get("ar") or "وضّح الهدف أكثر: ما المقياس الذي تقصده؟"),
                         "en": str(msg.get("en") or "Please say which measure the goal is about.")})
    return raw


def _clean_col(c):
    if not c:
        return None
    return str(c).strip().strip("{}")


def normalise(project: Project, raw: dict, adv) -> dict:
    """Check the parsed goal against the data (tables, columns, exact values) and make it a goal spec."""
    from app.agents.chat import Reply, _match_value
    table = raw.get("table")
    r = adv.tables.get(table)
    if r is None:
        raise GoalError("error", {"ar": "لم أجد البيانات المقصودة بالهدف.", "en": "The data the goal refers to was not found."})
    _src(adv, r)
    agg = raw.get("agg")
    col, per = _clean_col(raw.get("column")), _clean_col(raw.get("per"))
    try:
        if agg == "sum" and r.revenue_expr() and (not col or col in (r.price, r.revenue) or r.roles.get(col) in ("price", "unit_price")):
            agg, col = "sales", None            # "sales" is the line total, never a sum of unit prices
        metric_expr(r, agg, col, raw.get("value"))
    except TargetError as exc:
        raise GoalError("unsupported", {"ar": f"لا يمكن حساب هذا المقياس من بياناتك ({exc}).",
                                        "en": f"This measure cannot be computed from your data ({exc})."}) from None
    if per and per not in r.types:
        per = None
    notes = []
    scope = []
    try:
        value = raw.get("value")
        if agg == "share":
            value = _match_value(adv.con, r.table, col, value, notes)
        for s in raw.get("scope") or []:
            c = _clean_col(s.get("column"))
            if c not in r.types:
                continue
            vals = [_match_value(adv.con, r.table, c, v, notes) for v in (s.get("values") or [])][:20]
            if vals:
                scope.append({"column": c, "values": vals})
    except Reply as rep:
        raise GoalError(rep.kind, rep.text, rep.options) from None
    tg = raw.get("target") or {}
    kind = tg.get("kind") if tg.get("kind") in ("value", "change_pct", "points", "match", "improve") else "value"
    match = []
    if kind == "match":     # the target is another group's current level, read from the data
        try:
            for s_ in tg.get("of") or []:
                c = _clean_col(s_.get("column"))
                if c in r.types:
                    vals = [_match_value(adv.con, r.table, c, v, notes) for v in (s_.get("values") or [])][:20]
                    if vals:
                        match.append({"column": c, "values": vals})
        except Reply as rep:
            raise GoalError(rep.kind, rep.text, rep.options) from None
        if not match:
            raise GoalError("clarification", {"ar": "بأي مجموعة تريد المقارنة؟ (مثل مدينة أو فرع معيّن)",
                                              "en": "Which group should the goal match? (e.g. a city or a branch)"})
    number = _f(tg.get("number"))
    if number is None and kind not in ("match", "improve"):
        raise GoalError("clarification", {"ar": "ما القيمة التي تريد الوصول إليها؟ (مثل 20% أو 15 دقيقة)",
                                          "en": "What value do you want to reach? (e.g. 20% or 15 minutes)"})
    direction = raw.get("direction") if raw.get("direction") in ("at_least", "at_most") else (
        "at_least" if agg in ("margin", "sum", "count") else "at_most")
    months = raw.get("deadline_months")
    months = int(months) if isinstance(months, (int, float)) and 0 < months <= 36 else None
    name = raw.get("name") if isinstance(raw.get("name"), dict) and raw["name"].get("ar") else {"ar": "هدف", "en": "Goal"}
    basis = raw.get("basis") if raw.get("basis") in ("month", "total") else None
    return {"basis": basis, "table": r.table, "agg": agg, "column": col, "value": value, "scope": scope, "per": per,
            "kind": kind, "number": number, "match": match, "direction": direction, "months": months,
            "name": {"ar": str(name["ar"])[:80], "en": str(name.get("en") or name["ar"])[:80]}, "value_notes": notes}


# ------------------------------------------------------------------ computing


def _where(scope: list, extra: str = "TRUE") -> str:
    parts = [extra]
    for s in scope:
        parts.append(f"CAST({qi(s['column'])} AS VARCHAR) IN ({', '.join(_lit(v) for v in s['values'])})")
    return " AND ".join(parts)


def _months(adv, r, expr: str, where: str) -> list[tuple[str, float, int]]:
    """(month, value, records) for the complete months, nearly empty edge months dropped."""
    if not r.date:
        return []
    from app.agents.forecaster import trim_sparse
    view = _src(adv, r)
    d = f"CAST({qi(r.date)} AS DATE)"
    rows = adv.con.execute(f"SELECT strftime({d}, '%Y-%m') AS k, {expr}, count(*) FROM {view} WHERE {where} "
                           f"AND {qi(r.date)} IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
    rows = [(k, _f(v), int(n)) for k, v, n in rows if k]
    if not rows:
        return []
    _, hi = adv.date_range(r.table, r.date)
    if hi and (hi + timedelta(days=1)).day != 1 and rows[-1][0] == hi.strftime("%Y-%m"):
        rows = rows[:-1]                      # the last month is not over
    keys, ns, _ = trim_sparse([k for k, *_ in rows], [float(n) for *_, n in rows])
    keep = set(keys)
    return [x for x in rows if x[0] in keep and x[1] is not None]


def _pooled(adv, r, expr: str, where: str, months: list[str]) -> tuple[float | None, int]:
    if not months:
        row = adv.con.execute(f"SELECT {expr}, count(*) FROM {_src(adv, r)} WHERE {where}").fetchone()
        return _f(row[0]), int(row[1] or 0)
    d = f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m')"
    row = adv.con.execute(f"SELECT {expr}, count(*) FROM {_src(adv, r)} WHERE {where} AND {d} IN "
                          f"({', '.join(_lit(m) for m in months)})").fetchone()
    return _f(row[0]), int(row[1] or 0)


def _better(direction: str, a, b) -> bool:
    """a is at or beyond b in the good direction."""
    if a is None or b is None:
        return False
    return a >= b - 1e-9 if direction == "at_least" else a <= b + 1e-9


def assess(project: Project, g: dict, adv) -> dict:
    r = adv.tables[g["table"]]
    expr = metric_expr(r, g["agg"], g["column"], g["value"])
    ratio = g["agg"] in RATIOS
    up = g["direction"] == "at_least"
    where = _where(g["scope"])
    series = _months(adv, r, expr, where)
    # a rate of an outcome that is still being decided (claims under review, orders in progress): the last
    # months, where most records have no decision yet, would show a falsely low rate - they are left out
    immature = []
    if g["agg"] == "share" and series and r.date:
        from app.targets import is_pending, pending_sql
        if not is_pending(g["value"]):
            d = f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m')"
            pend = dict(adv.con.execute(f"SELECT {d}, count(*) FILTER (WHERE {pending_sql(g['column'])}) * 1.0 / count(*) "
                                        f"FROM {_src(adv, r)} WHERE {where} GROUP BY 1").fetchall())
            while series and (pend.get(series[-1][0]) or 0) > 0.5:
                immature.insert(0, (series[-1][0], pend[series[-1][0]] * 100))
                series = series[:-1]
    recent = [k for k, *_ in series[-(2 if ratio else 1):]] if series else []
    whole = (not ratio) and g.get("basis") == "total" and len(series) >= 2
    # today's level: the last complete month for totals, the last two pooled for rates and averages
    if ratio:
        current, n_recent = _pooled(adv, r, expr, where, recent)
    elif whole:   # the whole period: its total, judged as the average month (same ratio, comparable with the months)
        totals = {"current": sum(v for _, v, _ in series), "months": len(series), "from": series[0][0], "to": series[-1][0]}
        current, n_recent = totals["current"] / len(series), sum(n for *_, n in series)
        recent = [k for k, *_ in series]
    else:
        current, n_recent = (series[-1][1], series[-1][2]) if series else _pooled(adv, r, expr, where, [])
    if current is None:
        raise GoalError("no_data", {"ar": "لا توجد بيانات لهذا النطاق.", "en": "There is no data for this scope."})
    reference = None
    if g["kind"] == "match":
        # the other group's level over the SAME months: Riyadh's November orders for Jeddah's November
        cols = {m["column"] for m in g["match"]}
        ref_where = _where([s for s in g["scope"] if s["column"] not in cols] + g["match"])
        if ratio or not recent:
            ref, _ = _pooled(adv, r, expr, ref_where, recent)
        elif whole:
            rs = {k: v for k, v, _ in _months(adv, r, expr, ref_where)}
            ref_total = sum(rs.get(k) or 0 for k in recent)
            totals["reference"] = ref_total
            ref = ref_total / len(recent)
        else:
            ref = next((v for k, v, _ in _months(adv, r, expr, ref_where) if k == recent[-1]), None)
        if ref is None:
            raise GoalError("no_data", {"ar": "لا توجد بيانات للمجموعة المقارَن بها في نفس الفترة.",
                                        "en": "The group to match has no data for the same period."})
        names = "، ".join(v for m in g["match"] for v in m["values"])
        reference = {"value": ref, "name": names}
        target = ref
    elif g["kind"] == "improve":
        target = None          # proposed below, from this group's own best and its peers
    else:
        n = g["number"]
        if whole and g["kind"] == "value":
            n = n / totals["months"]          # a whole-period number, as the average month it needs
        target = (current * (1 + n / 100) if g["kind"] == "change_pct" else current + n if g["kind"] == "points" else n)
    months = g["months"] or DEFAULT_MONTHS
    period_label = {"ar": f"{recent[0]} – {recent[-1]}" if len(recent) > 1 else (recent[0] if recent else "كل الفترة"),
                    "en": f"{recent[0]} – {recent[-1]}" if len(recent) > 1 else (recent[0] if recent else "whole period")}

    # the best level this scope reached before (a month with enough records)
    usable = [x for x in series[-24:] if x[2] >= max(MIN_MONTH_ROWS, 0.3 * (sorted(y[2] for y in series)[len(series) // 2]))]
    own_best = None
    if usable:
        b = (max if up else min)(usable, key=lambda x: x[1])
        own_best = {"month": b[0], "value": b[1]}

    # where the peers are: the other values of the scope column (other categories, branches, departments)
    peers = None
    if g["scope"] and len(g["scope"][0]["values"]) == 1:
        sc = g["scope"][0]["column"]
        months_p = [k for k, *_ in series[-3:]]
        dflt = f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') IN ({', '.join(_lit(m) for m in months_p)})" if months_p and r.date else "TRUE"
        rest = _where(g["scope"][1:], dflt)
        rows = adv.con.execute(f"SELECT CAST({qi(sc)} AS VARCHAR), {expr}, count(*) FROM {_src(adv, r)} WHERE {rest} "
                               f"AND {qi(sc)} IS NOT NULL GROUP BY 1").fetchall()
        vals = [(k, _f(v), int(c)) for k, v, c in rows if _f(v) is not None and c >= 30 and k != g["scope"][0]["values"][0]
                and not (g["agg"] in ("share", "avg") and _f(v) == 0)]   # a structural zero is no benchmark
        if ratio and len(vals) >= 3:
            vs = sorted(v for _, v, _ in vals)
            q = vs[int(round(0.75 * (len(vs) - 1)))] if up else vs[int(round(0.25 * (len(vs) - 1)))]
            best = (max if up else min)(vals, key=lambda x: x[1])
            peers = {"column": sc, "label": _label(adv, r, sc), "count": len(vals), "top_quarter": q,
                     "best": {"key": best[0], "value": best[1]}, "median": __import__("statistics").median(vs)}

    # where the current trend leads by the deadline
    projected = None
    if len(series) >= 8:
        keys, vals = [k for k, *_ in series], [v for _, v, _ in series]
        steps = min(months, 3)
        try:
            if ratio:
                import numpy as np
                y = np.array(vals[-12:])
                x = np.arange(len(y))
                slope, icpt = np.polyfit(x, y, 1)
                projected = {"value": float(icpt + slope * (len(y) - 1 + steps)), "months": steps, "method": "trend"}
            else:
                from app.agents.forecaster import forecast_series
                fc = forecast_series(keys, vals, "month")
                p = fc["forecast"][steps - 1]
                projected = {"value": float(p["value"]), "months": steps, "key": p["key"], "method": "forecast"}
        except Exception:
            projected = None
    if projected and ratio and series:
        # a straight line through a rate can run off (24% from a history of 6-12%); keep it inside what was seen
        hist = [v for _, v, _ in series[-12:]]
        projected["value"] = max(min(hist), min(max(hist), projected["value"]))
    if projected and g["agg"] in ("margin", "share"):
        projected["value"] = max(-100.0, min(100.0, projected["value"]))

    members = None
    if g["per"]:
        period = (f" AND strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') IN ({', '.join(_lit(m) for m in recent)})"
                  if recent and r.date else "")
        rows = adv.con.execute(f"SELECT {expr}, count(*) FROM {_src(adv, r)} WHERE {where}{period} AND {qi(g['per'])} IS NOT NULL "
                               f"GROUP BY {qi(g['per'])} HAVING count(*) >= 5").fetchall()
        vals = [_f(v) for v, _ in rows if _f(v) is not None]
        if vals:
            members = {"total": len(vals), "meeting": sum(1 for v in vals if _better(g["direction"], v, target)),
                       "label": _label(adv, r, g["per"])}
    # the plan: concrete levers from the data, each with what it is worth per month
    from app.goal_plan import build_plan
    plan = build_plan(adv, r, g, expr, where, series, current, ratio, up, fmt_of(r, {"agg": g["agg"], "column": g["column"]}))
    proposed, proposed_from_data = None, True
    if g["kind"] == "improve" and plan and plan["expected"] >= 0.02 * abs(current or 1):
        # no level given: what the plan's steps are expected to bring (half of what each lever shows is reachable)
        target = current + plan["expected"] if up else current - plan["expected"]
        proposed = {"ar": "أثر خطوات الخطة أدناه، بافتراض تحقيق نصف المتاح في كل خطوة",
                    "en": "what the plan's steps below bring, assuming half of each step's potential is realized"}
        proposed_from_data = False      # the plan's own target: no second, different milestone
    elif g["kind"] == "improve":
        # no level given: the nearest level that the data shows is reachable - this group's best recent month,
        # else the middle of its peers - and at least a modest step beyond today
        cands = []
        if own_best and _better(g["direction"], own_best["value"], current) and abs(own_best["value"] - current) > 1e-9:
            cands.append((own_best["value"], {"ar": f"أفضل شهر لك ({own_best['month']})", "en": f"your best month ({own_best['month']})"}))
        if peers and _better(g["direction"], peers["median"], current) and abs(peers["median"] - current) > 1e-9:
            cands.append((peers["median"], {"ar": f"متوسط المجموعات المماثلة (حسب {peers['label']['ar']})",
                                            "en": f"the middle of the peers (by {peers['label']['en']})"}))
        # the nearest one that is a real step (at least 10% better); if none is, the most ambitious of them
        real = [c for c in cands if abs(c[0] - current) >= 0.10 * abs(current)]
        if real:
            target, why = (min if up else max)(real, key=lambda c: c[0])
        elif cands:
            target, why = (max if up else min)(cands, key=lambda c: c[0])
        proposed_from_data = bool(cands)
        if not cands:
            step = 0.05
            target = current * (1 + step) if up else current * (1 - step)
            why = {"ar": f"خطوة {int(step * 100)}% عن الوضع الحالي (أنت عند أفضل مستوى لك)",
                   "en": f"a {int(step * 100)}% step from today (you are at your best level)"}
        proposed = why
    need = (target - current) if up else (current - target)       # > 0: must improve by this much
    need_pct = need / abs(current) * 100 if current else None
    if members and members["meeting"] == members["total"]:
        verdict = "met"
    elif members and members["meeting"] >= 0.25 * members["total"]:
        verdict = "realistic"                 # a quarter of them already do it
    elif need <= 1e-9 and not members:
        verdict = "met"
    elif projected and _better(g["direction"], projected["value"], target):
        verdict = "realistic"
    elif own_best and _better(g["direction"], own_best["value"], target):
        verdict = "realistic"                 # it was reached before
    elif (peers and _better(g["direction"], peers["top_quarter"], target)) or (need_pct is not None and need_pct <= 10 + 1e-6):
        verdict = "ambitious"                 # others reach it, or it is a small step - but it was never done here
    else:
        verdict = "very_hard"
    if g["kind"] == "improve" and plan and not proposed_from_data and verdict == "very_hard":
        verdict = "ambitious"     # the steps that reach it are in the data; it was just never done here before
    realistic = None
    if verdict in ("ambitious", "very_hard") and not (g["kind"] == "improve" and not proposed_from_data):
        # (a step the assistant proposed itself is already the realistic one - no second, different milestone)
        # the most ambitious reference that lies between today and the goal: a first milestone
        refs = [x for x in (own_best and own_best["value"], peers and peers["median"], peers and peers["top_quarter"],
                            projected and projected["value"]) if x is not None]
        if plan:   # what the data's own steps reach is the grounded milestone
            refs.append(current + plan["expected"] if up else current - plan["expected"])
        between = [x for x in refs if _better(g["direction"], x, current) and not _better(g["direction"], x, target)
                   and abs(x - current) > 1e-9 and abs(x - current) >= (0.05 if plan else 0.15) * abs(target - current)]
        if between:
            realistic = (max if up else min)(between)
        elif need_pct is not None and need_pct > 10 and not plan:
            realistic = current + (target - current) / 2   # no reference in between and no plan: half the way
    levers = _levers(adv, r, g, expr, target, current, recent, where)
    # the fastest this group ever grew from one month to the next: a gap far beyond it is not closed by trend alone
    growth = None
    if not ratio and len(series) >= 3:
        gr = [(b[1] / a[1] - 1) * 100 for a, b in zip(series, series[1:]) if a[1]]
        if gr:
            growth = max(gr)
    m_ = g["months"] or DEFAULT_MONTHS
    # the monthly path leads to what is reachable: to the goal itself, unless it is very hard - then to the
    # grounded milestone, and the goal stays stated with what is missing
    path_to = realistic if verdict == "very_hard" and realistic is not None else target
    milestones = [(k, current + (path_to - current) * k / m_) for k in range(1, m_ + 1)] if path_to is not None else []
    # what the rest of a big total gap means in the data's own units: new members of the usual size
    scale = None
    if not ratio and plan is not None and target is not None and up and recent:
        rest = (target - current) - plan["expected"]
        member = _drill(adv, r, g)
        if rest > 0 and member:
            nm = adv.con.execute(f"SELECT count(DISTINCT {qi(member)}) FROM {_src(adv, r)} WHERE {where} AND "
                                 f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') = {_lit(recent[-1])}").fetchone()[0]
            if nm:
                per = (series[-1][1] if series else current) / nm
                if per > 0:
                    scale = {"rest": rest, "members": rest / per, "per": per, "label": _label(adv, r, member), "count": nm}
    out = {"scale": scale, "path_to": path_to, "plan": plan, "milestones": milestones, "immature": immature, "proposed": proposed, "totals": totals if whole else None, "basis": "total" if whole else ("month" if not ratio else None),
           "reference": reference, "best_growth": growth,
           "members": members, "current": current, "records": n_recent, "period": period_label, "target": target, "need": need,
           "need_pct": need_pct, "own_best": own_best, "peers": peers, "projected": projected, "verdict": verdict,
           "realistic": realistic, "levers": levers, "months": months, "fmt": fmt_of(r, {"agg": g["agg"], "column": g["column"]}),
           "data_end": adv.date_range(r.table, r.date)[1].isoformat() if r.date else None}
    out["notes"] = _notes(project, adv, r, g, out)
    return out


def _drill(adv, r, g) -> str | None:
    """The members whose changes reach the goal: the one the goal is per, else the finest grouping inside the
    scope (products in a category, doctors in a department, branches in a city)."""
    if g["per"]:
        return g["per"]
    scoped = {s["column"] for s in g["scope"]}
    for c in (r.item, *[c for c in r.entities if r.roles.get(c) in ("entity_name", "person_name", "name")], r.location, r.category, *r.entities):
        if c and c not in scoped and c in r.types and c != g.get("column"):
            n, filled, rows = adv.con.execute(f"SELECT count(DISTINCT {qi(c)}), count({qi(c)}), count(*) FROM {_src(adv, r)} "
                                              f"WHERE {_where(g['scope'])}").fetchone()
            # a column filled only for some records (a rejection reason exists only for rejected claims) would
            # explain the outcome by itself - drill only into groupings that (nearly) every record has
            if 2 <= n <= 20000 and rows and filled >= 0.9 * rows:
                return c
    return None


def _levers(adv, r, g, expr, target, current, recent, where) -> dict | None:
    col = _drill(adv, r, g)
    if not col:
        return None
    view = _src(adv, r)
    up = g["direction"] == "at_least"
    period = (f" AND strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') IN ({', '.join(_lit(m) for m in recent)})"
              if recent and r.date else "")
    w = where + period
    label = _label(adv, r, col)
    rows_out, total_gap, covered = [], None, 0.0
    if g["agg"] == "margin":
        rev = r.revenue_expr().replace("{", '"').replace("}", '"')
        rows = adv.con.execute(f"SELECT CAST({qi(col)} AS VARCHAR), sum({rev}), sum({qi(r.quantity)} * {qi(r.cost)}), "
                               f"sum({qi(r.quantity)}) FROM {view} WHERE {w} AND {qi(col)} IS NOT NULL GROUP BY 1").fetchall()
        t = target / 100
        R = sum(float(x[1] or 0) for x in rows)
        C = sum(float(x[2] or 0) for x in rows)
        total_gap = t * R - (R - C)                       # profit missing at the same sales to reach the margin
        cands = []
        for k, rv, cg, u in rows:
            rv, cg, u = float(rv or 0), float(cg or 0), float(u or 0)
            if not rv or not u or (rv - cg) / rv >= t:
                continue
            price, cost = rv / u, cg / u
            new_p = cost / (1 - t)
            cands.append({"key": k, "now": (rv - cg) / rv * 100, "price": price, "cost": cost, "new_price": new_p,
                          "rise_pct": (new_p / price - 1) * 100, "gain": (new_p - price) * u})
        cands.sort(key=lambda x: -x["gain"])
        for c in cands:
            covered += c["gain"]
            rows_out.append(c)
            if total_gap > 0 and covered >= total_gap:
                break
        kind = "margin"
    elif g["agg"] in ("avg", "share"):
        rows = adv.con.execute(f"SELECT CAST({qi(col)} AS VARCHAR), {expr}, count(*) FROM {view} WHERE {w} "
                               f"AND {qi(col)} IS NOT NULL GROUP BY 1").fetchall()
        N = sum(int(c) for _, _, c in rows)
        scale = 100.0 if g["agg"] == "share" else 1.0
        total_gap = abs(current - target) * N / scale     # minutes / cases above (or below) the target overall
        cands = []
        for k, v, c in rows:
            v = _f(v)
            if v is None or c < 5 or _better(g["direction"], v, target):
                continue
            excess = abs(v - target) * int(c) / scale
            cands.append({"key": k, "now": v, "n": int(c), "excess": excess})
        cands.sort(key=lambda x: -x["excess"])
        for c in cands:
            covered += c["excess"]
            rows_out.append(c)
            if total_gap > 0 and covered >= total_gap:
                break
        kind = g["agg"]
    elif g["agg"] in ("sum", "count", "sales") and r.date:
        # room = how far each member is from its own best recent month: getting back there adds that much
        d = f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m')"
        last = recent[-1] if recent else None
        if not last:
            return None
        rows = adv.con.execute(f"""
            WITH m AS (SELECT CAST({qi(col)} AS VARCHAR) AS k, {d} AS mo, {expr} AS v FROM {view}
                       WHERE {where} AND {qi(col)} IS NOT NULL GROUP BY 1, 2)
            SELECT k, max(v) FILTER (WHERE mo = {_lit(last)}), max(v) FILTER (WHERE mo > {_lit(_shift(last, -6))}),
                   arg_max(mo, v) FILTER (WHERE mo > {_lit(_shift(last, -6))})
            FROM m GROUP BY 1""").fetchall()
        total_gap = abs(target - current)
        cands = []
        for k, now, best, bm in rows:
            now, best = _f(now) or 0.0, _f(best)
            if best is None:
                continue
            room = (best - now) if up else (now - min(now, best))
            if room > 0 and bm != last:
                cands.append({"key": k, "now": now, "best": best, "best_month": bm, "room": room})
        cands.sort(key=lambda x: -x["room"])
        for c in cands:
            covered += c["room"]
            rows_out.append(c)
            if covered >= total_gap:
                break
        kind = "total"
    else:
        return None
    return {"column": col, "label": label, "kind": kind, "rows": rows_out[:10], "more": max(0, len(rows_out) - 10),
            "gap": total_gap, "covered": covered, "coverage": (min(covered, total_gap) / total_gap * 100) if total_gap and total_gap > 0 else None}


def _shift(month: str, k: int) -> str:
    y, m = map(int, month.split("-"))
    m += k
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return f"{y:04d}-{m:02d}"


def _notes(project, adv, r, g, a) -> list[dict]:
    from app.targets import _n
    out = list(g.get("value_notes") or [])
    f = a["fmt"]
    tg = a["target"]
    if g["agg"] in ("margin", "share") and not (-100 < tg < 100):
        out.append({"ar": f"القيمة {_n(tg, 'percent')} غير ممكنة لنسبة مئوية؛ راجع الرقم.",
                    "en": f"{_n(tg, 'percent', 'en')} is not possible for a percentage; check the number."})
    if g["agg"] == "margin" and tg >= 60:
        out.append({"ar": "هامش بهذا الارتفاع نادر في التجزئة؛ تأكد أن المقصود هامش الربح الإجمالي وليس نسبة الزيادة على التكلفة.",
                    "en": "A margin this high is rare in retail; make sure you mean gross margin, not mark-up on cost."})
    if g["kind"] == "change_pct" and g["agg"] in ("margin", "share"):
        out.append({"ar": f"فُهمت النسبة على أنها زيادة نسبية على الوضع الحالي ({_n(a['current'], 'percent')} ← {_n(tg, 'percent')})، "
                          f"وليست نقاطاً مئوية. إن قصدت نقاطاً فاكتب مثلاً «3 نقاط».",
                    "en": f"Read as a relative change of today's level ({_n(a['current'], 'percent', 'en')} → {_n(tg, 'percent', 'en')}), "
                          f"not percentage points. For points, write e.g. '3 points'."})
    if a["verdict"] == "met":
        out.append({"ar": "الهدف محقق أصلاً بالوضع الحالي؛ يمكنك حفظه لمراقبة عدم التراجع، أو رفعه.",
                    "en": "The goal is already met today; save it to watch for slipping back, or raise it."})
    if a["records"] < 100:
        out.append({"ar": f"الحكم مبني على {_n(a['records'], 'integer')} سجل فقط في آخر فترة، فهو أقل تأكيداً.",
                    "en": f"The assessment rests on only {_n(a['records'], 'integer', 'en')} records in the latest period, so it is less certain."})
    if a.get("data_end"):
        lag = (date.today() - date.fromisoformat(a["data_end"])).days
        if lag > 60:
            out.append({"ar": f"بياناتك تنتهي في {a['data_end']}؛ «الوضع الحالي» هو آخر ما في البيانات، فحدّثها للحكم على اليوم.",
                        "en": f"Your data ends on {a['data_end']}; 'today' means the end of the data, so refresh it to judge the present."})
    if g["agg"] == "margin" and a["levers"] and a["levers"]["rows"]:
        rows = a["levers"]["rows"]
        rise = max(x["rise_pct"] for x in rows)
        out.append({"ar": f"رفع الأسعار (حتى {_n(rise, 'percent')} لبعض الأصناف) قد يقلل الكمية المباعة؛ جرّبه في فرع أو أسبوع أولاً، "
                          f"أو اجمعه مع تفاوض على التكلفة.",
                    "en": f"Raising prices (up to {_n(rise, 'percent', 'en')} on some items) may lower volumes; test it in one branch or week first, "
                          f"or combine it with cost negotiation."})
    sc = a.get("scale")
    if sc and sc["members"] >= 1:
        from app.engine.naming import entity_plural
        pl = entity_plural(sc["label"]["ar"])
        who = f"من {pl} الجديدة" if pl else f"من «{sc['label']['ar']}» الجديدة"
        out.append({"ar": f"المتبقي بعد الخطة ({_n(sc['rest'], f)} شهرياً) يعادل تقريباً {_n(sc['members'], 'integer')} {who} "
                          f"بحجم المتوسط الحالي ({_n(sc['per'], 'number')} شهرياً لكل واحد، ولديك الآن {_n(sc['count'], 'integer')})؛ "
                          f"أي يحتاج توسعاً حقيقياً لا تحسيناً فقط.",
                    "en": f"What remains after the plan ({_n(sc['rest'], f, 'en')} a month) equals about {_n(sc['members'], 'integer', 'en')} new "
                          f"{sc['label']['en']} of today's average size ({_n(sc['per'], 'number', 'en')} a month each; you have {_n(sc['count'], 'integer', 'en')}) - "
                          f"real expansion, not just improvement."})
    if a.get("immature"):
        ms_ar = "، ".join(f"{k} ({_n(v, 'percent')} بلا قرار بعد)" for k, v in a["immature"])
        ms_en = ", ".join(f"{k} ({_n(v, 'percent', 'en')} undecided)" for k, v in a["immature"])
        out.append({"ar": f"استبعدت آخر الأشهر لأن أغلب سجلاتها لم يُحسم بعد: {ms_ar}؛ نسبتها ستتغير عند الحسم.",
                    "en": f"The latest months were left out because most of their records are not decided yet: {ms_en}."})
    if a.get("best_growth") is not None and a["need"] > 0 and a.get("need_pct") is not None and a["need_pct"] > a["best_growth"] * 1.5 and a["need_pct"] > 15:
        out.append({"ar": f"الهدف يتطلب نمواً {_n(a['need_pct'], 'percent')}، وأعلى نمو حققته هذه المجموعة من شهر لشهر كان "
                          f"{_n(a['best_growth'], 'percent')}؛ فالوصول يحتاج خطوات كبيرة (توسع، مطاعم أو عروض جديدة) لا مجرد استمرار الاتجاه.",
                    "en": f"The goal needs {_n(a['need_pct'], 'percent', 'en')} growth, while this group's best month-on-month growth was "
                          f"{_n(a['best_growth'], 'percent', 'en')}; it takes big moves (expansion, new partners, offers), not the trend alone."})
    if g["agg"] in ("sum", "count", "sales") and not g["months"]:
        out.append({"ar": "لم تحدد موعداً، فافترضت 3 أشهر؛ والهدف محسوب شهرياً.",
                    "en": "No deadline was given, so 3 months is assumed; the goal is measured per month."})
    elif g["agg"] in ("sum", "count", "sales"):
        out.append({"ar": "الهدف محسوب شهرياً (قيمة الشهر الواحد).", "en": "The goal is measured per month (one month's value)."})
    # another target on the same measure that disagrees
    for t in load_targets(project):
        if t["table"] != g["table"] or t["agg"] != g["agg"] or t.get("column") != g["column"] or t.get("value") != g["value"]:
            continue
        sc = g["scope"][0] if g["scope"] else None
        existing = None
        if sc and len(sc["values"]) == 1:
            existing = (t.get("levels") or {}).get(sc["column"], {}).get(sc["values"][0])
        if existing is None and not g["scope"] and not g["per"]:
            existing = t.get("default") if not t.get("group_by") else None
        if existing is not None and abs(existing - tg) > 1e-9:
            out.append({"ar": f"لديك هدف آخر «{t['name']}» يضع {_n(existing, f)} لنفس الشيء؛ حفظ هذا الهدف لا يغيّره، فوحّدهما.",
                        "en": f"Your target «{t.get('name_en') or t['name']}» already sets {_n(existing, f, 'en')} for the same thing; saving this one does not change it."})
    return out


# ------------------------------------------------------------------ the card


VERDICT = {"met": ("محقق أصلاً", "Already met", "good"), "realistic": ("واقعي", "Realistic", "good"),
           "ambitious": ("طموح", "Ambitious", "warn"), "very_hard": ("صعب جداً", "Very hard", "bad")}


def card(g: dict, a: dict, adv) -> dict:
    from app.targets import _n
    r = adv.tables[g["table"]]
    f = a["fmt"]
    up = g["direction"] == "at_least"
    scope_ar = "، ".join(f"{_label(adv, r, s['column'])['ar']}: {'، '.join(s['values'])}" for s in g["scope"])
    scope_en = ", ".join(f"{_label(adv, r, s['column'])['en']}: {', '.join(s['values'])}" for s in g["scope"])
    measure = {"margin": ("هامش الربح", "gross margin"), "sales": ("المبيعات", "sales")}.get(g["agg"])
    if g["agg"] == "sales" and r.revenue:
        from app.engine.naming import total_label
        tl = total_label(_label(adv, r, r.revenue), bare={"ar": "إجمالي المبيعات", "en": "total sales"})
        measure = (tl["ar"], tl["en"].lower())
    if g["agg"] == "count":   # what one record is, counted: «عدد الطلبات», «عدد الزيارات»
        from app.engine.explore import _table_name
        from app.engine.naming import rows_label
        sem = next((t for t in adv.semantic["tables"] if t["name"] == r.table), {})
        idc = next((c["name"] for c in sem.get("columns", []) if c.get("role") == "id"), None)
        rl = rows_label(_label(adv, r, idc) if idc else None, _table_name(adv, r.table), r.table, sem.get("grain"))
        measure = (rl["ar"], rl["en"].lower())
    if not measure:
        cl = _label(adv, r, g["column"])
        measure = ({"avg": (f"متوسط {cl['ar']}", f"average {cl['en']}"), "sum": (cl["ar"], cl["en"]),
                    "share": ((f"نسبة «{cl['ar']}»", f"rate of «{cl['en']}»")
                              if str(g['value']).strip().lower() in YES else (f"نسبة «{g['value']}»", f"rate of «{g['value']}»"))
                    }).get(g["agg"], (cl["ar"], cl["en"]))
    per = _label(adv, r, g["per"]) if g["per"] else None
    understood = {
        "ar": (f"{measure[0]}" + (f" لكل {per['ar']}" if per else "") + (f" ({scope_ar})" if scope_ar else "")
               + f" {'لا يقل عن' if up else 'لا يزيد على'} {_n(a['target'], f)}" + (" شهرياً" if g["agg"] in ("sum", "count", "sales") else "")
               + ((f"، أي متوسط «{a['reference']['name']}» الشهري في الفترة (إجمالي {_n(a['totals']['reference'], f)})"
                   if a.get("totals") and a["totals"].get("reference") is not None else f"، أي مستوى «{a['reference']['name']}» الحالي")
                  if a.get("reference") else "")
               + f" خلال {a['months']} {'أشهر' if 3 <= a['months'] <= 10 else 'شهراً'}."),
        "en": (f"{measure[1].capitalize()}" + (f" for each {per['en']}" if per else "") + (f" ({scope_en})" if scope_en else "")
               + f" {'at least' if up else 'at most'} {_n(a['target'], f, 'en')}" + (" per month" if g["agg"] in ("sum", "count", "sales") else "")
               + ((f", «{a['reference']['name']}»'s average month in the period (total {_n(a['totals']['reference'], f, 'en')})"
                   if a.get("totals") and a["totals"].get("reference") is not None else f", the current level of «{a['reference']['name']}»")
                  if a.get("reference") else "")
               + f" within {a['months']} months."),
    }
    if a.get("proposed"):
        understood = {
            "ar": (f"تريد {'رفع' if up else 'خفض'} {measure[0]}" + (f" ({scope_ar})" if scope_ar else "")
                   + f" دون رقم محدد، فاقترحت هدفاً واقعياً: {_n(a['target'], f)}"
                   + (" شهرياً" if g["agg"] in ("sum", "count", "sales") else "") + f" = {a['proposed']['ar']}."),
            "en": (f"You want to {'raise' if up else 'lower'} {measure[1]}" + (f" ({scope_en})" if scope_en else "")
                   + f" with no number given, so a realistic target is proposed: {_n(a['target'], f, 'en')}"
                   + (" per month" if g["agg"] in ("sum", "count", "sales") else "") + f" = {a['proposed']['en']}."),
        }
    v_ar, v_en, tone = VERDICT[a["verdict"]]
    facts = [{"ar": f"الوضع الحالي ({a['period']['ar']}): {_n(a['current'], f)}", "en": f"Today ({a['period']['en']}): {_n(a['current'], f, 'en')}"},
             {"ar": f"الهدف: {_n(a['target'], f)}" + ((f" (يلزم تحسن {_n(abs(a['need']), 'number')} نقطة)" if f == "percent" else
                                                     f" (يلزم تحسن {_n(abs(a['need']), f)}، أي {_n(abs(a['need_pct']), 'percent')})")
                                                    if a['need'] > 0 and a['need_pct'] is not None else ""),
              "en": f"Goal: {_n(a['target'], f, 'en')}" + ((f" (needs {_n(abs(a['need']), 'number', 'en')} points)" if f == "percent" else
                                                        f" (needs {_n(abs(a['need']), f, 'en')} better, {_n(abs(a['need_pct']), 'percent', 'en')})")
                                                       if a['need'] > 0 and a['need_pct'] is not None else "")}]
    if a.get("totals"):
        tt = a["totals"]
        line_ar = f"إجمالي الفترة ({tt['from']} – {tt['to']}، {tt['months']} أشهر): {_n(tt['current'], f)}"
        line_en = f"Whole period ({tt['from']} – {tt['to']}, {tt['months']} months): {_n(tt['current'], f, 'en')}"
        if tt.get("reference") is not None:
            line_ar += f" مقابل {_n(tt['reference'], f)} لـ«{a['reference']['name']}» (الفرق {_n(tt['reference'] - tt['current'], f)})"
            line_en += f" vs {_n(tt['reference'], f, 'en')} for «{a['reference']['name']}» (gap {_n(tt['reference'] - tt['current'], f, 'en')})"
        facts.insert(0, {"ar": line_ar, "en": line_en})
        facts[1] = {"ar": f"المتوسط الشهري في الفترة: {_n(a['current'], f)}", "en": f"Average month in the period: {_n(a['current'], f, 'en')}"}
    if a.get("reference"):
        rf = a["reference"]
        facts.insert(2 if a.get("totals") else 1,
                     {"ar": (f"متوسط «{rf['name']}» الشهري في نفس الفترة: {_n(rf['value'], f)}" if a.get("totals") else
                             f"مستوى «{rf['name']}» في نفس الفترة ({a['period']['ar']}): {_n(rf['value'], f)}"),
                      "en": (f"«{rf['name']}» average month in the same period: {_n(rf['value'], f, 'en')}" if a.get("totals") else
                             f"«{rf['name']}» in the same period ({a['period']['en']}): {_n(rf['value'], f, 'en')}")})
    if a.get("members"):
        m = a["members"]
        facts.append({"ar": f"يحققه الآن {_n(m['meeting'], 'integer')} من {_n(m['total'], 'integer')} (حسب {m['label']['ar']})",
                      "en": f"{_n(m['meeting'], 'integer', 'en')} of {_n(m['total'], 'integer', 'en')} {m['label']['en']} meet it today"})
    if a["own_best"]:
        facts.append({"ar": f"أفضل مستوى وصلت إليه في آخر سنتين: {_n(a['own_best']['value'], f)} ({a['own_best']['month']})",
                      "en": f"Best level in the last two years: {_n(a['own_best']['value'], f, 'en')} ({a['own_best']['month']})"})
    if a["peers"]:
        p = a["peers"]
        facts.append({"ar": f"بين {_n(p['count'], 'integer')} قيم أخرى (حسب {p['label']['ar']}): أفضل ربع عند {_n(p['top_quarter'], f)}، والأفضل «{p['best']['key']}» عند {_n(p['best']['value'], f)}",
                      "en": f"Among {_n(p['count'], 'integer', 'en')} other {p['label']['en']}: the best quarter is at {_n(p['top_quarter'], f, 'en')}, the best «{p['best']['key']}» at {_n(p['best']['value'], f, 'en')}"})
    if a["projected"]:
        pj = a["projected"]
        facts.append({"ar": f"لو استمر الاتجاه الحالي: {_n(pj['value'], f)} بعد {pj['months']} {'أشهر' if pj['months'] >= 3 else 'شهر'}",
                      "en": f"If the current trend continues: {_n(pj['value'], f, 'en')} in {pj['months']} month(s)"})
    if a["realistic"] is not None:
        facts.append({"ar": f"القيمة الواقعية المقترحة: {_n(a['realistic'], f)}", "en": f"Suggested realistic value: {_n(a['realistic'], f, 'en')}"})
    steps = _steps(a, f)
    plan, lead = None, None
    P = a.get("plan")
    if P and a["verdict"] != "met":
        per_ar = " شهرياً" if g["agg"] in ("sum", "count", "sales") else ""
        per_en = " a month" if g["agg"] in ("sum", "count", "sales") else ""
        sign = 1 if up else -1
        ps = []
        pts = f == "percent"
        q = (lambda v, lg="ar": (_n(v, "number", lg) + (" نقطة" if lg == "ar" else " pts")) if pts else _n(v, f, lg))
        for i, st in enumerate(P["steps"], 1):
            imp = st["expected"]
            ps.append({"title": st["title"], "detail": st["detail"],
                       "impact": {"ar": f"{'+' if up else '−'}{q(imp)}{per_ar} متوقع (من {q(st['potential'])} متاحة)",
                                  "en": f"{'+' if up else '−'}{q(imp, 'en')}{per_en} expected (of {q(st['potential'], 'en')} available)"}})
        ms = [{"ar": f"الشهر {k}: {_n(v, f)}", "en": f"Month {k}: {_n(v, f, 'en')}"} for k, v in a.get("milestones", [])]
        toward = a.get("path_to")
        real_path = toward is not None and a.get("target") is not None and abs(toward - a["target"]) > 1e-9
        plan = {"steps": ps, "milestones": ms,
                "path_label": ({"ar": f"المسار الواقعي نحو {_n(toward, f)} (المرحلة الأولى قبل هدفك)",
                                "en": f"Realistic path toward {_n(toward, f, 'en')} (the first stage before your goal)"} if real_path else
                               {"ar": "المسار الشهري", "en": "Monthly path"}),
                "note": {"ar": ("التقدير متحفظ: يحسب نصف ما تتيحه كل خطوة" + ("، والخطوات متداخلة جزئياً فلا تُجمع كاملة" if P["overlap"] else "")
                                + f"؛ المتاح كاملاً يصل إلى {_n(a['current'] + sign * P['potential'], f)}{per_ar}."),
                         "en": ("A cautious estimate: half of what each step makes available" + (", and the steps overlap so they are not simply added" if P["overlap"] else "")
                                + f"; the full potential reaches {_n(a['current'] + sign * P['potential'], f, 'en')}{per_en}.")}}
        verb_ar, verb_en = ("رفع", "raise") if up else ("خفض", "lower")
        scope_txt_ar = f" ({scope_ar})" if scope_ar else ""
        scope_txt_en = f" ({scope_en})" if scope_en else ""
        if a.get("proposed") and g["kind"] == "improve":
            sure_ar = {"realistic": "وهو مستوى سبق أن وصلت إليه", "ambitious": "وهو هدف طموح لم تصل إليه من قبل لكن خطواته موجودة في بياناتك"}.get(a["verdict"], "")
            sure_en = {"realistic": "a level you reached before", "ambitious": "an ambitious level never reached before, but its steps are in your data"}.get(a["verdict"], "")
            lead = {"ar": (f"يمكن {verb_ar} {measure[0]}{scope_txt_ar} من {_n(a['current'], f)} إلى {_n(a['target'], f)}{per_ar} "
                           f"خلال {a['months']} {'أشهر' if 3 <= a['months'] <= 10 else 'شهراً'} ({sure_ar}) عبر "
                           f"{f'{len(ps)} خطوات' if len(ps) > 2 else 'خطوتين' if len(ps) == 2 else 'خطوة واحدة'}:"),
                    "en": (f"You can {verb_en} {measure[1]}{scope_txt_en} from {_n(a['current'], f, 'en')} to {_n(a['target'], f, 'en')}{per_en} "
                           f"within {a['months']} months ({sure_en}) through {len(ps)} step(s):")}
        else:
            need = abs(a["target"] - a["current"])
            cov = min(100.0, P["expected"] / need * 100) if need else 100.0
            lead = {"ar": (f"هدفك {v_ar}: من {_n(a['current'], f)} إلى {_n(a['target'], f)}{per_ar}. الخطوات المتاحة في بياناتك "
                           f"تضيف حوالي {_n(P['expected'], f)}{per_ar}، أي تغطي {_n(cov, 'percent')} من الفرق"
                           + ("." if cov >= 99.5 else
                              (f"؛ ويتحقق كاملاً إذا نُفّذ {_n(need / P['potential'] * 100, 'percent')} من المتاح في هذه الخطوات." if P["potential"] >= need else
                               "؛ والباقي يحتاج نمواً جديداً (توسع، شراكات، تسويق) لا تظهر فرصته في البيانات الحالية."))),
                    "en": (f"Your goal is {v_en.lower()}: from {_n(a['current'], f, 'en')} to {_n(a['target'], f, 'en')}{per_en}. The steps available in your data "
                           f"add about {_n(P['expected'], f, 'en')}{per_en}, covering {_n(cov, 'percent', 'en')} of the gap"
                           + ("." if cov >= 99.5 else
                              (f"; it is fully met if {_n(need / P['potential'] * 100, 'percent', 'en')} of these steps' potential is realized." if P["potential"] >= need else
                               "; the rest needs new growth (expansion, partners, marketing) the current data cannot show.")))}
    return {"understood": understood, "verdict": {"key": a["verdict"], "ar": v_ar, "en": v_en, "tone": tone},
            "facts": facts, "steps": steps, "notes": a["notes"], "plan": plan, "lead": lead,
            "levers_table": _lever_table(a, f)}


def _steps(a, f) -> list[dict]:
    from app.targets import _n
    L = a["levers"]
    if a["verdict"] == "met" or not L or not L["rows"]:
        return []
    lab = L["label"]
    cov = L["coverage"]
    n = len(L["rows"]) + L["more"]
    word = "عنصر" if n == 1 else "عنصرين" if n == 2 else "عناصر" if n <= 10 else "عنصراً"
    head_ar = (f"ركّز على {_n(n, 'integer')} {word} (حسب {lab['ar']}): تحسينها وحدها يغطي {_n(cov, 'percent')} من الفرق." if cov is not None
               else f"ركّز على هذه العناصر (حسب {lab['ar']}).")
    head_en = (f"Focus on {_n(n, 'integer', 'en')} {lab['en']}: fixing them alone covers {_n(cov, 'percent', 'en')} of the gap." if cov is not None
               else f"Focus on these {lab['en']}.")
    out = [{"ar": head_ar, "en": head_en}]
    x = L["rows"][0]
    if L["kind"] == "margin":
        out.append({"ar": f"ابدأ بـ «{x['key']}»: ارفع سعره من {_n(x['price'], 'money')} إلى {_n(x['new_price'], 'money')} "
                          f"أو خفّض تكلفته، فيضيف {_n(x['gain'], 'money')} ربحاً بالكمية نفسها.",
                    "en": f"Start with «{x['key']}»: raise its price from {_n(x['price'], 'money', 'en')} to {_n(x['new_price'], 'money', 'en')} "
                          f"or lower its cost, adding {_n(x['gain'], 'money', 'en')} at the same volume."})
        out.append({"ar": "بدلاً من رفع السعر: تفاوض على التكلفة مع الموردين، أو قلّل الخصومات على هذه الأصناف، أو اعرض بدائل أعلى هامشاً بجانبها.",
                    "en": "Instead of raising prices: negotiate costs with suppliers, cut discounts on these items, or place higher-margin alternatives next to them."})
    elif L["kind"] in ("avg", "share"):
        part = min(100.0, x["excess"] / L["gap"] * 100) if L["gap"] else None
        cases_ar = f" ({_n(x['excess'], 'integer')} حالة)" if L["kind"] == "share" else ""
        cases_en = f" ({_n(x['excess'], 'integer', 'en')} cases)" if L["kind"] == "share" else ""
        out.append({"ar": f"ابدأ بـ «{x['key']}»: {_n(x['now'], f)} مقابل الهدف {_n(a['target'], f)}، وهو وحده يمثل "
                          f"{_n(part, 'percent')} من الفرق{cases_ar}.",
                    "en": f"Start with «{x['key']}»: {_n(x['now'], f, 'en')} against the {_n(a['target'], f, 'en')} goal; it alone accounts for "
                          f"{_n(part, 'percent', 'en')} of the gap{cases_en}."})
        out.append({"ar": "قارن طريقة عمل هذه العناصر بأفضلها أداءً (المواعيد، توزيع الموظفين، الإجراءات)، وتابع التقدم شهرياً من صفحة الأهداف.",
                    "en": "Compare how these members work with the best performers (scheduling, staffing, procedures), and follow progress monthly on the Targets page."})
    elif L["kind"] == "total":
        out.append({"ar": f"ابدأ بـ «{x['key']}»: كان {_n(x['best'], f)} في {x['best_month']} وأصبح {_n(x['now'], f)}؛ عودته لمستواه تضيف {_n(x['room'], f)} شهرياً.",
                    "en": f"Start with «{x['key']}»: it was {_n(x['best'], f, 'en')} in {x['best_month']} and is now {_n(x['now'], f, 'en')}; getting back adds {_n(x['room'], f, 'en')} a month."})
        out.append({"ar": "ابحث عن سبب تراجع هذه العناصر (توفر المخزون، الأسعار، المنافسة، الطاقم) قبل البحث عن نمو جديد.",
                    "en": "Find why these members dropped (stock, prices, competition, staff) before looking for new growth."})
    if a["verdict"] in ("ambitious", "very_hard") and a["realistic"] is not None:
        out.append({"ar": f"ضع هدفاً مرحلياً عند {_n(a['realistic'], f)} أولاً، ثم ارفعه بعد تحقيقه.",
                    "en": f"Set a first milestone at {_n(a['realistic'], f, 'en')}, then raise it once reached."})
    return out


def _lever_table(a, f) -> dict | None:
    from app.targets import _n
    L = a["levers"]
    if not L or not L["rows"] or a["verdict"] == "met":
        return None
    lab = L["label"]
    if L["kind"] == "margin":
        cols = [lab, {"ar": "الهامش الآن", "en": "Margin now"}, {"ar": "السعر", "en": "Price"}, {"ar": "السعر المطلوب", "en": "Price needed"},
                {"ar": "ربح إضافي", "en": "Extra profit"}]
        rows = [[x["key"], _bi_n(x["now"], "percent"), _bi_n(x["price"], "money"), _bi_n(x["new_price"], "money"), _bi_n(x["gain"], "money")] for x in L["rows"]]
    elif L["kind"] in ("avg", "share"):
        cols = [lab, {"ar": "الآن", "en": "Now"}, {"ar": "السجلات", "en": "Records"}, {"ar": "نصيبه من الفرق", "en": "Share of the gap"}]
        rows = [[x["key"], _bi_n(x["now"], f), _bi_n(x["n"], "integer"),
                 _bi_n(min(100.0, x["excess"] / L["gap"] * 100) if L["gap"] else None, "percent")] for x in L["rows"]]
    else:
        cols = [lab, {"ar": "آخر شهر", "en": "Last month"}, {"ar": "أفضل شهر قريب", "en": "Best recent month"},
                {"ar": "يمكن استعادته", "en": "Can be regained"}]
        rows = [[x["key"], _bi_n(x["now"], f), {"ar": f"{_n(x['best'], f)} ({x['best_month']})", "en": f"{_n(x['best'], f, 'en')} ({x['best_month']})"},
                 _bi_n(x["room"], f)] for x in L["rows"]]
    return {"columns": cols, "rows": rows}


def _bi_n(v, f):
    from app.targets import _n
    return {"ar": _n(v, f), "en": _n(v, f, "en")} if v is not None else {"ar": "—", "en": "—"}


def summary(g: dict, a: dict, lang: str) -> str:
    """The verdict in two sentences, built from the computed facts (every number in its right role)."""
    from app.targets import _n
    f = a["fmt"]
    ar = lang == "ar"
    n = (lambda v, ff=f: _n(v, ff, lang))
    reasons = []
    m = a.get("members")
    if m:
        reasons.append((f"يحققه الآن {n(m['meeting'], 'integer')} من {n(m['total'], 'integer')}") if ar else
                       f"{n(m['meeting'], 'integer')} of {n(m['total'], 'integer')} meet it today")
    if a["own_best"]:
        reached = _better(g["direction"], a["own_best"]["value"], a["target"])
        reasons.append((f"{'سبق أن وصلت إليه' if reached else 'لم تصل إليه من قبل؛ أفضل مستوى'} {n(a['own_best']['value'])} في {a['own_best']['month']}") if ar else
                       f"{'you reached' if reached else 'never reached before; your best was'} {n(a['own_best']['value'])} in {a['own_best']['month']}")
    if a["projected"]:
        reasons.append((f"والاتجاه الحالي يشير إلى {n(a['projected']['value'])} بعد {a['projected']['months']} أشهر") if ar else
                       f"the current trend points to {n(a['projected']['value'])} in {a['projected']['months']} months")
    if a["peers"] and a["verdict"] in ("ambitious", "very_hard"):
        reasons.append((f"بينما أفضل ربع من القيم الأخرى (حسب {a['peers']['label']['ar']}) عند {n(a['peers']['top_quarter'])}") if ar else
                       f"while the best quarter of the other {a['peers']['label']['en']} is at {n(a['peers']['top_quarter'])}")
    v = VERDICT[a["verdict"]]
    if a["verdict"] == "met":
        first = (f"هدفك محقق أصلاً: الوضع الحالي {n(a['current'])} والهدف {n(a['target'])}." if ar else
                 f"Your goal is already met: today {n(a['current'])}, goal {n(a['target'])}.")
    else:
        first = ((f"هدفك {v[0]}: الانتقال من {n(a['current'])} إلى {n(a['target'])}" + ("؛ " + "، ".join(reasons) if reasons else "") + ".") if ar else
                 (f"Your goal is {v[1].lower()}: from {n(a['current'])} to {n(a['target'])}" + ("; " + ", ".join(reasons) if reasons else "") + "."))
    second = ""
    if a["realistic"] is not None:
        second = (f" ابدأ بمرحلة أولى عند {n(a['realistic'])}" if ar else f" Start with a first milestone at {n(a['realistic'])}")
    L = a["levers"]
    if L and L["rows"] and a["verdict"] != "met":
        k = L["rows"][0]["key"]
        second += ((" ثم " if second else " ") + f"ركّز أولاً على «{k}» والعناصر التالية في الجدول." if ar else
                   (" then" if second else "") + f" focus first on «{k}» and the next ones in the table.")
    elif second:
        second += "."
    return (first + second).strip()


def _adjust_options(g: dict, a: dict, text: str, lang: str) -> list[dict]:
    """Ready follow-ups to set your own target or period: a bolder target over a longer time, the same faster."""
    from app.targets import _n
    if a["verdict"] == "met" or a.get("target") is None:
        return []
    f = a["fmt"]
    up = g["direction"] == "at_least"
    P = a.get("plan")
    bold = a["current"] + (1 if up else -1) * (P["potential"] if P else abs(a["target"] - a["current"]) * 2)
    per = " شهرياً" if g["agg"] in ("sum", "count", "sales") else ""
    base = text.split(" (الهدف")[0].split(" (target")[0]
    return [{"ar": f"{base} (الهدف {_n(bold, f)}{per} خلال 6 أشهر)", "en": f"{base} (target {_n(bold, f, 'en')} within 6 months)"},
            {"ar": f"{base} (الهدف {_n(a['target'], f)}{per} خلال شهر واحد)", "en": f"{base} (target {_n(a['target'], f, 'en')} within 1 month)"}]


def _ask_basis(g: dict, adv, text: str, lang: str) -> dict | None:
    """A total (orders, sales, visits) with a level to reach but no "per month" / "whole period": the two readings
    give very different numbers, so ask first - showing both, so the choice is easy. A % change needs no question
    (it is the same either way), and a rate or an average neither."""
    from app.targets import _n
    if g["agg"] in RATIOS or g.get("basis") or g["kind"] not in ("match", "value"):
        return None
    r = adv.tables[g["table"]]
    expr = metric_expr(r, g["agg"], g["column"], g["value"])
    series = _months(adv, r, expr, _where(g["scope"]))
    if len(series) < 2:
        return None
    f = fmt_of(r, {"agg": g["agg"], "column": g["column"]})
    last, first = series[-1][0], series[0][0]
    cur_m, cur_t = series[-1][1], sum(v for _, v, _ in series)
    names = "، ".join(v for s_ in g["scope"] for v in s_["values"]) or ("الإجمالي" if lang == "ar" else "overall")
    if g["kind"] == "match":
        cols = {m["column"] for m in g["match"]}
        rs = {k: v for k, v, _ in _months(adv, r, expr, _where([s_ for s_ in g["scope"] if s_["column"] not in cols] + g["match"]))}
        ref_name = "، ".join(v for m in g["match"] for v in m["values"])
        ref_m, ref_t = rs.get(last) or 0, sum(rs.get(k) or 0 for k, *_ in series)
        msg_ar = (f"هل تقصد في الشهر أم إجمالي الفترة؟ الرقمان مختلفان: في آخر شهر ({last}) «{names}» {_n(cur_m, f)} مقابل "
                  f"«{ref_name}» {_n(ref_m, f)}، وفي الفترة كاملة ({first} – {last}) {_n(cur_t, f)} مقابل {_n(ref_t, f)}.")
        msg_en = (f"Per month or for the whole period? They differ: last month ({last}) «{names}» {_n(cur_m, f, 'en')} vs "
                  f"«{ref_name}» {_n(ref_m, f, 'en')}; the whole period ({first} – {last}) {_n(cur_t, f, 'en')} vs {_n(ref_t, f, 'en')}.")
    else:
        msg_ar = (f"هل الرقم {_n(g['number'], f)} في الشهر أم إجمالي الفترة؟ للمقارنة: «{names}» الآن {_n(cur_m, f)} في الشهر ({last})، "
                  f"و{_n(cur_t, f)} في الفترة كاملة ({first} – {last}).")
        msg_en = (f"Is {_n(g['number'], f, 'en')} per month or for the whole period? For reference: «{names}» is at {_n(cur_m, f, 'en')} "
                  f"a month ({last}) and {_n(cur_t, f, 'en')} for the whole period ({first} – {last}).")
    opts = [{"ar": f"{text} (شهرياً، أي في الشهر الواحد)", "en": f"{text} (per month)"},
            {"ar": f"{text} (إجمالي الفترة كاملة من {first} إلى {last})", "en": f"{text} (total of the whole period {first} to {last})"}]
    return {"status": "clarification", "message": {"ar": msg_ar, "en": msg_en}, "options": opts}


def detect_lang(text: str) -> str:
    return "ar" if re.search(r"[؀-ۿ]", text) else "en"


def help_goal(project: Project, text: str, ctx: dict, llm) -> dict:
    """The whole round: parse, check, compute, word. Returns the card and the goal ready to be saved."""
    from app.advisor.core import open_advisor
    lang = detect_lang(text)
    try:
        raw = parse_goal(text, ctx, llm)
        with open_advisor(project) as adv:
            g = normalise(project, raw, adv)
            ask = _ask_basis(g, adv, text, lang)
            if ask:
                return ask
            a = assess(project, g, adv)
            c = card(g, a, adv)
            target = to_target(g, a, adv)
    except GoalError as e:
        return {"status": e.kind, "message": e.text, "options": e.options}
    c["summary"] = c.get("lead") or {"ar": summary(g, a, "ar"), "en": summary(g, a, "en")}
    c["options"] = _adjust_options(g, a, text, lang)
    return {"status": "ok", "lang": lang, "goal": {k: v for k, v in g.items() if k != "value_notes"}, "card": c,
            "assessment": {k: v for k, v in a.items() if k != "levers"}, "levers": a["levers"], "target": target}


def to_target(g: dict, a: dict, adv) -> dict:
    """The goal as a target of the Targets page (alerts, dashboard and chat follow it from then on)."""
    r = adv.tables[g["table"]]
    scope = g["scope"][0] if g["scope"] and len(g["scope"][0]["values"]) == 1 else None
    t = {"name": g["name"]["ar"], "name_en": g["name"]["en"], "table": g["table"], "agg": g["agg"], "column": g["column"],
         "value": g["value"], "direction": g["direction"], "severity": "warn", "enabled": True,
         "window_days": 56 if g["agg"] == "margin" else 30 if g["agg"] in ("sum", "count", "sales") else 60 if r.date else None}
    if g["per"]:
        t["group_by"] = g["per"]
        if scope:
            t["level_columns"] = [scope["column"]]
            t["levels"] = {scope["column"]: {scope["values"][0]: a["target"]}}
            t["default"] = None
        else:
            t["default"] = a["target"]
    elif scope:
        t["group_by"] = scope["column"]
        t["levels"] = {scope["column"]: {scope["values"][0]: a["target"]}}
        t["default"] = None
    else:
        t["group_by"] = None
        t["default"] = a["target"]
    t["goal"] = {"deadline": _deadline(a), "start": a["current"], "months": a["months"]}
    return t


def _deadline(a) -> str | None:
    if not a.get("data_end"):
        return None
    d = date.fromisoformat(a["data_end"])
    m = d.month - 1 + a["months"]
    y = d.year + m // 12
    m = m % 12 + 1
    import calendar
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1])).isoformat()
