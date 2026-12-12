"""Targets: what "good" means for each thing the user manages, in any kind of data.

A target is a measure (margin, average waiting time, rejection rate, sales, absences...) computed for each member
of a grouping (each product, doctor, branch, employee...) and compared with the value the user wants. The value
comes from the most specific level that has one:

    the member itself  >  a group it belongs to (its category, department...)  >  the default for everyone

e.g. margin: 15% for every product, 8% for the dairy category, 5% for one milk SKU. The direction says whether
the target is a floor ("at least": margin, sales, scores) or a ceiling ("at most": waiting time, rejections).

Every number is computed by SQL on the clean data; the same evaluation feeds the Targets page, the alerts (with a
ready recommendation per member), the dashboard's breakdowns, the pricing tools (the margin of each product) and
the chat ("who missed their target?")."""

from __future__ import annotations

import math
from datetime import timedelta

from app.engine.db import clean_view, qi
from app.engine.storage import Project

AGGS = ("sum", "avg", "min", "max", "count", "margin", "share", "sales")
RATIO_AGGS = ("avg", "min", "max", "margin", "share")   # comparable across any grouping (a sum is not)
MIN_ROWS = 5           # a member with fewer records is shown but never judged
MAX_GROUPS = 20000


class TargetError(ValueError):
    pass


def _lit(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def load_targets(project: Project) -> list[dict]:
    return project.load("targets") if project.has("targets") else []


def save_targets(project: Project, targets: list[dict]) -> None:
    project.save("targets", targets)


def _f(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ------------------------------------------------------------------ the measure


def metric_expr(r, agg: str, column: str | None, value: str | None = None) -> str:
    """The SQL aggregate of a target or a rule, on the clean view of the table r describes."""
    if agg == "margin":
        if not (r.revenue_expr() and r.cost and r.quantity):
            raise TargetError("margin needs a selling price and a unit cost")
        rev = r.revenue_expr().replace("{", '"').replace("}", '"')
        return f"(sum({rev}) - sum({qi(r.quantity)} * {qi(r.cost)})) / NULLIF(sum({rev}), 0) * 100"
    if agg == "count":
        return "count(*)"
    if agg == "sales":    # sales value: the line total, or quantity x price when there is no total column
        if not r.revenue_expr():
            raise TargetError("sales need a line total or a quantity and a price")
        return "sum(" + r.revenue_expr().replace("{", '"').replace("}", '"') + ")"
    if agg in ("sum", "avg", "min", "max"):
        if not column or column not in r.types:
            raise TargetError("a numeric column is needed")
        return f"{agg}({qi(column)})"
    if agg == "share":
        if not column or column not in r.types:
            raise TargetError("a column is needed")
        # over the records that have a DECIDED value: a cancelled order (blank «late») is neither late nor on time,
        # and a claim still under review is neither rejected nor accepted yet
        return (f"count(*) FILTER (WHERE CAST({qi(column)} AS VARCHAR) = {_lit(value or '')}) * 100.0 / "
                f"NULLIF(count(*) FILTER (WHERE {qi(column)} IS NOT NULL{'' if is_pending(value) else ' AND NOT ' + pending_sql(column)}), 0)")
    raise TargetError("unknown aggregate")


PENDING = "قيد|معلق|بانتظار|انتظار|جار[يٍ]|تحت المراجعة|pending|in review|under review|in progress|processing|awaiting|open"


def is_pending(value) -> bool:
    """A value meaning "not decided yet" (under review, pending, in progress)."""
    import re as _re
    return bool(value) and bool(_re.search(PENDING, str(value).lower()))


def pending_sql(column: str) -> str:
    return f"coalesce(regexp_matches(lower(CAST({qi(column)} AS VARCHAR)), '{PENDING}'), false)"


def fmt_of(r, t: dict) -> str:
    if t["agg"] in ("margin", "share"):
        return "percent"
    if t["agg"] == "count":
        return "integer"
    if t["agg"] == "sales":
        return "money"
    role = r.roles.get(t.get("column") or "", "")
    return "money" if role in ("amount", "cost", "salary", "price") else "number"


def _src(adv, r) -> str:
    from app.engine.explore import _attach_related, _src as src
    _attach_related(adv, r)
    return src(r)


def _window_where(adv, r, t: dict) -> str:
    days = int(t.get("window_days") or 0)
    if days and r.date:
        _, hi = adv.date_range(r.table, r.date)
        if hi:
            return f"CAST({qi(r.date)} AS DATE) > DATE '{(hi - timedelta(days=days)).isoformat()}'"
    return "TRUE"


def validate(adv, t: dict) -> dict:
    """Check a target can run on this data and normalise it."""
    r = adv.tables.get(t.get("table"))
    if r is None:
        raise TargetError("unknown table")
    _src(adv, r)
    if t.get("agg") not in AGGS:
        raise TargetError("unknown aggregate")
    metric_expr(r, t["agg"], t.get("column"), t.get("value"))
    g = t.get("group_by")
    if g and g not in r.types:
        raise TargetError(f"unknown column {g}")
    if t.get("direction") not in ("at_least", "at_most"):
        t["direction"] = "at_least" if t["agg"] in ("margin", "sum", "count") else "at_most"
    t["default"] = _f(t.get("default"))
    levels = {}
    for col, vals in (t.get("levels") or {}).items():
        if col not in r.types:
            raise TargetError(f"unknown column {col}")
        clean = {str(k): _f(v) for k, v in (vals or {}).items() if _f(v) is not None}
        if clean:
            levels[col] = clean
    t["levels"] = levels
    t["level_columns"] = [c for c in dict.fromkeys(t.get("level_columns") or []) if c in r.types and c != g][:3]
    if t["agg"] == "margin":
        for v in [t["default"]] + [x for vals in levels.values() for x in vals.values()]:
            if v is not None and not (-100 < v < 95):
                raise TargetError("a margin target must be below 95%")
    return t


# ------------------------------------------------------------------ resolving the target of a member


def _parents(adv, r, t: dict, where: str = "TRUE") -> dict[str, dict[str, str]]:
    """For each grouping level other than the members' own column: member -> the group it belongs to (its most
    frequent value, e.g. a product's category)."""
    g = t.get("group_by")
    out = {}
    if not g:
        return out
    view = _src(adv, r)
    for col in dict.fromkeys(list(t.get("level_columns") or []) + list(t.get("levels") or {})):
        if col == g or col not in r.types:
            continue
        rows = adv.con.execute(f"SELECT CAST({qi(g)} AS VARCHAR), mode(CAST({qi(col)} AS VARCHAR)) FROM {view} "
                               f"WHERE {where} AND {qi(g)} IS NOT NULL GROUP BY 1").fetchall()
        out[col] = {k: v for k, v in rows}
    return out


def resolve(t: dict, key: str | None, parents: dict, column: str | None = None) -> tuple[float | None, str | None]:
    """(target, where it came from) for one member: its own value, else its group's, else the default."""
    levels = t.get("levels") or {}
    own = column or t.get("group_by")
    if key is not None and own in levels and key in levels[own]:
        return levels[own][key], "own"
    if key is not None:
        for col, mapping in parents.items():
            p = mapping.get(key)
            if p is not None and p in levels.get(col, {}):
                return levels[col][p], col
    return t.get("default"), ("default" if t.get("default") is not None else None)


def _met(t: dict, actual, target) -> bool | None:
    if actual is None or target is None:
        return None
    return actual >= target - 1e-9 if t["direction"] == "at_least" else actual <= target + 1e-9


# ------------------------------------------------------------------ evaluation


def evaluate(project: Project, t: dict, adv=None) -> dict:
    """The measure of every member against its target, with a ready recommendation for each one that missed."""
    if adv is None:
        from app.advisor.core import open_advisor
        with open_advisor(project) as a:
            return evaluate(project, t, a)
    r = adv.tables.get(t["table"])
    if r is None:
        raise TargetError("unknown table")
    view = _src(adv, r)
    expr = metric_expr(r, t["agg"], t.get("column"), t.get("value"))
    where = _window_where(adv, r, t)
    g = t.get("group_by")
    extra = ""
    pricing = t["agg"] == "margin"
    if pricing:
        rev = r.revenue_expr().replace("{", '"').replace("}", '"')
        extra = f", sum({rev}), sum({qi(r.quantity)} * {qi(r.cost)}), sum({qi(r.quantity)})"
    if g:
        rows = adv.con.execute(f"SELECT CAST({qi(g)} AS VARCHAR) AS k, {expr}, count(*){extra} FROM {view} WHERE {where} "
                               f"AND {qi(g)} IS NOT NULL GROUP BY 1 ORDER BY 1 LIMIT {MAX_GROUPS}").fetchall()
    else:
        rows = [(None,) + tuple(adv.con.execute(f"SELECT {expr}, count(*){extra} FROM {view} WHERE {where}").fetchone())]
    parents = _parents(adv, r, t, where)
    out = []
    for row in rows:
        k, v, n = row[0], _f(row[1]), int(row[2] or 0)
        tg, src = resolve(t, k, parents)
        item = {"key": k, "actual": v, "n": n, "target": tg, "source": src,
                "groups": {c: m.get(k) for c, m in parents.items()} if k is not None else {},
                "judged": n >= MIN_ROWS or not g}
        item["met"] = _met(t, v, tg) if item["judged"] else None
        if v is not None and tg is not None:
            item["gap"] = v - tg
            item["gap_pct"] = (v - tg) / abs(tg) * 100 if tg else None
        if pricing and row[5]:
            item["price"], item["cost"], item["units"] = row[3] / row[5], row[4] / row[5], row[5]
        out.append(item)
    missed = [x for x in out if x["met"] is False]
    met = [x for x in out if x["met"] is True]
    # worst first: the biggest relative gap in the wrong direction
    missed.sort(key=lambda x: -abs(x.get("gap_pct") or x.get("gap") or 0))
    best = None
    judged = [x for x in out if x["judged"] and x["actual"] is not None]
    # an exact zero rate / average is usually structural (an emergency department has no appointments to miss),
    # not a performance to copy: compare with the best real one
    if t["agg"] in ("share", "avg") and any(x["actual"] for x in judged):
        judged = [x for x in judged if x["actual"]]
    if g and judged:
        best = (max if t["direction"] == "at_least" else min)(judged, key=lambda x: x["actual"])
    fmt = fmt_of(r, t)
    for x in missed:
        x["advice"] = _advice(t, x, best, fmt)
    lo = hi = None
    if r.date:
        lo, hi = adv.date_range(r.table, r.date)
        days = int(t.get("window_days") or 0)
        if days and hi:
            lo = max(lo, hi - timedelta(days=days - 1)) if lo else hi - timedelta(days=days - 1)
    return {"target": t, "fmt": fmt, "rows": out, "missed": missed, "best": best,
            "period": [lo.isoformat(), hi.isoformat()] if lo and hi else None,
            "summary": {"members": len(out), "judged": sum(1 for x in out if x["judged"]), "met": len(met),
                        "missed": len(missed), "no_target": sum(1 for x in out if x["target"] is None)}}


def _n(v, fmt: str, lang: str = "ar") -> str:
    from app.engine.formatting import fmt_number
    return fmt_number(v, {"money": "currency", "integer": "integer", "percent": "percent"}.get(fmt, "number"), lang)


def _advice(t: dict, x: dict, best: dict | None, fmt: str) -> dict:
    """What to do about one member that missed its target - computed, never guessed."""
    a, tg = x["actual"], x["target"]
    up = t["direction"] == "at_least"
    gap = abs(a - tg)
    peer_ar = peer_en = ""
    if best and best["key"] != x["key"] and _met(t, best["actual"], tg):
        peer_ar = f" للمقارنة: أفضل أداء «{best['key']}» بقيمة {_n(best['actual'], fmt)}."
        peer_en = f" For comparison, the best performer «{best['key']}» is at {_n(best['actual'], fmt, 'en')}."
    if t["agg"] == "margin" and x.get("price") and x.get("cost") is not None:
        p, c, u = x["price"], x["cost"], x["units"]
        sp = c / (1 - tg / 100)
        gain = (sp - p) * u
        lowest_cost = p * (1 - tg / 100)
        return {"ar": f"ارفع السعر من {_n(p, 'money')} إلى {_n(sp, 'money')}، أو خفّض التكلفة من {_n(c, 'money')} إلى "
                      f"{_n(lowest_cost, 'money')}. بالكمية نفسها يضيف ذلك {_n(gain, 'money')} ربحاً.",
                "en": f"Raise the price from {_n(p, 'money', 'en')} to {_n(sp, 'money', 'en')}, or bring the cost from "
                      f"{_n(c, 'money', 'en')} down to {_n(lowest_cost, 'money', 'en')}. At the same volume that adds "
                      f"{_n(gain, 'money', 'en')} profit.",
                "suggested_price": sp, "gain": gain}
    if t["agg"] == "share":
        cases = round(gap / 100 * x["n"])
        return {"ar": (f"النسبة {_n(a, 'percent')} والهدف {'لا يقل عن' if up else 'لا يزيد على'} {_n(tg, 'percent')}: "
                       f"{'ينقص' if up else 'يزيد'} {_n(cases, 'integer')} حالة من {_n(x['n'], 'integer')} عن الهدف." + peer_ar),
                "en": (f"The rate is {_n(a, 'percent', 'en')} against a target of {'at least' if up else 'at most'} "
                       f"{_n(tg, 'percent', 'en')}: {_n(cases, 'integer', 'en')} case(s) of {_n(x['n'], 'integer', 'en')} "
                       f"{'short of' if up else 'over'} the target." + peer_en), "cases": cases}
    pct = gap / abs(tg) * 100 if tg else None
    pct_ar = f" ({_n(pct, 'percent')})" if pct is not None else ""
    pct_en = f" ({_n(pct, 'percent', 'en')})" if pct is not None else ""
    if t["agg"] in ("avg", "min", "max"):
        total_ar = f" على {_n(x['n'], 'integer')} سجل" if x["n"] else ""
        total_en = f" over {_n(x['n'], 'integer', 'en')} records" if x["n"] else ""
        return {"ar": (f"{'أقل' if up else 'أعلى'} من الهدف بـ {_n(gap, fmt)}{pct_ar}{total_ar}. "
                       f"{'يجب أن يرتفع' if up else 'يجب أن ينخفض'} إلى {_n(tg, fmt)}." + peer_ar),
                "en": (f"{'Below' if up else 'Above'} the target by {_n(gap, fmt, 'en')}{pct_en}{total_en}. "
                       f"It must {'rise' if up else 'fall'} to {_n(tg, fmt, 'en')}." + peer_en)}
    return {"ar": (f"{'ينقصه' if up else 'تجاوز الحد بـ'} {_n(gap, fmt)}{pct_ar} {'لبلوغ الهدف' if up else ''} "
                   f"({_n(a, fmt)} من {_n(tg, fmt)})." + peer_ar).replace("  ", " "),
            "en": (f"{'Short of' if up else 'Over'} the target by {_n(gap, fmt, 'en')}{pct_en} "
                   f"({_n(a, fmt, 'en')} vs {_n(tg, fmt, 'en')})." + peer_en)}


# ------------------------------------------------------------------ margins for the pricing tools


def margin_lookup(adv, r):
    """item -> the margin it must keep: from the user's margin target for this table (item > its category >
    default), else the project's single target margin."""
    base = float(adv.settings["target_margin_pct"])
    cache = getattr(adv, "_margin_lookup", None)
    if cache is not None and cache[0] == r.table:
        return cache[1]
    targets = [t for t in load_targets(adv.project) if t.get("enabled", True) and t["agg"] == "margin" and t["table"] == r.table]
    targets.sort(key=lambda t: (t.get("group_by") != r.item, t.get("group_by") is None))
    if not targets:
        fn = lambda item: base  # noqa: E731
    else:
        t = dict(targets[0])
        if not t.get("group_by"):
            t["group_by"] = r.item
        parents = _parents(adv, r, t) if t.get("levels") else {}
        default = t.get("default") if t.get("default") is not None else base
        t["default"] = default

        def fn(item):
            v, _ = resolve(t, None if item is None else str(item), parents)
            return default if v is None else v
    adv._margin_lookup = (r.table, fn)
    return fn


# ------------------------------------------------------------------ the dashboard


def for_breakdown(adv, r, column: str, keys: list[str], where: str) -> list[dict]:
    """The targets that apply to a dashboard breakdown, with each shown member's value and target in the
    dashboard's own period and filters."""
    out = []
    view = _src(adv, r)
    for t in load_targets(adv.project):
        if not t.get("enabled", True) or t["table"] != r.table:
            continue
        g = t.get("group_by")
        if not (column == g or column in (t.get("levels") or {}) or (t["agg"] in RATIO_AGGS and t.get("default") is not None)):
            continue
        try:
            expr = metric_expr(r, t["agg"], t.get("column"), t.get("value"))
        except TargetError:
            continue
        if not keys:
            continue
        inl = ", ".join(_lit(k) for k in keys)
        rows = adv.con.execute(f"SELECT CAST({qi(column)} AS VARCHAR), {expr}, count(*) FROM {view} WHERE {where} "
                               f"AND CAST({qi(column)} AS VARCHAR) IN ({inl}) GROUP BY 1").fetchall()
        parents = _parents(adv, r, t) if column == g else {}
        vals = {}
        for k, v, n in rows:
            tg, src = resolve(t, k, parents, column)
            v = _f(v)
            vals[k] = {"actual": v, "target": tg, "source": src, "met": _met(t, v, tg) if n >= MIN_ROWS or not g else None}
        out.append({"id": t["id"], "name": t["name"], "fmt": fmt_of(r, t), "direction": t["direction"], "values": vals})
    return out[:2]


def for_kpis(adv, r, ms: list[dict], filters: dict) -> dict:
    """The user's targets that read on the dashboard's KPI cards, per measure id. A rate or an average target
    (margin, waiting time, rejection rate) compares with the KPI of any period: its own value when the filters pick
    exactly one member or group that has one, else the default. A total target (sales, visits) is per month: it is
    returned as a monthly line for the trend, never compared with a whole period's total."""
    main = next((m for m in ms if m.get("main")), None)
    out = {}
    single = {c: v[0] for c, v in (filters or {}).items() if v and len(v) == 1}
    for t in load_targets(adv.project):
        if not t.get("enabled", True) or t["table"] != r.table:
            continue
        agg, col = t["agg"], t.get("column")
        mid = None
        if agg == "margin":
            mid = "margin"
        elif agg == "count":
            mid = "rows"
        elif main and agg == "sales" and main["agg"].startswith("sum(") and r.revenue_expr():
            mid = "value"
        elif main and agg in ("sum", "avg") and main["agg"] in (f"{agg}({qi(col)})",):
            mid = "value"
        elif agg == "avg" and any(m["id"] == f"avg:{col}" for m in ms):
            mid = f"avg:{col}"
        elif agg == "share" and any(m["id"] == f"share:{col}={t.get('value')}" for m in ms):
            mid = f"share:{col}={t.get('value')}"
        if mid is None or mid in out:
            continue
        value, src = None, None
        levels = t.get("levels") or {}
        for c, v in single.items():
            if v in levels.get(c, {}):
                value, src = levels[c][v], c
                break
        if value is None and not single and t.get("default") is not None and (not t.get("group_by") or agg in RATIO_AGGS):
            value, src = t["default"], "default"
        if value is None and single and t.get("default") is not None and agg in RATIO_AGGS:
            value, src = t["default"], "default"
        if value is None:
            continue
        monthly = agg in ("sum", "count", "sales")
        if monthly and t.get("group_by") and src == "default":
            continue          # a per-branch monthly total is not the whole company's
        out[mid] = {"id": t["id"], "name": t["name"], "name_en": t.get("name_en") or t["name"], "target": value,
                    "direction": t["direction"], "monthly": monthly, "fmt": fmt_of(r, t), "goal": t.get("goal")}
    return out


# ------------------------------------------------------------------ suggestions


def suggestions(project: Project) -> list[dict]:
    """Ready-made targets for this data (the user only edits the numbers): margins per product, averages of
    durations / scores per unit, rates of negative outcomes per unit, and the main measure per branch."""
    from app.advisor.core import open_advisor
    out = []
    with open_advisor(project) as adv:
        for r in adv.tables.values():
            if adv.rows[r.table] < 500:   # lists (staff, products) are not activity to set targets on
                continue
            _src(adv, r)
            unit = r.item or r.location or next((c for c in r.entities if c not in (r.category,)), None)
            if r.revenue_expr() and r.cost and r.quantity and r.item:
                out.append(_suggest(adv, r, {"agg": "margin", "group_by": r.item, "direction": "at_least",
                                             "window_days": 56 if r.date else None, "levels_hint": r.category},
                                    ("هامش الربح لكل منتج (بأسعار آخر 8 أسابيع)", "Margin per product (prices of the last 8 weeks)")))
            for c in r.measures:
                role = r.roles.get(c)
                if role in ("duration", "rating") and unit and not _not_a_target(adv, r, c):
                    lower = role == "duration"
                    out.append(_suggest(adv, r, {"agg": "avg", "column": c, "group_by": unit,
                                                 "direction": "at_most" if lower else "at_least"},
                                        (f"متوسط {_label(adv, r, c)['ar']} لكل {_label(adv, r, unit)['ar']}",
                                         f"Average {_label(adv, r, c)['en']} per {_label(adv, r, unit)['en']}")))
            for c, bad in _negative_outcomes(adv, r):
                if unit and unit != c:
                    out.append(_suggest(adv, r, {"agg": "share", "column": c, "value": bad, "group_by": unit, "direction": "at_most"},
                                        (f"نسبة «{bad}» لكل {_label(adv, r, unit)['ar']}", f"Rate of «{bad}» per {_label(adv, r, unit)['en']}")))
            if r.location and r.measures and r.date:
                m = r.revenue or next((c for c in r.measures if r.roles.get(c) == "amount" and not _not_a_target(adv, r, c)), None)
                if m:
                    out.append(_suggest(adv, r, {"agg": "sum", "column": m, "group_by": r.location, "direction": "at_least",
                                                 "window_days": 30},
                                        (f"{_label(adv, r, m)['ar']} خلال آخر 30 يوماً لكل {_label(adv, r, r.location)['ar']}",
                                         f"{_label(adv, r, m)['en']} in the last 30 days per {_label(adv, r, r.location)['en']}")))
    existing = {(t["table"], t["agg"], t.get("column"), t.get("value"), t.get("group_by")) for t in load_targets(project)}
    return [s for s in out if s and (s["table"], s["agg"], s.get("column"), s.get("value"), s.get("group_by")) not in existing][:8]


NOT_TARGETS = ("experience", "خبرة", "age", "عمر", "سن", "discount", "خصم", "cost", "تكلف", "expense", "مصروف",
               "salary", "راتب", "id", "رقم", "year", "سنة", "سنوات")


def _not_a_target(adv, r, c) -> bool:
    """Columns that describe things rather than results someone manages (experience, age, discounts given,
    costs, salaries...): never offered as ready-made targets (the user can still set one)."""
    lab = _label(adv, r, c)
    text = f"{c} {lab['ar']} {lab['en']}".lower()
    return any(w in text for w in NOT_TARGETS)


def _label(adv, r, c) -> dict:
    from app.advisor.tools import _display
    return getattr(r, "_rel_labels", {}).get(c) or _display(adv, r.table, c)


NEGATIVE = ("reject", "denied", "cancel", "no-show", "no show", "noshow", "late", "delay", "fail", "return", "left",
            "resign", "absent", "مرفوض", "رفض", "ملغ", "إلغاء", "الغاء", "متأخر", "تأخر", "لم يحضر", "غياب", "غائب",
            "راسب", "مرتجع", "استقال", "ترك")


def _negative_outcomes(adv, r) -> list[tuple[str, str]]:
    """Status-like columns with a value that reads as a bad outcome (rejected, cancelled, no-show, late...)."""
    out = []
    view = _src(adv, r)
    for c in r.entities:
        try:
            vals = adv.con.execute(f"SELECT CAST({qi(c)} AS VARCHAR), count(*) FROM {view} WHERE {qi(c)} IS NOT NULL "
                                   f"GROUP BY 1 ORDER BY 2 DESC LIMIT 9").fetchall()
        except Exception:
            continue
        if not 2 <= len(vals) <= 8:
            continue
        for v, n in vals:
            if any(w in str(v).lower() for w in NEGATIVE):
                out.append((c, str(v)))
                break
    return out[:2]


def _suggest(adv, r, spec: dict, name: tuple[str, str]) -> dict | None:
    t = {"table": r.table, "agg": spec["agg"], "column": spec.get("column"), "value": spec.get("value"),
         "group_by": spec.get("group_by"), "direction": spec["direction"], "window_days": spec.get("window_days"),
         "levels": {}, "name": name[0], "name_en": name[1]}
    try:
        expr = metric_expr(r, t["agg"], t["column"], t["value"])
        overall = _f(adv.con.execute(f"SELECT {expr} FROM {_src(adv, r)} WHERE {_window_where(adv, r, t)}").fetchone()[0])
    except Exception:
        return None
    if overall is None:
        return None
    if t["agg"] == "margin":
        t["default"] = float(adv.settings["target_margin_pct"])
    elif t["agg"] == "sum" and t["group_by"]:
        n = adv.con.execute(f"SELECT count(DISTINCT {qi(t['group_by'])}) FROM {_src(adv, r)}").fetchone()[0] or 1
        t["default"] = round(overall / n, 2)
    else:
        t["default"] = round(overall, 2)
    t["current"] = overall
    t["levels_hint"] = spec.get("levels_hint")
    return t


# ------------------------------------------------------------------ alerts


def alerts(project: Project) -> list[dict]:
    """One alert per target that some members missed, with each one's gap and what to do."""
    from app.advisor.core import open_advisor
    out = []
    targets = [t for t in load_targets(project) if t.get("enabled", True)]
    if not targets:
        return out
    with open_advisor(project) as adv:
        for t in targets:
            try:
                ev = evaluate(project, t, adv)
            except Exception:
                continue
            missed = ev["missed"]
            if not missed:
                continue
            fmt, up = ev["fmt"], t["direction"] == "at_least"
            r = adv.tables[t["table"]]
            g = t.get("group_by")
            glabel = _label(adv, r, g) if g else {"ar": "الإجمالي", "en": "Overall"}
            per = ev["summary"]["judged"]
            period = ev["period"]
            when_ar = f" (من {period[0]} إلى {period[1]})" if period else ""
            when_en = f" ({period[0]} to {period[1]})" if period else ""
            src_ar = {"own": "خاص به", "default": "الافتراضي"}
            src_en = {"own": "its own", "default": "default"}
            rows = []
            for x in missed[:10]:
                src = x["source"]
                lvl_ar = src_ar.get(src) or f"هدف {_label(adv, r, src)['ar']} «{x['groups'].get(src)}»"
                lvl_en = src_en.get(src) or f"{_label(adv, r, src)['en']} «{x['groups'].get(src)}» target"
                rows.append([str(x["key"]) if x["key"] is not None else glabel["ar"],
                             {"ar": _n(x["actual"], fmt), "en": _n(x["actual"], fmt, "en")},
                             {"ar": f"{_n(x['target'], fmt)} ({lvl_ar})", "en": f"{_n(x['target'], fmt, 'en')} ({lvl_en})"},
                             {"ar": _n(abs(x["gap"]), fmt), "en": _n(abs(x["gap"]), fmt, "en")},
                             {"ar": x["advice"]["ar"], "en": x["advice"]["en"]}])
            name_en = t.get("name_en") or t["name"]
            gains = sum(x["advice"].get("gain") or 0 for x in missed)
            more = len(missed) - len(rows)
            act_ar = ("لكل عنصر أدناه الفرق عن هدفه وما يلزم لبلوغه" + (f"؛ تحقيق أهداف الهامش كلها يضيف {_n(gains, 'money')} ربحاً بالكميات نفسها" if gains else "")
                      + (f". وهناك {more} عنصراً آخر في صفحة «الأهداف»." if more else "."))
            act_en = ("Each member below has its gap and what reaching the target takes" + (f"; meeting every margin target adds {_n(gains, 'money', 'en')} at the same volumes" if gains else "")
                      + (f". {more} more on the Targets page." if more else "."))
            out.append({
                "id": f"target:{t['id']}:{len(missed)}:{round(missed[0]['actual'] or 0, 2)}", "type": "target",
                "severity": t.get("severity") or "warn",
                "title": {"ar": f"هدف «{t['name']}»: {len(missed)} من {per} لم يحققوه",
                          "en": f"Target «{name_en}»: {len(missed)} of {per} missed it"},
                "text": {"ar": f"الهدف {'لا يقل عن' if up else 'لا يزيد على'} القيمة المحددة لكل {glabel['ar']}{when_ar}. "
                               f"حققه {ev['summary']['met']}، ولم يحققه {len(missed)}.",
                         "en": f"The target is {'at least' if up else 'at most'} the value set for each {glabel['en']}{when_en}. "
                               f"{ev['summary']['met']} met it, {len(missed)} did not."},
                "action": {"ar": act_ar, "en": act_en},
                "plan": {"columns": [glabel, {"ar": "الفعلي", "en": "Actual"}, {"ar": "الهدف", "en": "Target"},
                                     {"ar": "الفرق", "en": "Gap"}, {"ar": "ماذا تفعل", "en": "What to do"}], "rows": rows},
                "table": t["table"],
                "link": {"table": t["table"], "filters": {g: [x["key"] for x in missed[:10]]} if g else {},
                         **({"start": period[0], "end": period[1]} if period and t.get("window_days") else {})},
                "numbers": {"missed": len(missed), "met": ev["summary"]["met"], "gain": gains},
            })
    return out


# ------------------------------------------------------------------ Excel round trip


def to_excel(project: Project, t: dict, lang: str = "ar") -> bytes:
    """The members with their actual value and the target applied, plus a column to fill: the member's own
    target. One more sheet per group level (category...) and the default. Edit and upload it back."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    ev = evaluate(project, t)
    ar = lang == "ar"
    wb = Workbook()
    ws = wb.active
    ws.title = "العناصر" if ar else "Members"
    ws.sheet_view.rightToLeft = ar
    levels = t.get("levels") or {}
    own = levels.get(t.get("group_by"), {})
    gcols = list(t.get("level_columns") or []) + [c for c in levels if c != t.get("group_by") and c not in (t.get("level_columns") or [])]
    head = [t.get("group_by") or ("الإجمالي" if ar else "Overall")] + gcols + \
           (["الفعلي", "عدد السجلات", "الهدف المطبّق", "الهدف الخاص (عدّل هنا)"] if ar else
            ["Actual", "Records", "Target applied", "Own target (edit here)"])
    ws.append(head)
    for x in ev["rows"]:
        ws.append([x["key"]] + [x["groups"].get(c) for c in gcols] +
                  [round(x["actual"], 4) if x["actual"] is not None else None, x["n"], x["target"], own.get(x["key"])])
    fill = PatternFill("solid", fgColor="FFF4CC")
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=len(head), max_col=len(head)):
        row[0].fill = fill
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in gcols:
        sh = wb.create_sheet(col[:31])
        sh.sheet_view.rightToLeft = ar
        sh.append([col, "الهدف (عدّل هنا)" if ar else "Target (edit here)"])
        vals = sorted({x["groups"].get(col) for x in ev["rows"] if x["groups"].get(col) is not None})
        for v in vals:
            sh.append([v, levels.get(col, {}).get(v)])
        for c in sh[1]:
            c.font = Font(bold=True)
    d = wb.create_sheet("الافتراضي" if ar else "Default")
    d.append(["الهدف الافتراضي للجميع" if ar else "Default target for everyone", t.get("default")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def from_excel(t: dict, data: bytes) -> tuple[dict, dict]:
    """Read back an edited sheet: the last column of the members sheet = own targets, one sheet per group level,
    and the default. A blank cell removes that override. Returns the updated target and a count of changes."""
    import io

    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise TargetError("the file is not an Excel workbook (.xlsx)") from exc
    t = dict(t, levels={k: dict(v) for k, v in (t.get("levels") or {}).items()})
    g = t.get("group_by")
    counts = {"members": 0, "groups": 0, "default": 0}
    sheets = wb.sheetnames
    first = wb[sheets[0]]
    rows = list(first.iter_rows(values_only=True))
    if g and rows:
        own = {}
        for row in rows[1:]:
            if not row or row[0] is None:
                continue
            v = _f(row[-1])
            if v is not None:
                own[str(row[0])] = v
        counts["members"] = len(own)
        t["levels"][g] = own
    for name in sheets[1:]:
        sh = wb[name]
        rs = list(sh.iter_rows(values_only=True))
        if name in ("الافتراضي", "Default"):
            if rs and len(rs[0]) > 1:
                t["default"] = _f(rs[0][1])
                counts["default"] = 1
            continue
        col = str(rs[0][0]) if rs and rs[0] and rs[0][0] is not None else name
        vals = {str(r_[0]): _f(r_[1]) for r_ in rs[1:] if r_ and r_[0] is not None and len(r_) > 1 and _f(r_[1]) is not None}
        t["levels"][col] = vals
        counts["groups"] += len(vals)
        if col not in (t.get("level_columns") or []):
            t["level_columns"] = list(t.get("level_columns") or []) + [col]
    t["levels"] = {k: v for k, v in t["levels"].items() if v}
    return t, counts
