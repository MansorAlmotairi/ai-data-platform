"""Alerts: the platform tells the user what changed or went wrong, without being asked. They come from the shape
of the data, not from the name of the domain (sales, visits, claims, leaves, shipments...):

  metric_change   - the main measure of an activity moved a lot in the last complete period
  forecast_miss   - the last period fell outside the range the forecast expected
  outcome_rise    - an outcome such as rejected / cancelled / no-show / late / left jumped in one segment
  peer_outlier    - one unit (doctor, driver, branch...) is far from its peers
  workload        - activity per resource is unbalanced
  loss_items      - items sold below their cost
  data_quality    - records left out of the analysis because of errors
  rule            - a condition the user set ("margin of any product below 10%")
  target          - members that missed the target the user set for them (Targets page)

Every number comes from verified computations (the advisor lenses, the explorer, the forecaster). An alert has a
stable id, so seeing or dismissing it is remembered across re-analyses."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from app.engine.storage import Project

SEVERITY_ORDER = {"urgent": 0, "warn": 1, "info": 2}
CHANGE_WARN, CHANGE_URGENT = 15.0, 30.0
RULE_OPS = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b}


def _bi(ar: str, en: str) -> dict:
    return {"ar": ar, "en": en}


def _n(v, fmt: str = "number", lang: str = "ar") -> str:
    from app.engine.formatting import fmt_number
    return fmt_number(v, {"money": "currency", "integer": "integer", "percent": "percent"}.get(fmt, "number"), lang)


def _month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


# ------------------------------------------------------------------ the checks


def _metric_changes(project: Project) -> list[dict]:
    """Last complete month vs the same month last year (else the month before), per activity table - with what
    moved it: more records or a different value per record, and which branches / categories drove the change."""
    from app.engine.explore import _agg_row, _measures, _where, _src, meta
    from app.advisor.core import open_advisor
    out = []
    for t in meta(project)["tables"]:
        if not t["date"]:
            continue
        end = date.fromisoformat(t["end"])
        last_full = end if (end + timedelta(days=1)).day == 1 else end.replace(day=1) - timedelta(days=1)
        with open_advisor(project) as adv:
            r = adv.tables[t["table"]]
            all_ms = _measures(adv, r)
            measures = [m for m in all_ms if m.get("main")]
            if not measures:
                continue
            m = measures[0]
            # months at the end with almost no data mean collection stopped, not a collapse: use the last real month
            from app.agents.forecaster import trim_sparse
            from app.engine.db import clean_view, qi
            rows = adv.con.execute(f"SELECT strftime(CAST({qi(r.date)} AS DATE), '%Y-%m'), {m['agg']} FROM {qi(clean_view(r.table))} "
                                   f"WHERE CAST({qi(r.date)} AS DATE) <= DATE '{last_full.isoformat()}' GROUP BY 1 ORDER BY 1").fetchall()
            keys, vals, _ = trim_sparse([k for k, _ in rows], [float(v or 0) for _, v in rows])
            if not keys:
                continue
            ms, me = _month_bounds(date.fromisoformat(keys[-1] + "-01"))
            if ms < date.fromisoformat(t["start"]):
                continue
            cur = _agg_row(adv, r, [m], _where(r, {}, ms, me)).get(m["id"])
            ly_s, ly_e = _month_bounds(ms.replace(year=ms.year - 1))
            if ly_s >= date.fromisoformat(t["start"]):
                bs, be = ly_s, ly_e
                base_kind = _bi("نفس الشهر من العام الماضي", "the same month last year")
            else:
                bs, be = _month_bounds(ms - timedelta(days=1))
                if bs < date.fromisoformat(t["start"]):
                    continue
                base_kind = _bi("الشهر السابق", "the previous month")
            base = _agg_row(adv, r, [m], _where(r, {}, bs, be)).get(m["id"])
            if not base or cur is None:
                continue
            ch = (cur - base) / abs(base) * 100
            if abs(ch) < CHANGE_WARN:
                continue
            from app.engine.naming import month_label
            details = _change_details(adv, r, m, all_ms, (ms, me), (bs, be), cur, base, _src, _where, _agg_row, qi,
                                      month_label(ms), month_label(bs))
        down = ch < 0
        # which way is good: stated on the measure (waiting time: down), or clear from its name (sales, revenue, rating).
        # Otherwise (a cost, a claimed amount) a rise is not called good or bad: it is a note to read.
        from app.advisor.lenses import HIGHER_BETTER, _has
        good_way = m.get("better") or ("up" if _has(f"{m['label']['ar']} {m['label']['en']}", HIGHER_BETTER) else None)
        bad = down != (good_way == "down")
        sev = ("urgent" if abs(ch) >= CHANGE_URGENT else "warn") if bad else "info"
        tone = "bad" if bad else "good" if good_way else "neutral"
        from app.engine.naming import month_label, verb
        label, month, bmonth = m["label"], month_label(ms), month_label(bs)
        fmt = m["fmt"]
        drivers = details.get("drivers_names", [])
        lead_ar = "، ".join(f"«{d}»" for d in drivers[:2])
        lead_en = ", ".join(f"«{d}»" for d in drivers[:2])
        out.append({
            "id": f"metric_change:{t['table']}:{m['id']}:{ms.strftime('%Y-%m')}", "type": "metric_change", "severity": sev,
            "tone": tone,
            "title": _bi(f"{verb(label['ar'], 'تراجع' if down else 'ارتفع')} {label['ar']} في {month['ar']} بنسبة {abs(ch):.1f}% عن {bmonth['ar']}",
                         f"{label['en']} {'fell' if down else 'rose'} {abs(ch):.1f}% in {month['en']} vs {bmonth['en']}"),
            "text": _bi(f"بلغ {label['ar']} في {month['ar']} {_n(cur, fmt)} مقابل {_n(base, fmt)} في {bmonth['ar']} "
                        f"({base_kind['ar']})، أي {'أقل' if down else 'أكثر'} بـ {_n(abs(cur - base), fmt)}.",
                        f"{label['en']} was {_n(cur, fmt, 'en')} in {month['en']} vs {_n(base, fmt, 'en')} in {bmonth['en']} "
                        f"({base_kind['en']}): {_n(abs(cur - base), fmt, 'en')} {'less' if down else 'more'}."),
            "details": details["lines"],
            "action": (_bi(f"ابدأ بـ{lead_ar} لأنها سبب معظم التراجع: افهم السبب في كل منها (إغلاق، منافس، نقص مخزون أو "
                           f"موظفين، تغيّر سعر) وضع خطة استعادة بهدف شهري." if drivers else
                           "افتح اللوحة على هذا الشهر وابحث في التفصيل عن الفئات التي تراجعت أكثر من غيرها.",
                           f"Start with {lead_en}, which explain most of the fall: find the cause in each (closure, competitor, "
                           f"stock or staff shortage, price change) and set a recovery plan with a monthly target." if drivers else
                           "Open the dashboard on this month and look in the breakdown for the groups that fell most.") if down else
                       _bi(f"جزء كبير من الارتفاع من {details['new_what']['ar']} جديدة ({'، '.join(f'«{d}»' for d in details['new_lead'][:2])})، "
                           f"أي نمو من التوسع وليس من القائم. تابع أداء الموجود في الفترتين وحده (في التفاصيل)، وتأكد أن الجديد "
                           f"يحقق المتوقع منه."
                           if details.get("new_lead") else
                           f"اعرف ما الذي رفع {lead_ar} (موسم، عرض، فرع جديد، توسّع) وكرّره حيث يمكن، وتأكد أن الطاقة "
                           f"والمخزون يكفيان إن استمر الارتفاع." if drivers else
                           "تحقق من مصدر الارتفاع في التفصيل، وتأكد أن الطاقة والمخزون يكفيان إن استمر.",
                           f"A large part of the rise comes from new {details['new_what']['en']} "
                           f"({', '.join(f'«{d}»' for d in details['new_lead'][:2])}): growth from expansion, not from what "
                           f"existed. Follow those present in both periods alone (see details) and check that the new ones "
                           f"deliver what was expected." if details.get("new_lead") else
                           f"Find out what lifted {lead_en} (season, offer, new branch, expansion) and repeat it where you can; "
                           f"make sure capacity and stock can follow if the rise continues." if drivers else
                           "Check where the rise came from, and make sure capacity and stock can follow if it continues.")),
            "table": t["table"], "link": {"table": t["table"], "start": ms.isoformat(), "end": me.isoformat(), "filters": {}},
            "numbers": {"current": cur, "base": base, "change_pct": ch, "base_period": [bs.isoformat(), be.isoformat()]},
        })
    return out


def _pct(a, b) -> str:
    return "—" if not b else f"{(a - b) / abs(b) * 100:+.1f}%".replace("-", "−")


def _change_details(adv, r, m, all_ms, cur_p, base_p, cur, base, _src, _where, _agg_row, qi, month, bmonth) -> dict:
    """Supporting facts of a change: how many records vs the value per record, and the biggest contributors."""
    from app.advisor.lenses import _display, _outcomes
    from app.engine.naming import one_of
    lines, names = [], []
    fmt = m["fmt"]
    w_cur, w_base = _where(r, {}, *cur_p), _where(r, {}, *base_p)
    count_m = next((x for x in all_ms if x["id"] == "orders" and "agg" in x), None) or \
        next((x for x in all_ms if x["id"] == "rows"), None)
    if count_m and m["id"] != count_m["id"] and m.get("additive") and not m.get("avg"):
        c1 = _agg_row(adv, r, [count_m], w_cur).get(count_m["id"]) or 0
        c0 = _agg_row(adv, r, [count_m], w_base).get(count_m["id"]) or 0
        if c1 and c0:
            each = one_of(count_m["label"])
            lab = count_m["label"]
            lines.append(_bi(f"{lab['ar']}: {_n(c1, 'integer')} مقابل {_n(c0, 'integer')} ({_pct(c1, c0)})، ومتوسط القيمة "
                             f"{each['ar']}: {_n(cur / c1, fmt)} مقابل {_n(base / c0, fmt)} ({_pct(cur / c1, base / c0)}).",
                             f"{lab['en']}: {_n(c1, 'integer', 'en')} vs {_n(c0, 'integer', 'en')} ({_pct(c1, c0)}), and the "
                             f"average value {each['en']}: {_n(cur / c1, fmt, 'en')} vs {_n(base / c0, fmt, 'en')} "
                             f"({_pct(cur / c1, base / c0)})."))
    # who drove it: what the business manages (branch, category, product) before anything else
    try:
        outcome_cols = {c for c, _, _ in _outcomes(adv, r)}
    except Exception:
        outcome_cols = set()
    managed = [c for c in (r.location, r.category, r.item) if c]
    best = None
    for s in dict.fromkeys(managed + list(r.entities)):
        if s in outcome_cols or s not in r.types or (best and best[1] in managed and s not in managed):
            continue
        try:
            q = lambda w: dict(adv.con.execute(f"SELECT CAST({qi(s)} AS VARCHAR), {m['agg']} FROM {_src(r)} WHERE {w} "  # noqa: E731
                                               f"GROUP BY 1").fetchall())
            ga, gb = q(w_cur), q(w_base)
        except Exception:
            continue
        keys = [k for k in set(ga) | set(gb) if k is not None]
        if not 2 <= len(keys) <= 300:
            continue
        diffs = sorted(((k, float(ga.get(k) or 0) - float(gb.get(k) or 0), float(gb.get(k) or 0), float(ga.get(k) or 0))
                        for k in keys), key=lambda x: x[1] if cur < base else -x[1])
        # a dimension explains the change when the change is concentrated in some of its values; if every value
        # grew by the same rate (all departments +15%), it explains nothing
        tb = sum(d[2] for d in diffs)
        g = (sum(d[3] for d in diffs) - tb) / tb if tb else 0
        lead = sum(abs(d[1] - d[2] * g) for d in diffs) / abs(cur - base) if cur != base else 0
        if best is None or lead > best[0] * (1.0 if s in managed or best[1] not in managed else 1.5):
            best = (lead, s, diffs)
    if best:
        _, s, diffs = best
        from app.engine.naming import unit_noun
        col = _display(adv, r.table, s)
        by = unit_noun(col)
        top = [d for d in diffs[:3] if (d[1] < 0) == (cur < base) and d[1]]
        if top:
            names = [k for k, *_ in top]
            def one(d, lang):
                k, diff, b, c = d
                tag = (" (جديد)" if lang == "ar" else " (new)") if not b and c else \
                      (" (توقف)" if lang == "ar" else " (stopped)") if b and not c else ""
                frm = (f" (من {_n(b, fmt)} إلى {_n(c, fmt)})" if lang == "ar" else f" (from {_n(b, fmt, 'en')} to {_n(c, fmt, 'en')})")                     if b and c else ""
                return f"«{k}»{tag} {'+' if diff >= 0 else '−'}{_n(abs(diff), fmt, lang)}{frm}"
            lines.append(_bi(f"أكبر المساهمين حسب {by['ar']}: " + "، ".join(one(d, "ar") for d in top) + ".",
                             f"Biggest contributors by {by['en'].lower()}: " + ", ".join(one(d, "en") for d in top) + "."))
            share = sum(d[1] for d in top) / (cur - base) * 100 if cur != base else 0
            if 0 < share <= 400:
                lines.append(_bi(f"هذه {'الثلاثة' if len(top) == 3 else 'المساهمات'} وحدها تفسّر {share:.0f}% من الفرق.",
                                 f"These alone explain {share:.0f}% of the difference."))
        new = [d for d in diffs if not d[2] and d[3]]
        gone = [d for d in diffs if d[2] and not d[3]]
        from app.engine.naming import plural_noun
        pl = plural_noun(col)
        what = ({"ar": pl["ar"].removeprefix("ال"), "en": pl["en"]} if pl else
                {"ar": f"قيم «{col['ar']}»", "en": f"values of «{col['en']}»"})
        new_sum, gone_sum = sum(d[3] for d in new), sum(d[2] for d in gone)
        if new and len(new) < len(diffs):
            lines.append(_bi(f"{what['ar']} جديدة لم تكن موجودة في {bmonth['ar']}: {len(new)} ("
                             + "، ".join(f"«{d[0]}»" for d in new[:4]) + f")، أضافت {_n(new_sum, fmt)}.",
                             f"New {what['en']} absent in {bmonth['en']}: {len(new)} ("
                             + ", ".join(f"«{d[0]}»" for d in new[:4]) + f"), adding {_n(new_sum, fmt, 'en')}."))
        if gone and len(gone) < len(diffs):
            lines.append(_bi(f"{what['ar']} بلا نشاط في {month['ar']}: " + "، ".join(f"«{d[0]}»" for d in gone[:5])
                             + f" (كانت {_n(gone_sum, fmt)} في {bmonth['ar']}).",
                             f"{what['en'].capitalize()} with no activity in {month['en']}: " + ", ".join(f"«{d[0]}»" for d in gone[:5])
                             + f" (were {_n(gone_sum, fmt, 'en')} in {bmonth['en']})."))
        if (new or gone) and len(new) + len(gone) < len(diffs):
            same_c, same_b = cur - new_sum, base - gone_sum
            if same_b > 0:
                lines.append(_bi(f"{pl['ar'] if pl else 'القيم'} الموجودة في الفترتين فقط (دون الجديدة والمتوقفة): من "
                                 f"{_n(same_b, fmt)} إلى {_n(same_c, fmt)} ({_pct(same_c, same_b)}).",
                                 f"Without the new and stopped ones, the {what['en']} present in both periods changed by "
                                 f"{_pct(same_c, same_b)} (from {_n(same_b, fmt, 'en')} to {_n(same_c, fmt, 'en')})."))
        names_new = {d[0] for d in new}
        new_lead = [k for k in names if k in names_new]
        new_what = what
    return {"lines": lines, "drivers_names": names, "new_lead": locals().get("new_lead", []),
            "new_what": locals().get("new_what")}


def _forecast_misses(project: Project) -> list[dict]:
    """The last actual period compared with what the model expected from the periods before it."""
    if not project.has("forecast"):
        return []
    from app.agents.forecaster import forecast_series
    out = []
    for s in project.load("forecast").get("series", []):
        hist = s.get("history") or []
        if len(hist) < 10:
            continue
        keys, vals = [h["key"] for h in hist], [float(h["value"] or 0) for h in hist]
        try:
            fc = forecast_series(keys[:-1], vals[:-1], s["grain"])
        except Exception:
            continue
        p = fc["forecast"][0]
        actual, key = vals[-1], keys[-1]
        if p["lo95"] <= actual <= p["hi95"]:
            continue
        below = actual < p["lo95"]
        name = s["name"]
        out.append({
            "id": f"forecast_miss:{s['kpi_id']}:{key}", "type": "forecast_miss", "severity": "warn" if below else "info",
            "tone": "bad" if below else "neutral",
            "title": _bi(f"{name['ar']} في {key} {'أقل' if below else 'أعلى'} من المتوقع",
                         f"{name['en']} in {key} was {'below' if below else 'above'} the expected range"),
            "text": _bi(f"الفعلي {_n(actual)} بينما كان المتوقع بين {_n(p['lo95'])} و{_n(p['hi95'])} (نطاق 95%).",
                        f"Actual {_n(actual, lang='en')} while the expected range was {_n(p['lo95'], lang='en')} – {_n(p['hi95'], lang='en')} (95%)."),
            "action": _bi("هذا خروج عن النمط المعتاد وليس تقلباً عادياً: راجع ما حدث في هذه الفترة.",
                          "This is outside the usual pattern, not normal noise: review what happened in this period."),
            "table": None, "link": None,
            "numbers": {"actual": actual, "expected": p["value"], "lo95": p["lo95"], "hi95": p["hi95"]},
        })
    return out


def _from_lenses(project: Project) -> list[dict]:
    """Rising outcomes, units far from their peers and unbalanced workload (the advisor's general lenses)."""
    from app.advisor import lenses as L
    from app.advisor.core import open_advisor
    out = []
    with open_advisor(project) as adv:
        for kind, fn, sev in (("outcome_rise", L.emerging, "urgent"), ("peer_outlier", L.peer_gaps, "warn"),
                              ("workload", L.workload, "warn")):
            try:
                cards = fn(adv)
            except Exception:
                continue
            for c in cards:
                p = c.params or {}
                link = None
                if kind == "outcome_rise":
                    link = {"table": p.get("table"), "filters": {p["segment"]: [p["value"]]} if p.get("segment") else {}}
                elif kind == "peer_outlier":
                    v = p.get("value") or (c.title["en"].split("«")[1].split("»")[0] if "«" in c.title["en"] else None)
                    link = {"table": p.get("table"), "filters": {p["unit"]: [str(v)]} if p.get("unit") and v else {}}
                elif kind == "workload":
                    link = {"table": p.get("table"), "filters": {}}
                tone = p.get("tone", "bad")
                s = "info" if tone == "good" or c.confidence == "low" else sev   # a gain in our favour is not a warning
                out.append({"id": f"{kind}:{c.id}", "type": kind, "severity": s, "tone": tone,
                            "title": c.title, "text": c.finding, "action": c.action, "details": c.details or [],
                            "table": p.get("table"), "link": link,
                            "numbers": {"impact": (c.impact or {}).get("value")}})
    return out


STOCK_SHOWN = 6    # products with their own alert; the rest are listed in one alert


def _days(d: float, subject: bool = False) -> dict:
    """«9 أيام», «21 يوماً (3 أسابيع)», "21 days (3 weeks)". subject: «مدة التوريد يومان» rather than «خلال يومين»."""
    n = max(0, int(round(d)))
    ar = "أقل من يوم" if n == 0 else "يوم واحد" if n == 1 else ("يومان" if subject else "يومين") if n == 2 else f"{n} أيام" if n <= 10 else f"{n} يوماً"
    en = "less than a day" if n == 0 else f"{n} day" + ("s" if n != 1 else "")
    if n >= 14:
        w = round(n / 7)
        ar += f" (نحو {w} أسابيع)" if w <= 10 else f" (نحو {w} أسبوعاً)"
        en += f" (about {w} weeks)"
    return _bi(ar, en)


def _stock_alerts(project: Project) -> list[dict]:
    """Products to reorder now: stock will run out within the supplier lead time plus a safety margin at the current
    demand, so an order placed today still arrives before the shelf is empty. Works on any stock data the advisor
    can read (one table, or stock + sales tables)."""
    from app.advisor import domain as D
    from app.advisor.core import open_advisor
    from app.advisor.tools import _display
    out = []
    with open_advisor(project) as adv:
        for s in D.stock_levels(adv):
            dlab = _display(adv, s.get("sales_table") or s["table"], s["demand"])
            blab = _display(adv, s["table"], s["base"]) if s["base"] else None
            clab = _display(adv, s["table"], s["cost"]) if s["cost"] else None
            low = sorted([x for x in s["rows"] if x["status"] in ("late", "order_now") and x["order"] > 0],
                         key=lambda x: (x["status"] != "late", x["cover"] - x["lead"], -x["daily"]))   # least margin first
            # every product already too late gets its own alert, then the closest others
            shown = max(STOCK_SHOWN, sum(x["status"] == "late" for x in low))
            for x in low[:shown]:
                nm = x["name"] or x["key"]
                code = f" ({x['key']})" if x["name"] and x["name"] != x["key"] else ""
                who = f"«{nm}»{code}"
                cover, lead, after = _days(x["cover"]), _days(x["lead"], subject=True), _days(x["cover_after"])
                q, q_en = _n(x["order"], "integer"), _n(x["order"], "integer", "en")
                rate = _bi(f"المتوفر {_n(x['on_hand'], 'integer')} وحدة، ويُطلب منه {_n(x['daily'], 'integer')} وحدة يومياً "
                           f"في المتوسط (حسب «{dlab['ar']}»)، فيكفي {cover['ar']}.",
                           f"{_n(x['on_hand'], 'integer', 'en')} units on hand and demand is {_n(x['daily'], 'integer', 'en')} a day "
                           f"on average (from «{dlab['en']}»), so it lasts {cover['en']}.")
                if x["status"] == "late":
                    gap = _days(x["lead"] - x["cover"])
                    short = x["daily"] * (x["lead"] - x["cover"])
                    title = _bi(f"سينفد {who} خلال {cover['ar']}، قبل أن يصل أي طلب جديد - اطلب {q} وحدة الآن",
                                f"{who} runs out in {cover['en']}, before any new order can arrive - order {q_en} units now")
                    text = _bi(f"{rate['ar']} ومدة التوريد {lead['ar']}، فسيبقى الرف فارغاً نحو {gap['ar']} "
                               f"(ينقص نحو {_n(short, 'integer')} وحدة) حتى لو طلبت اليوم. كان يجب الطلب عندما بقي ما يكفي "
                               f"{_days(x['order_at_days'])['ar']}.",
                               f"{rate['en']} Lead time is {lead['en']}, so the shelf stays empty for about {gap['en']} "
                               f"(about {_n(short, 'integer', 'en')} units short) even if you order today. The order was due when "
                               f"{_days(x['order_at_days'])['en']} of stock were left.")
                else:
                    title = _bi(f"سينفد {who} خلال {cover['ar']} بمعدل الطلب الحالي - اطلب {q} وحدة الآن",
                                f"{who} runs out in {cover['en']} at the current demand - order {q_en} units now")
                    text = _bi(f"{rate['ar']} ومدة التوريد {lead['ar']}، فإذا طلبت اليوم يصل الطلب وفي المخزون ما يكفي "
                               f"{_days(x['cover'] - x['lead'])['ar']} تقريباً ({_n(x['left_on_arrival'], 'integer')} وحدة).",
                               f"{rate['en']} Lead time is {lead['en']}: ordered today, it arrives with about "
                               f"{_days(x['cover'] - x['lead'])['en']} of stock left ({_n(x['left_on_arrival'], 'integer', 'en')} units).")
                details = []
                if x["base_daily"]:
                    ch = (x["daily"] - x["base_daily"]) / x["base_daily"] * 100
                    if abs(ch) >= 10:
                        details.append(_bi(
                            f"الطلب الآن {'أعلى' if ch > 0 else 'أقل'} بـ {_n(abs(ch), 'percent')} من معدله في «{blab['ar']}» "
                            f"({_n(x['base_daily'], 'integer')} يومياً)" + ("، لذلك ينفد أسرع من المعتاد." if ch > 0 else "."),
                            f"Demand is now {_n(abs(ch), 'percent', 'en')} {'above' if ch > 0 else 'below'} its rate in «{blab['en']}» "
                            f"({_n(x['base_daily'], 'integer', 'en')} a day)" + (", so it is running out faster than usual." if ch > 0 else ".")))
                need = x["daily"] * x["cover_after"]
                details.append(_bi(
                    f"لماذا {q} وحدة: ليكفي المخزون {after['ar']} بعد وصول الطلب يلزم {_n(need, 'integer')} وحدة "
                    f"({_n(x['daily'], 'integer')} × {_n(x['cover_after'], 'integer')})، "
                    + (f"ويبقى عند الوصول {_n(x['left_on_arrival'], 'integer')} وحدة، فالفارق {q} وحدة."
                       if x["left_on_arrival"] > 0 else f"والمخزون سيكون فارغاً عند الوصول، فالكمية كلها مطلوبة."),
                    f"Why {q_en} units: stock for {after['en']} after the order arrives needs {_n(need, 'integer', 'en')} units "
                    f"({_n(x['daily'], 'integer', 'en')} × {_n(x['cover_after'], 'integer', 'en')}); "
                    + (f"{_n(x['left_on_arrival'], 'integer', 'en')} will be left on arrival, so the gap is {q_en}."
                       if x["left_on_arrival"] > 0 else "the shelf will be empty on arrival, so all of it is needed.")))
                if x["order_cost"]:
                    details.append(_bi(f"تكلفتها التقريبية {_n(x['order_cost'], 'money')} (حسب «{clab['ar']}»).",
                                       f"It costs about {_n(x['order_cost'], 'money', 'en')} (from «{clab['en']}»)."))
                action = _bi(f"اطلب {q} وحدة من {who} اليوم." + (" وإلى أن يصل الطلب: انقل كمية من موقع آخر أو جهّز بديلاً حتى لا يتوقف البيع."
                                                                  if x["status"] == "late" else ""),
                             f"Order {q_en} units of {who} today." + (" Until it arrives, move stock from another location or prepare a substitute."
                                                                       if x["status"] == "late" else ""))
                out.append({"id": f"stock:{s['table']}:{x['key']}:{x['status']}", "type": "stock_reorder",
                            "severity": "urgent" if x["status"] == "late" else "warn", "tone": "bad",
                            "title": title, "text": text, "action": action, "details": details, "table": s["table"],
                            "link": {"table": s["table"], "filters": {s["item"]: [x["key"]]}},
                            "numbers": {"on_hand": x["on_hand"], "daily": x["daily"], "cover_days": x["cover"],
                                        "lead_days": x["lead"], "order": x["order"]}})
            rest = low[shown:]
            if rest:
                n = len(rest)
                out.append({
                    "id": f"stock:{s['table']}:more:{n}", "type": "stock_reorder", "severity": "warn", "tone": "bad",
                    "title": _bi(("صنف آخر سينفد قبل الطلب التالي" if n == 1 else "صنفان آخران سينفدان قبل الطلب التالي" if n == 2
                                  else f"{_n(n, 'integer')} {'أصناف أخرى' if n <= 10 else 'صنفاً آخر'} ستنفد قريباً") + " - اطلبها الآن",
                                 f"{_n(n, 'integer', 'en')} more items will run out soon - order them now"),
                    "text": _bi("مخزون كل منها يكفي مدة التوريد وهامش الأمان فقط بمعدل الطلب الحالي. الأضيق وقتاً أولاً:",
                                "Each one's stock lasts only the lead time and safety margin at the current demand. Tightest first:"),
                    "details": [_bi(f"«{x['name'] or x['key']}»: سينفد خلال {_days(x['cover'])['ar']} والتوريد {_days(x['lead'], subject=True)['ar']}، "
                                    f"اطلب {_n(x['order'], 'integer')} وحدة.",
                                    f"«{x['name'] or x['key']}»: runs out in {_days(x['cover'])['en']}, lead time {_days(x['lead'])['en']}, "
                                    f"order {_n(x['order'], 'integer', 'en')} units.") for x in rest[:15]],
                    "action": _bi("اجمع هذه الأصناف في أمر شراء واحد لكل مورد اليوم.",
                                  "Put these items into one purchase order per supplier today."),
                    "table": s["table"], "link": {"table": s["table"], "filters": {}}, "numbers": {"count": n}})
    return out


LOSS_WEEKS = 8      # judge today's prices and costs: an average over years would hide a recent price cut or cost rise
LOSS_SHOWN = 10


def _tg_text(targets: dict, base: float) -> str:
    vals = sorted(set(targets.values())) or [base]
    return f"{vals[0]:g}%" if len(vals) == 1 else f"{vals[0]:g}% – {vals[-1]:g}%"


def _loss_items(project: Project) -> list[dict]:
    """Items whose recent revenue did not cover their cost, each with a ready fix: the price that covers the cost,
    the price that keeps the target margin, what it is worth at the same volume, and what changed (a price cut, a
    cost rise, or a loss from the start) - so the user does not have to ask for it again."""
    from app.advisor.core import open_advisor
    with open_advisor(project) as adv:
        r = adv.sales_table()
        if r is None or not (r.item and r.cost and r.quantity and r.date):
            return []
        lo, hi = adv.date_range(r.table, r.date)
        start = hi - timedelta(days=7 * LOSS_WEEKS)
        whole = start <= lo  # short data: the whole period is the recent period
        d = "{" + r.date + "}"
        end_f = {"column": d, "op": "<", "value": (hi + timedelta(days=1)).isoformat()}
        recent = [end_f] + ([] if whole else [{"column": d, "op": ">", "value": start.isoformat()}])
        before = [] if whole else [{"column": d, "op": "<=", "value": start.isoformat()}]
        cogs_e = "{" + r.quantity + "} * {" + r.cost + "}"
        q_e = "{" + r.quantity + "}"

        def stats(flt):
            return (adv.groups(r.table, r.item, "sum", r.revenue_expr(), flt),
                    adv.groups(r.table, r.item, "sum", cogs_e, flt),
                    adv.groups(r.table, r.item, "sum", q_e, flt))

        rev, cogs, units = stats(recent)
        loss = sorted(((k, rev[k], cogs.get(k) or 0, units.get(k) or 0) for k in rev
                       if rev[k] and units.get(k) and (cogs.get(k) or 0) > rev[k]), key=lambda x: x[1] - x[2])
        if not loss:
            return []
        p_rev, p_cogs, p_units = stats(before) if before else ({}, {}, {})
        from app.targets import margin_lookup
        mfor = margin_lookup(adv, r)
        targets = {k: float(mfor(k)) for k, *_ in loss[:LOSS_SHOWN]}
        target = float(adv.settings["target_margin_pct"])
    days = (hi - (lo if whole else start)).days + (1 if whole else 0)
    rows, total = [], sum(x[2] - x[1] for x in loss)
    gain_total = 0.0
    for k, rv, cg, u in loss[:LOSS_SHOWN]:
        price, cost = rv / u, cg / u
        floor = cost / (1 - targets[k] / 100)   # the item's own target margin
        gain = (floor - price) * u            # loss removed + target margin earned, at the same volume
        gain_total += gain
        pu = p_units.get(k) or 0
        old_p = p_rev.get(k, 0) / pu if pu else None
        old_c = p_cogs.get(k, 0) / pu if pu else None
        if old_p is None:
            cause = _bi("يُباع بخسارة منذ بدايته", "sold at a loss since it started")
            fix = _bi(f"ارفع السعر إلى {_n(floor, 'money')}، أو أوقفه إن لم يكن له دور في جذب العملاء.",
                      f"Raise the price to {_n(floor, 'money', 'en')}, or drop it unless it brings customers in.")
        elif old_p <= old_c:
            cause = _bi("كان يُباع بخسارة قبل ذلك أيضاً", "it was sold at a loss before too")
            fix = _bi(f"خسارة مستمرة: ارفع السعر إلى {_n(floor, 'money')} أو تفاوض على تكلفة أقل من {_n(price, 'money')}، أو أوقفه.",
                      f"A lasting loss: raise the price to {_n(floor, 'money', 'en')}, negotiate a cost below {_n(price, 'money', 'en')}, or drop it.")
        elif price < old_p * 0.98 and cost <= old_c * 1.02:
            cause = _bi(f"انخفض سعره من {_n(old_p, 'money')} إلى {_n(price, 'money')}",
                        f"its price fell from {_n(old_p, 'money', 'en')} to {_n(price, 'money', 'en')}")
            fix = _bi(f"إن كان التخفيض عرضاً فقد تجاوز التكلفة: أعد السعر إلى {_n(max(old_p, floor), 'money')}، ولا تنزل عن {_n(cost, 'money')}.",
                      f"If the cut was a promotion it went below cost: bring the price back to {_n(max(old_p, floor), 'money', 'en')}, never below {_n(cost, 'money', 'en')}.")
        else:
            cause = _bi(f"ارتفعت تكلفته من {_n(old_c, 'money')} إلى {_n(cost, 'money')} ولم يتغير السعر بما يكفي",
                        f"its cost rose from {_n(old_c, 'money', 'en')} to {_n(cost, 'money', 'en')} and the price did not follow")
            fix = _bi(f"ارفع السعر إلى {_n(floor, 'money')}، أو تفاوض مع المورد لإعادة التكلفة إلى {_n(old_c, 'money')}.",
                      f"Raise the price to {_n(floor, 'money', 'en')}, or negotiate the cost back to {_n(old_c, 'money', 'en')} with the supplier.")
        rows.append({"item": str(k), "price": price, "cost": cost, "units": u, "loss": cg - rv, "target_price": floor,
                     "gain": gain, "cause": cause, "fix": fix})
    span_ar = (f"كامل فترة البيانات ({lo.isoformat()} إلى {hi.isoformat()})" if whole else
               f"آخر {LOSS_WEEKS} أسابيع ({(start + timedelta(days=1)).isoformat()} إلى {hi.isoformat()})")
    span_en = (f"the whole data period ({lo.isoformat()} to {hi.isoformat()})" if whole else
               f"the last {LOSS_WEEKS} weeks ({(start + timedelta(days=1)).isoformat()} to {hi.isoformat()})")
    more = len(loss) - len(rows)
    return [{
        "id": f"loss_items:{r.table}:{hi.isoformat()[:7]}", "type": "loss_items", "severity": "urgent", "tone": "bad",
        "title": _bi(f"{len(loss)} صنف يُباع بأقل من تكلفته", f"{len(loss)} item(s) sold below cost"),
        "text": _bi(f"خلال {span_ar} بلغت الخسارة {_n(total, 'money')}. الفترة حديثة عمداً: نحكم على الأسعار والتكاليف "
                    f"الحالية، لأن متوسط سنوات يخفي تخفيض سعر أو ارتفاع تكلفة حدث مؤخراً.",
                    f"Over {span_en} the loss was {_n(total, 'money', 'en')}. The period is recent on purpose: it judges "
                    f"today's prices and costs, which an average over years would hide."),
        "action": _bi(f"لكل صنف أدناه السعر المقترح الذي يحقق هامشه المستهدف ({_tg_text(targets, target)}) وسبب الخسارة وما تفعله. "
                      f"تطبيقها بالكمية نفسها يحوّل الخسارة إلى ربح، والفرق {_n(gain_total, 'money')} خلال فترة مماثلة"
                      + (f" (لأول {len(rows)} أصناف؛ وهناك {more} أخرى في اللوحة)." if more else "."),
                      f"Each item below has the price that keeps its target margin ({_tg_text(targets, target)}), the cause and the fix. "
                      f"At the same volume this turns the loss into profit: {_n(gain_total, 'money', 'en')} better over a similar period"
                      + (f" (first {len(rows)} items; {more} more in the dashboard)." if more else ".")),
        "plan": {"columns": [_bi("الصنف", "Item"), _bi("السعر الحالي", "Price now"), _bi("التكلفة", "Cost"),
                             _bi("الخسارة", "Loss"), _bi("السعر المقترح", "Suggested price"), _bi("السبب", "Cause"),
                             _bi("ماذا تفعل", "What to do")],
                 "rows": [[r_["item"], _bi(_n(r_["price"], "money"), _n(r_["price"], "money", "en")),
                           _bi(_n(r_["cost"], "money"), _n(r_["cost"], "money", "en")),
                           _bi(_n(r_["loss"], "money"), _n(r_["loss"], "money", "en")),
                           _bi(_n(r_["target_price"], "money"), _n(r_["target_price"], "money", "en")),
                           r_["cause"], r_["fix"]] for r_ in rows]},
        "table": r.table, "link": {"table": r.table, "filters": {r.item: [x[0] for x in loss[:LOSS_SHOWN]]}},
        "numbers": {"items": len(loss), "loss": total, "gain": gain_total, "period_days": days,
                    "details": [{k: v for k, v in r_.items() if k not in ("cause", "fix")} for r_ in rows]},
    }]


QUALITY_TEXT = {  # type -> (ar, en) of what is wrong, then ": {n}"; {c} columns - "label: count" reads right for any n
    "duplicate_row": ("أسطر مكررة بالكامل (السجل نفسه مسجّل أكثر من مرة)", "Fully duplicated rows (the same record entered more than once)"),
    "identical_rows": ("أسطر متطابقة تماماً ثبت أنها نسخ مكررة", "Identical rows proven to be copies"),
    "duplicate_block": ("أسطر ضمن كتل مكررة (جزء من الملف مكرر)", "Rows in repeated blocks (part of the file repeated)"),
    "duplicate_key": ("أسطر يتكرر فيها المعرّف «{c}» بقيم مختلفة", "Rows repeating the id «{c}» with different values"),
    "future_date": ("تواريخ في المستقبل في «{c}» (غالباً خطأ إدخال في السنة)", "Future dates in «{c}» (usually a typo in the year)"),
    "possible_future_date": ("تواريخ بعد آخر تاريخ متوقع في «{c}»", "Dates after the expected end in «{c}»"),
    "gross_outlier": ("قيم شاذة جداً في «{c}» (أكبر أو أصغر بكثير من كل القيم الأخرى)", "Extreme values in «{c}» (far beyond all other values)"),
    "negative_value": ("قيم سالبة غير منطقية في «{c}»", "Impossible negative values in «{c}»"),
    "non_positive_value": ("قيم صفرية أو سالبة غير منطقية في «{c}»", "Impossible zero or negative values in «{c}»"),
    "invalid_type": ("قيم بصيغة خاطئة في «{c}» (نص بدل رقم أو تاريخ)", "Values in the wrong format in «{c}» (text instead of a number or date)"),
    "out_of_range": ("قيم خارج النطاق الممكن في «{c}»", "Values outside the possible range in «{c}»"),
    "amount_bound": ("مبالغ غير معقولة في «{c}»", "Implausible amounts in «{c}»"),
    "unexpected_missing": ("خانات فارغة في «{c}» رغم أنها يجب أن تُعبّأ", "Empty cells in «{c}» that should be filled"),
    "missing_value": ("خانات فارغة في «{c}»", "Empty cells in «{c}»"),
}
TREATMENT = {"row": ("استُبعدت هذه الأسطر من الحسابات", "these rows were left out of the calculations"),
             "cell": ("أُفرغت الخانة الخاطئة فقط وبقي باقي السطر في الحسابات", "only the wrong cell was blanked; the rest of the row still counts"),
             None: ("لم يُستبعد شيء", "nothing was left out")}


def _data_quality(project: Project) -> list[dict]:
    """What is wrong in the data, in plain words: each kind of error, how many, what the platform did with it and
    examples to look up in the source - not a bare count of excluded rows."""
    if not project.has("quality_report"):
        return []
    q = project.load("quality_report")
    sem = project.load("semantic_model") if project.has("semantic_model") else {"tables": []}
    labels = {t["name"]: ({c["name"]: c.get("display_name") or {"ar": c["name"], "en": c["name"]} for c in t["columns"]},
                          t.get("display_name")) for t in sem.get("tables", [])}
    out = []
    for t in q["summary"]["tables"]:
        cells = t.get("blanked_cells", 0)
        bad = t["excluded_rows"] + cells
        if not bad:
            continue
        cols, tname = labels.get(t["table"], ({}, None))
        tname = tname if isinstance(tname, dict) else {"ar": t["table"].replace("_", " "), "en": t["table"].replace("_", " ")}
        col = lambda c, lang: (cols.get(c) or {}).get(lang) or c.replace("_", " ")  # noqa: E731
        share = t["excluded_rows"] / t["rows"] * 100 if t["rows"] else 0
        issues = [i for i in q.get("issues", []) if i.get("table") == t["table"]]
        crit = [i for i in issues if i.get("severity") == "critical"]
        gaps = [i for i in issues if i.get("type") in ("missing_value", "unexpected_missing") and i.get("severity") != "critical"
                and (i.get("type") == "unexpected_missing" or (i.get("pct") or 100) < 20)]
        # the same error on the same rows in several columns (one wrong order: subtotal, tax and total) is one error
        merged: dict = {}
        for i in crit:
            k = (i.get("type"), i.get("scope"), tuple(i.get("keys_sample") or ()) or i.get("id"))
            if k in merged and QUALITY_TEXT.get(i.get("type")) and len(i.get("columns") or []) == 1:
                merged[k]["columns"] = merged[k]["columns"] + i["columns"]
            else:
                merged[k] = dict(i, columns=list(i.get("columns") or []))
        crit = list(merged.values())
        details = []
        for i in sorted(crit, key=lambda i: -(i.get("count") or 0)) + gaps[:3]:
            n = i.get("count") or i.get("rows_affected") or 0
            cs = i.get("columns") or []
            tpl = QUALITY_TEXT.get(i.get("type"))
            if tpl and (len(cs) <= 1 or i.get("type") in ("gross_outlier", "negative_value", "non_positive_value", "invalid_type",
                                                          "out_of_range", "amount_bound")):
                ar = tpl[0].format(c="» و«".join(col(c, "ar") for c in cs))
                en = tpl[1].format(c="», «".join(col(c, "en") for c in cs))
                if len(cs) > 1:
                    ar, en = ar + " في نفس الأسطر", en + " on the same rows"
                ar, en = f"{ar}: {_n(n, 'integer')}", f"{en}: {_n(n, 'integer', 'en')}"
            else:  # rules between columns: the platform's own sentence, with readable column names
                ar, en = i["message"]["ar"], i["message"]["en"]
                for c in sorted(cs, key=len, reverse=True):
                    ar, en = ar.replace(c, col(c, "ar")), en.replace(c, col(c, "en"))
                ar, en = ar.replace("_", " ").rstrip("."), en.replace("_", " ").rstrip(".")
                import re
                ma = re.match(r"^[\d,]+\s+\S+\s+(?:يخالف|تخالف)\s+القاعدة:\s*(.+)$", ar)
                me = re.match(r"^[\d,]+\s+records?\s+breaks?\s+the\s+rule:\s*(.+)$", en, re.I)
                if ma:
                    ar = f"أسطر لا تحقق القاعدة «{ma.group(1)}»: {_n(n, 'integer')}"
                if me:
                    en = f"Rows breaking the rule «{me.group(1)}»: {_n(n, 'integer', 'en')}"
            how = TREATMENT.get(i.get("scope"), TREATMENT[None])
            if i.get("type") in ("duplicate_row", "identical_rows", "duplicate_block") and i.get("scope") == "row":
                how = ("حُذفت النسخ الزائدة وبقيت نسخة واحدة من كل سجل", "the extra copies were removed, one copy of each record kept")
            keys = [str(k) for k in (i.get("keys_sample") or [])[:3]]
            ex = (f"، أمثلة: {'، '.join(keys)}", f"; e.g. {', '.join(keys)}") if keys else ("", "")
            details.append(_bi(f"{ar} - {how[0]}{ex[0]}.", f"{en} - {how[1]}{ex[1]}."))
        dup = any(i.get("type") in ("duplicate_row", "identical_rows", "duplicate_block") for i in crit)
        cells_ar = f"، وأُفرغت {_n(cells, 'integer')} خانة خاطئة فقط" if cells else ""
        cells_en = f", and {_n(cells, 'integer', 'en')} wrong cells were blanked" if cells else ""
        out.append({
            "id": f"data_quality:{t['table']}:{t['excluded_rows']}:{cells}", "type": "data_quality",
            "severity": "warn" if share >= 1 else "info", "tone": "bad",
            "title": _bi(f"أخطاء في بيانات «{tname['ar']}»: {_n(len(crit), 'integer')} أنواع، واستُبعد {_n(t['excluded_rows'], 'integer')} سطراً",
                         f"Errors in «{tname['en']}»: {_n(len(crit), 'integer', 'en')} kinds, {_n(t['excluded_rows'], 'integer', 'en')} rows left out"),
            "text": _bi(f"استُبعد {_n(t['excluded_rows'], 'integer')} سطراً من أصل {_n(t['rows'], 'integer')} ({share:.2f}%){cells_ar}، "
                        f"فكل الأرقام في اللوحة والتقارير محسوبة بدونها. الأخطاء بالتفصيل:",
                        f"{_n(t['excluded_rows'], 'integer', 'en')} of {_n(t['rows'], 'integer', 'en')} rows ({share:.2f}%) were left "
                        f"out{cells_en}, so every number on the dashboard and in reports is computed without them. The errors:"),
            "details": details,
            "action": _bi("صحّح هذه الأخطاء في النظام الذي يُصدِّر الملف (ابحث بالأمثلة المذكورة)"
                          + ("، وتأكد أن التصدير لا يكرر السجلات" if dup else "")
                          + "، ثم ارفع الملف المصحح. التفاصيل الكاملة في صفحة «جودة البيانات».",
                          "Fix these errors in the system that exports the file (look up the examples)"
                          + (", make sure the export does not repeat records" if dup else "")
                          + ", then upload the corrected file. Full details are on the Data quality page."),
            "table": t["table"], "link": None, "numbers": {"excluded": t["excluded_rows"]},
        })
    return out


def _targets(project: Project) -> list[dict]:
    from app.targets import alerts
    return alerts(project)


# ------------------------------------------------------------------ user rules


def evaluate_rule(project: Project, rule: dict) -> list[dict]:
    """A condition the user set: aggregate a measure (optionally per group, over a recent window) and compare."""
    from app.engine.db import clean_view, qi
    from app.advisor.core import open_advisor
    with open_advisor(project) as adv:
        r = adv.tables.get(rule["table"])
        if r is None:
            raise ValueError("unknown table")
        col, agg, group = rule.get("column"), rule.get("agg", "sum"), rule.get("group_by")
        for c in (col, group):
            if c and c not in r.types:
                raise ValueError(f"unknown column {c}")
        if agg == "margin":
            if not (r.revenue_expr() and r.cost and r.quantity):
                raise ValueError("margin needs a selling price and a unit cost")
            rev = r.revenue_expr().replace("{", '"').replace("}", '"')
            expr = f"(sum({rev}) - sum({qi(r.quantity)} * {qi(r.cost)})) / NULLIF(sum({rev}), 0) * 100"
        elif agg == "count":
            expr = "count(*)"
        elif agg in ("sum", "avg", "min", "max"):
            if not col:
                raise ValueError("a column is needed")
            expr = f"{agg}({qi(col)})"
        elif agg == "share":  # share of rows having column = value
            from app.targets import metric_expr as _share
            expr = _share(r, "share", col, rule.get("value"))
        else:
            raise ValueError("unknown aggregate")
        where = "TRUE"
        days = int(rule.get("window_days") or 0)
        if days and r.date:
            _, hi = adv.date_range(r.table, r.date)
            where = f"CAST({qi(r.date)} AS DATE) > DATE '{(hi - timedelta(days=days)).isoformat()}'"
        view = qi(clean_view(r.table))
        if group:
            rows = adv.con.execute(f"SELECT CAST({qi(group)} AS VARCHAR), {expr} FROM {view} WHERE {where} "
                                   f"GROUP BY 1 HAVING count(*) >= 5").fetchall()
        else:
            rows = [(None, adv.con.execute(f"SELECT {expr} FROM {view} WHERE {where}").fetchone()[0])]
    op, thr = rule["op"], float(rule["threshold"])
    hits = [(k, float(v)) for k, v in rows if v is not None and RULE_OPS[op](float(v), thr)]
    if not hits:
        return []
    hits.sort(key=lambda kv: kv[1], reverse=op in (">", ">="))
    shown = "، ".join(f"«{k}» ({v:,.2f})" if k is not None else f"{v:,.2f}" for k, v in hits[:8])
    shown_en = ", ".join(f"«{k}» ({v:,.2f})" if k is not None else f"{v:,.2f}" for k, v in hits[:8])
    return [{
        "id": f"rule:{rule['id']}:{len(hits)}:{round(hits[0][1], 2)}", "type": "rule", "severity": rule.get("severity", "warn"),
        "title": _bi(f"قاعدتك «{rule['name']}»: {len(hits)} حالة", f"Your rule «{rule['name']}»: {len(hits)} case(s)"),
        "text": _bi(f"الحالات: {shown}.", f"Cases: {shown_en}."),
        "action": _bi("افتح اللوحة على هذه الحالات لمعرفة التفاصيل.", "Open the dashboard on these cases for details."),
        "table": rule["table"], "link": {"table": rule["table"], "filters": {group: [k for k, _ in hits[:8]]} if group else {}},
        "numbers": {"cases": len(hits)},
    }]


# ------------------------------------------------------------------ run and state


def compute_alerts(project: Project) -> dict:
    alerts, errors = [], []
    for name, fn in (("metric_change", _metric_changes), ("forecast_miss", _forecast_misses), ("lenses", _from_lenses),
                     ("loss_items", _loss_items), ("stock", _stock_alerts), ("data_quality", _data_quality), ("targets", _targets)):
        try:
            alerts += fn(project)
        except Exception as exc:  # one check failing never hides the others
            errors.append({"check": name, "error": str(exc).splitlines()[0][:300]})
    for rule in (project.load("alert_rules") if project.has("alert_rules") else []):
        if not rule.get("enabled", True):
            continue
        try:
            alerts += evaluate_rule(project, rule)
        except Exception as exc:
            errors.append({"check": f"rule {rule.get('name')}", "error": str(exc)[:300]})
    seen = {a["id"] for a in alerts}
    alerts = [a for i, a in enumerate(alerts) if a["id"] not in {x["id"] for x in alerts[:i]}]
    alerts.sort(key=lambda a: SEVERITY_ORDER[a["severity"]])
    out = {"generated": datetime.now().isoformat(timespec="seconds"), "alerts": alerts, "errors": errors}
    project.save("alerts", out)
    return out


def refresh_target_alerts(project: Project, kinds: tuple = ("targets",)) -> dict:
    """After a target is added or edited: recompute only what depends on targets - the target alerts, and (after
    a margin change) the below-cost items, whose suggested prices use each item's margin. The rest is unchanged."""
    if not project.has("alerts"):
        return compute_alerts(project)
    checks = {"targets": ("target", _targets), "loss_items": ("loss_items", _loss_items)}
    new, errors_new = [], []
    for name in kinds:
        try:
            new += checks[name][1](project)
        except Exception as exc:
            errors_new.append({"check": name, "error": str(exc).splitlines()[0][:300]})
    data = project.load("alerts")   # read after computing: another refresh may have saved meanwhile
    types = {checks[k][0] for k in kinds}
    keep = [a for a in data["alerts"] if a["type"] not in types]
    errors = [e for e in data.get("errors", []) if e.get("check") not in kinds] + errors_new
    alerts = sorted(keep + new, key=lambda a: SEVERITY_ORDER[a["severity"]])
    out = {"generated": datetime.now().isoformat(timespec="seconds"), "alerts": alerts, "errors": errors}
    project.save("alerts", out)
    return out


def load_alerts(project: Project) -> dict:
    data = project.load("alerts") if project.has("alerts") else compute_alerts(project)
    state = project.load("alert_state") if project.has("alert_state") else {"seen": [], "dismissed_types": [], "dismissed": []}
    shown = []
    for a in data["alerts"]:
        if a["type"] in state["dismissed_types"] or a["id"] in state["dismissed"]:
            continue
        shown.append(dict(a, seen=a["id"] in state["seen"]))
    return {"generated": data["generated"], "alerts": shown, "errors": data.get("errors", []),
            "new": sum(1 for a in shown if not a["seen"]), "dismissed_types": state["dismissed_types"]}


def update_state(project: Project, action: str, alert_id: str | None = None, alert_type: str | None = None) -> dict:
    state = project.load("alert_state") if project.has("alert_state") else {"seen": [], "dismissed_types": [], "dismissed": []}
    data = project.load("alerts") if project.has("alerts") else {"alerts": []}
    if action == "seen_all":
        state["seen"] = sorted(set(state["seen"]) | {a["id"] for a in data["alerts"]})
    elif action == "seen" and alert_id:
        state["seen"] = sorted(set(state["seen"]) | {alert_id})
    elif action == "dismiss" and alert_id:
        state["dismissed"] = sorted(set(state["dismissed"]) | {alert_id})
    elif action == "dismiss_type" and alert_type:
        state["dismissed_types"] = sorted(set(state["dismissed_types"]) | {alert_type})
    elif action == "restore_type" and alert_type:
        state["dismissed_types"] = [t for t in state["dismissed_types"] if t != alert_type]
    else:
        raise ValueError("unknown action")
    project.save("alert_state", state)
    return load_alerts(project)
