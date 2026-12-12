"""The analytical PDF report of the dashboard view the user is looking at (table, period, filters).

Not a printout of the screen: a written analysis. Every number comes from the explorer (which checks totals
against their parts) or from SQL on the same clean data and the same filters; every sentence is generated from
those numbers by code - no language model writes a figure. Sections appear only when the data supports them, so
the same report works for orders, claims, visits, payroll or anything else.

Sections: cover - executive summary - all indicators - trend - breakdown by every dimension - averages by
segment - rates of bad outcomes by segment - time patterns - advisor recommendations - targets - alerts -
data quality and method."""

from __future__ import annotations

import base64
import html
import json
import math
import re
from calendar import monthrange
from datetime import date, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.engine.db import qi
from app.engine.explore import _roles, _src, _where, explore, meta
from app.engine.storage import Project
from app.reports.builder import HERE, VENDOR, html_to_pdf

RIYAL = ('<svg class="riyal" viewBox="0 0 1124.14 1256.39" aria-label="ريال سعودي"><path d="M699.62,1113.02h0c-20.06,'
         '44.48-33.32,92.75-38.4,143.37l424.51-90.24c20.06-44.47,33.31-92.75,38.4-143.37l-424.51,90.24Z"/><path d="M1085.73,'
         '895.8c20.06-44.47,33.32-92.75,38.4-143.37l-330.68,70.33v-135.2l292.27-62.11c20.06-44.47,33.32-92.75,38.4-143.37l'
         '-330.68,70.27V66.13c-50.67,28.45-95.67,66.32-132.25,110.99v403.35l-132.25,28.11V0c-50.67,28.44-95.67,66.32-132.25,'
         '110.99v525.69l-295.91,62.88c-20.06,44.47-33.33,92.75-38.42,143.37l334.33-71.05v170.26l-358.3,76.14c-20.06,44.47-'
         '33.32,92.75-38.4,143.37l375.04-79.7c30.53-6.35,56.77-24.4,73.83-49.24l68.78-101.97v-.02c7.14-10.55,11.3-23.27,'
         '11.3-36.97v-149.98l132.25-28.11v270.4l424.53-90.28Z"/></svg>')

MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]
DAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
YES = {"نعم", "yes", "true", "1", "y", "صح"}
ROLE_ORDER = {"location": 0, "geo": 1, "category": 2, "item": 3, "entity_name": 3, "foreign_key": 5}
MAX_DIMS = 7
MAX_ROWS = 12          # rows per breakdown table
MIN_SEGMENT_ROWS = 30  # a rate or average of a smaller group is not compared

T = {
    "ar": {
        "dir": "rtl", "title": "تقرير تحليلي", "period": "الفترة", "filters": "الفلاتر", "none": "بدون فلاتر",
        "generated": "تاريخ الإنشاء", "records": "السجلات المحللة", "toc": "المحتويات", "exec": "الملخص التنفيذي",
        "kpis": "المؤشرات الرئيسية", "trend": "الاتجاه عبر الزمن", "breakdown": "التفصيل حسب",
        "avgs": "المتوسطات حسب القطاع", "rates": "النسب حسب القطاع", "time": "أنماط الوقت",
        "advisor": "ملاحظات وتوصيات المستشار", "targets": "الأهداف", "alerts": "التنبيهات المفتوحة",
        "quality": "جودة البيانات والمنهجية", "indicator": "المؤشر", "value": "القيمة", "prev": "الفترة السابقة",
        "change": "التغير", "yoy": "العام الماضي", "share": "الحصة", "rank": "#", "others": "أخرى",
        "month": "الشهر", "partial": "غير مكتمل", "count": "عدد السجلات", "rate": "النسبة", "overall": "الإجمالي",
        "weekday": "حسب يوم الأسبوع", "hour": "حسب الساعة", "heat": "النشاط حسب اليوم والساعة",
        "all_data_note": "هذه التوصيات محسوبة على كل البيانات، لا على الفترة والفلاتر المختارة فقط.",
        "impact": "الأثر المتوقع", "action": "الإجراء المقترح", "why": "لماذا", "confidence": "الثقة",
        "conf": {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"},
        "target": "الهدف", "met": "حققوا الهدف", "missed": "لم يحققوا", "members": "العناصر",
        "q_rows": "سطور الملف", "q_excl": "سطور مستبعدة", "q_blank": "خلايا مستبعدة", "q_clean": "السطور المستخدمة",
        "q_issues": "المشكلات الحرجة التي عولجت", "q_policy": "سياسة المعالجة",
        "method": "طريقة الحساب والتحقق", "checks_ok": "اجتازت كل فحوص المطابقة",
        "checks_bad": "لم تتطابق بعض الفحوص", "page": "صفحة", "of": "من", "better_up": "الأعلى أفضل",
        "better_down": "الأقل أفضل", "no_prev": "لا توجد فترة سابقة مماثلة في البيانات للمقارنة.",
        "all": "كل البيانات", "to": "إلى", "days": "يوماً",
    },
    "en": {
        "dir": "ltr", "title": "Analytical report", "period": "Period", "filters": "Filters", "none": "No filters",
        "generated": "Generated", "records": "Records analysed", "toc": "Contents", "exec": "Executive summary",
        "kpis": "Key indicators", "trend": "Trend over time", "breakdown": "Breakdown by",
        "avgs": "Averages by segment", "rates": "Rates by segment", "time": "Time patterns",
        "advisor": "Advisor findings and recommendations", "targets": "Targets", "alerts": "Open alerts",
        "quality": "Data quality and method", "indicator": "Indicator", "value": "Value", "prev": "Previous period",
        "change": "Change", "yoy": "Last year", "share": "Share", "rank": "#", "others": "Others",
        "month": "Month", "partial": "partial", "count": "Records", "rate": "Rate", "overall": "Overall",
        "weekday": "By weekday", "hour": "By hour", "heat": "Activity by day and hour",
        "all_data_note": "These recommendations are computed on all the data, not only the selected period and filters.",
        "impact": "Expected impact", "action": "Suggested action", "why": "Why", "confidence": "Confidence",
        "conf": {"high": "high", "medium": "medium", "low": "low"},
        "target": "Target", "met": "met the target", "missed": "missed", "members": "members",
        "q_rows": "Rows in the file", "q_excl": "Rows excluded", "q_blank": "Cells excluded", "q_clean": "Rows used",
        "q_issues": "Critical problems handled", "q_policy": "Handling policy",
        "method": "How the numbers are computed and checked", "checks_ok": "passed every reconciliation check",
        "checks_bad": "some checks did not reconcile", "page": "Page", "of": "of", "better_up": "higher is better",
        "better_down": "lower is better", "no_prev": "There is no comparable previous period in the data.",
        "all": "All data", "to": "to", "days": "days",
    },
}


# ------------------------------------------------------------------ numbers as text


def _ok(v) -> bool:
    return isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v)))


def plain(v, fmt: str = "number") -> str:
    """The full number: 311,780.68 / 9,975 / 48.3%."""
    if not _ok(v):
        return "—"
    if fmt == "percent":
        return f"{v:,.1f}%"
    if fmt == "integer" or (fmt != "money" and float(v).is_integer()):
        return f"{int(round(v)):,}"
    if fmt == "money":
        return f"{v:,.2f}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def compact(v, fmt: str, lang: str) -> str:
    """For sentences: 645.5 ألف, 1.2 مليون, 9,975."""
    if not _ok(v):
        return "—"
    if fmt == "percent":
        return f"{v:,.1f}%"
    a = abs(v)
    units = ((1e9, "مليار", "B"), (1e6, "مليون", "M"), (1e3, "ألف", "K")) if fmt == "money" or a >= 1e5 else ()
    for size, ar, en in units:
        if a >= size:
            n = f"{v / size:,.1f}".rstrip("0").rstrip(".")
            return f"{n} {ar}" if lang == "ar" else f"{n}{en}"
    return plain(v, fmt)


def num(v, fmt: str = "number", lang: str = "ar", short: bool = False) -> Markup:
    """A number for the page: money gets the official riyal symbol to its left (SAMA's rule)."""
    text = compact(v, fmt, lang) if short else plain(v, fmt)
    if fmt == "money" and _ok(v):
        return Markup(f'<span class="money" dir="ltr">{RIYAL}&#8239;<bdi dir="auto">{html.escape(text)}</bdi></span>')
    return Markup(f'<bdi dir="ltr" class="n">{html.escape(text)}</bdi>')


def money_text(text: str) -> Markup:
    """Text that writes amounts as «1,234.5 ر.س» / «SAR»: the amounts get the official symbol on their left."""
    out = html.escape(text or "")
    pat = r"([⁦⁨]?[\d.,]+(?:\s*(?:ألف|مليون|مليار|K|M|B))?[⁩]?)\s*(?:ر\.\s?س|SAR)"
    return Markup(re.sub(pat, lambda m: f'<span class="money" dir="ltr">{RIYAL}&#8239;<bdi dir="auto">{m.group(1)}</bdi></span>', out))


def pct_change(v, points: bool = False) -> Markup:
    if not _ok(v):
        return Markup('<span class="mut">—</span>')
    cls = "up" if v >= 0 else "down"
    sign = "▲" if v >= 0 else "▼"
    return Markup(f'<span class="{cls}" dir="ltr">{sign} {abs(v):,.1f}{"" if points else "%"}</span>')


def tone(v, better: str) -> str:
    if not _ok(v) or abs(v) < 0.05:
        return "flat"
    good = (v > 0) == (better != "down")
    return "good" if good else "bad"


def _q(s) -> str:
    return f"«{s}»"


def _date_text(d: str, lang: str) -> str:
    y, m, dd = (int(x) for x in d[:10].split("-"))
    return f"{dd} {(MONTHS_AR if lang == 'ar' else MONTHS_EN)[m - 1]} {y}"


def _month_text(key: str, lang: str) -> str:
    y, m = key[:7].split("-")
    return f"{(MONTHS_AR if lang == 'ar' else MONTHS_EN)[int(m) - 1]} {y}"


# ------------------------------------------------------------------ the analysis


class _Report:
    def __init__(self, project: Project, project_name: str, table: str, filters: dict, start, end, lang: str):
        self.p, self.name, self.table, self.filters, self.lang = project, project_name, table, filters or {}, lang
        self.t = T[lang]
        self.start, self.end = start, end
        self.d = explore(project, table, filters=self.filters, start=start, end=end, grain=None)
        self.dated = bool(self.d.get("period"))
        if self.dated and self.d["period"]["days"] >= 75:  # months read best in a report
            self.d = explore(project, table, filters=self.filters, start=start, end=end, grain="month")
        self.k = {k["id"]: k for k in self.d["kpis"]}
        self.main = self.d["measure"]
        self.charts: list[dict] = []
        self.summary: list[str] = []

    # --- helpers
    def L(self, lab: dict) -> str:
        return lab.get(self.lang) or lab.get("ar") or ""

    def key(self, k) -> str:
        return ("(بدون قيمة)" if self.lang == "ar" else "(blank)") if k is None or str(k) in ("None", "") else str(k)

    def one(self) -> str:
        """What one record is, in the singular: «عدد الطلبات» -> «طلب»; else «سجل»."""
        from app.engine.naming import PLURALS
        lab = self.L(self.k["rows"]["label"]) if "rows" in self.k else ""
        w = re.sub(r"^عدد\s+", "", lab).split(" ")[0]
        w = w[2:] if w.startswith("ال") else w
        sing = {v: k for k, v in PLURALS.items()}.get(w)
        return sing or ("سجل" if self.lang == "ar" else "record")

    def chart(self, option: dict, height: int = 300, compact_axis: str | None = "x") -> str:
        cid = f"ch{len(self.charts)}"
        self.charts.append({"id": cid, "option": option, "height": height, "compact": compact_axis})
        return cid

    def where(self) -> str:
        per = self.d.get("period")
        s = date.fromisoformat(per["start"]) if per else None
        e = date.fromisoformat(per["end"]) if per else None
        return _where(self.r, self.filters, s, e)

    # --- sections
    def cover(self) -> dict:
        t = self.t
        per = self.d.get("period")
        if per:
            ptxt = f"{_date_text(per['start'], self.lang)} {t['to']} {_date_text(per['end'], self.lang)} ({per['days']} {t['days']})"
        else:
            ptxt = t["all"]
        tmeta = next((x for x in meta(self.p)["tables"] if x["table"] == self.table), {})
        dims = {d["column"]: self.L(d["label"]) for d in tmeta.get("dimensions", [])}
        flt = " · ".join(f"{dims.get(c, c)}: {'، '.join(map(str, v))}" for c, v in self.filters.items() if v) or t["none"]
        rows = self.k.get("rows", {}).get("value")
        return {"project": self.name, "period": ptxt, "filters": flt, "rows": plain(rows, "integer") if rows else None,
                "rows_label": self.L(self.k["rows"]["label"]) if "rows" in self.k else t["records"],
                "generated": datetime.now().strftime("%Y-%m-%d %H:%M")}

    def kpi_table(self) -> list[dict]:
        out = []
        for k in self.d["kpis"]:
            out.append({"label": self.L(k["label"]), "value": num(k["value"], k["fmt"], self.lang),
                        "prev": num(k.get("prev"), k["fmt"], self.lang) if k.get("prev") is not None else Markup("—"),
                        "change": pct_change(k.get("change"), k.get("points")), "tone": tone(k.get("change"), k.get("better")),
                        "yoy": pct_change(k.get("change_yoy"), k.get("points")),
                        "better": self.t["better_down"] if k.get("better") == "down" else self.t["better_up"]})
        return out

    def headline(self) -> None:
        lang, m = self.lang, self.main
        k = self.k.get(m["id"])
        if not k:
            return
        per = self.d.get("period")
        s = (f"بلغ {_q(self.L(m['label']))} {compact(k['value'], m['fmt'], lang)}" if lang == "ar"
             else f"{self.L(m['label'])} reached {compact(k['value'], m['fmt'], lang)}")
        if per:
            s += (f" خلال {per['days']} يوماً" if lang == "ar" else f" over {per['days']} days")
        if _ok(k.get("change")):
            s += (f"، {'بارتفاع' if k['change'] >= 0 else 'بانخفاض'} {abs(k['change']):.1f}% عن الفترة السابقة" if lang == "ar"
                  else f", {'up' if k['change'] >= 0 else 'down'} {abs(k['change']):.1f}% on the previous period")
        if _ok(k.get("change_yoy")):
            s += (f" و{'بارتفاع' if k['change_yoy'] >= 0 else 'بانخفاض'} {abs(k['change_yoy']):.1f}% عن نفس الفترة من العام الماضي"
                  if lang == "ar" else f" and {'up' if k['change_yoy'] >= 0 else 'down'} {abs(k['change_yoy']):.1f}% on last year")
        self.summary.append(s + ".")
        rows = self.k.get("rows")
        if rows and m["fmt"] == "money" and rows["value"]:
            avg = k["value"] / rows["value"]
            self.summary.append(
                f"{self.L(rows['label'])}: {plain(rows['value'], 'integer')}، بمتوسط {compact(avg, 'money', lang)} ريال لكل {self.one()}."
                if lang == "ar" else f"{self.L(rows['label'])}: {plain(rows['value'], 'integer')}, "
                f"an average of {compact(avg, 'money', lang)} SAR each.")
        # the biggest movers among the other indicators
        moved = [x for x in self.d["kpis"] if x["id"] != m["id"] and _ok(x.get("change")) and abs(x["change"]) >= 5]
        moved.sort(key=lambda x: -abs(x["change"]))
        from app.engine.naming import verb
        for x in moved[:2]:
            good = tone(x["change"], x.get("better")) == "good"
            self.summary.append(
                f"{_q(self.L(x['label']))} {verb(self.L(x['label']), 'ارتفع' if x['change'] > 0 else 'انخفض')} {abs(x['change']):.1f}% "
                f"({compact(x['value'], x['fmt'], lang)})، وهذا {'تحسن' if good else 'تراجع يستحق المتابعة'}."
                if lang == "ar" else f"{self.L(x['label'])} {'rose' if x['change'] > 0 else 'fell'} {abs(x['change']):.1f}% "
                f"({compact(x['value'], x['fmt'], lang)}) - {'an improvement' if good else 'worth watching'}.")

    def trend(self) -> dict | None:
        tr = [x for x in self.d.get("trend", []) if x.get("value") is not None]
        if len(tr) < 2:
            return None
        lang, m, grain = self.lang, self.main, self.d.get("grain")
        per = self.d["period"]
        monthly = grain == "month"
        rows, partial = [], set()
        if monthly:
            s, e = date.fromisoformat(per["start"]), date.fromisoformat(per["end"])
            data_end = date.fromisoformat(self.d.get("data_end") or per["end"])
            last_day = min(e, data_end)
            for x in tr:
                y, mo = int(x["key"][:4]), int(x["key"][5:7])
                if (y, mo) == (s.year, s.month) and s.day > 1:
                    partial.add(x["key"])
                if (y, mo) == (last_day.year, last_day.month) and last_day.day < monthrange(y, mo)[1]:
                    partial.add(x["key"])
        full = [x for x in tr if x["key"] not in partial]
        if len(full) >= 4:  # a few stray records at either end (a typo date) are not a month of activity
            med = sorted(x["value"] for x in full)[len(full) // 2]
            while full and med and abs(full[0]["value"]) < 0.2 * abs(med):
                partial.add(full.pop(0)["key"])
            while full and med and abs(full[-1]["value"]) < 0.2 * abs(med):
                partial.add(full.pop()["key"])
        prev = None
        for x in tr:
            ch = (x["value"] - prev) / abs(prev) * 100 if _ok(prev) and prev else None
            rows.append({"key": _month_text(x["key"], lang) if monthly else x["key"], "value": num(x["value"], m["fmt"], lang),
                         "change": pct_change(ch), "tone": tone(ch, m.get("better")), "partial": x["key"] in partial})
            prev = x["value"]
        notes = []
        if len(full) >= 2:
            hi, lo = max(full, key=lambda x: x["value"]), min(full, key=lambda x: x["value"])
            lab = (lambda x: _month_text(x["key"], lang)) if monthly else (lambda x: x["key"])
            avg = sum(x["value"] for x in full) / len(full)
            # growth on 3-period averages, not two single periods (one weak or seasonal month would distort it);
            # with two years of data, the last 3 periods against the same 3 a year earlier
            first, last, a, b = full[0], full[-1], None, None
            by_key = {x["key"]: x for x in full}

            def year_before(k: str) -> str:
                return f"{int(k[:4]) - 1}{k[4:]}"
            if monthly and len(full) >= 15 and all(year_before(x["key"]) in by_key for x in full[-3:]):
                a, b = [by_key[year_before(x["key"])] for x in full[-3:]], full[-3:]
            elif len(full) >= 6:
                a, b = full[:3], full[-3:]
            if a and b:
                va, vb = sum(x["value"] for x in a) / 3, sum(x["value"] for x in b) / 3
                g = (vb - va) / abs(va) * 100 if va else None
                first, last = a[0], b[-1]
                span_a = f"{lab(a[0])} – {lab(a[-1])}" if lang == "ar" else f"{lab(a[0])}–{lab(a[-1])}"
                span_b = f"{lab(b[0])} – {lab(b[-1])}" if lang == "ar" else f"{lab(b[0])}–{lab(b[-1])}"
            else:
                g = (full[-1]["value"] - full[0]["value"]) / abs(full[0]["value"]) * 100 if full[0]["value"] else None
                span_a, span_b = lab(full[0]), lab(full[-1])
            if lang == "ar":
                notes.append(f"أعلى قيمة في {lab(hi)} ({compact(hi['value'], m['fmt'], lang)}) وأدناها في {lab(lo)} "
                             f"({compact(lo['value'], m['fmt'], lang)})، والمتوسط {compact(avg, m['fmt'], lang)} لكل "
                             f"{'شهر' if monthly else 'فترة'}.")
                if _ok(g):
                    notes.append((f"متوسط {span_b} {'أعلى' if g >= 0 else 'أقل'} بـ{abs(g):.1f}% من متوسط {span_a}."
                                  if a else f"من {span_a} إلى {span_b} {'نما' if g >= 0 else 'تراجع'} المؤشر {abs(g):.1f}%."))
                spread = (hi["value"] - lo["value"]) / avg * 100 if avg else 0
                notes.append("الأداء مستقر نسبياً بين الفترات." if spread < 15 else
                             f"التذبذب واضح: الفرق بين أعلى وأدنى فترة {spread:.0f}% من المتوسط.")
            else:
                notes.append(f"Highest in {lab(hi)} ({compact(hi['value'], m['fmt'], lang)}), lowest in {lab(lo)} "
                             f"({compact(lo['value'], m['fmt'], lang)}); average {compact(avg, m['fmt'], lang)} per period.")
                if _ok(g):
                    notes.append(f"The average of {span_b} is {abs(g):.1f}% {'above' if g >= 0 else 'below'} that of {span_a}."
                                 if a else f"From {span_a} to {span_b} it {'grew' if g >= 0 else 'fell'} {abs(g):.1f}%.")
            if _ok(g):
                self.summary.append(notes[1] if len(notes) > 1 else notes[0])
        if partial:
            notes.append("الفترات المعلَّمة «غير مكتمل» لا تغطي الشهر كله، فلا تُقارن بغيرها مباشرة." if lang == "ar"
                         else "Periods marked partial do not cover the whole month; do not compare them directly.")
        keys = [(_month_text(x["key"], lang) if monthly else x["key"]) for x in tr]
        ly = self.d.get("trend_last_year") or []
        series = [{"name": self.L(m["label"]), "type": "bar" if monthly else "line", "data": [x["value"] for x in tr],
                   "itemStyle": {"color": "#2563eb", "borderRadius": [4, 4, 0, 0]}, "barMaxWidth": 46,
                   "label": {"show": monthly and len(tr) <= 14, "position": "top", "fontSize": 10, "_compact": True}}]
        if any(v is not None for v in ly):
            series.append({"name": self.t["yoy"], "type": "line", "data": ly, "lineStyle": {"type": "dashed"},
                           "itemStyle": {"color": "#94a3b8"}})
        cid = self.chart({"grid": {"left": 10, "right": 10, "top": 30, "bottom": 10, "containLabel": True},
                          "legend": {"show": len(series) > 1, "top": 0},
                          "xAxis": {"type": "category", "data": keys, "axisLabel": {"fontSize": 10, "hideOverlap": True}},
                          "yAxis": {"type": "value"}, "series": series}, 280, "y")
        return {"chart": cid, "rows": rows if len(rows) <= 24 else [], "notes": notes, "title": self.L(m["label"])}

    def _dims(self) -> list[dict]:
        bds = [b for b in self.d.get("breakdowns", []) if b.get("items") and (b.get("count") or len(b["items"])) >= 2
               and len(self.filters.get(b["column"]) or []) != 1]  # a column filtered to one value has nothing to compare
        names = [b for b in bds if b.get("role") in ("item", "entity_name")]
        out = []
        for b in bds:
            # an id column whose things already have a name column is the same breakdown, less readable
            if b.get("role") == "foreign_key" and names and any(
                    re.sub(r"^(رقم|اسم|معرف|كود)[ _]", "", n["column"]) == re.sub(r"^(رقم|اسم|معرف|كود)[ _]", "", b["column"])
                    for n in names):
                continue
            out.append(b)
        out.sort(key=lambda b: ROLE_ORDER.get(b.get("role"), 4))
        return out[:MAX_DIMS]

    def breakdowns(self) -> list[dict]:
        dims = self._dims()
        lang, m = self.lang, self.main
        out = []
        rows_by = self._counts if "rows" in self.k and self.k["rows"]["value"] else {}
        colors = ["#2563eb", "#0f8a5f", "#d97706", "#7c3aed", "#db2777", "#0891b2", "#4d7c0f"]
        for i, b in enumerate(dims):
            items = b["items"]
            total = sum(x["value"] or 0 for x in items) + (b.get("others") or 0)
            lab = self.L(b["label"])
            cnt = rows_by.get(b["column"], {})
            table = [{"key": self.key(x["key"]), "value": num(x["value"], m["fmt"], lang),
                      "share": plain(x.get("share"), "percent") if x.get("share") is not None else "—",
                      "count": plain(cnt.get(x["key"]), "integer") if cnt.get(x["key"]) is not None else None,
                      "avg": num(x["value"] / cnt[x["key"]], "money", lang) if m["fmt"] == "money" and cnt.get(x["key"]) and _ok(x["value"]) else None,
                      "change": pct_change(x.get("change")), "tone": tone(x.get("change"), m.get("better"))}
                     for x in items[:MAX_ROWS]]
            rest = items[MAX_ROWS:]
            others = (b.get("others") or 0) + sum(x["value"] or 0 for x in rest)
            n_others = (b.get("others_count") or 0) + len(rest)
            notes = []
            top = items[0]
            if top.get("share") is not None and total:
                n_all = b.get("count") or len(items)
                if lang == "ar":
                    notes.append(f"{_q(self.key(top['key']))} في المقدمة بـ{compact(top['value'], m['fmt'], lang)}، أي "
                                 f"{top['share']:.1f}% من الإجمالي (من أصل {n_all} في {_q(lab)}).")
                else:
                    notes.append(f"{self.key(top['key'])} leads with {compact(top['value'], m['fmt'], lang)} ({top['share']:.1f}% of the total) "
                                 f"out of {n_all}.")
                if n_all >= 5:
                    k3 = sum(x.get("share") or 0 for x in items[:3])
                    notes.append(f"أعلى 3 تمثل {k3:.1f}% من الإجمالي." if lang == "ar" else f"The top 3 make {k3:.1f}% of the total.")
                pa = b.get("pareto")
                if pa and _ok(pa.get("top20_share")):
                    notes.append(f"أعلى 20% من {lab} تصنع {pa['top20_share']:.0f}% من الإجمالي"
                                 + ("، أي أن النتائج متركزة في عدد قليل." if pa["top20_share"] >= 50 else "، أي أن التوزيع متوازن نسبياً.")
                                 if lang == "ar" else f"The top 20% make {pa['top20_share']:.0f}% of the total.")
                low = items[-1] if len(items) >= 3 and not n_others else None
                if low and low.get("share") is not None:
                    notes.append(f"الأقل: {_q(self.key(low['key']))} بـ{low['share']:.1f}%." if lang == "ar"
                                 else f"Lowest: {low['key']} at {low['share']:.1f}%.")
            ch = [x for x in items if _ok(x.get("change")) and (x.get("share") or 0) >= 2]
            if ch:
                up, dn = max(ch, key=lambda x: x["change"]), min(ch, key=lambda x: x["change"])
                if up["change"] > 0:
                    notes.append(f"أكبر نمو عن الفترة السابقة: {_q(up['key'])} (+{up['change']:.1f}%)." if lang == "ar"
                                 else f"Fastest growth: {up['key']} (+{up['change']:.1f}%).")
                if dn["change"] < 0:
                    notes.append(f"أكبر تراجع: {_q(dn['key'])} ({dn['change']:.1f}%)." if lang == "ar"
                                 else f"Biggest fall: {dn['key']} ({dn['change']:.1f}%).")
            for lost in (b.get("lost") or [])[:1]:
                k = lost.get("key") if isinstance(lost, dict) else lost
                notes.append(f"{_q(k)} كان نشطاً في الفترة السابقة وغاب في هذه الفترة." if lang == "ar"
                             else f"{k} was active in the previous period and absent in this one.")
            notes = [n for n in notes if n]
            if i == 0 and notes:
                self.summary.append(notes[0])
            shown = list(reversed(items[:MAX_ROWS]))
            cid = self.chart({"grid": {"left": 10, "right": 56, "top": 6, "bottom": 6, "containLabel": True},
                              "xAxis": {"type": "value"},
                              "yAxis": {"type": "category", "data": [self.key(x["key"]) for x in shown],
                                        "axisLabel": {"width": 150, "overflow": "truncate", "fontSize": 11}},
                              "series": [{"type": "bar", "data": [x["value"] for x in shown], "barMaxWidth": 22,
                                          "itemStyle": {"color": colors[i % len(colors)], "borderRadius": [0, 4, 4, 0]},
                                          "label": {"show": True, "position": "right", "fontSize": 10, "_compact": True}}]},
                             max(160, 24 * len(shown) + 30), "x")
            out.append({"title": f"{self.t['breakdown']} {lab}", "dim": lab, "chart": cid, "rows": table,
                        "others": num(others, m["fmt"], lang) if n_others else None, "others_n": n_others,
                        "has_count": bool(cnt), "has_avg": m["fmt"] == "money" and bool(cnt),
                        "count_label": self.L(self.k["rows"]["label"]) if "rows" in self.k else self.t["count"],
                        "has_change": any(_ok(x.get("change")) for x in items), "notes": notes,
                        "measure": self.L(m["label"])})
        return out

    def _groups(self, dims: list[dict], n: int) -> list[dict]:
        """The groupings worth comparing rates and averages on: places and kinds first, then names, then areas."""
        pref = {"location": 0, "category": 1, "item": 2, "entity_name": 2, "geo": 3}
        gs = sorted([b for b in dims if b.get("role") in pref], key=lambda b: pref[b["role"]])
        return gs[:n]

    def _by_group(self, expr: str, col: str, extra: str = "TRUE") -> list[tuple]:
        """(key, value, records) for every member of a grouping, on the report's period and filters."""
        return self.adv.con.execute(
            f"SELECT CAST({qi(col)} AS VARCHAR) k, {expr} v, count(*) FILTER (WHERE {extra}) n FROM {_src(self.r)} "
            f"WHERE {self.where()} AND {qi(col)} IS NOT NULL GROUP BY 1").fetchall()

    def averages(self, dims: list[dict]) -> list[dict]:
        """Every average indicator by the main groupings (all members, not only the largest): best, worst, gap."""
        lang = self.lang
        avgs = [k for k in self.d["kpis"] if k["id"].startswith("avg:")][:3]
        out = []
        for k in avgs:
            col = k["id"][4:]
            if col not in self.r.types:
                continue
            widest = None
            for g in self._groups(dims, 2):
                rows = [(kk, v, n) for kk, v, n in self._by_group(f"avg({qi(col)})", g["column"], f"{qi(col)} IS NOT NULL")
                        if _ok(v) and n >= self.min_n]
                if len(rows) < 2:
                    continue
                low_good = k.get("better") == "down"
                rows.sort(key=lambda x: x[1], reverse=not low_good)  # best first
                best, worst = rows[0], rows[-1]
                gap = (worst[1] - best[1]) / best[1] * 100 if best[1] else None
                if not _ok(gap) or abs(gap) < 3:
                    continue
                lab, dl = self.L(k["label"]), self.L(g["label"])
                note = (f"الأفضل {_q(best[0])} ({plain(best[1])}) والأضعف {_q(worst[0])} ({plain(worst[1])}) مقابل "
                        f"{plain(k['value'])} للإجمالي؛ الفرق بينهما {abs(gap):.0f}%." if lang == "ar" else
                        f"Best {best[0]} ({plain(best[1])}), weakest {worst[0]} ({plain(worst[1])}) vs {plain(k['value'])} "
                        f"overall; a {abs(gap):.0f}% gap.")
                shown = rows if len(rows) <= MAX_ROWS else rows[:6] + rows[-6:]
                out.append({"title": f"{lab} — {dl}", "note": note, "overall": plain(k["value"]),
                            "rows": [{"key": x[0], "value": plain(x[1]), "n": plain(x[2], "integer"),
                                      "flag": "good" if x is best else "bad" if x is worst else ""} for x in shown],
                            "cut": len(rows) > MAX_ROWS, "total_n": len(rows), "dim": dl, "measure": lab})
                if abs(gap) >= 15 and (widest is None or abs(gap) > widest[0]):
                    widest = (abs(gap), f"{lab}: {note}")
            if widest and len(self.summary) < 10:
                self.summary.append(widest[1])
        return out

    def _outcomes(self) -> list[dict]:
        """Columns that record a bad outcome: a yes/no flag named like one (late, cancelled, returned...) or a status
        with bad values (all of them together: cancelled by the customer + by the restaurant + failed)."""
        from app.advisor.tools import _display
        from app.targets import NEGATIVE, is_pending
        view = _src(self.r)
        tb = next(t for t in self.adv.semantic["tables"] if t["name"] == self.table)
        total = self.adv.con.execute(f"SELECT count(*) FROM {view}").fetchone()[0] or 1
        out = []
        for c in tb["columns"]:
            col = c["name"]
            if col in self.filters or c.get("role") in ("id", "foreign_key", "entity_name", "datetime", "date") \
                    or c["type"] not in ("text", "boolean", "integer"):
                continue
            try:
                vals = self.adv.con.execute(f"SELECT CAST({qi(col)} AS VARCHAR), count(*) FROM {view} WHERE {qi(col)} "
                                            f"IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12").fetchall()
            except Exception:
                continue
            if not 2 <= len(vals) <= 10:
                continue
            # a column filled only for some records (the reason of a cancellation) describes those records, not all
            if sum(n for _, n in vals) < 0.5 * total:
                continue
            lab = self.L(_display(self.adv, self.table, col))
            name_bad = any(w in f"{col} {lab}".lower() for w in NEGATIVE)
            if name_bad and len(vals) == 2 and any(str(v).strip().lower() in YES for v, _ in vals):
                ev = [v for v, _ in vals if str(v).strip().lower() in YES]
                title = f"نسبة {_q(lab)}" if self.lang == "ar" else f"{lab} rate"
            else:
                ev = [v for v, _ in vals if any(w in str(v).lower() for w in NEGATIVE + ("فشل", "فاشل", "مسترج", "معاد"))]
                if not ev or len(ev) == len(vals):
                    continue
                title = ((f"نسبة {_q(ev[0])}" if len(ev) == 1 else f"نسبة الحالات السلبية في {_q(lab)} ({'، '.join(ev)})")
                         if self.lang == "ar" else (f"Share «{ev[0]}»" if len(ev) == 1 else f"Bad outcomes in {lab} ({', '.join(ev)})"))
            pend = [v for v, _ in vals if is_pending(v)]
            lits = ", ".join(_lit(v) for v in ev)
            dec = f"{qi(col)} IS NOT NULL" + (f" AND CAST({qi(col)} AS VARCHAR) NOT IN ({', '.join(_lit(v) for v in pend)})" if pend else "")
            out.append({"col": col, "title": title, "dec": dec,
                        "expr": f"count(*) FILTER (WHERE CAST({qi(col)} AS VARCHAR) IN ({lits})) * 100.0 / NULLIF(count(*) FILTER (WHERE {dec}), 0)"})
        return out[:3]

    def rates(self, dims: list[dict]) -> list[dict]:
        """The share of records with a bad outcome by segment: who is far above the rest."""
        lang = self.lang
        out = []
        view = _src(self.r)
        for oc in self._outcomes():
            overall = self.adv.con.execute(f"SELECT {oc['expr']} FROM {view} WHERE {self.where()}").fetchone()[0]
            if not _ok(overall):
                continue
            best_gap = None
            for g in self._groups(dims, 3):
                if g["column"] == oc["col"]:
                    continue
                rows = [(k, v, n) for k, v, n in self._by_group(oc["expr"], g["column"], oc["dec"]) if _ok(v) and n >= self.min_n]
                if len(rows) < 2:
                    continue
                rows.sort(key=lambda x: -x[1])
                hi, lo = rows[0], rows[-1]
                if hi[1] - lo[1] < 2:
                    continue
                rest = self.adv.con.execute(
                    f"SELECT {oc['expr']} FROM {view} WHERE {self.where()} AND CAST({qi(g['column'])} AS VARCHAR) <> {_lit(hi[0])}").fetchone()[0]
                dl = self.L(g["label"])
                note = (f"الأعلى {_q(hi[0])} بـ{hi[1]:.1f}% مقابل {rest:.1f}% لبقية {dl}، والأدنى {_q(lo[0])} بـ{lo[1]:.1f}%."
                        if lang == "ar" else f"Highest {hi[0]} at {hi[1]:.1f}% vs {rest:.1f}% for the rest; lowest {lo[0]} at {lo[1]:.1f}%.")
                shown = rows if len(rows) <= MAX_ROWS else rows[:6] + rows[-6:]
                cid = self.chart({"grid": {"left": 10, "right": 50, "top": 6, "bottom": 6, "containLabel": True},
                                  "xAxis": {"type": "value", "axisLabel": {"formatter": "{value}%"}},
                                  "yAxis": {"type": "category", "data": [str(x[0]) for x in reversed(shown)],
                                            "axisLabel": {"width": 150, "overflow": "truncate", "fontSize": 11}},
                                  "series": [{"type": "bar", "barMaxWidth": 20, "data": [round(x[1], 1) for x in reversed(shown)],
                                              "itemStyle": {"color": "#c2410c", "borderRadius": [0, 4, 4, 0]},
                                              "label": {"show": True, "position": "right", "fontSize": 10, "formatter": "{c}%"},
                                              "markLine": {"symbol": "none", "label": {"formatter": f"{overall:.1f}%"},
                                                           "lineStyle": {"color": "#64748b", "type": "dashed"},
                                                           "data": [{"xAxis": round(overall, 1)}]}}]},
                                 max(150, 24 * len(shown) + 30), None)
                out.append({"title": f"{oc['title']} — {dl}", "oc": oc["col"], "note": note, "overall": f"{overall:.1f}%", "chart": cid,
                            "rows": [{"key": k, "rate": f"{v:.1f}%", "n": plain(n, "integer")} for k, v, n in shown],
                            "cut": len(rows) > MAX_ROWS, "total_n": len(rows), "dim": dl})
                ratio = hi[1] / max(rest or 0, 0.1)
                n_rest = sum(x[2] for x in rows) - hi[2]
                pool = (hi[1] * hi[2] + (rest or 0) * n_rest) / max(hi[2] + n_rest, 1) / 100
                z = ((hi[1] - (rest or 0)) / 100) / math.sqrt(max(pool * (1 - pool) * (1 / hi[2] + 1 / max(n_rest, 1)), 1e-12))
                if ratio >= 1.5 and z >= 3 and (best_gap is None or ratio > best_gap[0]):
                    best_gap = (ratio, f"{oc['title']}: {note}")
            if not any(x.get("oc") == oc["col"] for x in out):
                out.append({"title": oc["title"], "oc": oc["col"], "overall": f"{overall:.1f}%", "chart": None, "rows": [],
                            "note": (f"النسبة {overall:.1f}%، وهي متقاربة بين المجموعات (لا يتجاوز الفرق نقطتين مئويتين)."
                                     if lang == "ar" else f"{overall:.1f}% overall, similar across groups (under 2 points apart).")})
            if best_gap and len(self.summary) < 10:
                self.summary.append(best_gap[1])
        return out

    def counts(self, dims: list[dict]) -> dict:
        """Records per member of every grouping (all members), for the breakdown tables."""
        out = {}
        for b in dims:
            try:
                out[b["column"]] = {k: n for k, _, n in self._by_group("count(*)", b["column"])}
            except Exception:
                pass
        return out

    def time_patterns(self) -> dict | None:
        wd, heat = self.d.get("weekday"), self.d.get("heat")
        if not wd and not heat:
            return None
        lang = self.lang
        days = DAYS_AR if lang == "ar" else DAYS_EN
        notes, charts = [], []
        m = self.main
        if wd and len(wd) >= 5:
            vals = {int(x[0]): x[1] for x in wd if _ok(x[1])}
            mean = sum(vals.values()) / 7 if vals else 0
            idle = [i for i in range(7) if not vals.get(i) or abs(vals[i]) < 0.05 * abs(mean)]  # closed, or nearly
            act = {i: v for i, v in vals.items() if i not in idle}
            if idle and lang == "ar":
                notes.append(f"لا يوجد نشاط يُذكر يوم {'، '.join(days[i] for i in idle)} (أقل من 5% من متوسط الأيام).")
            elif idle:
                notes.append(f"Almost no activity on {', '.join(days[i] for i in idle)} (under 5% of the average day).")
            if len(act) >= 2:
                vals = act
                hi, lo = max(vals, key=vals.get), min(vals, key=vals.get)
                avg = sum(vals.values()) / len(vals)
                notes.append(f"أقوى يوم {days[hi]} ({compact(vals[hi], m['fmt'], lang)}، {(vals[hi] / avg - 1) * 100:+.0f}% عن متوسط الأيام) "
                             f"وأضعفه {days[lo]} ({(vals[lo] / avg - 1) * 100:+.0f}%)." if lang == "ar" else
                             f"Strongest day {days[hi]} ({(vals[hi] / avg - 1) * 100:+.0f}% vs the average day), weakest {days[lo]}.")
                charts.append({"title": self.t["weekday"], "chart": self.chart(
                    {"grid": {"left": 10, "right": 10, "top": 24, "bottom": 6, "containLabel": True},
                     "xAxis": {"type": "category", "data": [days[i] for i in sorted(vals)], "axisLabel": {"fontSize": 10}},
                     "yAxis": {"type": "value"},
                     "series": [{"type": "bar", "data": [vals[i] for i in sorted(vals)], "barMaxWidth": 36,
                                 "itemStyle": {"color": "#0f8a5f", "borderRadius": [4, 4, 0, 0]},
                                 "label": {"show": True, "position": "top", "fontSize": 10, "_compact": True}}]}, 230, "y")})
        if heat:
            hours = {}
            for d_, h, v in heat:
                if _ok(v):
                    hours[int(h)] = hours.get(int(h), 0) + v
            if hours:
                tot = sum(hours.values())
                top = sorted(hours, key=hours.get, reverse=True)[:3]
                share = sum(hours[h] for h in top) / tot * 100 if tot else 0
                hl = "، ".join(f"{h}:00" for h in sorted(top))
                notes.append(f"ساعات الذروة: {hl}، وتحمل معاً {share:.0f}% من الإجمالي." if lang == "ar"
                             else f"Peak hours: {hl}, together {share:.0f}% of the total.")
                hs = sorted(hours)
                charts.append({"title": self.t["hour"], "chart": self.chart(
                    {"grid": {"left": 10, "right": 10, "top": 16, "bottom": 6, "containLabel": True},
                     "xAxis": {"type": "category", "data": [str(h) for h in hs], "axisLabel": {"fontSize": 10}},
                     "yAxis": {"type": "value"},
                     "series": [{"type": "bar", "data": [hours[h] for h in hs], "barMaxWidth": 18,
                                 "itemStyle": {"color": "#7c3aed", "borderRadius": [3, 3, 0, 0]}}]}, 220, "y")})
                mx = max(v for _, _, v in heat if _ok(v))
                charts.append({"title": self.t["heat"], "chart": self.chart(
                    {"grid": {"left": 10, "right": 10, "top": 6, "bottom": 46, "containLabel": True},
                     "xAxis": {"type": "category", "data": [str(h) for h in range(24)], "axisLabel": {"fontSize": 9}},
                     "yAxis": {"type": "category", "data": days, "axisLabel": {"fontSize": 10}},
                     "visualMap": {"min": 0, "max": mx, "orient": "horizontal", "left": "center", "bottom": 0,
                                   "itemHeight": 120, "text": [compact(mx, m["fmt"], lang), "0"],
                                   "inRange": {"color": ["#eef4ff", "#93b4f5", "#2563eb", "#1e3a8a"]}},
                     "series": [{"type": "heatmap", "data": [[int(h), int(d_), v] for d_, h, v in heat]}]}, 270, None)})
        if notes and len(self.summary) < 9:
            self.summary.append(" ".join(notes))
        return {"notes": notes, "charts": charts} if charts else None

    def advisor(self) -> dict | None:
        if not self.p.has("advisor"):
            return None
        lang = self.lang
        data = self.p.load("advisor")
        q = self.p.root / "quality_report.json"
        if q.exists() and (self.p.root / "advisor.json").stat().st_mtime < q.stat().st_mtime:
            from app.advisor.runner import advise  # the data changed after the advice was written: recompute it
            data = advise(self.p)
        cards = []
        for c in (data.get("cards") or [])[:8]:
            if (c.get("params") or {}).get("table") not in (None, self.table):
                continue
            tb = c.get("table") or {}
            cols = [self.L(x) for x in tb.get("columns", [])] if isinstance(tb, dict) else []
            rows = []
            if isinstance(tb, dict):
                fm = tb.get("formats") or []
                for r in tb.get("rows", [])[:8]:
                    rows.append([self.L(v) if isinstance(v, dict) else
                                 (plain(v, fm[j]) if j < len(fm) and fm[j] else (plain(v) if _ok(v) else str(v)))
                                 for j, v in enumerate(r)])
            cards.append({"title": self.L(c["title"]), "finding": money_text(self.L(c.get("finding") or {})),
                          "action": money_text(self.L(c.get("action") or {})), "why": self.L(c.get("why") or {}),
                          "impact": money_text(self.L((c.get("impact") or {}).get("text") or {})),
                          "confidence": self.t["conf"].get(c.get("confidence"), ""), "columns": cols, "rows": rows})
        if not cards:
            return None
        per = self.d.get("period") or {}
        full = not self.filters and (not self.start or self.start <= per.get("start", "")) and not self.end
        return {"cards": cards, "note": None if full else self.t["all_data_note"]}

    def targets(self) -> list[dict]:
        from app.targets import evaluate, load_targets
        out = []
        for t in load_targets(self.p):
            if t.get("table") != self.table:
                continue
            try:
                x = evaluate(self.p, t)
            except Exception:
                continue
            s = x["summary"]
            fmt = "percent" if x["fmt"] == "percent" else ("money" if x["fmt"] == "currency" else "number")
            if t.get("group_by"):
                text = (f"حقق الهدف {s['met']} من {s['judged']}، ولم يحققه {s['missed']}." if self.lang == "ar"
                        else f"{s['met']} of {s['judged']} met the target, {s['missed']} missed it.")
            else:
                row = x["rows"][0] if x["rows"] else {}
                text = (f"الفعلي {plain(row.get('actual'), fmt)} مقابل هدف {plain(row.get('target'), fmt)}." if self.lang == "ar"
                        else f"Actual {plain(row.get('actual'), fmt)} vs target {plain(row.get('target'), fmt)}.")
            worst = [{"key": m["key"], "actual": plain(m["actual"], fmt), "target": plain(m["target"], fmt),
                      "advice": self.L((m.get("advice") or {}).get("text") or {}) if isinstance(m.get("advice"), dict) else ""}
                     for m in x["missed"][:5]]
            out.append({"name": t.get("name") if self.lang == "ar" else (t.get("name_en") or t.get("name")),
                        "text": text, "missed": worst})
        return out

    def alerts(self) -> list[dict]:
        from app.alerts import compute_alerts
        try:
            data = compute_alerts(self.p)
        except Exception:
            return []
        tags = {"good": ("فرصة", "Opportunity"), "neutral": ("ملاحظة", "Note"), "urgent": ("عاجل", "Urgent"),
                "warn": ("انتبه", "Watch"), "info": ("للعلم", "FYI")}

        def tag(a):
            k = a.get("tone") if a.get("tone") in ("good", "neutral") else a.get("severity")
            return k, tags.get(k, ("", ""))[0 if self.lang == "ar" else 1]
        return [{"sev": tag(a)[0], "tag": tag(a)[1], "title": self.L(a["title"]), "text": self.L(a["text"]),
                 "action": self.L(a.get("action") or {}), "details": [self.L(d) for d in a.get("details") or []]}
                for a in data.get("alerts", []) if a.get("table") in (None, self.table) and a.get("type") != "data_quality"][:10]

    def quality(self) -> dict | None:
        if not self.p.has("quality_report"):
            return None
        q = self.p.load("quality_report")
        tb = next((x for x in q["summary"]["tables"] if x["table"] == self.table), None)
        if not tb:
            return None
        issues = [{"text": self.L(i["message"]), "scope": i.get("scope"), "count": plain(i.get("rows_affected"), "integer")}
                  for i in q.get("issues", []) if i["table"] == self.table and i["severity"] == "critical"]
        checks = self.d.get("verification") or {}
        passed = sum(1 for c in checks.get("checks", []) if c.get("passed"))
        lang = self.lang
        if tb["excluded_rows"] or tb["blanked_cells"]:
            parts_ar = ([f"{plain(tb['excluded_rows'], 'integer')} سطراً"] if tb["excluded_rows"] else []) +                        ([f"{plain(tb['blanked_cells'], 'integer')} خلية"] if tb["blanked_cells"] else [])
            parts_en = ([f"{tb['excluded_rows']:,} rows"] if tb["excluded_rows"] else []) +                        ([f"{tb['blanked_cells']:,} cells"] if tb["blanked_cells"] else [])
            self.summary.append(
                f"جودة البيانات: استُبعد {' و'.join(parts_ar)} بها أخطاء حرجة من أصل {plain(tb['rows'], 'integer')} سطر، "
                f"والتفاصيل في آخر التقرير." if lang == "ar" else
                f"Data quality: {' and '.join(parts_en)} with critical errors were left out of {tb['rows']:,} rows (details at the end).")
        return {"rows": plain(tb["rows"], "integer"), "excluded": plain(tb["excluded_rows"], "integer"),
                "blanked": plain(tb["blanked_cells"], "integer"), "clean": plain(tb["clean_rows"], "integer"),
                "issues": issues, "policy": self.L(q.get("policy") or {}),
                "checks": f"{passed}/{len(checks.get('checks', []))}",
                "verified": checks.get("status") == "verified"}

    def build(self) -> dict:
        t = self.t
        cover = self.cover()
        self.headline()
        trend = self.trend() if self.dated else None
        from app.advisor.core import open_advisor
        dims = self._dims()
        with open_advisor(self.p) as adv:
            self.adv, self.r = adv, _roles(adv, self.table)
            self._counts = self.counts(dims)
            n_all = self.adv.con.execute(f"SELECT count(*) FROM {_src(self.r)} WHERE {self.where()}").fetchone()[0] or 0
            self.min_n = max(MIN_SEGMENT_ROWS, int(n_all * 0.005))  # a member must be big enough for its rate to mean something
            bds = self.breakdowns()
            rates = self.rates(dims)
            avgs = self.averages(dims)
        time = self.time_patterns()
        adv = self.advisor()
        tg = self.targets()
        al = self.alerts()
        q = self.quality()
        if adv and len(self.summary) < 10:
            self.summary.append((f"أهم توصية: {adv['cards'][0]['title']}." if self.lang == "ar"
                                 else f"Top recommendation: {adv['cards'][0]['title']}."))
        prev_note = None if self.d.get("previous") else t["no_prev"]
        sections = [("exec", t["exec"]), ("kpis", t["kpis"])]
        sections += [("trend", t["trend"])] if trend else []
        sections += [(f"bd{i}", b["title"]) for i, b in enumerate(bds)]
        sections += [("avgs", t["avgs"])] if avgs else []
        sections += [("rates", t["rates"])] if rates else []
        sections += [("time", t["time"])] if time else []
        sections += [("advisor", t["advisor"])] if adv else []
        sections += [("targets", t["targets"])] if tg else []
        sections += [("alerts", t["alerts"])] if al else []
        sections += [("quality", t["quality"])] if q else []
        return {"T": t, "lang": self.lang, "cover": cover, "summary": self.summary, "kpis": self.kpi_table(),
                "prev_note": prev_note, "trend": trend, "breakdowns": bds, "averages": avgs, "rates": rates,
                "time": time, "advisor": adv, "targets": tg, "alerts": al, "quality": q, "sections": sections,
                "charts": self.charts, "main": self.L(self.main["label"])}


def _lit(v) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def render_html(ctx: dict) -> str:
    fonts = {k: base64.b64encode((VENDOR / "fonts" / f).read_bytes()).decode("ascii") for k, f in {
        "ar400": "noto-sans-arabic-arabic-400-normal.woff2", "ar700": "noto-sans-arabic-arabic-700-normal.woff2",
        "en400": "inter-latin-400-normal.woff2", "en700": "inter-latin-700-normal.woff2"}.items()}
    js = (VENDOR / "echarts.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(["html", "j2"]))
    charts = json.dumps(ctx["charts"], ensure_ascii=False, default=str).replace("</", "<\\/")
    return env.get_template("analytic_report.html.j2").render(**ctx, fonts=fonts, echarts_js=Markup(js),
                                                               charts_json=Markup(charts))


def build_report(project: Project, project_name: str, table: str, filters: dict | None, start: str | None,
                 end: str | None, lang: str = "ar") -> dict:
    return _Report(project, project_name, table, filters or {}, start, end, lang).build()


def render_report_pdf(project: Project, project_name: str, table: str, filters: dict | None, start: str | None,
                      end: str | None, lang: str = "ar", grain: str | None = None) -> Path:
    ctx = build_report(project, project_name, table, filters, start, end, lang)
    out = project.root / "reports"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    html_path = (out / f"analysis_{lang}_{stamp}.html").resolve()
    html_path.write_text(render_html(ctx), encoding="utf-8")
    pdf_path = html_path.with_suffix(".pdf")
    t = T[lang]
    html_to_pdf(html_path, pdf_path, {"labels": {"page": t["page"], "of": t["of"]}, "dir": t["dir"],
                                      "title": html.escape(f"{project_name} — {t['title']}")})
    return pdf_path
