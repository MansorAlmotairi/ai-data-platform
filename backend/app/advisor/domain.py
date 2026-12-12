"""Domain-specific advisor tools. They reuse the verified KPIs of the analysis (metrics.json) where possible
and compute anything new through Advisor.compute (SQL + pandas)."""

from __future__ import annotations

from datetime import timedelta

from app.advisor.core import Advisor, Card, Roles, T, bi, share
from app.advisor.tools import MATERIAL_GAP, TOP, _col, _display

MAX_MOVES = 5


def _items(adv: Advisor, kpi: str) -> dict | None:
    m = adv.metrics.get(kpi)
    if not m or "items" not in m:
        return None
    return {i["key"]: i["value"] for i in m["items"] if i["key"] is not None and i["value"] is not None}


def _slot(adv: Advisor, slot: str) -> tuple[str, str] | None:
    v = adv.plan["bindings"]["columns"].get(slot)
    return tuple(v) if v else None


def _value(adv: Advisor, slot: str):
    return adv.plan["bindings"]["values"].get(slot)


# ================================================================ workload


def staff_workload(adv: Advisor) -> list[Card]:
    """Visits per doctor by department -> move doctors from the lightest to the heaviest departments."""
    visits, doctors = _items(adv, "visits_by_department"), _items(adv, "doctors_by_department")
    if not visits or not doctors:
        return []
    deps = {d: (visits[d], doctors[d]) for d in visits if doctors.get(d)}
    if len(deps) < 3:
        return []
    load = {d: v / n for d, (v, n) in deps.items()}
    staff = {d: n for d, (_, n) in deps.items()}
    moves = []
    for _ in range(MAX_MOVES):
        cur = {d: deps[d][0] / staff[d] for d in deps}
        hi, lo = max(cur, key=cur.get), min((d for d in cur if staff[d] > 1), key=cur.get, default=None)
        if lo is None or lo == hi:
            break
        new_hi, new_lo = deps[hi][0] / (staff[hi] + 1), deps[lo][0] / (staff[lo] - 1)
        if max(new_hi, new_lo) >= cur[hi]:  # the move would not lower the heaviest load
            break
        staff[hi] += 1
        staff[lo] -= 1
        moves.append((lo, hi))
    if not moves:
        return []
    before = max(load.values()) / (sum(v for v, _ in deps.values()) / sum(n for _, n in deps.values()))
    after_loads = {d: deps[d][0] / staff[d] for d in deps}
    hi0 = max(load, key=load.get)
    t = T(adv)
    from collections import Counter
    plan = Counter(moves)
    steps = bi("؛ ".join(f"{n} من «{a}» إلى «{b}»" for (a, b), n in plan.items()),
               "; ".join(f"{n} from «{a}» to «{b}»" for (a, b), n in plan.items()))
    return [Card(
        id="workload:doctors", tool="staff_workload", priority=load[hi0] * len(moves),
        title=bi("إعادة توزيع الأطباء حسب ضغط العمل", "Rebalance doctors by workload"),
        finding=t("«{d}» هو الأعلى ضغطاً بـ{v} زيارة لكل طبيب، أي {x} ضعف المتوسط العام.",
                  "«{d}» carries the heaviest load: {v} visits per doctor, {x} times the overall average.",
                  d=str(hi0), v=(load[hi0], "number"), x=(before, "number")),
        action=t("انقل أطباء كالتالي: {s}. بعد ذلك ينخفض أعلى ضغط من {a} إلى {b} زيارة لكل طبيب.",
                 "Move doctors as follows: {s}. The heaviest load then drops from {a} to {b} visits per doctor.",
                 s=steps, a=(max(load.values()), "number"), b=(max(after_loads.values()), "number")),
        confidence="medium",
        table={"columns": [bi("القسم", "Department"), bi("الزيارات", "Visits"), bi("الأطباء الآن", "Doctors now"),
                           bi("لكل طبيب الآن", "Per doctor now"), bi("الأطباء بعد", "Doctors after"), bi("لكل طبيب بعد", "Per doctor after")],
               "formats": [None, "integer", "integer", "number", "integer", "number"],
               "rows": [[d, deps[d][0], deps[d][1], load[d], staff[d], after_loads[d]]
                        for d in sorted(deps, key=lambda d: -load[d])]},
        params={}, checks=["visits and doctors per department come from verified KPIs"],
        tags=["staffing"])]


# ================================================================ inventory


def stock_plan(adv: Advisor, r: Roles) -> list[Card]:
    """Days of cover, reorder point and overstock per item, from sales/issues velocity and stock on hand."""
    t = T(adv)
    cards = []
    safety = adv.settings["safety_stock_pct"]
    for s in stock_levels(adv):
        rows = s["rows"]
        sid = "" if s.get("sales_table") else f":{s['table']}"
        show = lambda x: x["key"] + (f" - {x['name']}" if x["name"] and x["name"] != x["key"] else "")  # noqa: E731
        reorder = sorted([x for x in rows if x["status"] in ("late", "order_now")], key=lambda x: x["cover"])
        if reorder:
            k = reorder[0]
            cards.append(Card(
                id=f"stock:reorder{sid}", tool="stock_plan", priority=len(reorder) * 1000,
                title=t("أصناف تحتاج طلب شراء الآن ({n})", "Items to reorder now ({n})", n=(len(reorder), "integer")),
                finding=t("«{k}»: المتوفر {q} يكفي {c} يوماً فقط بمعدل البيع الحالي ({d} يومياً)، ومدة التوريد {l} أيام.",
                          "«{k}»: {q} on hand covers only {c} days at the current rate ({d} per day); lead time is {l} days.",
                          k=show(k), q=(k["on_hand"], "integer"), c=(k["cover"], "number"), d=(k["daily"], "number"),
                          l=(k["lead"], "integer")),
                action=t("اطلب هذه الأصناف الآن: الكمية المقترحة لكل صنف تجعل مخزونه يكفي {n} يوماً بعد وصول الطلب.",
                         "Order these items now: each suggested quantity makes its stock last {n} days after the order arrives.",
                         n=(adv.settings.get("order_cover_days", 30), "integer")),
                confidence="high",
                assumptions=([] if s["lead"] else [{"key": "lead_time_days", "label": bi("مدة التوريد (أيام)", "Lead time (days)"),
                                                    "value": adv.settings["lead_time_days"], "unit": "", "min": 1, "max": 90, "step": 1}])
                + [{"key": "safety_stock_pct", "label": bi("مخزون الأمان %", "Safety stock %"), "value": safety,
                    "unit": "%", "min": 0, "max": 100, "step": 5},
                   {"key": "order_cover_days", "label": bi("يكفي الطلب بعد وصوله (أيام)", "Order lasts after arrival (days)"),
                    "value": adv.settings.get("order_cover_days", 30), "unit": "", "min": 7, "max": 120, "step": 1}],
                table={"columns": [bi("الصنف", "Item"), bi("المتوفر", "On hand"), bi("البيع اليومي", "Daily sales"),
                                   bi("يكفي (أيام)", "Days of cover"), bi("نقطة إعادة الطلب", "Reorder point"),
                                   bi("كمية الطلب المقترحة", "Suggested order")],
                       "formats": [None, "integer", "number", "number", "number", "integer"],
                       "rows": [[show(x), x["on_hand"], x["daily"], x["cover"], x["rop"], x["order"]] for x in reorder[:TOP * 2]]},
                params={"table": s["table"]}, checks=["stock on hand and demand per item: SQL"], tags=["inventory"]))
        over = sorted([x for x in rows if x["cover"] is not None and x["cover"] > 180], key=lambda x: -x["cover"])
        dead = [x for x in rows if x["daily"] == 0 and x["on_hand"] > 0]
        if over or dead:
            cards.append(Card(
                id=f"stock:overstock{sid}", tool="stock_plan", priority=len(over) + len(dead),
                title=t("مخزون زائد أو راكد ({n} صنفاً)", "Overstock or dead stock ({n} items)", n=(len(over) + len(dead), "integer")),
                finding=t("{o} صنفاً يكفي مخزونها أكثر من 180 يوماً، و{d} صنفاً لا يُطلب منها شيء.",
                          "{o} items have over 180 days of cover and {d} items have no demand at all.",
                          o=(len(over), "integer"), d=(len(dead), "integer")),
                action=bi("أوقف شراء هذه الأصناف، واعرضها في عروض أو أعد توزيعها على الفروع الأكثر بيعاً لتحرير رأس المال.",
                          "Stop buying these items, and move them through offers or to faster-selling branches to free up cash."),
                confidence="medium",
                table={"columns": [bi("الصنف", "Item"), bi("المتوفر", "On hand"), bi("البيع اليومي", "Daily sales"), bi("يكفي (أيام)", "Days of cover")],
                       "formats": [None, "integer", "number", "number"],
                       "rows": [[show(x), x["on_hand"], x["daily"], x["cover"]] for x in (over + dead)[:TOP * 2]]},
                params={"table": s["table"]}, checks=["stock on hand and demand per item: SQL"], tags=["inventory"]))
    return cards


# ---------------------------------------------------------------- stock levels (any data)
# A stock table is found by what its columns say, in any domain (shop, pharmacy, spare parts, hospital store):
# a quantity on hand, and a demand over a stated period («المبيعات الأسبوعية», «الصرف آخر 90 يوم», "monthly usage").
STOCK_WORDS = ("مخزون", "المتوفر", "متوفر", "رصيد", "stock", "on hand", "inventory")
NOT_STOCK = ("أمان", "safety", "الحد", "minimum", "reorder", "إعادة", "سعر", "تكلفة", "قيمة", "price", "cost", "value")
DEMAND_WORDS = ("مباع", "مبيعات", "المبيعات", "البيع", "الطلب", "استهلاك", "الصرف", "منصرف", "sold", "sales", "demand",
                "usage", "consumption", "issued")
NOT_QTY = ("سعر", "تكلفة", "price", "cost", "ريال", "مبلغ", "قيمة", "revenue", "إيراد", "%", "نسبة", "rate", "توريد", "lead")
RATE_UNITS = ((("يومي", "يومية", "daily", "per day"), 1), (("أسبوعي", "أسبوعية", "weekly", "per week"), 7),
              (("شهري", "شهرية", "monthly", "per month"), 30), (("سنوي", "سنوية", "annual", "yearly", "per year"), 365))
WINDOW_UNITS = {"يوم": 1, "أيام": 1, "يوما": 1, "يوماً": 1, "day": 1, "days": 1, "أسبوع": 7, "أسابيع": 7, "week": 7,
                "weeks": 7, "شهر": 30, "أشهر": 30, "شهور": 30, "month": 30, "months": 30, "سنة": 365, "سنوات": 365,
                "year": 365, "years": 365}
MIN_BUFFER_DAYS = 4     # order while stock still lasts the lead time plus at least this margin


def _words(adv: Advisor, table: str, col: str) -> str:
    d = _display(adv, table, col)
    return f" {col} {d['ar']} {d['en']} ".replace("_", " ").lower()


def _period_days(text: str) -> int | None:
    """Days a demand figure covers: «متوسط البيع الأسبوعي» -> 7 (a rate), «الكمية المباعة آخر 12 شهر» -> 360."""
    import re
    for words, days in RATE_UNITS:
        if any(w in text for w in words):
            return days
    m = re.search(r"(\d+)\s+(" + "|".join(sorted(WINDOW_UNITS, key=len, reverse=True)) + r")", text)
    return int(m.group(1)) * WINDOW_UNITS[m.group(2)] if m and int(m.group(1)) > 0 else None


def _one_stock_table(adv: Advisor, name: str, r: Roles) -> dict | None:
    from app.engine.db import clean_view, qi
    num = [c for c, t in r.types.items() if t in ("integer", "number", "float", "decimal", "double")] or list(r.measures)
    text = {c: _words(adv, name, c) for c in r.types}
    stock = next((c for c in num if any(w in text[c] for w in STOCK_WORDS) and not any(w in text[c] for w in NOT_STOCK)), None)
    if not stock:
        return None
    demand = [(c, _period_days(text[c])) for c in num if c != stock and any(w in text[c] for w in DEMAND_WORDS)
              and not any(w in text[c] for w in NOT_QTY) and r.roles.get(c) not in ("amount", "price", "cost", "revenue")]
    demand = sorted([(c, d) for c, d in demand if d], key=lambda x: x[1])
    if not demand:
        return None
    lead = next((c for c in num if any(w in text[c] for w in ("توريد", "lead time", "lead"))), None)
    cost = next((c for c in num if r.roles.get(c) == "cost" or any(w in text[c] for w in ("تكلفة", "cost"))), None)
    texts = [c for c, t in r.types.items() if t == "text"]
    n = adv.con.execute(f"SELECT count(*) FROM {qi(clean_view(name))}").fetchone()[0]
    keys = [c for c in ([r.item] if r.item else []) + texts
            if c and adv.con.execute(f"SELECT count(DISTINCT {qi(c)}) FROM {qi(clean_view(name))}").fetchone()[0] == n]
    if not keys or n == 0:
        return None          # one row per item, or the stock is not a level we can read
    # the code identifies the item, the name is what people read: «حليب طازج 2 لتر» (PR-1001)
    key = next((c for c in keys if r.roles.get(c) == "id"), keys[0])
    label = next((c for c in keys if c != key and (r.roles.get(c) == "entity_name" or any(w in text[c] for w in ("اسم", "name")))), None)
    cur, days = demand[0]
    base, bdays = demand[-1] if len(demand) > 1 else (None, None)
    cols = [key, label, stock, cur, base, lead, cost]
    sql = ", ".join(qi(c) if c else "NULL" for c in cols)
    rows = []
    default_lead = adv.settings["lead_time_days"]
    for k, nm, q, dv, bv, ld, uc in adv.con.execute(f"SELECT {sql} FROM {qi(clean_view(name))}").fetchall():
        if q is None or dv is None:
            continue
        lt = float(ld) * (7 if lead and "أسبوع" in text[lead] or lead and "week" in text[lead] else 1) if ld else default_lead
        rows.append(_cover_row(k, nm, float(q), float(dv) / days, float(bv) / bdays if bv is not None else None, lt,
                               float(uc) if uc is not None else None, adv.settings["safety_stock_pct"],
                               adv.settings.get("order_cover_days", 30)))
    return {"table": name, "item": key, "name": label, "stock": stock, "demand": cur, "demand_days": days,
            "base": base, "base_days": bdays, "lead": lead, "cost": cost, "rows": rows}


def _cover_row(key, name, on_hand: float, daily: float, base_daily: float | None, lead: float, unit_cost: float | None,
               safety: float, cover_after: float = 30) -> dict:
    """Days the stock lasts and when to order. The alert point is the lead time plus a safety margin, so an order
    placed then arrives while stock remains (lead 10 days -> order when 14 days are left). The suggested quantity
    makes stock last `cover_after` days once the order arrives."""
    import math
    cover = on_hand / daily if daily > 0 else None
    buffer = max(MIN_BUFFER_DAYS, lead * safety / 100)
    order_at = lead + buffer
    left_on_arrival = max(0.0, on_hand - daily * lead)
    order = daily * cover_after - left_on_arrival if daily > 0 else 0
    order = max(0, math.ceil(order / 10) * 10 if order >= 100 else math.ceil(order))
    return {"key": str(key), "name": str(name) if name not in (None, "") else None, "on_hand": on_hand, "daily": daily,
            "base_daily": base_daily, "cover": cover, "lead": lead, "order_at_days": order_at, "rop": daily * order_at,
            "left_on_arrival": left_on_arrival, "cover_after": cover_after,
            "order": order, "order_cost": order * unit_cost if unit_cost is not None else None,
            "status": None if cover is None else "late" if cover < lead else "order_now" if cover <= order_at else "ok"}


def stock_levels(adv: Advisor) -> list[dict]:
    """Every stock-on-hand set in the data with its days of cover per item. Either a stock table next to a sales
    (or issues) table with item, quantity and date, or one table that carries both the stock and the demand."""
    out = []
    r = adv.main_table()
    two = _stock_table(adv, r) if r is not None and r.item and r.quantity and r.date else None
    if two:
        st, s_item, s_qty = two
        lo, hi = adv.date_range(r.table, r.date)
        flt = [{"column": _col(r.date), "op": ">=", "value": (hi - timedelta(days=89)).isoformat()},
               {"column": _col(r.date), "op": "<", "value": (hi + timedelta(days=1)).isoformat()}]
        out_type, mv = _value(adv, "out_type"), _slot(adv, "movement_type")
        if out_type and mv and mv[0] == r.table:
            flt.append({"column": _col(mv[1]), "op": "=", "value": out_type})
        sold = adv.groups(r.table, r.item, "sum", _col(r.quantity), flt)
        lead, safety = adv.settings["lead_time_days"], adv.settings["safety_stock_pct"]
        out.append({"table": st, "item": s_item, "name": None, "stock": s_qty, "demand": r.quantity, "demand_days": 90,
                    "base": None, "base_days": None, "lead": None, "cost": None, "sales_table": r.table,
                    "rows": [_cover_row(k, None, float(q), (sold.get(k) or 0) / 90, None, lead, None, safety,
                                        adv.settings.get("order_cover_days", 30))
                             for k, q in adv.groups(st, s_item, "sum", _col(s_qty)).items()]})
    for name, t in adv.tables.items():
        if two and name == two[0]:
            continue
        got = _one_stock_table(adv, name, t)
        if got and got["rows"]:
            out.append(got)
    return out


def _stock_table(adv: Advisor, r: Roles):
    """(table, item column, quantity column) of a stock-on-hand table whose items match r.item values."""
    st, sq = _slot(adv, "stock_item"), _slot(adv, "stock_qty")
    if st and sq and st[0] == sq[0]:
        return st[0], st[1], sq[1]
    if not r.item:
        return None
    mine = {k for k in adv.groups(r.table, r.item, "count")}
    for name, other in adv.tables.items():
        if name == r.table or other.date and other.types.get(other.date) and not _has_expiry(adv, name):
            continue
        q = next((c for c in other.measures if other.roles.get(c) in ("quantity", "count")), None)
        for col in [c for c, t in other.types.items() if t == "text"]:
            vals = {k for k in adv.groups(name, col, "count")}
            if q and vals and len(vals & mine) >= 0.5 * len(vals):
                return name, col, q
    return None


def _has_expiry(adv: Advisor, table: str) -> bool:
    for t in adv.semantic["tables"]:
        if t["name"] == table:
            return any(c["type"] in ("date", "timestamp") and c.get("can_be_future") for c in t["columns"])
    return False


EXPIRY_WORDS = ("expir", "انتهاء", "صلاحي", "best before", "use by")


def expiry_risk(adv: Advisor, days: int = 90) -> list[Card]:
    for t in adv.semantic["tables"]:
        exp = next((c["name"] for c in t["columns"] if c["type"] in ("date", "timestamp") and any(
            w in (c["name"] + " " + c["display_name"]["ar"] + " " + c["display_name"]["en"]).lower() for w in EXPIRY_WORDS)), None)
        r = adv.tables[t["name"]]
        q = next((c for c in r.measures if r.roles.get(c) in ("quantity", "count")), None)
        cost = next((c for c in r.measures if r.roles.get(c) in ("cost", "price")), None)
        if not (exp and q):
            continue
        dates = [adv.date_range(x.table, x.date)[1] for x in adv.tables.values() if x.date and x.table != t["name"]]
        ref = max([d for d in dates if d] or [adv.date_range(t["name"], exp)[0]])
        flt = [{"column": _col(exp), "op": ">=", "value": ref.isoformat()},
               {"column": _col(exp), "op": "<", "value": (ref + timedelta(days=days)).isoformat()}]
        n = adv.scalar(t["name"], "count", None, flt)
        if not n:
            continue
        units = adv.scalar(t["name"], "sum", _col(q), flt)
        value = adv.scalar(t["name"], "sum", f"{_col(q)} * {_col(cost)}", flt) if cost else None
        tt = T(adv)
        return [Card(
            id=f"expiry:{t['name']}", tool="expiry_risk", priority=value or units or 0,
            title=tt("دفعات تنتهي صلاحيتها خلال {d} يوماً", "Batches expiring within {d} days", d=(days, "integer")),
            finding=tt("{n} دفعة ({u} وحدة) تنتهي بين {a} و{b}" + (" بقيمة {v} بالتكلفة." if value else "."),
                       "{n} batches ({u} units) expire between {a} and {b}" + (", worth {v} at cost." if value else "."),
                       n=(n, "integer"), u=(units or 0, "integer"), a=ref.isoformat(), b=(ref + timedelta(days=days)).isoformat(),
                       **({"v": (value, "money")} if value else {})),
            action=bi("قدّم هذه الدفعات في البيع أولاً، واعرضها بخصم تدريجي قبل انتهائها، وأوقف طلب الأصناف نفسها حتى تنفد.",
                      "Sell these batches first, discount them progressively before expiry, and pause reordering the same items."),
            impact={"value": value, "format": "money", "kind": "exact",
                    "text": tt("قيمة معرّضة للتلف: {v}", "Value at risk of expiring: {v}", v=(value, "money"))} if value else None,
            confidence="high", params={"days": days}, checks=["counts and sums: SQL = pandas"], tags=["inventory", "risk"])]
    return []


# ================================================================ churn


def churn_risk(adv: Advisor) -> list[Card]:
    by_plan = _items(adv, "churn_rate_by_plan")
    overall = (adv.metrics.get("churn_rate") or {}).get("value")
    flag, fee, plan = _slot(adv, "churn_flag"), _slot(adv, "fee"), _slot(adv, "plan")
    active = _value(adv, "active_value")
    if not (by_plan and overall and flag and fee and plan and active):
        return []
    risky = {p: v for p, v in by_plan.items() if v >= 1.25 * overall}
    if not risky:
        return []
    table = flag[0]
    at_risk = adv.scalar(table, "sum", _col(fee[1]),
                         [{"column": _col(flag[1]), "op": "=", "value": active},
                          {"column": _col(plan[1]), "op": "in", "value": list(risky)}])
    active_n = adv.scalar(table, "count", None, [{"column": _col(flag[1]), "op": "=", "value": active},
                                                {"column": _col(plan[1]), "op": "in", "value": list(risky)}])
    worst = max(risky, key=risky.get)
    t = T(adv)
    tickets = _items(adv, "tickets_by_churn")
    tk = ""
    if tickets and len(tickets) == 2:
        tk = t(" والعملاء الذين ألغوا فتحوا تذاكر دعم أكثر ({a} مقابل {b} في المتوسط).",
               " Customers who left opened more support tickets ({a} vs {b} on average).",
               a=(max(tickets.values()), "number"), b=(min(tickets.values()), "number"))
    return [Card(
        id="churn:plans", tool="churn_risk", priority=(at_risk or 0) * 12,
        title=bi("شرائح عالية الإلغاء", "High-churn segments"),
        finding=t("معدل الإلغاء في باقة «{p}» {v} مقابل {o} للجميع.{tk}",
                  "Churn on the «{p}» plan is {v} vs {o} overall.{tk}",
                  p=str(worst), v=(risky[worst], "percent"), o=(overall, "percent"), tk=tk or bi("", "")),
        action=t("تواصل استباقياً مع {n} عميلاً نشطاً في هذه الباقات: عرض ترقية أو خصم ولاء، وحل تذاكر الدعم المفتوحة أولاً.",
                 "Reach out to the {n} active customers on these plans: an upgrade or loyalty offer, and fix open support tickets first.",
                 n=(active_n or 0, "integer")),
        impact={"value": (at_risk or 0) * 12, "format": "money", "kind": "estimate",
                "text": t("إيراد شهري معرّض للخطر {m} (سنوياً {y}).", "Monthly revenue at risk {m} ({y} a year).",
                          m=(at_risk or 0, "money"), y=((at_risk or 0) * 12, "money"))},
        confidence="medium",
        table={"columns": [bi("الباقة", "Plan"), bi("معدل الإلغاء", "Churn rate")], "formats": [None, "percent"],
               "rows": [[p, v] for p, v in sorted(by_plan.items(), key=lambda kv: -kv[1])]},
        params={}, checks=["churn by plan from verified KPIs; revenue at risk: SQL = pandas"], tags=["retention"])]


# ================================================================ HR


def pay_equity(adv: Advisor) -> list[Card]:
    sal, gen, dep = _slot(adv, "salary"), _slot(adv, "gender"), _slot(adv, "department")
    if not (sal and gen and dep) or not (sal[0] == gen[0] == dep[0]):
        return []
    table = sal[0]
    rows = []
    for d in adv.groups(table, dep[1], "count"):
        g = adv.groups(table, gen[1], "avg", _col(sal[1]), [{"column": _col(dep[1]), "op": "=", "value": d}])
        n = adv.groups(table, gen[1], "count", None, [{"column": _col(dep[1]), "op": "=", "value": d}])
        g = {k: v for k, v in g.items() if n.get(k, 0) >= 5}
        if len(g) == 2:
            (a, va), (b, vb) = sorted(g.items(), key=lambda kv: -kv[1])
            rows.append((d, a, va, b, vb, (va - vb) / va * 100))
    gaps = [x for x in rows if x[5] >= MATERIAL_GAP * 100]
    if not gaps:
        return []
    gaps.sort(key=lambda x: -x[5])
    k = gaps[0]
    t = T(adv)
    return [Card(
        id="hr:pay_equity", tool="pay_equity", priority=k[5],
        title=bi("فجوة رواتب داخل القسم نفسه", "Pay gap within the same department"),
        finding=t("في قسم «{d}» متوسط راتب «{a}» {va} مقابل {vb} لـ«{b}»، بفارق {g}.",
                  "In «{d}», «{a}» average {va} vs {vb} for «{b}», a {g} gap.",
                  d=str(k[0]), a=str(k[1]), va=(k[2], "money"), b=str(k[3]), vb=(k[4], "money"), g=(k[5], "percent")),
        action=bi("راجع الرواتب في هذه الأقسام مع المسمى والخبرة والتقييم؛ إن بقي الفرق بلا مبرر فضع خطة تصحيح تدريجية.",
                  "Review these salaries against job title, experience and rating; if the gap remains unexplained, plan a gradual correction."),
        confidence="medium",
        table={"columns": [bi("القسم", "Department"), bi("الأعلى", "Higher"), bi("متوسطه", "Average"), bi("الأدنى", "Lower"),
                           bi("متوسطه", "Average"), bi("الفجوة %", "Gap %")],
               "formats": [None, None, "money", None, "money", "percent"], "rows": [list(x) for x in gaps]},
        params={}, checks=["average salary by gender in each department: SQL = pandas"], tags=["hr"])]


def attrition_hotspots(adv: Advisor) -> list[Card]:
    st, dep = _slot(adv, "status"), _slot(adv, "department")
    left = _value(adv, "left_status")
    if not (st and dep and left) or st[0] != dep[0]:
        return []
    table = st[0]
    total = adv.groups(table, dep[1], "count")
    gone = adv.groups(table, dep[1], "count", None, [{"column": _col(st[1]), "op": "=", "value": left}])
    rates = {d: share(gone.get(d, 0), n) for d, n in total.items() if n >= 10}
    if len(rates) < 3:
        return []
    overall = share(sum(gone.values()), sum(total.values()))
    worst = max(rates, key=rates.get)
    if rates[worst] < 1.3 * overall:
        return []
    t = T(adv)
    return [Card(
        id="hr:attrition", tool="attrition_hotspots", priority=rates[worst],
        title=bi("أقسام يرتفع فيها ترك العمل", "Departments with high attrition"),
        finding=t("ترك العمل في «{d}» {v} مقابل {o} للشركة.", "Attrition in «{d}» is {v} vs {o} company-wide.",
                  d=str(worst), v=(rates[worst], "percent"), o=(overall, "percent")),
        action=bi("أجرِ مقابلات خروج ومسح رضا في هذا القسم، وراجع الرواتب وعبء العمل والإدارة المباشرة فيه.",
                  "Run exit interviews and a satisfaction survey in this department, and review its pay, workload and management."),
        confidence="medium",
        table={"columns": [bi("القسم", "Department"), bi("معدل الترك", "Attrition")], "formats": [None, "percent"],
               "rows": [[d, v] for d, v in sorted(rates.items(), key=lambda kv: -kv[1])]},
        params={}, checks=["counts per department: SQL = pandas"], tags=["hr", "retention"])]


# ================================================================ real estate


def rent_benchmark(adv: Advisor) -> list[Card]:
    rent, city, typ, status = _slot(adv, "rent"), _slot(adv, "city"), _slot(adv, "unit_type"), _slot(adv, "status")
    active = _value(adv, "active_status")
    if not (rent and city and typ):
        return []
    table = rent[0]
    df = adv.frame(table, [rent[1], city[1], typ[1]] + ([status[1]] if status else []))
    df = df.dropna(subset=[rent[1], city[1], typ[1]])
    med = df.groupby([city[1], typ[1]])[rent[1]].transform("median")
    cnt = df.groupby([city[1], typ[1]])[rent[1]].transform("count")
    low = df[(df[rent[1]] < 0.85 * med) & (cnt >= 5)]
    if active and status:
        low = low[low[status[1]] == active]
    if low.empty:
        return []
    # the same medians recomputed in SQL as an independent check
    from app.engine.db import clean_view, qi
    sql = {(a, b): m for a, b, m in adv.con.execute(
        f"SELECT {qi(city[1])}, {qi(typ[1])}, median({qi(rent[1])}) FROM {qi(clean_view(table))} "
        f"WHERE {qi(rent[1])} IS NOT NULL GROUP BY 1, 2").fetchall()}
    gpd = df.groupby([city[1], typ[1]])[rent[1]].median().to_dict()
    if any(abs(sql.get(k, -1) - v) > 1e-6 for k, v in gpd.items()):
        return []
    uplift = float((med[low.index] - low[rent[1]]).sum())
    t = T(adv)
    return [Card(
        id="re:underpriced", tool="rent_benchmark", priority=uplift * 12,
        title=t("{n} عقداً بإيجار أقل من مثيلاته بأكثر من 15%", "{n} contracts rented 15%+ below similar units", n=(len(low), "integer")),
        finding=t("مقارنة بوسيط الإيجار لنفس المدينة ونوع الوحدة، الفرق الشهري مجتمعاً {v}.",
                  "Against the median rent for the same city and unit type, the monthly gap adds up to {v}.", v=(uplift, "money")),
        action=bi("عند تجديد هذه العقود ارفع الإيجار تدريجياً نحو وسيط السوق المحلي، مع مراعاة حالة الوحدة ومدة بقاء المستأجر.",
                  "At renewal, raise these rents gradually towards the local median, taking the unit's condition and the tenant's tenure into account."),
        impact={"value": uplift * 12, "format": "money", "kind": "estimate",
                "text": t("لو وصلت للوسيط: {y} سنوياً.", "If brought to the median: {y} a year.", y=(uplift * 12, "money"))},
        confidence="medium",
        table={"columns": [_display(adv, table, city[1]), _display(adv, table, typ[1]), bi("الإيجار", "Rent"), bi("الوسيط", "Median")],
               "formats": [None, None, "money", "money"],
               "rows": [[row[city[1]], row[typ[1]], row[rent[1]], float(med[i])] for i, row in low.head(TOP * 2).iterrows()]},
        params={}, checks=["medians per city and unit type: SQL = pandas"], tags=["pricing"])]


# ================================================================ logistics


def carrier_choice(adv: Advisor) -> list[Card]:
    ckg, ontime = _items(adv, "cost_per_kg_by_carrier"), _items(adv, "on_time_rate_by_carrier")
    w, car = _slot(adv, "weight"), _slot(adv, "carrier")
    if not (ckg and ontime and w and car) or len(ckg) < 2:
        return []
    weight = adv.groups(w[0], car[1], "sum", _col(w[1]))
    best = min(ckg, key=lambda c: (ckg[c], -ontime.get(c, 0)))
    worst = max(ckg, key=ckg.get)
    if worst == best or ontime.get(best, 0) < ontime.get(worst, 0) - 5:
        return []
    saving = weight.get(worst, 0) * (ckg[worst] - ckg[best]) * 0.5
    t = T(adv)
    return [Card(
        id="log:carriers", tool="carrier_choice", priority=saving,
        title=bi("توزيع الشحنات على شركات الشحن", "Carrier mix"),
        finding=t("تكلفة الكيلوغرام لدى «{w}» {a} مقابل {b} لدى «{c}»، والالتزام بالموعد {oa} مقابل {ob}.",
                  "Cost per kg with «{w}» is {a} vs {b} with «{c}»; on-time delivery {oa} vs {ob}.",
                  w=str(worst), a=(ckg[worst], "money"), c=str(best), b=(ckg[best], "money"),
                  oa=(ontime.get(worst, 0), "percent"), ob=(ontime.get(best, 0), "percent")),
        action=t("حوّل نصف شحنات «{w}» إلى «{c}» تدريجياً، وراقب الالتزام بالموعد لكل منطقة.",
                 "Shift half of «{w}»'s shipments to «{c}» gradually, and watch on-time delivery per region.", w=str(worst), c=str(best)),
        impact={"value": saving, "format": "money", "kind": "estimate",
                "text": t("توفير تقديري على حجم فترة البيانات: {v}", "Estimated saving on the data period's volume: {v}", v=(saving, "money"))},
        confidence="medium",
        table={"columns": [bi("الشركة", "Carrier"), bi("تكلفة الكيلو", "Cost per kg"), bi("في الموعد", "On time")],
               "formats": [None, "money", "percent"], "rows": [[c, ckg[c], ontime.get(c)] for c in sorted(ckg, key=ckg.get)]},
        params={}, checks=["cost per kg and on-time rate per carrier from verified KPIs"], tags=["cost"])]


# ================================================================ education


def weak_subjects(adv: Advisor) -> list[Card]:
    rates = _items(adv, "pass_rate_by_subject")
    overall = (adv.metrics.get("pass_rate") or {}).get("value")
    if not rates or overall is None:
        return []
    weak = {s: v for s, v in rates.items() if v < overall - 5}
    if not weak:
        return []
    s = min(weak, key=weak.get)
    t = T(adv)
    score, att = _slot(adv, "score"), _slot(adv, "attendance")
    extra = bi("", "")
    if score and att and score[0] == att[0]:
        hi = adv.scalar(score[0], "avg", _col(score[1]), [{"column": _col(att[1]), "op": ">=", "value": 90}])
        lo = adv.scalar(score[0], "avg", _col(score[1]), [{"column": _col(att[1]), "op": "<", "value": 90}])
        if hi and lo:
            extra = t(" ومتوسط درجات من حضورهم 90% فأكثر {a} مقابل {b} لمن هم دون ذلك (ارتباط لا يثبت السبب).",
                      " Students with 90%+ attendance average {a} vs {b} for the rest (an association, not proof of cause).",
                      a=(hi, "number"), b=(lo, "number"))
    return [Card(
        id="edu:weak_subjects", tool="weak_subjects", priority=overall - weak[s],
        title=bi("مواد تحتاج دعماً", "Subjects that need support"),
        finding=t("نسبة النجاح في «{s}» {v} مقابل {o} في كل المواد.{x}", "The pass rate in «{s}» is {v} vs {o} across subjects.{x}",
                  s=str(s), v=(weak[s], "percent"), o=(overall, "percent"), x=extra),
        action=bi("خصص حصص تقوية وتقييماً تشخيصياً مبكراً لهذه المواد، وتابع الطلاب منخفضي الحضور.",
                  "Add remedial sessions and early diagnostic tests for these subjects, and follow up students with low attendance."),
        confidence="medium",
        table={"columns": [bi("المادة", "Subject"), bi("نسبة النجاح", "Pass rate")], "formats": [None, "percent"],
               "rows": [[k, v] for k, v in sorted(rates.items(), key=lambda kv: kv[1])]},
        params={}, checks=["pass rate by subject from verified KPIs; averages: SQL = pandas"], tags=["education"])]


# ================================================================ finance


def expense_watch(adv: Advisor, r: Roles) -> list[Card]:
    from app.advisor.tools import trends
    acc, typ = _slot(adv, "account"), _slot(adv, "entry_type")
    exp = _value(adv, "expense_type")
    if not (acc and typ and exp) or acc[0] != r.table:
        return []
    # trends of expense accounts only
    sub = Roles(**{**r.__dict__, "item": acc[1]})
    by_acc = _items(adv, "expenses_by_account")
    if not by_acc:
        return []
    total = sum(by_acc.values())
    top = max(by_acc, key=by_acc.get)
    t = T(adv)
    cut = by_acc[top] * 0.10
    cards = [Card(
        id="fin:top_expense", tool="expense_watch", priority=cut,
        title=bi("أكبر بنود المصروفات", "Largest expense items"),
        finding=t("«{a}» وحده {s} من المصروفات ({v}).", "«{a}» alone is {s} of expenses ({v}).",
                  a=str(top), s=(share(by_acc[top], total), "percent"), v=(by_acc[top], "money")),
        action=t("ابدأ التوفير من «{a}»: مراجعة العقود والموردين والاستهلاك؛ خفض 10% فقط يوفّر {c}.",
                 "Start saving with «{a}»: review contracts, suppliers and usage; a 10% cut alone saves {c}.", a=str(top), c=(cut, "money")),
        impact={"value": cut, "format": "money", "kind": "scenario",
                "text": t("خفض 10%: {c}", "A 10% cut: {c}", c=(cut, "money"))},
        confidence="medium",
        table={"columns": [bi("الحساب", "Account"), bi("المبلغ", "Amount"), bi("الحصة", "Share")], "formats": [None, "money", "percent"],
               "rows": [[k, v, share(v, total)] for k, v in sorted(by_acc.items(), key=lambda kv: -kv[1])]},
        params={}, checks=["expenses by account from verified KPIs"], tags=["cost"])]
    _ = sub
    return cards


# ================================================================ menu engineering


def menu_engineering(adv: Advisor, r: Roles) -> list[Card]:
    """Popularity x unit margin: stars (keep), plowhorses (re-price), puzzles (promote), dogs (drop)."""
    if not (r.item and r.quantity and r.cost and (r.price or r.revenue)):
        return []
    units = adv.groups(r.table, r.item, "sum", _col(r.quantity))
    rev = adv.groups(r.table, r.item, "sum", r.revenue_expr())
    cost = adv.groups(r.table, r.item, "sum", f"{_col(r.quantity)} * {_col(r.cost)}")
    if not 4 <= len(units) <= 80:
        return []
    cm = {k: (rev[k] - cost[k]) / units[k] for k in units if units[k]}
    pop = {k: units[k] / sum(units.values()) for k in cm}
    pop_line = 0.7 / len(cm)        # classic menu engineering: 70% of an equal share
    cm_line = sum(rev[k] - cost[k] for k in cm) / sum(units[k] for k in cm)
    cls = {}
    for k in cm:
        hp, hm = pop[k] >= pop_line, cm[k] >= cm_line
        cls[k] = "star" if hp and hm else "plowhorse" if hp else "puzzle" if hm else "dog"
    names = {"star": bi("نجوم", "Stars"), "plowhorse": bi("رائجة ضعيفة الربح", "Plowhorses"),
             "puzzle": bi("مربحة قليلة الطلب", "Puzzles"), "dog": bi("ضعيفة", "Dogs")}
    t = T(adv)
    count = {c: sum(1 for v in cls.values() if v == c) for c in names}
    puzzles = sorted((k for k in cls if cls[k] == "puzzle"), key=lambda k: -cm[k])
    horses = sorted((k for k in cls if cls[k] == "plowhorse"), key=lambda k: -pop[k])
    return [Card(
        id=f"menu:{r.table}", tool="menu_engineering", priority=0.45,
        title=bi("هندسة القائمة: الشعبية × الربح", "Menu engineering: popularity × profit"),
        finding=t("{s} نجوم، {h} رائجة ضعيفة الربح، {p} مربحة قليلة الطلب، {d} ضعيفة.",
                  "{s} stars, {h} plowhorses, {p} puzzles, {d} dogs.",
                  s=(count["star"], "integer"), h=(count["plowhorse"], "integer"), p=(count["puzzle"], "integer"), d=(count["dog"], "integer")),
        action=t("روّج للأصناف المربحة قليلة الطلب ({p})، وارفع سعر الرائجة ضعيفة الربح قليلاً ({h})، وراجع الضعيفة لإلغائها.",
                 "Promote the profitable slow items ({p}), nudge up the price of popular low-profit items ({h}), and review the dogs for removal.",
                 p=bi("، ".join(map(str, puzzles[:3])) or "—", ", ".join(map(str, puzzles[:3])) or "—"),
                 h=bi("، ".join(map(str, horses[:3])) or "—", ", ".join(map(str, horses[:3])) or "—")),
        confidence="high",
        table={"columns": [bi("الصنف", "Item"), bi("الفئة", "Class"), bi("حصة الطلب", "Popularity"), bi("ربح الوحدة", "Profit per unit")],
               "formats": [None, None, "percent", "money"],
               "rows": [[k, names[cls[k]], pop[k] * 100, cm[k]] for k in sorted(cm, key=lambda k: (list(names).index(cls[k]), -pop[k]))]},
        params={"table": r.table}, checks=["units, revenue and cost per item: SQL = pandas"], tags=["pricing", "portfolio"])]
