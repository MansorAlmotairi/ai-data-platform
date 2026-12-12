"""A realistic plan for a goal, from the data: several levers, each with the members it concerns and what it is
worth per month, then a timeline. Works for any table and any measure.

Totals (orders, sales, visits, claims paid...):
  recover   - members (restaurants, products, doctors, branches) below their own best month of the last 6 months
  weak days - weekdays clearly below the group's own daily average
  mix       - sub-groups (a cuisine, a category, a district) that weigh less here than in the comparable groups
Rates and averages (late %, waiting time, rejection %, margin...):
  drivers   - the groupings whose worst values pull the result the most (restaurant, hour, vehicle, department...)

Each lever's potential is what the data shows is reachable; the plan assumes half of it is realized (stated), and
for overlapping drivers counts the main one fully and a fraction of the others, so the result stays a cautious,
defendable number. Every figure is computed by SQL on the clean data."""

from __future__ import annotations

from app.engine.db import qi
from app.targets import _f, _label, _lit, _src

REALIZE = 0.5
# groupings that describe how or who, not something to grow: payment, status, gender, reasons, ids
NOT_LEVERS = ("دفع", "payment", "حالة", "status", "جنس", "gender", "سبب", "reason", "رقم", " id", "_id", "كود", "code")          # share of each lever's potential the plan counts on
DAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _n(v, f, lang="ar"):
    from app.targets import _n as n
    return n(v, f, lang)


def _cands(adv, r, g, where, skip: set, max_values=40, min_filled=0.9) -> list[str]:
    """Groupings every record has (>= 90% filled), with a sensible number of values."""
    out = []
    view = _src(adv, r)
    for c in dict.fromkeys([r.item, r.location, r.category, *r.entities]):
        if not c or c in skip or c not in r.types or c == g.get("column"):
            continue
        n, filled, rows = adv.con.execute(f"SELECT count(DISTINCT {qi(c)}), count({qi(c)}), count(*) FROM {view} WHERE {where}").fetchone()
        if 2 <= n <= max_values and rows and filled >= min_filled * rows:
            out.append(c)
    return out


def _in(months: list[str], r) -> str:
    return f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') IN ({', '.join(_lit(m) for m in months)})"


def build_plan(adv, r, g, expr: str, where: str, series: list, current: float, ratio: bool, up: bool, fmt: str) -> dict | None:
    if not series or not r.date or current is None:
        return None
    keys = [k for k, *_ in series]
    last = keys[-1]
    scoped = {s["column"] for s in g["scope"]}
    steps = (_ratio_steps if ratio else _total_steps)(adv, r, g, expr, where, keys, last, scoped, current, up, fmt)
    steps = [s for s in steps if s["potential"] and s["potential"] >= 0.01 * abs(current or 1)]   # under 1%: not a step
    if not steps:
        return None
    steps.sort(key=lambda s: -s["potential"])
    steps = steps[:4]
    if ratio:   # drivers overlap (a slow restaurant is also in a busy hour): the main one fully, others partly
        full = min(steps[0]["potential"] + 0.4 * sum(s["potential"] for s in steps[1:]), abs(current) * 0.8)
    else:
        full = sum(s["potential"] for s in steps)
    expected = REALIZE * full
    for s in steps:
        s["expected"] = REALIZE * s["potential"]
    return {"steps": steps, "potential": full, "expected": expected,
            "realize": REALIZE, "overlap": ratio}


# ------------------------------------------------------------------ totals


def _total_steps(adv, r, g, expr, where, keys, last, scoped, current, up, fmt) -> list[dict]:
    out = []
    view = _src(adv, r)
    d = f"strftime(CAST({qi(r.date)} AS DATE), '%Y-%m')"
    six = keys[-6:]
    cands = _cands(adv, r, g, where, scoped, max_values=20000)
    # 1. members below their own best recent month
    from app.goal_assistant import _drill
    member = _drill(adv, r, g)
    if member and up:
        # against each member's own usual month (its average over the previous months), and only real drops -
        # a best month among many small items is mostly chance, not something to win back
        prev = [k for k in six if k != last]
        rows = adv.con.execute(f"""
            WITH m AS (SELECT CAST({qi(member)} AS VARCHAR) k, {d} mo, {expr} v FROM {view}
                       WHERE {where} AND {_in(six, r)} AND {qi(member)} IS NOT NULL GROUP BY 1, 2)
            SELECT k, sum(v) FILTER (WHERE mo <> {_lit(last)}) / {max(1, len(prev))}, arg_max(mo, v),
                   coalesce(max(v) FILTER (WHERE mo = {_lit(last)}), 0) FROM m GROUP BY 1""").fetchall()
        lost = sorted(((k, _f(b) or 0, bm, _f(now) or 0) for k, b, bm, now in rows
                       if (_f(b) or 0) > 0 and (_f(now) or 0) < 0.7 * (_f(b) or 0)), key=lambda x: -(x[1] - x[3]))
        pot = sum(b - n for _, b, _, n in lost)
        # members move against each other: the group can win back at most how far it is from its own recent best
        grp = adv.con.execute(f"SELECT {d}, {expr} FROM {view} WHERE {where} AND {_in(six, r)} GROUP BY 1").fetchall()
        best_grp = max((_f(v) or 0) for _, v in grp) if grp else current
        pot = min(pot, max(best_grp - current, 0.10 * abs(current)))
        if lost:
            lab = _label(adv, r, member)
            top = lost[:3]
            names_ar = "، ".join(f"«{k}» ({_n(n, fmt)} الآن مقابل {_n(b, fmt)} في الشهر المعتاد)" for k, b, bm, n in top)
            names_en = ", ".join(f"«{k}» ({_n(n, fmt, 'en')} now vs {_n(b, fmt, 'en')} in a usual month)" for k, b, bm, n in top)
            out.append({"key": "recover", "potential": pot,
                        "title": {"ar": f"استعادة ما تراجع ({len(lost)} حسب {lab['ar']})", "en": f"Recover what dropped ({len(lost)} {lab['en']})"},
                        "detail": {"ar": f"{len(lost)} من «{lab['ar']}» تراجعت بأكثر من 30% عن شهرها المعتاد في آخر 6 أشهر؛ أبرزها {names_ar}. "
                                         f"ابحث في كل منها عن السبب (التوفر، السعر، التقييم، وقت التجهيز) وعالجه.",
                                   "en": f"{len(lost)} {lab['en']} dropped over 30% below their usual month of the last 6 months; the largest: {names_en}. "
                                         f"Find each one's cause (availability, price, rating, preparation time) and fix it."}})
    # 2. weekdays clearly below the average day
    if up:
        three = keys[-3:]
        rows = adv.con.execute(f"""
            SELECT isodow(CAST({qi(r.date)} AS DATE)) - 1 wd, {expr} v, count(DISTINCT CAST({qi(r.date)} AS DATE)) n_days
            FROM {view} WHERE {where} AND {_in(three, r)} GROUP BY 1""").fetchall()
        per = {int(wd): (_f(v) or 0) / days for wd, v, days in rows if days}
        if len(per) >= 5:
            mean = sum(per.values()) / len(per)
            weak = sorted(((wd, v) for wd, v in per.items() if v < 0.85 * mean), key=lambda x: x[1])
            pot = sum((mean - v) * 4.3 for _, v in weak)   # about 4.3 of each weekday in a month
            if weak:
                ds_ar = " و".join(f"«{DAYS_AR[wd]}»" for wd, _ in weak[:3])
                ds_en = " and ".join(DAYS_EN[wd] for wd, _ in weak[:3])
                gap = (1 - sum(v for _, v in weak) / len(weak) / mean) * 100
                out.append({"key": "weekdays", "potential": pot,
                            "title": {"ar": f"تقوية الأيام الضعيفة ({ds_ar})", "en": f"Lift the weak days ({ds_en})"},
                            "detail": {"ar": f"أيام {ds_ar} أقل من متوسط أيامك بـ {_n(gap, 'percent')}؛ عروض أو تسويق موجّه في هذه الأيام "
                                             f"يقرّبها من المتوسط.",
                                       "en": f"{ds_en} run {_n(gap, 'percent', 'en')} below your average day; offers or targeted marketing on "
                                             f"those days bring them closer."}})
    # 3. sub-groups that weigh less here than in the comparable groups (only when the goal is about one group)
    if g["scope"] and up:
        peers_where = "NOT (" + " AND ".join(f"CAST({qi(s['column'])} AS VARCHAR) IN ({', '.join(_lit(v) for v in s['values'])})"
                                            for s in g["scope"]) + ")"
        three = keys[-3:]
        best = None
        for c in cands:
            lab_ = _label(adv, r, c)
            text_ = f"{c} {lab_['ar']} {lab_['en']}".lower()
            if c == member or any(w in text_ for w in NOT_LEVERS):
                continue
            k = adv.con.execute(f"SELECT count(DISTINCT {qi(c)}) FROM {view} WHERE {where}").fetchone()[0]
            if k > 30:
                continue
            own = dict(adv.con.execute(f"SELECT CAST({qi(c)} AS VARCHAR), {expr} FROM {view} WHERE {where} AND {_in(three, r)} GROUP BY 1").fetchall())
            oth = dict(adv.con.execute(f"SELECT CAST({qi(c)} AS VARCHAR), {expr} FROM {view} WHERE {peers_where} AND {_in(three, r)} GROUP BY 1").fetchall())
            to, tt = sum(_f(v) or 0 for v in own.values()), sum(_f(v) or 0 for v in oth.values())
            if not to or not tt:
                continue
            gaps = []
            if len(set(own) & set(oth)) < 0.5 * len(own):
                continue            # groupings that belong to one group only (districts of a city) do not compare
            for v_, ov in oth.items():
                if not _f(own.get(v_)):
                    continue        # not offered here at all: nothing to compare with
                ps, os_ = (_f(own.get(v_)) or 0) / to, (_f(ov) or 0) / tt
                if os_ - ps > 0.01:
                    gaps.append((v_, ps * 100, os_ * 100, (os_ - ps) * to / len(three)))
            gaps.sort(key=lambda x: -x[3])
            pot = sum(x[3] for x in gaps[:3])
            if gaps and (best is None or pot > best[0]):
                best = (pot, c, gaps[:3])
        if best:
            pot, c, gaps = best
            lab = _label(adv, r, c)
            ar = "، ".join(f"«{v_}» {_n(p, 'percent')} هنا مقابل {_n(o, 'percent')} في البقية" for v_, p, o, _ in gaps)
            en = ", ".join(f"«{v_}» {_n(p, 'percent', 'en')} here vs {_n(o, 'percent', 'en')} elsewhere" for v_, p, o, _ in gaps)
            out.append({"key": "mix", "potential": pot,
                        "title": {"ar": f"توسيع ما هو أضعف هنا من غيره (حسب {lab['ar']})", "en": f"Grow what is weaker here than elsewhere (by {lab['en']})"},
                        "detail": {"ar": f"حصة {ar}؛ زيادة الخيارات والظهور لهذه الفئات تقرّبها من بقية المجموعات.",
                                   "en": f"Share of {en}; more choice and visibility for these closes the gap with the other groups."}})
    return out


# ------------------------------------------------------------------ rates and averages


def _ratio_steps(adv, r, g, expr, where, keys, last, scoped, current, up, fmt) -> list[dict]:
    out = []
    view = _src(adv, r)
    recent = keys[-2:]
    dims = [(c, qi(c), _label(adv, r, c)) for c in _cands(adv, r, g, where, scoped, max_values=60)]
    if r.timestamp:
        dims.append(("__hour", f"hour({qi(r.date)})", {"ar": "ساعة اليوم", "en": "hour of the day"}))
    seen = set()
    for c, sql, lab in dims:
        rows = adv.con.execute(f"SELECT CAST({sql} AS VARCHAR), {expr}, count(*) FROM {view} WHERE {where} AND {_in(recent, r)} "
                               f"AND {sql} IS NOT NULL GROUP BY 1 HAVING count(*) >= 15").fetchall()
        vals = [(k, _f(v), int(n)) for k, v, n in rows if _f(v) is not None]
        if len(vals) < 2:
            continue
        sig = tuple(sorted((round(v, 6), n) for _, v, n in vals))
        if sig in seen:
            continue        # the same grouping under another column (a restaurant's id and its name)
        seen.add(sig)
        import statistics
        med = statistics.median(v for _, v, _ in vals)     # the true middle (the mean of the two middle values)
        total = sum(n for *_, n in vals)
        worse = [(k, v, n) for k, v, n in vals if (v < med if up else v > med)]
        pot = sum(abs(v - med) * n for _, v, n in worse) / total if total else 0
        if not worse or pot <= 0:
            continue
        worse.sort(key=lambda x: -abs(x[1] - med) * x[2])
        top = worse[:2]
        name = (lambda k: f"{k}:00") if c == "__hour" else (lambda k: k)
        ar = "، ".join(f"«{name(k)}» {_n(v, fmt)}" for k, v, _ in top)
        en = ", ".join(f"«{name(k)}» {_n(v, fmt, 'en')}" for k, v, _ in top)
        out.append({"key": f"driver:{c}", "potential": pot,
                    "title": {"ar": f"معالجة الأسوأ حسب {lab['ar']}", "en": f"Fix the worst by {lab['en']}"},
                    "detail": {"ar": f"الأسوأ: {ar} مقابل الوسط {_n(med, fmt)}؛ تقريبها من الوسط يحسّن النتيجة الكلية.",
                               "en": f"Worst: {en} against a middle of {_n(med, fmt, 'en')}; bringing them to the middle improves the whole."}})
    out.sort(key=lambda s: -s["potential"])
    return out[:4]
