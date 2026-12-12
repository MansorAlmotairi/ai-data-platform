"""General analysis lenses of the advisor: they look at the SHAPE of the data, not at the name of the domain,
so they serve sales, clinics, schools, warehouses, HR, logistics... alike.

  outcome_rates  - an outcome (cancelled, rejected, no-show, returned, failed, late...) is far more frequent
                   in one segment than in the rest
  emerging       - such a rate jumped recently in one segment while the rest stayed stable (since when)
  peer_gaps      - one unit (doctor, driver, agent, branch...) is far from its peers on an average measure
  workload       - activity per resource (visits per doctor, orders per driver...) is unbalanced across groups
  trend_drivers  - the main value grew / fell, and which segments drove the change

Numbers are computed with pandas on the clean data and every number shown in a card is re-computed with
DuckDB SQL; a card whose numbers do not match is dropped."""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd

from app.advisor.core import Advisor, Card, Roles, T, bi, pct_change
from app.advisor.tools import _display, _money_expr
from app.engine.db import clean_view, qi

MIN_ROWS = 200          # tables smaller than this are not analysed by the lenses
MIN_SEGMENT = 30        # smallest segment whose rate may be compared
RATE_RATIO = 1.5        # a segment's rate must be 1.5x the rest ...
RATE_DIFF = 0.03        # ... and at least 3 percentage points above it
Z_MIN = 4.0             # and statistically clear (two-proportion z)
NEVER = 0.002           # an outcome that (almost) never happens in a large segment does not apply to it
PEER_Z = 4.0            # robust z of a unit against its peers
PEER_REL = 0.30         # and at least 30% away from the peers' median
LOAD_RATIO = 1.4        # a group carrying 1.4x the median load per resource is overloaded
UNIT_ROLES = ("foreign_key", "geo", "person_name")
RESOURCE_WORDS = ("موظف", "طبيب", "أطباء", "ممرض", "سائق", "معلم", "مدرس", "مندوب", "فني", "وكيل", "عامل", "كادر", "مركب",
                  "سيار", "غرف", "سرير", "staff", "employee", "doctor", "physician", "nurse", "driver", "teacher",
                  "agent", "rep", "technician", "worker", "vehicle", "truck", "room", "bed", "courier")
TREND_MIN = 5.0         # % change worth reporting
WEEKDAY = "__weekday"
AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
EN_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

NEG_WORDS = ("لم ", "لم_", "ملغ", "إلغاء", "الغاء", "مرفوض", "رفض", "فشل", "راسب", "رسوب", "متأخر", "تأخر",
             "مرتجع", "ارجاع", "إرجاع", "غائب", "غياب", "مفقود", "تالف", "معيب", "شكوى", "مستقيل", "استقال",
             "متعثر", "معلق", "خسار", "cancel", "reject", "declin", "fail", "no-show", "no show", "noshow", "late",
             "delay", "return", "refund", "churn", "lost", "absent", "defect", "damag", "complain", "resign",
             "overdue", "default", "unpaid", "inactive", "terminat")
POS_WORDS = ("حضر", "مقبول", "ناجح", "نجاح", "مكتمل", "مسلم", "تم التسليم", "نشط", "مدفوع", "approved", "accept",
             "success", "pass", "complete", "deliver", "active", "paid", "attend", "won", "ok")
STATUS_WORDS = ("حالة", "الحالة", "نتيجة", "وضع", "قرار", "status", "state", "result", "outcome", "decision")
NOT_OUTCOME = ("اجتماع", "زوج", "جنس", "marital", "gender", "sex", "nationality", "جنسية", "state_", "province")
# yes/no columns whose NAME says what happened (left the company, churned, returned, defaulted...)
EVENT_NAME_WORDS = NEG_WORDS + ("attrition", "ترك", "مغادر", "انسحاب", "استرجاع", "تسرب", "exited", "left", "quit")
YES = ("yes", "y", "true", "1", "نعم", "صح")
NO = ("no", "n", "false", "0", "لا", "خطأ")
LOWER_BETTER = ("انتظار", "تأخ", "تاخ", "wait", "delay", "late", "response", "استجابة", "غياب", "absence",
                "defect", "عيوب", "complaint", "شكاو")
HIGHER_BETTER = ("تقييم", "رضا", "درجة", "rating", "score", "satisf", "مبيعات", "sales", "revenue", "إيراد")


# ------------------------------------------------------------------ helpers


def _lit(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _text_of(adv: Advisor, table: str, col: str) -> str:
    d = _display(adv, table, col)
    return f"{col} {d['ar']} {d['en']}".lower()


def _has(text: str, words) -> bool:
    t = f" {str(text).lower()} "
    return any(w in t for w in words)


def _z(k1, n1, k2, n2) -> float:
    if not n1 or not n2:
        return 0.0
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2)) if 0 < p < 1 else 0
    return 0.0 if se == 0 else (k1 / n1 - k2 / n2) / se


def _tables(adv: Advisor) -> list[Roles]:
    return [r for r in adv.tables.values() if adv.rows[r.table] >= MIN_ROWS]


def _frame(adv: Advisor, r: Roles, extra: list[str] = ()) -> pd.DataFrame:
    cols = [c for c, ty in r.types.items() if ty == "text"] + list(extra)
    if r.date:
        cols.append(r.date)
    df = adv.frame(r.table, cols)
    if r.date:
        df[r.date] = pd.to_datetime(df[r.date], errors="coerce")
        df[WEEKDAY] = df[r.date].dt.dayofweek
    return df


def _segments(adv: Advisor, r: Roles, df: pd.DataFrame, exclude: str | None = None) -> list[str]:
    segs = [c for c in r.entities if c != exclude and c in df and 2 <= df[c].nunique() <= 300]
    if r.date and WEEKDAY in df and df[WEEKDAY].nunique() >= 5:
        segs.append(WEEKDAY)
    return segs


def _seg_name(adv: Advisor, r: Roles, seg: str) -> dict:
    return bi("يوم الأسبوع", "day of week") if seg == WEEKDAY else _display(adv, r.table, seg)


def _val(seg: str, v) -> dict:
    if seg == WEEKDAY:
        return bi(AR_DAYS[int(v)], EN_DAYS[int(v)])
    return bi(str(v), str(v))


def _seg_sql(r: Roles, seg: str) -> str:
    return f"(isodow(CAST({qi(r.date)} AS DATE)) - 1)" if seg == WEEKDAY else f"CAST({qi(seg)} AS VARCHAR)"


def _key(seg: str, v) -> str:
    return str(int(v)) if seg == WEEKDAY else str(v)


def _sql_counts(adv: Advisor, r: Roles, seg: str, event_col: str, event: str, where: str = "TRUE") -> dict:
    """Per segment value: (rows, rows with the event) - the SQL side of the verification."""
    s = _seg_sql(r, seg)
    rows = adv.con.execute(
        f"SELECT CAST({s} AS VARCHAR), count(*), count(*) FILTER (WHERE CAST({qi(event_col)} AS VARCHAR) = {_lit(event)}) "
        f"FROM {qi(clean_view(r.table))} WHERE {qi(event_col)} IS NOT NULL AND {s} IS NOT NULL AND ({where}) GROUP BY 1"
    ).fetchall()
    return {k: (n, e) for k, n, e in rows}


def _not_in_sql(r: Roles, excluded: dict[str, list]) -> str:
    parts = [f"{_seg_sql(r, s)} NOT IN ({', '.join(_lit(_key(s, v)) for v in vals)})"
             for s, vals in excluded.items() if vals]
    return " AND ".join(f"({p})" for p in parts) or "TRUE"


def _outcomes(adv: Advisor, r: Roles, df: pd.DataFrame | None = None) -> list[tuple[str, str, str]]:
    """(column, value, tone) of outcome-like columns: a few values, some of which describe what went wrong
    (cancelled, rejected, no-show...) - tone 'neg' - or, in a status column, minority values - tone 'neutral'.
    Value counts come from SQL, so a table without such a column is never loaded into memory."""
    cache = adv.__dict__.setdefault("_outcomes_cache", {})
    if r.table in cache:
        return cache[r.table]
    out = []
    for c, ty in r.types.items():
        if ty != "text" or r.roles.get(c) in ("id", "foreign_key", "person_name", "text"):
            continue
        rows = adv.con.execute(f"SELECT CAST({qi(c)} AS VARCHAR), count(*) FROM {qi(clean_view(r.table))} "
                               f"WHERE {qi(c)} IS NOT NULL GROUP BY 1 LIMIT 7").fetchall()
        vc = pd.Series({k: n for k, n in rows}, dtype="int64").sort_values(ascending=False)
        if not 2 <= len(vc) <= 6 or vc.sum() < MIN_ROWS:
            continue
        shares = vc / vc.sum()
        name = _text_of(adv, r.table, c)
        if _has(name, NOT_OUTCOME):
            continue
        low = {v: str(v).strip().lower() for v in vc.index}
        if len(vc) == 2 and all(x in YES + NO for x in low.values()):
            yes = next(v for v in vc.index if low[v] in YES)
            if _has(name, EVENT_NAME_WORDS) and 0.01 <= shares[yes] <= 0.6:
                out.append((c, yes, "neg"))
            continue
        neg = [v for v in vc.index if _has(v, NEG_WORDS) and 0.01 <= shares[v] <= 0.6]
        if neg:
            out += [(c, v, "neg") for v in neg]
        elif _has(name, STATUS_WORDS):
            out += [(c, v, "neutral") for v in vc.index if 0.02 <= shares[v] <= 0.45 and not _has(v, POS_WORDS)]
    cache[r.table] = out
    return out


def _applicable(df: pd.DataFrame, y: pd.Series, segs: list[str]) -> tuple[pd.Series, dict]:
    """Rows where the outcome can happen at all: large segments in which it (almost) never happens are left
    out (e.g. 'no-show' does not exist for emergency visits), so they do not hide real differences."""
    base = y.notna()
    excluded = {}
    floor = max(50, 0.01 * len(df))
    for s in segs:
        g = pd.DataFrame({"s": df[s], "y": y}).dropna().groupby("s")["y"].agg(["size", "mean"])
        never = g[(g["size"] >= floor) & (g["mean"] <= NEVER)].index.tolist()
        if never and len(never) < len(g):
            excluded[s] = never
            base &= ~df[s].isin(never)
    return base, excluded


# ============================================================ 1. outcome rates


def outcome_rates(adv: Advisor) -> list[Card]:
    cards = []
    for r in _tables(adv):
        if not _outcomes(adv, r):
            continue
        df = _frame(adv, r)
        for col, ev, tone in _outcomes(adv, r):
            y = (df[col].astype(str) == ev).where(df[col].notna())
            segs = _segments(adv, r, df, exclude=col)
            base, excluded = _applicable(df, y, segs)
            best = None
            for s in segs:
                if s in excluded and df.loc[base, s].nunique() < 2:
                    continue
                d = pd.DataFrame({"s": df.loc[base, s], "y": y[base].astype(float)}).dropna()
                g = d.groupby("s")["y"].agg(["size", "sum"])
                if len(g) < 2:
                    continue
                N, K = g["size"].sum(), g["sum"].sum()
                for v, row in g.iterrows():
                    n, k = row["size"], row["sum"]
                    if n < MIN_SEGMENT or N - n < MIN_SEGMENT:
                        continue
                    p, q = k / n, (K - k) / (N - n)
                    if p >= 0.9 or p < RATE_RATIO * q or p - q < RATE_DIFF or _z(k, n, K - k, N - n) < Z_MIN:
                        continue
                    excess = (p - q) * n
                    if best is None or excess > best[0]:
                        best = (excess, s, v, n, k, N, K, g)
            if best:
                card = _rate_card(adv, r, col, ev, tone, best, excluded)
                if card:
                    cards.append(card)
    return cards


def _label(adv: Advisor, r: Roles, col: str, ev: str):
    """How an outcome is named in the text: the value itself, or the column's name for a yes/no column."""
    return _display(adv, r.table, col) if str(ev).strip().lower() in YES else ev


def _rate_card(adv, r, col, ev, tone, best, excluded) -> Card | None:
    excess, s, v, n, k, N, K, g = best
    raw_ev, ev = ev, _label(adv, r, col, ev)
    where = _not_in_sql(r, excluded)
    sql = _sql_counts(adv, r, s, col, raw_ev, where)
    key = _key(s, v)
    if sql.get(key) != (int(n), int(k)) or sum(a for a, _ in sql.values()) != int(N):
        return None  # pandas and SQL disagree -> not shown
    p, q = k / n * 100, (K - k) / (N - n) * 100
    t = T(adv)
    sname, vname, cname = _seg_name(adv, r, s), _val(s, v), _display(adv, r.table, col)
    if str(v).strip().lower() in YES + NO:  # a yes/no segment reads as "overtime: Yes"
        vname = bi(f"{sname['ar']}: {v}", f"{sname['en']}: {v}")
    g = g.assign(rate=g["sum"] / g["size"] * 100).sort_values("rate", ascending=False)
    lowest = g[g["size"] >= MIN_SEGMENT].index[-1]
    rows = [[_val(s, i), int(x["size"]), x["rate"]] for i, x in g.head(12).iterrows()]
    scope = bi("", "")
    if excluded:
        shown = excluded.get(s) or next(iter(excluded.values()))
        sc = s if s in excluded else next(iter(excluded))
        if len(shown) <= 4:
            scope = t(" (دون {x}، حيث لا ينطبق ذلك)", " (without {x}, where it does not apply)",
                      x=bi("، ".join(_val(sc, b)["ar"] for b in shown), ", ".join(_val(sc, b)["en"] for b in shown)))
        else:
            scope = bi(" (دون السجلات التي لا ينطبق عليها ذلك)", " (without the records where it does not apply)")
    if tone == "neg":
        action = t("ابحث عن سبب ارتفاع «{e}» في «{v}» وقارنها بـ«{lo}» الأقل نسبة. لو انخفضت إلى مستوى البقية لقلّت الحالات بنحو {x} في الفترة نفسها.",
                   "Find out why «{e}» is high in «{v}» and compare it with «{lo}», the lowest. Bringing it to the level of the rest "
                   "would mean about {x} fewer cases over the same period.",
                   e=ev, v=vname, lo=_val(s, lowest), x=(excess, "integer"))
    else:
        action = t("تحقق: هل ارتفاع «{e}» في «{v}» مقصود أم يدل على مشكلة؟ الفرق عن البقية نحو {x} حالة.",
                   "Check whether the high share of «{e}» in «{v}» is intended or points to a problem: about {x} cases above the rest.",
                   e=ev, v=vname, x=(excess, "integer"))
    return Card(
        id=f"outcome_rates:{r.table}:{col}:{ev}", tool="outcome_rates", priority=excess,
        title=t("نسبة «{e}» مرتفعة في «{v}» ({s})", "High share of «{e}» in «{v}» ({s})", e=ev, v=vname, s=sname),
        finding=t("نسبة «{e}» في «{v}» {p} مقابل {q} في بقية {s} ({n} سجل في «{v}»){x}.",
                  "«{e}» is {p} in «{v}» vs {q} in the rest of {s} ({n} records in «{v}»){x}.",
                  e=ev, v=vname, p=(p, "percent"), q=(q, "percent"), s=sname, n=(n, "integer"), x=scope),
        action=action,
        why=t("الفرق كبير وثابت إحصائياً (ليس صدفة) ومحسوب من «{c}».", "The gap is large and statistically clear (not chance); computed from «{c}».", c=cname),
        impact={"value": excess, "format": "integer", "kind": "estimate",
                "text": t("حالات «{e}» الزائدة عن مستوى البقية: {x}", "Cases of «{e}» above the level of the rest: {x}",
                          e=ev, x=(excess, "integer"))},
        confidence="high" if n >= 300 else "medium",
        table={"columns": [sname, bi("السجلات", "Records"), _pct_head(ev)],
               "formats": [None, "integer", "percent"], "rows": rows},
        params={"table": r.table, "column": col, "event": raw_ev, "segment": s},
        checks=["rates: pandas = DuckDB SQL", "two-proportion z-test"], tags=["outcomes"])


# ============================================================ 2. emerging problems


def _pct_head(ev) -> dict:
    if isinstance(ev, dict):
        return bi(f"نسبة «{ev['ar']}» %", f"«{ev['en']}» %")
    return bi(f"نسبة «{ev}» %", f"«{ev}» %")


def _months(df: pd.DataFrame, r: Roles) -> pd.Series:
    return df[r.date].dt.strftime("%Y-%m")


def emerging(adv: Advisor) -> list[Card]:
    cards = []
    for r in _tables(adv):
        if not r.date or not _outcomes(adv, r):
            continue
        df = _frame(adv, r)
        if df[r.date].isna().all():
            continue
        m = _months(df, r)
        months = sorted(m.dropna().unique())
        last = df[r.date].max()
        if last.day < 28 and months:
            months = months[:-1]  # incomplete last month
        if len(months) < 9:
            continue
        recent = months[-6:]
        before = months[-18:-6]
        for col, ev, tone in _outcomes(adv, r):
            y = (df[col].astype(str) == ev).where(df[col].notna())
            segs = [s for s in _segments(adv, r, df, exclude=col) if s != WEEKDAY]
            base, excluded = _applicable(df, y, segs)
            best = None
            for s in segs:
                d = pd.DataFrame({"s": df[s], "m": m, "y": y.astype(float)})[base].dropna()
                d["w"] = np.where(d["m"].isin(recent), "r", np.where(d["m"].isin(before), "b", None))
                d = d.dropna(subset=["w"])
                g = d.groupby(["s", "w"])["y"].agg(["size", "sum"]).unstack("w")
                if g.shape[0] < 2 or ("size", "r") not in g or ("size", "b") not in g:
                    continue
                g = g.fillna(0)
                tr, kr = g[("size", "r")].sum(), g[("sum", "r")].sum()
                tb, kb = g[("size", "b")].sum(), g[("sum", "b")].sum()
                for v, row in g.iterrows():
                    nr, er, nb, eb = row[("size", "r")], row[("sum", "r")], row[("size", "b")], row[("sum", "b")]
                    if nr < 50 or nb < 50 or tr - nr < 50 or tb - nb < 50:
                        continue
                    pr, pb = er / nr, eb / nb
                    qr, qb = (kr - er) / (tr - nr), (kb - eb) / (tb - nb)
                    if pr < RATE_RATIO * pb or pr - pb < RATE_DIFF or _z(er, nr, eb, nb) < Z_MIN:
                        continue
                    if qb > 0 and (pr / max(pb, 1e-9)) < 1.3 * (qr / qb):
                        continue  # everyone rose the same way: not specific to this segment
                    extra = (pr - pb) * nr
                    if best is None or extra > best[0]:
                        best = (extra, s, v, pb, pr, qb, qr, nr)
            if best:
                card = _emerging_card(adv, r, df, m, months, col, ev, tone, best, base, y)
                if card:
                    cards.append(card)
    return cards


def _emerging_card(adv, r, df, m, months, col, ev, tone, best, base, y) -> Card | None:
    extra, s, v, pb, pr, qb, qr, nr = best
    raw_ev, ev = ev, _label(adv, r, col, ev)
    window = months[-12:]
    sel = base & (df[s] == v)
    rest = base & (df[s] != v) & df[s].notna()
    rate_v = y[sel].astype(float).groupby(m[sel]).mean()
    rate_r = y[rest].astype(float).groupby(m[rest]).mean()
    n_v = y[sel].groupby(m[sel]).size()
    mid = (pb + pr) / 2
    seq = [mo for mo in window if mo in rate_v.index]
    start = None
    for i, mo in enumerate(seq):
        tail = [rate_v[x] for x in seq[i:]]
        if rate_v[mo] > mid and sum(x > mid for x in tail) >= 0.75 * len(tail):
            start = mo
            break
    if start is None:
        return None
    # SQL verification of the monthly counts of the segment
    s_sql = f"CAST({qi(s)} AS VARCHAR) = {_lit(v)} AND strftime(CAST({qi(r.date)} AS DATE), '%Y-%m') IN ({', '.join(_lit(x) for x in seq)})"
    got = dict((k, (n, e)) for k, n, e in adv.con.execute(
        f"SELECT strftime(CAST({qi(r.date)} AS DATE), '%Y-%m'), count(*), count(*) FILTER (WHERE CAST({qi(col)} AS VARCHAR) = {_lit(raw_ev)}) "
        f"FROM {qi(clean_view(r.table))} WHERE {qi(col)} IS NOT NULL AND {s_sql} GROUP BY 1").fetchall())
    for mo in seq:
        if got.get(mo, (0, 0))[0] != int(n_v.get(mo, 0)) or abs(got[mo][1] / got[mo][0] - rate_v[mo]) > 1e-9:
            return None
    t = T(adv)
    from app.engine.naming import month_label, plural_noun
    vname, sname = _val(s, v), _seg_name(adv, r, s)
    ml = lambda mo: month_label(date.fromisoformat(mo + "-01"))  # noqa: E731
    since = ml(start)
    pl = plural_noun(sname) if s != WEEKDAY else bi("الأيام", "days")
    rest_of = (t("بقية {p}", "the other {p}", p=pl) if pl else t("بقية قيم «{s}»", "the other values of «{s}»", s=sname))
    rows = [[mo, rate_v.get(mo, float("nan")) * 100, rate_r.get(mo, float("nan")) * 100] for mo in seq]
    recent = [mo for mo in seq if mo >= start][-6:]
    details = [bi("النسبة شهرياً لدى «" + vname["ar"] + "»: " + "، ".join(
                      f"{ml(mo)['ar'].split()[0]} {rate_v[mo] * 100:.1f}%" for mo in recent) + ".",
                  "Monthly share for «" + vname["en"] + "»: " + ", ".join(
                      f"{ml(mo)['en'].split()[0][:3]} {rate_v[mo] * 100:.1f}%" for mo in recent) + ".")]
    details.append(t("حالات «{e}» الإضافية بسبب الارتفاع في آخر 6 أشهر: نحو {x} حالة.",
                     "Extra «{e}» cases due to the rise in the last 6 months: about {x}.", e=_label(adv, r, col, raw_ev),
                     x=(extra, "integer")))
    action = (t("راجع ما تغيّر لدى «{v}» حول {m} (اتفاقية، سياسة، إجراء، نظام، أشخاص) وعالجه مبكراً قبل أن يتراكم أثره.",
                "Review what changed for «{v}» around {m} (agreement, policy, procedure, system, people) and fix it before it adds up.",
                v=vname, m=since) if tone == "neg" else
              t("تحقق مما تغيّر لدى «{v}» حول {m}؛ النسبة تغيرت فجأة بخلاف البقية.",
                "Check what changed for «{v}» around {m}; the share changed suddenly, unlike the rest.", v=vname, m=since))
    return Card(
        id=f"emerging:{r.table}:{col}:{ev}", tool="emerging", priority=extra,
        title=t("ارتفاع مفاجئ في نسبة «{e}» لدى «{v}» منذ {m}", "Sudden rise of «{e}» for «{v}» since {m}", e=ev, v=vname, m=since),
        finding=t("نسبة «{e}» لدى «{v}» ({s}) ارتفعت من {a} سابقاً إلى {b} في آخر 6 أشهر، بينما بقيت لدى {r} قرابة {c}. "
                  "بدأ الارتفاع في {m}.",
                  "The share of «{e}» for «{v}» ({s}) rose from {a} before to {b} in the last 6 months, while {r} stayed near {c}. "
                  "It started in {m}.",
                  e=ev, v=vname, s=sname, a=(pb * 100, "percent"), b=(pr * 100, "percent"), r=rest_of, c=(qr * 100, "percent"),
                  m=since),
        action=action, details=details,
        impact={"value": extra, "format": "integer", "kind": "estimate",
                "text": t("حالات إضافية بسبب الارتفاع في آخر 6 أشهر: {x}", "Extra cases due to the rise in the last 6 months: {x}",
                          x=(extra, "integer"))},
        confidence="high" if nr >= 300 else "medium",
        table={"columns": [bi("الشهر", "Month"), bi(f"«{v}» %", f"«{v}» %"), bi("البقية %", "Rest %")],
               "formats": [None, "percent", "percent"], "rows": rows},
        params={"table": r.table, "column": col, "event": raw_ev, "segment": s, "value": str(v), "since": start},
        checks=["monthly rates: pandas = DuckDB SQL", "two-proportion z-test"], tags=["outcomes", "trend"])


# ============================================================ 3. peer gaps


def _direction(adv: Advisor, r: Roles, measure: str) -> str:
    txt = _text_of(adv, r.table, measure)
    if _has(txt, LOWER_BETTER):
        return "lower"
    if _has(txt, HIGHER_BETTER) or r.roles.get(measure) == "rating":
        return "higher"
    if measure and measure == r.revenue:        # the line total of sales: more per record is more income
        return "higher"
    return "neutral"


SAME_MOVE = 0.9         # measures whose unit averages move together (subtotal, tax, total) are one difference
MONEY_ROLES = ("amount", "cost", "salary", "price")


def peer_gaps(adv: Advisor) -> list[Card]:
    cards = []
    for r in _tables(adv):
        # how units PERFORM (waiting time, rating, value handled...), not what items ARE (a unit price or cost
        # differs between products by nature)
        measures = [c for c in r.measures if r.roles.get(c) not in ("count", "quantity", "price", "cost")]
        if not measures:
            continue
        # comparable units that act: people, branches / places, or references to them (doctor id, driver id)
        units = [c for c, ty in r.types.items() if ty == "text" and r.roles.get(c) in UNIT_ROLES]
        if not units:
            continue
        df = _frame(adv, r, measures)
        _ONE.clear()
        cats = [c for c in r.entities if c not in units and 2 <= df[c].nunique() <= 50]
        for u in dict.fromkeys(units):
            if not 5 <= df[u].nunique() <= 500:
                continue
            parent = _parent(df, u, cats)
            found = [(meas, f) for meas in measures if (f := _peer_outlier(df, u, parent, meas))]
            for group in _same_difference(df, r, u, found):
                card = _peer_card(adv, r, df, u, parent, group, cats)
                if card:
                    cards.append(card)
    return cards


def _parent(df: pd.DataFrame, u: str, cats: list[str]) -> str | None:
    """The most specific category each unit belongs to (a doctor's department, a driver's city)."""
    best = None
    for c in cats:
        d = df[[u, c]].dropna()
        k = d.groupby(u)[c].nunique()
        if len(k) and (k <= 1).mean() >= 0.99:
            sizes = d.drop_duplicates([u, c]).groupby(c).size()
            if (sizes >= 4).sum() >= 1 and (best is None or len(sizes) > best[1]):
                best = (c, len(sizes))
    return best[0] if best else None


def _peer_outlier(df, u, parent, meas):
    d = df[[u, meas] + ([parent] if parent else [])].dropna()
    if parent:
        d = d.assign(_p=d[parent])
    else:
        d = d.assign(_p="__all__")
    stats = d.groupby(["_p", u])[meas].agg(["mean", "size"]).reset_index()
    stats = stats[stats["size"] >= MIN_SEGMENT]
    best = None
    for p, g in stats.groupby("_p"):
        if len(g) < 4:
            continue
        med = g["mean"].median()
        mad = (g["mean"] - med).abs().median() * 1.4826
        if med == 0 or mad == 0:
            continue
        for _, row in g.iterrows():
            z = (row["mean"] - med) / mad
            rel = (row["mean"] - med) / abs(med)
            if abs(z) >= PEER_Z and abs(rel) >= PEER_REL and (best is None or abs(z) > abs(best["z"])):
                best = {"unit": row[u], "parent": p, "value": row["mean"], "n": int(row["size"]), "median": med, "z": z,
                        "rel": rel, "peers": g.sort_values("mean", ascending=False)[[u, "mean", "size"]].values.tolist()}
    return best


def _same_difference(df: pd.DataFrame, r: Roles, u: str, found: list) -> list[list]:
    """One alert per real difference: a branch whose subtotal, tax and total are all high has ONE finding (its
    orders are bigger), shown on the main measure with the others as supporting facts."""
    groups: list[list] = []
    rest = sorted(found, key=lambda x: (x[0] != r.revenue, -abs(x[1]["z"])))
    means = {}
    while rest:
        head, rest = rest[0], rest[1:]
        same, other = [head], []
        for m, f in rest:
            if f["unit"] == head[1]["unit"] and f["parent"] == head[1]["parent"] and (f["rel"] > 0) == (head[1]["rel"] > 0):
                for c in (head[0], m):
                    if c not in means:
                        means[c] = df.groupby(u)[c].mean()
                corr = means[head[0]].corr(means[m])
                if corr == corr and corr >= SAME_MOVE:
                    same.append((m, f))
                    continue
            other.append((m, f))
        groups.append(same)
        rest = other
    return groups


def _fmt(r: Roles, col: str) -> str:
    return "money" if r.roles.get(col) in MONEY_ROLES else "number"


_ONE: dict = {}


def _one_to_one(df: pd.DataFrame, u: str, c: str) -> bool:
    """Each unit has one value of `c` (a branch has one city): an attribute of the unit, not of its records."""
    key = (id(df), u, c)
    if key not in _ONE:
        k = df[[u, c]].dropna().groupby(u)[c].nunique()
        _ONE[key] = bool(len(k) > 0 and (k <= 1).mean() >= 0.99)
    return _ONE[key]


def _unit_desc(adv: Advisor, r: Roles, df: pd.DataFrame, u: str, x: str) -> tuple[str | None, list[str]]:
    """What the code «BR-159» is: its name and its fixed attributes (city, type) - from the same table or from a
    reference table (a branches list) that has the same column."""
    name, attrs = None, []
    rows = df[u] == x
    for c in r.types:
        if c == u or r.types[c] != "text" or r.roles.get(c) not in ("entity_name", "geo", "category") or c not in df:
            continue
        vals = df.loc[rows, c].dropna().unique()
        if len(vals) != 1 or not _one_to_one(df, u, c):
            continue
        if r.roles.get(c) == "entity_name" and name is None:
            name = str(vals[0])
        else:
            attrs.append(str(vals[0]))
    for t2 in adv.tables.values():
        if t2.table == r.table or u not in t2.types or adv.rows[t2.table] > 20000:
            continue
        extra = [c for c, ty in t2.types.items() if c != u and ty == "text" and t2.roles.get(c) in ("entity_name", "geo", "category")]
        if not extra:
            continue
        try:
            got = adv.con.execute(f"SELECT {', '.join(qi(c) for c in extra[:4])} FROM {qi(clean_view(t2.table))} "
                                  f"WHERE CAST({qi(u)} AS VARCHAR) = {_lit(x)} LIMIT 2").fetchall()
        except Exception:
            continue
        if len(got) != 1:
            continue
        for c, v in zip(extra[:4], got[0]):
            if v is None:
                continue
            if t2.roles.get(c) == "entity_name" and name is None:
                name = str(v)
            else:
                attrs.append(str(v))
    attrs = [a for i, a in enumerate(attrs) if a not in attrs[:i] and not (name and a in name) and a != x]
    return (name if name != x else None), attrs[:3]


def _distinct(df: pd.DataFrame, u: str, x: str, meas: str, cats: list[str], rel: float):
    """The clearest reason in the data itself: a group that is far more (or less) frequent in this unit than in
    the others AND that moves the measure the same way everywhere (a branch selling more electronics has bigger
    orders)."""
    inside = df[u] == x
    best = None
    for c in cats:
        if c == u or _one_to_one(df, u, c):
            continue
        a = df.loc[inside, c].value_counts(normalize=True)
        out = df.loc[~inside, [c, meas]].dropna()
        if out.empty:
            continue
        b = out[c].value_counts(normalize=True)
        base = out[meas].mean()
        if not base:
            continue
        by = out.groupby(c)[meas].mean()
        for v in set(a.index) | set(b.index):
            gap = a.get(v, 0.0) - b.get(v, 0.0)
            eff = (by.get(v, base) - base) / abs(base)
            if abs(gap) < 0.10 or abs(eff) < 0.10 or gap * eff * rel <= 0:
                continue
            score = abs(gap * eff)
            if best is None or score > best["score"]:
                best = {"col": c, "value": v, "in": a.get(v, 0.0) * 100, "out": b.get(v, 0.0) * 100,
                        "mean": by.get(v, base), "base": base, "score": score}
    return best


def _peer_card(adv, r, df, u, parent, group, cats) -> Card | None:
    meas, f = group[0]
    got = adv.con.execute(f"SELECT avg({qi(meas)}), count({qi(meas)}) FROM {qi(clean_view(r.table))} WHERE "
                          f"CAST({qi(u)} AS VARCHAR) = {_lit(f['unit'])} AND {qi(meas)} IS NOT NULL"
                          + (f" AND CAST({qi(parent)} AS VARCHAR) = {_lit(f['parent'])}" if parent else "")).fetchone()
    if got[1] != f["n"] or not math.isclose(got[0], f["value"], rel_tol=1e-9):
        return None
    from app.engine.naming import one_of, plural_noun, rows_label, unit_noun
    t = T(adv)
    x = str(f["unit"])
    fmt = _fmt(r, meas)
    direction = _direction(adv, r, meas)
    up = f["rel"] > 0
    worse = (direction == "lower" and up) or (direction == "higher" and not up)
    better = (direction == "lower" and not up) or (direction == "higher" and up)
    ulab, mname = _display(adv, r.table, u), _display(adv, r.table, meas)
    noun = unit_noun(ulab)
    plural = plural_noun(ulab)
    name, attrs = _unit_desc(adv, r, df, u, x)
    who_short = bi(f"{noun['ar']} «{x}»", f"{noun['en']} «{x}»")
    desc = ([name] if name else []) + attrs
    who = bi(who_short["ar"] + (f" ({'، '.join(desc)})" if desc else ""),
             who_short["en"] + (f" ({', '.join(desc)})" if desc else ""))
    k = len(f["peers"])
    where = t(" في «{p}»", " in «{p}»", p=str(f["parent"])) if parent else bi("", "")
    among = (t("بين {k} من {pl}{w}", "among {k} {pl}{w}", k=(k, "integer"), pl=plural, w=where) if plural else
             t("بين {k} قيمة لـ«{n}»{w}", "among {k} values of «{n}»{w}", k=(k, "integer"), n=noun, w=where))
    order = [str(p[0]) for p in f["peers"]]          # highest first
    rank = order.index(x) + 1 if x in order else None
    if rank == 1:
        pos = bi("وهو الأعلى في المقارنة.", "It is the highest of them.")
    elif rank == k:
        pos = bi("وهو الأقل في المقارنة.", "It is the lowest of them.")
    elif rank:
        pos = t("وترتيبه {i} من {k} من الأعلى.", "It ranks {i} of {k} from the top.", i=(rank, "integer"), k=(k, "integer"))
    else:
        pos = bi("", "")
    sem = next((s for s in adv.semantic["tables"] if s["name"] == r.table), {})
    id_col = next((c["name"] for c in sem.get("columns", []) if c.get("role") == "id"), None)
    rl = rows_label(_display(adv, r.table, id_col) if id_col else None, _table_name(adv, r.table), r.table, sem.get("grain"))
    n_txt = t("({l}: {n})", "({l}: {n})", l=rl, n=(f["n"], "integer"))
    each = one_of(rl)
    pct = (abs(f["rel"]) * 100, "percent")
    why = _distinct(df, u, x, meas, [c for c in cats if c != parent], f["rel"])
    hint = (t("، وابدأ بأثر «{v}» (التفصيل أدناه)", " - start with the effect of «{v}» (see below)", v=str(why["value"]))
            if why else bi("", ""))
    if f["value"] == 0:
        title = t("{w}: «{m}» صفر في كل السجلات", "{w}: «{m}» is zero on every record", w=who_short, m=mname)
        finding = t("قيمة «{m}» لدى {w} صفر في كل السجلات {c}، بينما المعتاد {a} هو {med} {e} (الوسيط).",
                    "«{m}» for {w} is zero on every record {c}, while the usual value {a} is {med} {e} (median).",
                    m=mname, w=who, c=n_txt, a=among, med=(f["median"], fmt), e=each)
        action = t("تأكد: هل هذه الخدمة أو هذا البند غير موجود لدى {w} أصلاً (فيكون الصفر طبيعياً)، أم أن القيم لا تُدخل "
                   "هناك؟ إن كانت لا تُدخل فصحّح طريقة الإدخال، لأن غيابها يُنقص الأرقام في كل التقارير.",
                   "Check: does {w} not have this service or item at all (then zero is normal), or are the values not "
                   "being entered there? If they are not entered, fix the entry, because the gap lowers every report.",
                   w=who_short)
    else:
        title = t("{w}: متوسط {m} {d} من المعتاد بـ {p}", "{w}: average {m} {d} the usual by {p}",
                  w=who_short, m=mname, d=bi("أعلى" if up else "أقل", "above" if up else "below"), p=pct)
        finding = t("متوسط {m} لدى {w} هو {v} {e}، بينما المعتاد {a} هو {med} (الوسيط)، أي {d} بـ {p}. {pos} {c}",
                    "Average {m} for {w} is {v} {e}, while the usual value {a} is {med} (median): {p} {d}. {pos} {c}",
                    m=mname, w=who, v=(f["value"], fmt), a=among, med=(f["median"], fmt), e=each,
                    d=bi("أعلى" if up else "أقل", "higher" if up else "lower"), p=pct, pos=pos, c=n_txt)
        if worse:
            action = t("راجع طريقة العمل لدى {w} (الجدولة، الإجراءات، ضغط العمل، التدريب) مقارنةً بأفضل النظراء، "
                       "واجعل الهدف الوصول إلى المعتاد ({med}).",
                       "Review how {w} works (scheduling, procedures, load, training) against the best peers, and aim "
                       "for the usual level ({med}).", w=who_short, med=(f["median"], fmt))
        elif better:
            action = t("اعرف ما يفعله {w} بشكل مختلف (الإجراءات، الفريق، طريقة الخدمة) وانقله إلى البقية.",
                       "Find out what {w} does differently (procedures, team, way of serving) and carry it to the rest.",
                       w=who_short)
        else:
            action = t("افتح سجلات {w} وتأكد أولاً أن القيم صحيحة وليست خطأ إدخال. إن كانت صحيحة فالفرق يعكس طبيعته "
                       "(الحجم أو نوع العمل أو العملاء)، فقارنه بنظراء من نفس النوع عند وضع الأهداف{h}.",
                       "Open the records of {w} and first make sure the values are right, not entry errors. If they are, "
                       "the gap reflects what it is (size, kind of work or customers), so compare it with similar peers "
                       "when setting targets{h}.", w=who_short, h=hint)
    details = []
    for m2, f2 in group[1:]:
        details.append(t("{m}: {v} مقابل {med} المعتاد ({c}) - الفرق نفسه، لأنه يتحرك مع {m0}.",
                         "{m}: {v} vs a usual {med} ({c}) - the same difference, as it moves with {m0}.",
                         m=_display(adv, r.table, m2), v=(f2["value"], _fmt(r, m2)), med=(f2["median"], _fmt(r, m2)),
                         c=(f2["rel"] * 100, "change"), m0=mname))
    if why and why["in"] == 0:
        details.append(t("أقرب تفسير من البيانات: لا يوجد لدى {w} أي سجل «{v}» ({c})، مقابل {b} من سجلات البقية، "
                         "ومتوسط {m} في «{v}» {mv} مقابل {base} لغيرها.",
                         "Closest explanation in the data: {w} has no «{v}» records ({c}) vs {b} of the records elsewhere, "
                         "and average {m} for «{v}» is {mv} vs {base} for the rest.",
                         v=str(why["value"]), c=_display(adv, r.table, why["col"]), b=(why["out"], "percent"),
                         w=who_short, m=mname, mv=(why["mean"], fmt), base=(why["base"], fmt)))
    elif why:
        details.append(t("أقرب تفسير من البيانات: «{v}» ({c}) تمثل {a} من سجلات {w} مقابل {b} في البقية، ومتوسط {m} "
                         "في «{v}» عموماً {mv} مقابل {base} لبقية السجلات.",
                         "Closest explanation in the data: «{v}» ({c}) is {a} of the records of {w} vs {b} elsewhere, and "
                         "average {m} for «{v}» is {mv} overall vs {base} for other records.",
                         v=str(why["value"]), c=_display(adv, r.table, why["col"]), a=(why["in"], "percent"),
                         b=(why["out"], "percent"), w=who_short, m=mname, mv=(why["mean"], fmt), base=(why["base"], fmt)))
    names = {}
    for c in r.types:
        if r.roles.get(c) == "entity_name" and c in df and c != u and _one_to_one(df, u, c):
            names = df[[u, c]].dropna().drop_duplicates(u).set_index(u)[c].astype(str).to_dict()
            break
    show = lambda p: f"«{p[0]}{(' - ' + names[p[0]]) if p[0] in names and names[p[0]] != p[0] else ''}» "  # noqa: E731
    if k >= 6:
        hi = [p for p in f["peers"][:3]]
        lo = [p for p in f["peers"][-3:]][::-1]
        details.append(bi("الأعلى: " + "، ".join(show(p) + t("{v}", "{v}", v=(p[1], fmt))["ar"] for p in hi)
                          + " - الأقل: " + "، ".join(show(p) + t("{v}", "{v}", v=(p[1], fmt))["ar"] for p in lo) + ".",
                          "Highest: " + ", ".join(show(p) + t("{v}", "{v}", v=(p[1], fmt))["en"] for p in hi)
                          + " - lowest: " + ", ".join(show(p) + t("{v}", "{v}", v=(p[1], fmt))["en"] for p in lo) + "."))
    rows = [[str(a), b, int(c)] for a, b, c in f["peers"][:15]]
    return Card(
        id=f"peer_gaps:{r.table}:{u}:{meas}", tool="peer_gaps", priority=abs(f["z"]) * (2 if worse else 1),
        title=title, finding=finding, action=action,
        why=t("المقارنة بالوسيط (القيمة المعتادة) لنظراء من نفس الفئة، والفرق أبعد بكثير من التفاوت المعتاد بينهم.",
              "Compared with the median (usual value) of peers of the same group, and far beyond their usual spread."),
        confidence="high" if f["n"] >= 200 else "medium",
        table={"columns": [ulab, bi(f"متوسط {mname['ar']}", f"Average {mname['en']}"), bi("السجلات", "Records")],
               "formats": [None, fmt, "integer"], "rows": rows},
        params={"table": r.table, "unit": u, "measure": meas, "parent": parent, "value": x,
                "also": [m2 for m2, _ in group[1:]],
                "tone": "bad" if worse else "good" if better and f["value"] != 0 else "neutral"},
        checks=["unit average: pandas = DuckDB SQL", "robust z against peers"], tags=["performance"], details=details)


# ============================================================ 4. workload


def workload(adv: Advisor) -> list[Card]:
    cards = []
    acts = [r for r in _tables(adv) if r.date]
    for a in acts:
        for b in adv.tables.values():
            if b.table == a.table or adv.rows[b.table] > 0.2 * adv.rows[a.table] or adv.rows[b.table] < 5:
                continue
            if not _is_resource(adv, b):
                continue
            # groups both tables share (department, branch, city) - not the item the rows describe
            shared = [c for c in a.types if c in b.types and a.types[c] == "text" and b.types[c] == "text"
                      and a.roles.get(c) in ("category", "geo") and b.roles.get(c) in ("category", "geo")]
            if not shared:
                continue
            card = _workload_card(adv, a, b, shared)
            if card:
                cards.append(card)
    return cards


def _is_resource(adv: Advisor, b: Roles) -> bool:
    """A table listing resources that do the work: people (a name or a salary column) or, by its name or its
    columns' names, staff / vehicles / rooms."""
    if any(role in ("person_name", "salary") for role in b.roles.values()):
        return True
    names = " ".join([b.table, _table_name(adv, b.table)["ar"], _table_name(adv, b.table)["en"]] + list(b.types)).lower()
    return _has(names, RESOURCE_WORDS)


def _loads(adv, a, b, cols):
    da = adv.frame(a.table, cols).dropna(subset=cols).groupby(cols).size()
    db = adv.frame(b.table, cols).dropna(subset=cols).groupby(cols).size()
    j = pd.DataFrame({"act": da, "res": db}).dropna()
    j = j[j["res"] > 0]
    j["load"] = j["act"] / j["res"]
    return j


def _workload_card(adv, a, b, shared) -> Card | None:
    best = None
    for c in shared:
        j = _loads(adv, a, b, [c])
        if len(j) < 3:
            continue
        med = float(j["load"].median())
        j["excess"] = j["act"] - med * j["res"]
        top = j.sort_values("load", ascending=False).iloc[0]
        if top["load"] >= LOAD_RATIO * med and (best is None or top["excess"] > best[1]["excess"]):
            best = (c, top, med, j)
    if not best:
        return None
    c, top, med, j = best
    key = top.name if not isinstance(top.name, tuple) else top.name[0]
    # SQL verification
    na = adv.con.execute(f"SELECT count(*) FROM {qi(clean_view(a.table))} WHERE CAST({qi(c)} AS VARCHAR) = {_lit(key)}").fetchone()[0]
    nb = adv.con.execute(f"SELECT count(*) FROM {qi(clean_view(b.table))} WHERE CAST({qi(c)} AS VARCHAR) = {_lit(key)}").fetchone()[0]
    if na != int(top["act"]) or nb != int(top["res"]):
        return None
    need = math.ceil(top["act"] / med - top["res"])
    low = j.sort_values("load").iloc[0]
    t = T(adv)
    aname, bname, cname = _table_name(adv, a.table), _table_name(adv, b.table), _display(adv, a.table, c)
    extra_tables = []
    for c2 in shared:  # the same view one level deeper (e.g. department within each hospital)
        if c2 == c:
            continue
        j2 = _loads(adv, a, b, [c, c2])
        if len(j2) >= 4:
            j2 = j2.sort_values("load", ascending=False).head(10)
            extra_tables.append({"title": t("التفصيل حسب {x} و{y}", "Detail by {x} and {y}", x=cname, y=_display(adv, a.table, c2)),
                                 "columns": [cname, _display(adv, a.table, c2), bi(aname["ar"], aname["en"]), bi(bname["ar"], bname["en"]),
                                             bi("لكل واحد", "Per one")],
                                 "formats": [None, None, "integer", "integer", "number"],
                                 "rows": [[str(i[0]), str(i[1]), int(x["act"]), int(x["res"]), x["load"]] for i, x in j2.iterrows()]})
    from app.engine.naming import plural_noun, singular, unit_noun
    one = singular(bname["ar"])
    per = bi(f"لكل {one}" if one else f"لكل واحد من {bname['ar']}", f"per {bname['en'].rstrip('s').lower()}")
    fmt = "integer" if med >= 100 else "number"
    gname = unit_noun(cname)
    others = plural_noun(cname) or bi("القيم", "groups")
    lo_name = str(low.name if not isinstance(low.name, tuple) else low.name[0])
    details = []
    if a.date:
        d0, d1 = adv.date_range(a.table, a.date)
        months = max(1, round((d1 - d0).days / 30.44)) if d0 and d1 else 0
        if months >= 2:
            details.append(t("شهرياً: نحو {x} من {a} {p} في «{g}» مقابل {y} في المعتاد (على {n} شهراً من البيانات).",
                             "Per month: about {x} {a} {p} in «{g}» vs {y} usually (over {n} months of data).",
                             x=(round(top["load"] / months), "integer"), a=aname, p=per, g=str(key),
                             y=(round(med / months), "integer"), n=(months, "integer")))
    details.append(t("في «{g}»: {na} من {a} و{nb} من {b}.", "In «{g}»: {na} {a} and {nb} {b}.", g=str(key),
                     na=(int(top["act"]), "integer"), a=aname, nb=(int(top["res"]), "integer"), b=bname))
    if extra_tables:
        r0 = extra_tables[0]["rows"][0]
        details.append(t("الأشد ضغطاً بالتفصيل: «{a} / {b}» بـ{v} {p}.", "Heaviest in detail: «{a} / {b}» at {v} {p}.",
                         a=r0[0], b=r0[1], v=(r0[4], fmt), p=per))
    details.append(t("الأقل ضغطاً: «{lo}» بـ{ll} {p}.", "Least loaded: «{lo}» at {ll} {p}.", lo=lo_name,
                     ll=(low["load"], fmt), p=per))
    return Card(
        id=f"workload:{a.table}:{b.table}:{c}", tool="workload", priority=float(top["excess"]),
        title=t("ضغط عمل مرتفع في «{g}»: {l} من {a} {p} مقابل {m} معتاد",
                "Heavy workload in «{g}»: {l} {a} {p} vs a usual {m}",
                g=str(key), l=(top["load"], fmt), a=aname, p=per, m=(med, fmt)),
        finding=t("في {gn} «{g}» يقع على كل واحد من {b} في المتوسط {l} من {a} على كامل فترة البيانات، بينما المعتاد (الوسيط) "
                  "بين بقية {o} {m}، أي أكثر بـ {x}.",
                  "In {gn} «{g}» each of the {b} handles {l} {a} on average over the whole data period, while the usual (median) "
                  "across the others is {m}: {x} more.",
                  gn=gname, g=str(key), b=bname, l=(top["load"], fmt), a=aname, m=(med, fmt), o=others,
                  x=((top["load"] - med) / med * 100, "percent")),
        details=details,
        action=t("أعد توزيع {b}: لتصل «{g}» إلى الحمل المعتاد تحتاج نحو {n} إضافيين، ويمكن النقل من «{lo}» الأقل ضغطاً.",
                 "Rebalance {b}: «{g}» needs about {n} more to reach the usual load; «{lo}» is the least loaded.",
                 b=bname, g=str(key), n=(need, "integer"), lo=lo_name),
        why=t("الحمل = عدد سجلات {a} مقسوماً على عدد {b} في نفس المجموعة، على كامل الفترة.",
              "Load = records of {a} divided by the number of {b} in the same group, over the whole period.", a=aname, b=bname),
        impact={"value": need, "format": "integer", "kind": "estimate",
                "text": t("موارد إضافية مطلوبة في «{g}»: {n}", "Extra resources needed in «{g}»: {n}", g=str(key), n=(need, "integer"))},
        confidence="medium",
        table={"columns": [cname, aname, bname, bi("لكل واحد", "Per one")], "formats": [None, "integer", "integer", "number"],
               "rows": [[str(i), int(x["act"]), int(x["res"]), x["load"]] for i, x in j.sort_values("load", ascending=False).iterrows()]},
        extra_tables=extra_tables,
        params={"table": a.table, "resources": b.table, "by": c},
        checks=["group counts: pandas = DuckDB SQL"], tags=["capacity"])


def _table_name(adv: Advisor, table: str) -> dict:
    for t in adv.semantic["tables"]:
        if t["name"] == table:
            d = t.get("display_name")
            if isinstance(d, dict):
                return d
    return bi(table, table)


# ============================================================ 5. trend drivers


def trend_drivers(adv: Advisor) -> list[Card]:
    cards = []
    for r in _tables(adv):
        if not r.date or adv.rows[r.table] < 500:
            continue
        lo, hi = adv.date_range(r.table, r.date)
        if not lo or (hi - lo).days < 400:
            continue
        expr, fmt = _money_expr(r)
        if not expr or any(r.roles.get(c) == "salary" for c in r.types if "{" + c + "}" in expr):
            continue  # a count of rows or a salary roll by hiring date is not a business trend
        agg = "sum"
        last_year = hi.year if (hi.month == 12 and hi.day >= 28) else hi.year - 1
        cur = (date(last_year, 1, 1), date(last_year + 1, 1, 1))
        prev = (date(last_year - 1, 1, 1), date(last_year, 1, 1))
        label = (str(last_year), str(last_year - 1))
        if prev[0] < date(lo.year, lo.month, 1):
            continue
        f = lambda w: [{"column": "{" + r.date + "}", "op": ">=", "value": w[0].isoformat()},  # noqa: E731
                       {"column": "{" + r.date + "}", "op": "<", "value": w[1].isoformat()}]
        a, b = adv.scalar(r.table, agg, expr, f(cur)), adv.scalar(r.table, agg, expr, f(prev))
        ch = pct_change(a, b)
        if ch is None or abs(ch) < TREND_MIN:
            continue
        drivers = None
        outcome_cols = {c for c, _, _ in _outcomes(adv, r)}
        # explain the change by what the business manages (branch, category, product) before anything else
        managed = [c for c in (r.location, r.category, r.item) if c]
        for s in managed + [c for c in r.entities if c not in managed]:
            if s in outcome_cols or (drivers is not None and drivers[1] in managed and s not in managed):
                continue
            k = adv.con.execute(f"SELECT count(DISTINCT {qi(s)}) FROM {qi(clean_view(r.table))}").fetchone()[0]
            if not 2 <= k <= 50:
                continue  # thousands of products cannot be read as "drivers"
            try:
                ga, gb = adv.groups(r.table, s, agg, expr, f(cur)), adv.groups(r.table, s, agg, expr, f(prev))
            except Exception:
                continue
            if not 2 <= len(set(ga) | set(gb)) <= 50:
                continue
            diffs = sorted(((k, (ga.get(k) or 0) - (gb.get(k) or 0), gb.get(k) or 0, ga.get(k) or 0) for k in set(ga) | set(gb)),
                           key=lambda x: -x[1] if ch > 0 else x[1])
            lead = abs(diffs[0][1]) / abs(a - b) if a != b else 0
            if drivers is None or lead > drivers[0]:
                drivers = (lead, s, diffs)
        cards.append(_trend_card(adv, r, expr, fmt, a, b, ch, label, drivers))
    return cards


def _trend_card(adv, r, expr, fmt, a, b, ch, label, drivers) -> Card:
    t = T(adv)
    what = _display(adv, r.table, expr.strip("{}")) if expr and expr.count("{") == 1 else \
        (bi("القيمة", "value") if expr else bi(f"عدد سجلات {_table_name(adv, r.table)['ar']}", f"{_table_name(adv, r.table)['en']} records"))
    up = ch > 0
    lead = bi("", "")
    table = None
    if drivers:
        _, s, diffs = drivers
        top = diffs[:3]
        lead = t(" أكبر المساهمين حسب {s}: {l}.", " Biggest contributors by {s}: {l}.", s=_display(adv, r.table, s),
                 l=bi("، ".join(f"«{k}» ({_sign(d)})" for k, d, _, _ in top), ", ".join(f"«{k}» ({_sign(d)})" for k, d, _, _ in top)))
        table = {"columns": [_display(adv, r.table, s), bi(label[1], label[1]), bi(label[0], label[0]), bi("التغير", "Change")],
                 "formats": [None, fmt, fmt, "change"],
                 "rows": [[str(k), p, c, pct_change(c, p)] for k, _, p, c in diffs[:12]]}
    return Card(
        id=f"trend_drivers:{r.table}", tool="trend_drivers", priority=abs(a - b),
        title=t("{w}: {c} في {y1} مقارنة بـ{y0}", "{w}: {c} in {y1} vs {y0}", w=what, c=(ch, "change"), y1=label[0], y0=label[1]),
        finding=t("إجمالي «{w}»: {a} في {y1} مقابل {b} في {y0}.{l}", "Total «{w}»: {a} in {y1} vs {b} in {y0}.{l}",
                  w=what, a=(a, fmt), b=(b, fmt), y1=label[0], y0=label[1], l=lead),
        action=(t("ادعم مصادر النمو الأكبر (الطاقة، والتوفر، والتسويق) وراقب أن لا يتراجع غيرها.",
                  "Back the biggest growth sources (capacity, availability, marketing) and watch that others do not slip.")
                if up else
                t("ركّز على أكبر مصادر التراجع أولاً: افهم السبب في كل منها وضع خطة استعادة بأهداف شهرية.",
                  "Start with the biggest sources of the decline: find the cause in each and set a recovery plan with monthly targets.")),
        impact={"value": a - b, "format": fmt, "kind": "exact",
                "text": t("الفرق بين السنتين: {d}", "Difference between the two years: {d}", d=(a - b, fmt))},
        confidence="high", table=table,
        params={"table": r.table}, checks=["yearly totals and groups: SQL = pandas"], tags=["trend"])


def _sign(d: float) -> str:
    return ("+" if d >= 0 else "−") + f"{abs(d):,.0f}"
