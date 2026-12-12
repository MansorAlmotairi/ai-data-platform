"""General analysis tools of the advisor. Each returns a list of Cards (possibly empty when the data does
not support the analysis). Base aggregates go through Advisor.compute (SQL + pandas, verified); the
decision arithmetic on top (shares, gaps, break-even, scenarios) is plain, exact Python."""

from __future__ import annotations

import math
from datetime import date, timedelta
from itertools import combinations

import pandas as pd

from app.advisor.core import Advisor, AdvisorError, Card, Roles, T, bi, nice_price, pct_change, share
from app.engine.db import clean_view, qi

TOP = 10
COMPARABLE_SLOTS = ("store", "warehouse", "region", "city")  # branches / places: comparable by nature
MATERIAL_GAP = 0.10
MIN_DISCOUNT = 5.0    # an "offer" below 5% off is not noticed by customers   # a group must be at least 10% away from the median to be called a gap


def _col(c: str) -> str:
    return "{" + c + "}"


def _money_expr(r: Roles) -> tuple[str | None, str]:
    """(expression, format) of the main value of a table: revenue/amount, else quantity, else row count."""
    e = r.revenue_expr()
    if e:
        return e, "money"
    if r.quantity:
        return _col(r.quantity), "integer"
    return None, "integer"


def _value_groups(adv: Advisor, r: Roles, by: str, filters=None) -> tuple[dict, str]:
    expr, fmt = _money_expr(r)
    g = adv.groups(r.table, by, "sum" if expr else "count", expr, filters)
    return g, fmt


# ============================================================ concentration


def concentration(adv: Advisor, r: Roles, by: str | None = None) -> list[Card]:
    by = by or r.item or r.category
    if not adv.groupable(r, by):
        return []
    g, fmt = _value_groups(adv, r, by)
    if len(g) < 8:
        return []
    items = sorted(g.items(), key=lambda kv: -(kv[1] or 0))
    total = sum(v for _, v in items if v)
    if not total or total <= 0:
        return []
    k = max(1, round(len(items) * 0.2))
    top_share = share(sum(v for _, v in items[:k]), total)
    tail = [(n, v) for n, v in items if share(v or 0, total) < 1]
    t = T(adv)
    col = adv.semantic and _display(adv, r.table, by)
    card = Card(
        id=f"concentration:{r.table}:{by}", tool="concentration", priority=0.5,
        title=t("أين تتركز النتائج: {c}", "Where results concentrate: {c}", c=col),
        finding=t("أعلى {k} من أصل {n} ({p} منها) تحقق {s} من الإجمالي، بينما {m} عنصراً يحقق كل منها أقل من 1%.",
                  "The top {k} of {n} ({p} of them) bring {s} of the total, while {m} items each bring under 1%.",
                  k=(k, "integer"), n=(len(items), "integer"), p=(20, "percent"), s=(top_share, "percent"),
                  m=(len(tail), "integer")),
        action=(t("احمِ توفر العناصر الأعلى (مخزون، وظهور، وجودة)، وراجع العناصر الضعيفة: إلغاؤها أو ربطها بعناصر رائجة في عروض.",
                  "Protect the availability of the top items (stock, visibility, quality) and review the weak tail: "
                  "drop them or pair them with popular items in offers.") if adv.sales_table() is not None else
                t("أعطِ العناصر الأعلى الأولوية في الموارد والمتابعة والجودة، وراجع جدوى العناصر الصغيرة جداً.",
                  "Give the top items priority in resources, follow-up and quality, and review whether the very small ones are worth keeping.")),
        confidence="high",
        table=_table(adv, r, by, items[:TOP], fmt, total),
        params={"table": r.table, "by": by}, checks=["groups: SQL = pandas, groups add up to the total"],
        tags=["portfolio"])
    return [card]


def _display(adv: Advisor, table: str, col: str) -> dict:
    for t in adv.semantic["tables"]:
        if t["name"] == table:
            for c in t["columns"]:
                if c["name"] == col:
                    return c["display_name"]
    return bi(col, col)


def _table(adv: Advisor, r: Roles, by: str, items, fmt: str, total=None) -> dict:
    cols = [_display(adv, r.table, by), bi("القيمة", "Value")] + ([bi("الحصة", "Share")] if total else [])
    rows = [[str(k), v, *([share(v, total)] if total else [])] for k, v in items]
    return {"columns": cols, "rows": rows, "formats": [None, fmt, "percent"]}


# ============================================================ performance gaps


def performance_gaps(adv: Advisor, r: Roles, by: str | None = None, agg: str = "sum", expr: str | None = None,
                     better: str = "higher", fmt: str | None = None, label: dict | None = None) -> list[Card]:
    if by is None:
        # only comparable units (branches, stores, cities, regions, warehouses) are compared on totals;
        # departments / categories differ by nature, so a lower total there is not a weakness
        units = {tuple(v) for k, v in adv.plan["bindings"]["columns"].items() if k in COMPARABLE_SLOTS}
        by = r.location if r.location and (r.roles.get(r.location) == "geo" or (r.table, r.location) in units) else None
    if not adv.groupable(r, by):
        return []
    if expr is None and agg == "sum":
        g, fmt0 = _value_groups(adv, r, by)
    else:
        g = adv.groups(r.table, by, agg, expr)
        fmt0 = "number"
    fmt = fmt or fmt0
    sizes = adv.groups(r.table, by, "count")
    g = {k: v for k, v in g.items() if v is not None and sizes.get(k, 0) >= adv.settings["min_group_rows"]}
    if len(g) < 3:
        return []
    vals = sorted(g.values())
    med = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
    worse = {k: v for k, v in g.items() if (v < med if better == "higher" else v > med)}
    if not worse or not med:
        return []
    worst = min(worse, key=worse.get) if better == "higher" else max(worse, key=worse.get)
    gap = abs(med - g[worst])
    if gap < abs(med) * MATERIAL_GAP:  # differences of a few percent are noise, not a recommendation
        return []
    t = T(adv)
    name = label or _display(adv, r.table, by)
    additive = agg in ("sum", "count")
    potential = sum(abs(med - v) for v in worse.values()) if additive else None
    best = max(g, key=g.get) if better == "higher" else min(g, key=g.get)
    card = Card(
        id=f"gaps:{r.table}:{by}:{agg}:{expr}", tool="performance_gaps",
        priority=potential or gap,
        title=t("فجوة أداء حسب {c}", "Performance gap by {c}", c=name),
        finding=t("«{w}» هو الأضعف بقيمة {v} مقابل الوسيط {m} (الأفضل «{b}» بقيمة {bv}). {n} من أصل {all} دون الوسيط.",
                  "«{w}» is the weakest at {v} vs a median of {m} (best: «{b}» at {bv}). {n} of {all} are below the median.",
                  w=str(worst), v=(g[worst], fmt), m=(med, fmt), b=str(best), bv=(g[best], fmt),
                  n=(len(worse), "integer"), all=(len(g), "integer")),
        action=t("قارن «{w}» بـ«{b}»: ما الذي يختلف (الموقع، العاملون، التشكيلة، الأسعار، الأوقات)؟ ثم انقل الممارسات الناجحة وحدد هدفاً بالوصول إلى الوسيط.",
                 "Compare «{w}» with «{b}»: what differs (location, staff, assortment, prices, hours)? Copy what works and set the median as the target.",
                 w=str(worst), b=str(best)),
        impact=({"value": potential, "format": fmt, "kind": "estimate",
                 "text": t("لو وصل كل من هم دون الوسيط إلى الوسيط: {p} إضافية.",
                           "If everyone below the median reached it: {p} more.", p=(potential, fmt))} if potential else None),
        confidence="medium",
        table={"columns": [name, bi("القيمة", "Value")], "formats": [None, fmt],
               "rows": [[str(k), v] for k, v in sorted(g.items(), key=lambda kv: kv[1], reverse=(better == "higher"))]},
        params={"table": r.table, "by": by, "agg": agg, "expr": expr, "better": better},
        checks=["groups: SQL = pandas"], tags=["performance"])
    return [card]


# ================================================================== trends


def trends(adv: Advisor, r: Roles, by: str | None = None) -> list[Card]:
    by = by or r.item or r.category
    if not r.date or not adv.groupable(r, by):
        return []
    lo, hi = adv.date_range(r.table, r.date)
    if not lo:
        return []
    n = int(adv.settings["trend_months"])
    end = date(hi.year, hi.month, 1) - timedelta(days=1) if hi.day < 28 else hi  # last complete month
    recent_start = _month_shift(end, -n + 1)
    prev_start = _month_shift(end, -2 * n + 1)
    if prev_start < date(lo.year, lo.month, 1):
        return []
    f = lambda a, b: [{"column": _col(r.date), "op": ">=", "value": a.isoformat()},  # noqa: E731
                      {"column": _col(r.date), "op": "<", "value": b.isoformat()}]
    after_end = end + timedelta(days=1)
    rec, fmt = _value_groups(adv, r, by, f(recent_start, after_end))
    prev, _ = _value_groups(adv, r, by, f(prev_start, recent_start))
    total = sum(v for v in prev.values() if v) or 1
    moves = []
    for k in set(rec) | set(prev):
        a, b = rec.get(k) or 0, prev.get(k) or 0
        if share(max(a, b), total) >= 1 and b:
            moves.append((k, a, b, pct_change(a, b)))
    if len(moves) < 3:
        return []
    moves.sort(key=lambda x: x[3])
    down, up = [m for m in moves if m[3] <= -15][:3], [m for m in reversed(moves) if m[3] >= 15][:3]
    t = T(adv)
    name = _display(adv, r.table, by)
    period = t("آخر {n} أشهر حتى {e} مقارنة بالـ{n} التي قبلها", "last {n} months to {e} vs the {n} before",
               n=(n, "integer"), e=end.isoformat()[:7])
    cards = []
    if down:
        k, a, b, ch = down[0]
        cards.append(Card(
            id=f"trend_down:{r.table}:{by}", tool="trends", priority=abs(b - a),
            title=t("تراجع ملحوظ: {c}", "Clear decline: {c}", c=name),
            finding=t("«{k}» تراجع من {b} إلى {a} ({ch}) — {p}.", "«{k}» fell from {b} to {a} ({ch}) — {p}.",
                      k=str(k), b=(b, fmt), a=(a, fmt), ch=(ch, "change"), p=period),
            action=t("افحص سبب التراجع في «{k}» (التوفر، السعر، المنافسة، الجودة) قبل أي خصم، ثم جرّب عرضاً قصيراً وقِس أثره.",
                     "Check why «{k}» fell (availability, price, competition, quality) before discounting, then test a short offer and measure it.",
                     k=str(k)),
            impact={"value": b - a, "format": fmt, "kind": "exact",
                    "text": t("المفقود مقارنة بالفترة السابقة: {v}", "Lost vs the previous period: {v}", v=(b - a, fmt))},
            confidence="medium",
            table={"columns": [name, bi("السابق", "Before"), bi("الأخير", "Recent"), bi("التغير %", "Change %")],
                   "formats": [None, fmt, fmt, "change"], "rows": [[str(x[0]), x[2], x[1], x[3]] for x in down]},
            params={"table": r.table, "by": by}, checks=["two windows, each SQL = pandas"], tags=["trend"]))
    if up:
        k, a, b, ch = up[0]
        cards.append(Card(
            id=f"trend_up:{r.table}:{by}", tool="trends", priority=(a - b) * 0.5,
            title=t("نمو يستحق الاستثمار: {c}", "Growth worth backing: {c}", c=name),
            finding=t("«{k}» نما من {b} إلى {a} ({ch}) — {p}.", "«{k}» grew from {b} to {a} ({ch}) — {p}.",
                      k=str(k), b=(b, fmt), a=(a, fmt), ch=(ch, "change"), p=period),
            action=t("تأكد من توفر «{k}» دائماً وزد ظهوره، فنفاد العنصر النامي خسارة مباشرة.",
                     "Keep «{k}» always available and more visible: running out of a growing item is a direct loss.", k=str(k)),
            confidence="medium",
            table={"columns": [name, bi("السابق", "Before"), bi("الأخير", "Recent"), bi("التغير %", "Change %")],
                   "formats": [None, fmt, fmt, "change"], "rows": [[str(x[0]), x[2], x[1], x[3]] for x in up]},
            params={"table": r.table, "by": by}, checks=["two windows, each SQL = pandas"], tags=["trend"]))
    return cards


def _month_shift(d: date, months: int) -> date:
    idx = d.year * 12 + d.month - 1 + months
    return date(idx // 12, idx % 12 + 1, 1)


# ============================================================ time patterns


WEEKDAYS_AR = {"1": "الإثنين", "2": "الثلاثاء", "3": "الأربعاء", "4": "الخميس", "5": "الجمعة", "6": "السبت", "7": "الأحد"}


def weekday_name(key: str, lang: str) -> str:
    num, _, en = str(key).partition(" ")
    return WEEKDAYS_AR.get(num, en) if lang == "ar" else en


def time_patterns(adv: Advisor, r: Roles) -> list[Card]:
    if not r.date:
        return []
    expr, fmt = _money_expr(r)
    agg = "sum" if expr else "count"
    wd = adv.series(r.table, r.date, "weekday", agg, expr)
    if len(wd) < 7:
        return []
    if max(wd.values()) < 1.25 * max(1e-9, min(wd.values())):  # days are alike: nothing to act on
        wd = None
    if wd is None and not r.timestamp:
        return []
    t = T(adv)
    cards = []
    if wd is None:
        wd_all = adv.series(r.table, r.date, "weekday", agg, expr)
        total = sum(wd_all.values())
    else:
        total = sum(wd.values())
        peak, low = max(wd, key=wd.get), min(wd, key=wd.get)
        ratio = wd[peak] / wd[low] if wd[low] else None
    cards += [] if wd is None else [Card(
        id=f"weekday:{r.table}", tool="time_patterns", priority=0.4,
        title=bi("أيام الذروة والركود", "Busy and quiet days"),
        finding=t("{p} هو الأعلى ({ps} من الإجمالي) و{l} هو الأدنى ({ls})؛ الفرق {x} ضعفاً.",
                  "{p} is the busiest ({ps} of the total) and {l} the quietest ({ls}): {x} times apart.",
                  p=bi(weekday_name(peak, "ar"), weekday_name(peak, "en")), ps=(share(wd[peak], total), "percent"),
                  l=bi(weekday_name(low, "ar"), weekday_name(low, "en")), ls=(share(wd[low], total), "percent"),
                  x=(ratio or 0, "number")),
        action=(t("رتّب أعداد العاملين حسب اليوم، واستخدم أيام الركود ({l}) لعروض قصيرة تجذب العملاء بدل خصم أيام الذروة.",
                  "Staff by day, and use quiet days ({l}) for short offers that bring customers in, instead of discounting busy days.",
                  l=bi(weekday_name(low, "ar"), weekday_name(low, "en"))) if adv.sales_table() is not None else
                t("وزّع العاملين والمواعيد حسب اليوم: عزّز الجاهزية في {p}، وانقل ما يمكن تأجيله إلى {l}.",
                  "Plan staff and bookings by day: be fully ready on {p} and move what can wait to {l}.",
                  p=bi(weekday_name(peak, "ar"), weekday_name(peak, "en")), l=bi(weekday_name(low, "ar"), weekday_name(low, "en")))),
        confidence="high",
        table={"columns": [bi("اليوم", "Day"), bi("القيمة", "Value"), bi("الحصة", "Share")], "formats": [None, fmt, "percent"],
               "rows": [[weekday_name(k, "ar") + " / " + weekday_name(k, "en"), v, share(v, total)] for k, v in sorted(wd.items())]},
        params={"table": r.table}, checks=["weekday groups: SQL = pandas, add up to the total"], tags=["timing", "staffing"])]
    if r.timestamp:
        hr = adv.series(r.table, r.date, "hour", agg, expr)
        top3 = sorted(hr.values(), reverse=True)[:3]
        if len(hr) >= 4 and sum(top3) / max(1e-9, sum(hr.values())) >= 1.5 * 3 / len(hr):
            top = sorted(hr, key=hr.get, reverse=True)[:3]
            cards.append(Card(
                id=f"hour:{r.table}", tool="time_patterns", priority=0.35,
                title=bi("ساعات الذروة", "Peak hours"),
                finding=t("أعلى ثلاث ساعات ({h}) تحقق {s} من الإجمالي.", "The three busiest hours ({h}) bring {s} of the total.",
                          h=", ".join(f"{h}:00" for h in sorted(top)), s=(share(sum(hr[h] for h in top), total), "percent")),
                action=bi("عزّز الجاهزية في هذه الساعات (العاملون والتجهيز المسبق)، وخففها في الساعات الهادئة.",
                          "Be fully staffed and prepared in these hours, and lean in the quiet ones."),
                confidence="high",
                table={"columns": [bi("الساعة", "Hour"), bi("القيمة", "Value"), bi("الحصة", "Share")], "formats": [None, fmt, "percent"],
                       "rows": [[f"{k}:00", v, share(v, total)] for k, v in sorted(hr.items())]},
                params={"table": r.table}, checks=["hour groups: SQL = pandas"], tags=["timing", "staffing"]))
    return cards


# ============================================================== margins


def margins(adv: Advisor, r: Roles) -> list[Card]:
    if not (r.item and r.quantity and r.cost and (r.price or r.revenue)):
        return []
    q, c = _col(r.quantity), _col(r.cost)
    rev = r.revenue_expr()
    revenue = adv.groups(r.table, r.item, "sum", rev)
    cost = adv.groups(r.table, r.item, "sum", f"{q} * {c}")
    units = adv.groups(r.table, r.item, "sum", q)
    from app.targets import margin_lookup
    mfor = margin_lookup(adv, r)
    m = adv.settings["target_margin_pct"]
    rows = []
    for k in revenue:
        if not revenue[k] or not units.get(k):
            continue
        mg = (revenue[k] - cost[k]) / revenue[k] * 100
        price = revenue[k] / units[k]
        unit_cost = cost[k] / units[k]
        target = unit_cost / (1 - mfor(k) / 100)    # each product's own target margin (Targets page)
        rows.append((k, revenue[k], mg, price, unit_cost, target, units[k], mfor(k)))
    if not rows:
        return []
    t = T(adv)
    loss = [x for x in rows if x[2] < 0]
    low = [x for x in rows if 0 <= x[2] < x[7]]
    if len({x[7] for x in rows}) > 1:
        m = min(x[7] for x in low) if low else m   # per-product targets: the title quotes the lowest one involved
    cards = []
    for kind, group in (("loss", loss), ("low", low)):
        if not group:
            continue
        group.sort(key=lambda x: x[2])
        gain = sum((x[5] - x[3]) * x[6] for x in group)  # same volume at the target price
        k = group[0]
        cards.append(Card(
            id=f"margin_{kind}:{r.table}", tool="margins", priority=gain,
            title=t("منتجات تُباع بخسارة" if kind == "loss" else "منتجات هامشها دون {m}",
                    "Products sold at a loss" if kind == "loss" else "Products below a {m} margin", m=(m, "percent")),
            finding=t("{n} منتجاً؛ أسوؤها «{k}» بهامش {g} (متوسط سعر البيع {p} مقابل تكلفة {c}).",
                      "{n} products; the worst is «{k}» at a {g} margin (average price {p} vs cost {c}).",
                      n=(len(group), "integer"), k=str(k[0]), g=(k[2], "percent"), p=(k[3], "money"), c=(k[4], "money")),
            action=t("ارفع سعر «{k}» إلى {tp} على الأقل لتحقيق هامش {m}، أو فاوض المورد على التكلفة، أو أوقف الخصم عليه.",
                     "Raise «{k}» to at least {tp} for a {m} margin, negotiate its cost, or stop discounting it.",
                     k=str(k[0]), tp=(k[5], "money"), m=(m, "percent")),
            impact={"value": gain, "format": "money", "kind": "estimate",
                    "text": t("لو بيعت الكميات نفسها بأسعار الهامش المستهدف: {v} ربحاً إضافياً.",
                              "At the target-margin prices and the same volumes: {v} more profit.", v=(gain, "money"))},
            confidence="high" if kind == "loss" else "medium",
            assumptions=[{"key": "target_margin_pct", "label": bi("الهامش المستهدف", "Target margin"), "value": m,
                          "unit": "%", "min": 1, "max": 80, "step": 1}],
            table={"columns": [bi("المنتج", "Product"), bi("الهامش %", "Margin %"), bi("متوسط السعر", "Avg price"),
                               bi("التكلفة", "Unit cost"), bi("سعر الهامش المستهدف", "Target price")],
                   "formats": [None, "percent", "money", "money", "money"],
                   "rows": [[str(x[0]), x[2], x[3], x[4], x[5]] for x in group[:TOP]]},
            params={"table": r.table}, checks=["revenue, cost and units per product: SQL = pandas"], tags=["pricing"]))
    return cards


# ======================================================= bought together


def baskets(adv: Advisor, r: Roles, top: int = 8) -> tuple[list[dict], dict]:
    """Pairs of items bought in the same order, verified by computing them in SQL and in pandas."""
    if not (r.order and r.item):
        return [], {}
    cache = adv.__dict__.setdefault("_baskets_cache", {})
    if (r.table, top) not in cache:
        cache[(r.table, top)] = _baskets(adv, r, top)
    pairs, info = cache[(r.table, top)]
    return [dict(p) for p in pairs], dict(info)


def _baskets(adv: Advisor, r: Roles, top: int) -> tuple[list[dict], dict]:
    o, i, view = qi(r.order), qi(r.item), qi(clean_view(r.table))
    n_orders, n_lines = adv.con.execute(f"SELECT count(DISTINCT {o}), count(*) FROM {view} WHERE {o} IS NOT NULL").fetchone()
    if not n_orders or n_lines / n_orders < 1.3:
        return [], {}
    min_both = max(10, int(n_orders * 0.002))
    sql = f"""
        WITH b AS (SELECT DISTINCT {o} AS o, {i} AS i FROM {view} WHERE {o} IS NOT NULL AND {i} IS NOT NULL),
             n AS (SELECT i, count(*) AS c FROM b GROUP BY 1)
        SELECT x.i AS a, y.i AS b, count(*) AS both FROM b x JOIN b y ON x.o = y.o AND x.i < y.i
        GROUP BY 1, 2 HAVING count(*) >= {min_both}"""
    pairs = {(a, b): c for a, b, c in adv.con.execute(sql).fetchall()}
    counts = dict(adv.con.execute(f"SELECT {i}, count(DISTINCT {o}) FROM {view} WHERE {o} IS NOT NULL AND {i} IS NOT NULL "
                                  f"GROUP BY 1").fetchall())
    # independent recomputation in pandas
    df = adv.frame(r.table, [r.order, r.item]).dropna().drop_duplicates([r.order, r.item])
    # a pair can only reach min_both if each of its items is in at least min_both orders: keep only those
    # items before the self-join (same result, a fraction of the work on large files)
    freq = df[r.item].value_counts()
    df = df[df[r.item].isin(freq[freq >= min_both].index)]
    m = df.merge(df, on=r.order)
    m = m[m[r.item + "_x"] < m[r.item + "_y"]]
    pd_pairs = m.groupby([r.item + "_x", r.item + "_y"]).size()
    pd_pairs = {k: int(v) for k, v in pd_pairs.items() if v >= min_both}
    if pd_pairs != pairs:
        raise AdvisorError("basket pairs: SQL and pandas disagree")
    out = []
    for (a, b), both in pairs.items():
        lift = both * n_orders / (counts[a] * counts[b])
        out.append({"a": a, "b": b, "both": both, "lift": lift, "conf_ab": both / counts[a], "conf_ba": both / counts[b],
                    "orders_a": counts[a], "orders_b": counts[b]})
    out = [p for p in out if p["lift"] >= 1.2]
    out.sort(key=lambda p: (-p["lift"], -p["both"]))
    return out[:top], {"orders": n_orders, "lines": n_lines}


def cross_sell(adv: Advisor, r: Roles) -> list[Card]:
    pairs, info = baskets(adv, r)
    if not pairs:
        return []
    t = T(adv)
    p = pairs[0]
    return [Card(
        id=f"pairs:{r.table}", tool="baskets", priority=p["both"],
        title=bi("منتجات تُشترى معاً", "Products bought together"),
        finding=t("«{a}» و«{b}» اجتمعا في {n} طلباً؛ احتمال شراء «{b}» مع «{a}» {c}، أي {l} ضعف المعتاد.",
                  "«{a}» and «{b}» were in {n} orders together; «{b}» is bought with «{a}» {c} of the time, {l} times more than usual.",
                  a=str(p["a"]), b=str(p["b"]), n=(p["both"], "integer"), c=(p["conf_ab"] * 100, "percent"), l=(p["lift"], "number")),
        action=t("ضع «{a}» و«{b}» متجاورين، واقترح أحدهما عند شراء الآخر، وجرّب عرضاً مجمعاً لهما (انظر بطاقة العرض).",
                 "Place «{a}» and «{b}» side by side, suggest one when the other is bought, and test a bundle offer (see the offer card).",
                 a=str(p["a"]), b=str(p["b"])),
        confidence="high" if p["both"] >= 50 else "medium",
        table={"columns": [bi("المنتج أ", "Item A"), bi("المنتج ب", "Item B"), bi("طلبات معاً", "Orders together"),
                           bi("قوة الارتباط", "Lift")], "formats": [None, None, "integer", "number"],
               "rows": [[str(x["a"]), str(x["b"]), x["both"], x["lift"]] for x in pairs]},
        params={"table": r.table}, checks=["pairs counted in SQL and in pandas: identical"], tags=["cross_sell"])]


# ============================================================ offer builder


def _unit_stats(adv: Advisor, r: Roles, item: str, extra: list | None = None) -> dict:
    """Current selling price and unit cost of an item: from the latest WEEKS weeks (prices change over time, so
    an average over years would be stale), else the latest year, else all the data when the item sold rarely."""
    base = [{"column": _col(r.item), "op": "=", "value": item}] + (extra or [])
    windows = [None]
    if r.date:
        _, hi = adv.date_range(r.table, r.date)
        if hi:
            end = (hi + timedelta(days=1)).isoformat()
            windows = [(hi - timedelta(days=7 * WEEKS)).isoformat(), (hi - timedelta(days=365)).isoformat(), None]
    for start in windows:
        flt = base + ([{"column": _col(r.date), "op": ">", "value": start},
                       {"column": _col(r.date), "op": "<", "value": end}] if start else [])
        q = adv.scalar(r.table, "sum", _col(r.quantity), flt)
        if q:
            rev = adv.scalar(r.table, "sum", r.revenue_expr(), flt)
            cost = adv.scalar(r.table, "sum", f"{_col(r.quantity)} * {_col(r.cost)}", flt)
            # a blanked price / cost cell (an entry error) must not dilute the average: divide by the units
            # of the lines that do have it
            nn = lambda c: adv.scalar(r.table, "sum", _col(r.quantity), flt + [{"column": _col(c), "op": "not_null"}])  # noqa: E731
            q_price = nn(r.price) if r.price and not r.revenue else q
            q_cost = nn(r.cost)
            if not q_price or not q_cost:
                continue
            span = (bi(f"آخر {WEEKS} أسابيع", f"the last {WEEKS} weeks") if start == windows[0] and start else
                    bi("آخر 12 شهراً", "the last 12 months") if start else bi("كامل فترة البيانات", "the whole data period"))
            return {"units": q, "price": rev / q_price, "cost": cost / q_cost, "since": start, "span": span}
    raise AdvisorError(f"no sales for {item}")


DISCOUNTS = [5, 10, 15, 20, 25, 30]
WEEKS = 8   # the normal volume = average of the last 8 weeks, per weekday


def _branch_filter(r: Roles, branch: str | None) -> list:
    return [{"column": _col(r.location), "op": "=", "value": branch}] if branch and r.location else []


def _volume(adv: Advisor, r: Roles, items: list[str], days: int, branch: str | None = None):
    """(quietest weekdays, normal volume over those days, unit label) for the last WEEKS weeks."""
    lo, hi = adv.date_range(r.table, r.date)
    start = hi - timedelta(days=7 * WEEKS)
    if len(items) == 1 or not r.order:
        flt = [{"column": _col(r.date), "op": ">", "value": start.isoformat()},
               {"column": _col(r.date), "op": "<", "value": (hi + timedelta(days=1)).isoformat()},
               {"column": _col(r.item), "op": "=", "value": items[0]}] + _branch_filter(r, branch)
        per_day = adv.series(r.table, r.date, "weekday", "sum", _col(r.quantity), flt)
        unit = bi("وحدة", "units")
    else:
        per_day = _bundle_weekdays(adv, r, items, start, hi, branch)
        unit = bi("طلباً فيها المنتجات معاً", "orders with all items")
    weekly = {k: v / WEEKS for k, v in per_day.items()}
    quiet = sorted(weekly, key=lambda k: (weekly[k], k))[:days]  # ties: fixed order
    return quiet, sum(weekly.get(d, 0) for d in quiet), unit


def offer(adv: Advisor, r: Roles, items: list[str] | None = None, days: int | None = None,
          margin: float | None = None, uplifts: list[float] | None = None, discount: float | None = None,
          price: float | None = None, branch: str | None = None) -> list[Card]:
    """Offers that keep the minimum margin. Bundles of items bought together come first (they raise the basket
    instead of discounting what people buy anyway); the card lists the best alternatives and, when there are
    branches, each branch's quiet days and normal volume. Volume effects are scenarios, never promises."""
    if not (r.item and r.quantity and r.cost and r.date and (r.price or r.revenue)):
        return []
    days = int(days or adv.settings["offer_days"])
    from app.targets import margin_lookup
    mfor = margin_lookup(adv, r)
    asked = float(margin) if margin is not None else None
    m_of = lambda its: asked if asked is not None else max(float(mfor(i)) for i in its)  # noqa: E731
    uplifts = list(uplifts or adv.settings["uplift_scenarios"])
    mid = len(uplifts) // 2
    if items:  # the user chose the items: always price the offer, even when past volume is too small to size it
        c = _offer_card(adv, r, items, days, m_of(items), uplifts, discount, require_volume=False, price=price, branch=branch)
        if c and branch is None:
            _add_branches(adv, r, c, days, uplifts)
        return [c] if c else []
    candidates: list[list[str]] = []
    pairs, _ = baskets(adv, r)
    candidates += [[p["a"], p["b"]] for p in pairs[:8]]
    rev = adv.groups(r.table, r.item, "sum", r.revenue_expr(), _branch_filter(r, branch))
    cost = adv.groups(r.table, r.item, "sum", f"{_col(r.quantity)} * {_col(r.cost)}", _branch_filter(r, branch))
    rich = sorted((k for k in rev if rev[k] and (rev[k] - cost.get(k, 0)) / rev[k] * 100 >= 2 * m_of([k])),
                  key=lambda k: -(rev[k] - cost.get(k, 0)) / rev[k])
    candidates += [[k] for k in rich[:5]]
    cards = [c for items_ in candidates
             if (c := _offer_card(adv, r, items_, days, m_of(items_), uplifts, discount, branch=branch))]
    if not cards:
        return []
    pays = lambda c: c.params["break_even"] <= uplifts[mid]  # noqa: E731
    value = lambda c: c.scenarios[mid]["values"]["delta"]  # noqa: E731
    # paying offers first; among them bundles first; then the largest gain in the middle scenario
    cards.sort(key=lambda c: (not pays(c), len(c.params["items"]) < 2, -value(c), c.params["break_even"]))
    best, rest = cards[0], cards[1:4]
    t = T(adv)
    if rest:
        best.extra_tables.append({
            "title": bi("بدائل أخرى", "Other options"),
            "columns": [bi("العرض", "Offer"), bi("السعر", "Price"), bi("الخصم", "Discount"), bi("الهامش", "Margin"),
                        bi("الزيادة اللازمة للربح", "Rise needed to pay off"),
                        t("الفرق عن المعتاد عند زيادة {u}", "vs usual at +{u}", u=(uplifts[mid], "percent"))],
            "formats": [None, "money", "percent", "percent", "percent", "money"],
            "rows": [[" + ".join(c.params["items"]), c.params["price"], c.params["discount"], c.params["chosen_margin"],
                      c.params["break_even"], value(c)] for c in rest]})
        best.params["alternatives"] = [{"items": c.params["items"], "price": c.params["price"], "discount": c.params["discount"],
                                        "break_even": c.params["break_even"]} for c in rest]
    if branch is None:
        _add_branches(adv, r, best, days, uplifts)
    return [best]


def _add_branches(adv: Advisor, r: Roles, card: Card, days: int, uplifts: list[float]) -> None:
    """Each branch's quiet days and normal volume for the same offer (branches differ)."""
    if not r.location:
        return
    branches = [b for b in adv.groups(r.table, r.location, "count")]
    if not 2 <= len(branches) <= 30:
        return
    p, mid = card.params, len(uplifts) // 2
    unit_profit, regular_profit = p["price"] - p["unit_cost"], p["regular_price"] - p["unit_cost"]
    rows = []
    for b in branches:
        quiet, base, _ = _volume(adv, r, p["items"], days, b)
        if base <= 0:
            continue
        vol = base * (1 + uplifts[mid] / 100)
        rows.append([b, bi("، ".join(weekday_name(d, "ar") for d in sorted(quiet)), ", ".join(weekday_name(d, "en") for d in sorted(quiet))),
                     base, vol * unit_profit - base * regular_profit])
    if len(rows) >= 2:
        t = T(adv)
        rows.sort(key=lambda x: -x[2])
        card.extra_tables.append({
            "title": bi("حسب الفرع", "By branch"),
            "columns": [bi("الفرع", "Branch"), bi("الأيام الأهدأ", "Quietest days"), bi("الكمية المعتادة", "Usual volume"),
                        t("الفرق عن المعتاد عند زيادة {u}", "vs usual at +{u}", u=(uplifts[mid], "percent"))],
            "formats": [None, None, "number", "money"], "rows": rows})


def _offer_card(adv: Advisor, r: Roles, items: list[str], days: int, margin: float, uplifts: list[float],
                discount: float | None, require_volume: bool = True, price: float | None = None,
                branch: str | None = None) -> Card | None:
    extra = _branch_filter(r, branch)
    stats = {it: _unit_stats(adv, r, it, extra) for it in items}
    regular = sum(s["price"] for s in stats.values())
    cost = sum(s["cost"] for s in stats.values())
    floor = cost / (1 - margin / 100)
    max_disc = (1 - floor / regular) * 100 if regular else 0
    t = T(adv)
    if max_disc < MIN_DISCOUNT and price is None:
        if require_volume:
            return None
        return Card(id="offer:" + "+".join(items), tool="offer", priority=0,
                    title=t("لا يتسع هامش {i} لعرض", "{i}: no room for an offer", i=" + ".join(items)),
                    finding=t("السعر العادي {p} والتكلفة {c}: أكبر خصم يبقي هامش {m} هو {x} فقط.",
                              "Regular price {p}, cost {c}: the largest discount that keeps a {m} margin is only {x}.",
                              p=(regular, "money"), c=(cost, "money"), m=(margin, "percent"), x=(max(0, max_disc), "percent")),
                    action=bi("اختر منتجاً بهامش أعلى ليكون جزءاً من العرض، أو اقبل هامشاً أقل لهذه الفترة.",
                              "Include a higher-margin product in the offer, or accept a lower margin for this period."),
                    confidence="high", params={"table": r.table, "items": items, "days": days, "margin": margin,
                                               "break_even": None, "discount": 0, "price": regular})

    quiet, baseline, unit = _volume(adv, r, items, days, branch)
    if baseline < 3 and require_volume:  # too rare to move the needle
        return None
    low_volume = baseline < 3
    profit_regular = regular - cost
    mid = len(uplifts) // 2

    def level(d: float, fixed: float | None = None) -> dict:
        price_ = fixed if fixed is not None else nice_price(regular * (1 - d / 100), floor, regular)
        unit_profit = price_ - cost
        be = (profit_regular / unit_profit - 1) * 100 if unit_profit > 0 else math.inf
        scen = [{"uplift": u, "volume": baseline * (1 + u / 100),
                 "revenue": baseline * (1 + u / 100) * price_, "profit": baseline * (1 + u / 100) * unit_profit,
                 "delta": baseline * (1 + u / 100) * unit_profit - baseline * profit_regular} for u in uplifts]
        return {"discount": (1 - price_ / regular) * 100, "price": price_, "margin": unit_profit / price_ * 100,
                "break_even": be, "scenarios": scen}

    ladder = [x for x in (level(d) for d in DISCOUNTS if d <= max_disc + 1e-9) if x["discount"] >= MIN_DISCOUNT - 0.5]
    if price is not None:  # the user's own price: computed as asked, flagged if it breaks the minimum margin
        chosen = level(0, fixed=float(price))
    elif discount is not None:
        chosen = level(min(float(discount), max_disc))
    else:
        if not ladder:
            return None
        # the offer gives the most it can while keeping the required margin exactly: cost / (1 - margin),
        # rounded up to the smallest coin so the margin never falls below it
        chosen = level(0, fixed=math.ceil(floor * 100 - 1e-6) / 100)
    names = " + ".join(items)
    below_margin = chosen["margin"] < margin - 1e-9
    rel = bi("تحت", "below") if below_margin else bi("فوق", "above")
    good = chosen["break_even"] <= uplifts[mid] and not below_margin
    daynames = bi("، ".join(weekday_name(d, "ar") for d in sorted(quiet)), ", ".join(weekday_name(d, "en") for d in sorted(quiet)))
    scope = (t("في فرع «{b}»", "in the «{b}» branch", b=branch) if branch else
             bi("في كل الفروع مجتمعة", "across all branches combined") if r.location else bi("", ""))
    period = t("متوسط آخر {w} أسابيع", "average of the last {w} weeks", w=(WEEKS, "integer"))
    kind = bi("عرض مجمّع", "Bundle offer") if len(items) > 1 else bi("عرض", "Offer")
    sc = chosen["scenarios"]
    unit_profit = chosen["price"] - cost
    exact = abs(chosen["margin"] - margin) < 0.05
    finding = t("سعر العرض الإجمالي {p} بدلاً من {r} (خصم {x}). ",
                "Total offer price {p} instead of {r} ({x} off). ",
                p=(chosen["price"], "money"), r=(regular, "money"), x=(chosen["discount"], "percent"))
    ok = exact and not below_margin
    check = t("الهامش = ({p} − التكلفة {c}) ÷ {p} = {m}، " + ("أي الهامش المطلوب {mm} بالضبط. " if ok else "وهو {k} الهامش المطلوب {mm}. "),
              "Margin = ({p} − cost {c}) ÷ {p} = {m}: " + ("exactly the required {mm}. " if ok else "{k} the required {mm}. "),
              p=(chosen["price"], "money"), c=(cost, "money"), m=(chosen["margin"], "percent"), mm=(margin, "percent"), k=rel)
    if len(items) > 1:
        each = bi("تكلفة كل منتج: " + "، ".join(f"«{it}» {t('{c}', '{c}', c=(st['cost'], 'money'))['ar']} "
                                                f"(سعره العادي {t('{p}', '{p}', p=(st['price'], 'money'))['ar']})"
                                                for it, st in stats.items()) + ". ",
                  "Cost of each product: " + ", ".join(f"«{it}» {t('{c}', '{c}', c=(st['cost'], 'money'))['en']} "
                                                       f"(regular price {t('{p}', '{p}', p=(st['price'], 'money'))['en']})"
                                                       for it, st in stats.items()) + ". ")
    else:
        each = bi("", "")
    expected = baseline * unit_profit
    profit = (t("الربح المتوقع خلال {d} أيام: {up} لكل {one} × {b} {u} (المعتاد في الأيام الأهدأ {w}{s}) = {e}.",
                "Expected profit over {d} days: {up} per {one_en} × {b} {u} (the usual on the quietest days, {w}{s}) = {e}.",
                d=(days, "integer"), up=(unit_profit, "money"), one=bi("عرض", "offer"), one_en="offer",
                b=(baseline, "number"), u=bi("عرضاً", "offers") if len(items) > 1 else unit, w=daynames,
                s=bi(f"، {scope['ar']}", f", {scope['en']}") if scope["ar"] else bi("", ""), e=(expected, "money"))
              if not low_volume else
              t("الربح لكل {one} {up}. هذه المنتجات نادراً ما بيعت معاً سابقاً، فلا يوجد أساس لتقدير عدد العروض المباعة.",
                "Profit per offer {up}. These products rarely sold together before, so there is no basis to estimate how many will sell.",
                one=bi("عرض", "offer"), up=(unit_profit, "money")))
    finding = {lang: finding[lang] + check[lang] + each[lang] + profit[lang] for lang in ("ar", "en")}
    return Card(
        id="offer:" + "+".join(items) + (f"@{branch}" if branch else ""), tool="offer", priority=max(s["delta"] for s in sc),
        title=t("{k} مقترح: {i} بسعر {p} لمدة {d} أيام", "Suggested {k}: {i} for {p}, {d} days",
                k=kind, i=names, p=(chosen["price"], "money"), d=(days, "integer")),
        finding=finding,
        action=(t("شغّل العرض {d} أيام في الأيام الأهدأ ({w}) بسعر {p}، واعرضه عند الكاشير وفي المدخل وعلى وسائل التواصل، ثم قارن المبيعات بنفس الأيام من الأسابيع السابقة.",
                  "Run it for {d} days on the quietest days ({w}) at {p}, promote it at the till, the entrance and on social media, then compare with the same days of previous weeks.",
                  d=(days, "integer"), w=daynames, p=(chosen["price"], "money")) if not below_margin else
                t("ارفع سعر العرض إلى {f} على الأقل حتى يحافظ على الهامش المطلوب {mm}.",
                  "Raise the offer price to at least {f} to keep the required {mm} margin.",
                  f=(math.ceil(floor * 100 - 1e-6) / 100, "money"), mm=(margin, "percent"))),
        why=(t("تنبيه: السعر {p} يعطي هامش {m} فقط، وهو أقل من الحد الأدنى {mm}؛ أقل سعر يحقق الحد الأدنى هو {f}.",
               "Warning: {p} gives only a {m} margin, below the {mm} minimum; the lowest price that keeps it is {f}.",
               p=(chosen["price"], "money"), m=(chosen["margin"], "percent"), mm=(margin, "percent"), f=(floor, "money"))
             if below_margin else None),
        impact={"value": expected, "format": "money", "kind": "estimate",
                "text": t("وإذا زادت الكمية {u} بسبب العرض يصبح الربح خلال العرض {v}.",
                          "If the offer lifts volume {u}, profit over the offer becomes {v}.",
                          u=(sc[mid]["uplift"], "percent"), v=(sc[mid]["profit"], "money"))} if not low_volume else None,
        confidence="low" if below_margin else "medium" if low_volume else "high",
        assumptions=[
            {"key": "margin", "label": bi("أقل هامش مقبول", "Minimum margin"), "value": margin, "unit": "%", "min": 0, "max": 80, "step": 1},
            {"key": "days", "label": bi("مدة العرض (أيام)", "Offer length (days)"), "value": days, "unit": "", "min": 1, "max": 7, "step": 1},
            {"key": "discount", "label": bi("الخصم %", "Discount %"), "value": round(chosen["discount"], 1), "unit": "%",
             "min": MIN_DISCOUNT, "max": round(max(max_disc, MIN_DISCOUNT), 1), "step": 1},
        ],
        scenarios=[{"label": t("زيادة {u}", "+{u} volume", u=(s["uplift"], "percent")),
                    "values": {k: s[k] for k in ("volume", "revenue", "profit", "delta")}} for s in sc],
        table={"columns": [bi("الخصم", "Discount"), bi("السعر", "Price"), bi("الهامش", "Margin"),
                           bi("الزيادة اللازمة للربح", "Volume rise to pay off")],
               "formats": ["percent", "money", "percent", "percent"],
               "rows": [[x["discount"], x["price"], x["margin"], x["break_even"]] for x in ladder]},
        params={"table": r.table, "items": items, "days": days, "margin": margin, "price": chosen["price"],
                "discount": chosen["discount"], "chosen_margin": chosen["margin"], "break_even": chosen["break_even"],
                "baseline": baseline, "unit_cost": cost, "regular_price": regular, "branch": branch},
        checks=["units, revenue and cost per item: SQL = pandas", "weekday volumes: SQL = pandas",
                f"every price in the ladder ≥ cost ÷ (1 − minimum margin) = {floor:.2f}"],
        tags=["offer", "pricing"])


def _bundle_weekdays(adv: Advisor, r: Roles, items: list[str], start: date, end: date, branch: str | None = None) -> dict:
    """Orders containing all `items`, per weekday key ('1 Monday'...), in SQL and pandas."""
    o, i, d, view = qi(r.order), qi(r.item), qi(r.date), qi(clean_view(r.table))
    marks = ", ".join("?" for _ in items)
    where_b, args_b = (f" AND {qi(r.location)} = ?", [branch]) if branch and r.location else ("", [])
    rows = adv.con.execute(f"""
        SELECT CAST(isodow({d}) AS VARCHAR) || ' ' || dayname({d}) AS k, count(*) FROM (
            SELECT {o}, min({d}) AS {d} FROM {view}
            WHERE {i} IN ({marks}) AND {d} > ? AND {d} <= ?{where_b} GROUP BY 1 HAVING count(DISTINCT {i}) = {len(items)}) x
        GROUP BY 1""", [*items, start, end + timedelta(days=1), *args_b]).fetchall()
    sql = {k: c for k, c in rows}
    cols = [r.order, r.item, r.date] + ([r.location] if branch and r.location else [])
    df = adv.frame(r.table, cols)
    df = df[df[r.item].isin(items)]          # the few lines of these items first, then dates on them only
    dt = pd.to_datetime(df[r.date])
    keep = (dt > pd.Timestamp(start)) & (dt <= pd.Timestamp(end + timedelta(days=1)))
    if branch and r.location:
        keep &= df[r.location] == branch
    df = df[keep]
    g = df.groupby(r.order).agg(n=(r.item, "nunique"), d=(r.date, "min"))
    g = g[g["n"] == len(items)]
    dd = pd.to_datetime(g["d"])
    pdk = ((dd.dt.day_of_week + 1).astype(str) + " " + dd.dt.day_name()).value_counts().to_dict()
    if {k: int(v) for k, v in pdk.items()} != sql:
        raise AdvisorError("bundle volumes: SQL and pandas disagree")
    return sql


# ================================================================ what if


def what_if_price(adv: Advisor, r: Roles, item: str | None = None, change_pct: float = 5.0) -> list[Card]:
    """Raising (or cutting) a price: profit at the same volume, and the volume change that would cancel it."""
    if not (r.item and r.quantity and r.cost and (r.price or r.revenue)):
        return []
    if item is None:
        rev = adv.groups(r.table, r.item, "sum", r.revenue_expr())
        if not rev:
            return []
        item = max(rev, key=rev.get)
    s = _unit_stats(adv, r, item)
    x = change_pct / 100
    m = (s["price"] - s["cost"]) / s["price"] if s["price"] else 0
    if not s["price"]:
        return []
    if m <= 0:
        return [_what_if_loss(adv, r, item, s, change_pct)]
    # profit stays equal when (p(1+x) - c) * q' = (p - c) * q  ->  q'/q = m / (m + x)
    gain = s["units"] * s["price"] * x
    new_p = s["price"] * (1 + x)
    new_m = (new_p - s["cost"]) / new_p * 100 if new_p else 0
    t = T(adv)
    common = dict(p=(s["price"], "money"), c=(s["cost"], "money"), m=(m * 100, "percent"), np=(new_p, "money"),
                  nm=(new_m, "percent"), u=(s["units"], "number"), sp=s["span"], g=(abs(gain), "money"))
    if x >= 0:
        volume_limit = (1 - m / (m + x)) * 100
        finding = t("السعر الحالي {p} والتكلفة {c} (هامش {m}). بعد التغيير يصبح السعر {np} والهامش {nm}. "
                    "بالكمية نفسها ({u} وحدة خلال {sp}) يضيف التغيير {g} ربحاً خلال الفترة نفسها.",
                    "Current price {p}, cost {c} (margin {m}). After the change: price {np}, margin {nm}. "
                    "At the same volume ({u} units in {sp}) the change adds {g} profit over that period.", **common)
        action = t("التغيير يبقى رابحاً ما لم تنخفض الكمية المباعة أكثر من {v}. جرّبه في فرع أو أسبوع واحد أولاً وقِس الكمية.",
                   "It stays profitable unless the volume sold falls by more than {v}. Test it in one branch or one week first.",
                   v=(volume_limit, "percent"))
    elif m + x > 0:  # a price cut that still sells above cost: how much more must be sold to keep the profit
        needed = (m / (m + x) - 1) * 100
        finding = t("السعر الحالي {p} والتكلفة {c} (هامش {m}). بعد التخفيض يصبح السعر {np} والهامش {nm}. "
                    "بالكمية نفسها ({u} وحدة خلال {sp}) ينقص الربح {g} خلال الفترة نفسها.",
                    "Current price {p}, cost {c} (margin {m}). After the cut: price {np}, margin {nm}. "
                    "At the same volume ({u} units in {sp}) profit falls by {g} over that period.", **common)
        action = t("ليبقى الربح كما هو يجب أن تزيد الكمية المباعة {v} على الأقل. خفّض السعر فقط إن كنت تتوقع هذه الزيادة "
                   "(منافسة، أو جذب عملاء)، وجرّبه في فرع أو أسبوع واحد أولاً.",
                   "To keep the same profit, volume must rise at least {v}. Cut the price only if you expect that "
                   "(competition, attracting customers), and test it in one branch or one week first.",
                   v=(needed, "percent"))
    else:  # the cut takes the price below the cost
        finding = t("السعر الحالي {p} والتكلفة {c} (هامش {m}). بعد التخفيض يصبح السعر {np}، أي أقل من التكلفة (هامش {nm}).",
                    "Current price {p}, cost {c} (margin {m}). After the cut the price {np} is below the cost (margin {nm}).", **common)
        action = t("هذا التخفيض يجعل كل وحدة تُباع بخسارة، فلا توجد زيادة في الكمية تعوّضه. أقل سعر يغطي التكلفة {c}.",
                   "This cut sells every unit at a loss, so no volume increase can make up for it. The lowest price that covers the cost is {c}.",
                   c=(s["cost"], "money"))
    return [Card(
        id=f"whatif_price:{r.table}:{item}", tool="what_if", priority=abs(gain) * 0.3,
        title=t("ماذا لو غيّرت سعر «{i}» بنسبة {x}؟", "What if the price of «{i}» changed by {x}?", i=str(item), x=(change_pct, "change")),
        finding=finding,
        action=action,
        impact={"value": gain, "format": "money", "kind": "scenario",
                "text": t("بالكمية نفسها: {g}", "At the same volume: {g}", g=(gain, "money"))},
        confidence="medium",
        assumptions=[{"key": "change_pct", "label": bi("تغيير السعر %", "Price change %"), "value": change_pct,
                      "unit": "%", "min": -30, "max": 30, "step": 1}],
        params={"table": r.table, "item": item, "change_pct": change_pct},
        checks=["units, revenue and cost: SQL = pandas"], tags=["pricing", "what_if"])]


def _what_if_loss(adv: Advisor, r: Roles, item: str, s: dict, change_pct: float) -> Card:
    """A price change on an item sold at or below its cost: the new margin, the price that covers the cost and
    the price that keeps the minimum margin. There is no "volume it may lose": at a loss, selling less loses less."""
    x = change_pct / 100
    p, c, u = s["price"], s["cost"], s["units"]
    from app.targets import margin_lookup
    target = float(margin_lookup(adv, r)(item))
    new_p = p * (1 + x)
    new_m = (new_p - c) / new_p * 100 if new_p else 0
    floor = c / (1 - target / 100)
    loss_now = (c - p) * u
    loss_new = (c - new_p) * u                      # negative = profit
    t = T(adv)
    covers = new_p >= c
    return Card(
        id=f"whatif_price:{r.table}:{item}", tool="what_if", priority=abs(loss_now),
        title=t("ماذا لو غيّرت سعر «{i}» بنسبة {x}؟ (يُباع حالياً بخسارة)", "What if «{i}» cost {x} more? (sold at a loss today)",
                i=str(item), x=(change_pct, "change")),
        finding=t("السعر الحالي {p} أقل من التكلفة {c} (هامش {m})، أي خسارة {l} خلال {sp} ({u} وحدة). "
                  "بعد التغيير يصبح السعر {np} والهامش {nm}؛ بالكمية نفسها تصبح النتيجة {r}.",
                  "The current price {p} is below the cost {c} (margin {m}): a loss of {l} over {sp} ({u} units). "
                  "After the change: price {np}, margin {nm}; at the same volume the result becomes {r}.",
                  p=(p, "money"), c=(c, "money"), m=((p - c) / p * 100, "percent"), l=(loss_now, "money"), sp=s["span"],
                  u=(u, "number"), np=(new_p, "money"), nm=(new_m, "percent"),
                  r=(t("ربحاً قدره {v}", "a profit of {v}", v=(-loss_new, "money")) if covers else
                     t("خسارة أقل قدرها {v}", "a smaller loss of {v}", v=(loss_new, "money")))),
        action=t("أقل سعر يغطي التكلفة {c}، والسعر الذي يحقق الحد الأدنى للهامش {mm} هو {f}. ارفع السعر إلى هذا المستوى، "
                 "أو تفاوض على تكلفة أقل، أو أبقِ المنتج عمداً كجاذب للعملاء مع معرفة كلفته.",
                 "The lowest price that covers the cost is {c}; the price that keeps the {mm} minimum margin is {f}. "
                 "Raise the price to that level, negotiate a lower cost, or keep the item as a deliberate traffic builder knowing its cost.",
                 c=(c, "money"), mm=(target, "percent"), f=(floor, "money")),
        why=bi("في منتج خاسر لا يوجد «حد أقصى لانخفاض الكمية»: كل وحدة تُباع بأقل من تكلفتها تزيد الخسارة.",
               "For an item sold at a loss there is no 'volume it may lose': every unit sold below cost adds to the loss."),
        impact={"value": loss_now - loss_new, "format": "money", "kind": "scenario",
                "text": t("التحسن بالكمية نفسها: {g}", "Improvement at the same volume: {g}", g=(loss_now - loss_new, "money"))},
        confidence="medium",
        assumptions=[{"key": "change_pct", "label": bi("تغيير السعر %", "Price change %"), "value": change_pct,
                      "unit": "%", "min": -30, "max": 30, "step": 1}],
        params={"table": r.table, "item": item, "change_pct": change_pct, "break_even_price": c, "target_price": floor},
        checks=["units, revenue and cost: SQL = pandas"], tags=["pricing", "what_if", "loss"])
