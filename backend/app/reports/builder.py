"""PDF report: Jinja2 HTML template (print CSS, RTL/LTR) -> PDF through a headless Chromium
browser (Microsoft Edge / Chrome already installed, or Playwright's own Chromium).

Every number in the report comes from verified artifacts and is formatted by
app.engine.formatting; texts written by the LLM were validated in the insights agent.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.agents.insights import LRI, PDI, period_change
from app.engine.db import qi, safe_conn
from app.engine.formatting import fmt_change, fmt_number
from app.engine.storage import Project

HERE = Path(__file__).parent
VENDOR = HERE / "vendor"
DOMAIN_NAMES = {
    "retail": ("المبيعات والتجزئة", "Retail & Sales"), "healthcare": ("الرعاية الصحية", "Healthcare"),
    "hr": ("الموارد البشرية", "Human Resources"), "inventory": ("المخزون", "Inventory"),
    "finance": ("المالية", "Finance"), "education": ("التعليم", "Education"),
    "logistics": ("الخدمات اللوجستية", "Logistics"), "real_estate": ("العقارات", "Real estate"),
    "subscriptions": ("الاشتراكات", "Subscriptions"), "other": ("عام", "General"),
}
AGG_TEXT = {
    "sum": ("مجموع", "Sum of"), "avg": ("متوسط", "Average of"), "count": ("عدد", "Count of"),
    "count_distinct": ("عدد القيم المختلفة في", "Distinct count of"), "min": ("أقل قيمة في", "Minimum of"),
    "max": ("أعلى قيمة في", "Maximum of"), "median": ("الوسيط لـ", "Median of"),
}
SUMMARY_CHARTS, SUMMARY_RECS = 2, 3


def _t(lang):
    return lambda ar, en: ar if lang == "ar" else en


# ===================================================================== context


def build_context(project: Project, lang: str = "ar", kind: str = "full", period: tuple | None = None,
                  insights: dict | None = None) -> dict:
    """`period` = (start, end) dates: KPIs recomputed for that period (see periodview); the analysis texts
    are then those passed in `insights` (written for that period) or none."""
    t = _t(lang)
    semantic, metrics = project.load("semantic_model"), project.load("metrics")
    quality = project.load("quality_report")
    spec = project.load("dashboard_spec")
    forecast = project.load("forecast") if project.has("forecast") else {"series": []}
    pview = None
    if period:
        from app.agents.periodview import period_metrics
        pview = period_metrics(project, *period)
        metrics = {"kpis": pview["kpis"]}
        insights = insights or {}
        last = max((h["key"] for s in forecast["series"] for h in s["history"][-1:]), default="")
        if period[1].isoformat()[:7] < last[:7]:
            forecast = {"series": []}  # forecasts start after the data: irrelevant to an earlier period
    elif insights is None:
        insights = project.load("insights")
    profile = project.load("profile")
    by_id = {m["id"]: m for m in metrics["kpis"]}
    plan = project.load("kpi_plan")
    col_names = {(tb["name"], c["name"]): c["display_name"][lang] for tb in semantic["tables"] for c in tb["columns"]}

    # data period, from the clean data (impossible dates are already excluded). Prefer the date columns the
    # trend KPIs are built on (e.g. visit date), not every date (staff hire dates would stretch it by years).
    slots = plan["bindings"]["columns"]
    trend_cols = set()
    for m in metrics["kpis"]:
        ref = (m["spec"].get("time") or {}).get("column", "").strip("{}")
        if m["verification"]["status"] == "verified" and ref:
            trend_cols.add(tuple(slots.get(ref, (m["table"], ref))))
    periods = []
    with safe_conn(project) as con:
        for tb in semantic["tables"]:
            for c in tb["columns"]:
                use = (tb["name"], c["name"]) in trend_cols if trend_cols else c["role"] == "date"
                if c["type"] in ("date", "timestamp") and use:
                    lo, hi = con.execute(f"SELECT min({qi(c['name'])}), max({qi(c['name'])}) FROM {qi('clean__' + tb['name'])}").fetchone()
                    if lo:
                        periods.append((str(lo)[:10], str(hi)[:10]))
    period_range = (min(p[0] for p in periods), max(p[1] for p in periods)) if periods else None
    if pview:
        period_range = (pview["period"]["start"], pview["period"]["end"])

    cards = []
    for c in spec["cards"]:
        m = by_id.get(c["kpi_id"])
        if not m:
            continue
        change = None
        ts = by_id.get(c.get("compare_with") or "")
        if ts:
            ch = period_change(ts)
            if ch and ch["pct"] is not None:
                change = {"text": fmt_change(ch["pct"], lang), "up": ch["pct"] >= 0, "label": ch["label"][lang]}
        cards.append({"name": m["name"][lang], "value": fmt_number(m["value"], m["format"], lang), "change": change})

    notes = insights.get("chart_notes") or {}
    charts = []
    for c in spec["charts"]:
        m = by_id.get(c["kpi_id"])
        if not m:
            continue
        item = {"id": f"chart_{len(charts)}", "kpi_id": m["id"], "title": m["name"][lang], "type": c["type"],
                "note": (notes.get(m["id"]) or {}).get(lang)}
        if c["type"] == "table":
            item["columns"] = [col_names.get((m["table"], x), x) for x in m["columns"]]
            item["rows"] = [[fmt_number(v, m["format"], lang) if j == len(r) - 1 else ("—" if v is None else v)
                             for j, v in enumerate(r)] for r in m["rows"]]
        else:
            item["option"] = chart_option(m, c["type"], lang)
        charts.append(item)

    fcs = []
    for s in forecast["series"]:
        if s["verification"]["status"] != "verified":
            continue
        nxt = s["forecast"][0]
        acc = s["accuracy"]["accuracy_pct"]
        fcs.append({
            "id": f"fc_{len(fcs)}", "title": s["name"][lang], "model": s["model_name"][lang],
            "accuracy": fmt_number(acc, "percent", lang) if acc is not None else "—",
            "next_key": nxt["key"], "next": fmt_number(nxt["value"], s["format"], lang),
            "range80": f"{fmt_number(nxt['lo80'], s['format'], lang)} – {fmt_number(nxt['hi80'], s['format'], lang)}",
            "rows": [{"key": p["key"], "value": fmt_number(p["value"], s["format"], lang),
                      "lo": fmt_number(p["lo80"], s["format"], lang), "hi": fmt_number(p["hi80"], s["format"], lang)}
                     for p in s["forecast"]],
            "warnings": [w[lang] for w in s["warnings"]],
            "option": forecast_option(s, lang),
        })

    issues = [{"severity": i["severity"], "message": i["message"][lang], "suggestion": i["suggestion"][lang],
               "count": fmt_number(i["rows_affected"], "integer", lang),
               "examples": ", ".join(i["keys_sample"][:5])} for i in quality["issues"]]
    qtables = [{"table": x["table"], "rows": fmt_number(x["rows"], "integer", lang),
                "excluded": fmt_number(x["excluded_rows"], "integer", lang),
                "clean": fmt_number(x["clean_rows"], "integer", lang),
                "score": fmt_number(x["quality_score"], "percent", lang),
                "critical": x["critical_issues"], "warnings": x["warnings"]} for x in quality["summary"]["tables"]]

    definitions = []
    for m in metrics["kpis"]:
        definitions.append({"name": m["name"][lang], "how": describe_spec(m["spec"], m["table"], plan, col_names, lang),
                            "rows": fmt_number(m.get("rows_used"), "integer", lang),
                            "ok": m["verification"]["status"] == "verified"})

    recs = insights.get("recommendations", [])
    full = kind == "full"
    dn = DOMAIN_NAMES.get(semantic["domain"], DOMAIN_NAMES["other"])
    return {
        "lang": lang, "dir": "rtl" if lang == "ar" else "ltr", "full": full,
        "title": t(f"تقرير تحليل البيانات: {dn[0]}", f"Data Analysis Report: {dn[1]}"),
        "kind_label": t("تقرير كامل", "Full report") if full else t("ملخص تنفيذي", "Executive summary"),
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": semantic["summary"][lang],
        "domain": dn[0 if lang == "ar" else 1],
        "confidence": fmt_number(semantic["domain_confidence"] * 100, "percent", lang),
        "sources": [{"file": s["file"] + (f" / {s['sheet']}" if s.get("sheet") else ""),
                     "rows": fmt_number(s["rows"], "integer", lang), "columns": len(s["columns"])} for s in profile["sources"]],
        "tables": [{"name": tb["name"], "description": tb["description"][lang], "grain": tb["grain"][lang]} for tb in semantic["tables"]],
        "advice": _advice(project, lang, 6 if full else 3) if not pview else [],
        "period": period_range,
        "period_label": pview["period"]["label"][lang] if pview else None,
        "unfiltered_tables": pview["unfiltered_tables"] if pview else [],
        "executive_summary": [s[lang] for s in insights.get("executive_summary", [])],
        "findings": [{"title": f["title"][lang], "text": f["text"][lang], "tone": f.get("tone", "neutral")}
                     for f in insights.get("findings", [])] if full else [],
        "recommendations": [{"title": r["title"][lang], "action": r["action"][lang], "rationale": r["rationale"][lang],
                             "impact": r["expected_impact"][lang], "priority": r.get("priority", "medium")}
                            for r in (recs if full else recs[:SUMMARY_RECS])],
        "cards": cards,
        "charts": charts if full else charts[:SUMMARY_CHARTS],
        "forecasts": fcs if full else fcs[:1],
        "quality": {"tables": qtables, "issues": issues if full else issues[:5],
                    "note": (insights.get("data_quality_note") or {}).get(lang), "policy": quality["policy"][lang]},
        "definitions": definitions if full else [],
        "vendor": VENDOR.as_uri(),
        "labels": LABELS[lang],
    }


def _advice(project: Project, lang: str, n: int) -> list[dict]:
    if not project.has("advisor"):
        return []
    out = []
    for c in project.load("advisor").get("cards", [])[:n]:
        out.append({"title": c["title"][lang], "finding": c["finding"][lang], "action": c["action"][lang],
                    "why": (c.get("why") or {}).get(lang), "impact": ((c.get("impact") or {}).get("text") or {}).get(lang),
                    "confidence": c.get("confidence", "medium")})
    return out


def describe_spec(spec: dict, table: str, plan: dict, col_names: dict, lang: str) -> str:
    """Human-readable definition of a KPI, e.g. 'Sum of (Quantity × Unit price) by Product'."""
    slots = plan["bindings"]["columns"]

    def col(ref: str) -> str:
        name = ref.strip("{}")
        t_, c = slots.get(name, (table, name))
        return col_names.get((t_, c), c)

    def expr(e: str | None) -> str:
        if not e:
            return "السجلات" if lang == "ar" else "records"
        import re
        return re.sub(r"\{([^{}]+)\}", lambda m: col(m.group(1)), e).replace("*", "×")

    def measure(m: dict) -> str:
        a = AGG_TEXT[m["agg"]][0 if lang == "ar" else 1]
        txt = f"{a} {expr(m.get('expr'))}"
        if m.get("filters"):
            conds = " و ".join(f"{col(f['column'])} {f['op']} {f.get('value') if not str(f.get('value', '')).startswith('$') else plan['bindings']['values'].get(f['value'][1:], f['value'])}"
                               for f in m["filters"])
            txt += (f" (حيث {conds})" if lang == "ar" else f" (where {conds})")
        return txt

    if spec.get("ratio"):
        r = spec["ratio"]
        txt = f"{measure(r['numerator'])} ÷ {measure(r['denominator'])}" + (" × 100" if r.get("scale") == 100 else "")
    elif spec.get("difference"):
        d = spec["difference"]
        txt = f"{measure(d['left'])} − {measure(d['right'])}"
    elif spec.get("rank"):
        txt = (f"ترتيب حسب {expr(spec['rank']['order_by'])}" if lang == "ar" else f"ranked by {expr(spec['rank']['order_by'])}")
    else:
        txt = measure(spec["measure"])
    if spec.get("filters"):
        txt += " — " + ", ".join(f"{col(f['column'])} {f['op']} {f.get('value')}" for f in spec["filters"])
    if spec.get("group_by"):
        txt += (f" حسب {col(spec['group_by'])}" if lang == "ar" else f" by {col(spec['group_by'])}")
    if spec.get("time"):
        g = {"month": ("شهرياً", "per month"), "year": ("سنوياً", "per year"), "quarter": ("ربع سنوي", "per quarter"),
             "week": ("أسبوعياً", "per week"), "day": ("يومياً", "per day"),
             "hour": ("حسب ساعة اليوم", "by hour of day"), "weekday": ("حسب يوم الأسبوع", "by day of week")}[spec["time"]["grain"]]
        txt += " " + g[0 if lang == "ar" else 1]
    return txt


# ====================================================================== charts

PALETTE = ["#2563eb", "#0d9488", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2", "#65a30d", "#db2777"]


def _label(key, lang):
    return ("غير محدد" if lang == "ar" else "Unspecified") if key is None else str(key)


def chart_option(m: dict, kind: str, lang: str) -> dict:
    items = m["items"]
    keys = [_label(i["key"], lang) for i in items]
    vals = [i["value"] for i in items]
    base = {"animation": False, "color": PALETTE, "grid": {"left": 70, "right": 30, "top": 20, "bottom": 50, "containLabel": True},
            "textStyle": {"fontFamily": "Noto Sans Arabic, Inter, sans-serif"}}
    value_axis = {"type": "value", "axisLabel": {"formatter": "__compact__"}, "splitLine": {"lineStyle": {"color": "#e5e7eb"}}}
    if kind == "line":
        return {**base, "xAxis": {"type": "category", "data": keys, "axisLabel": {"rotate": 45 if len(keys) > 12 else 0}},
                "yAxis": value_axis,
                "series": [{"type": "line", "data": vals, "smooth": False, "symbolSize": 5, "areaStyle": {"opacity": 0.08},
                            "label": {"show": len(keys) <= 12, "position": "top", "formatter": "__compact_label__", "fontSize": 9}}]}
    if kind == "hbar":
        rtl = lang == "ar"
        label_room = min(160, 14 + 7 * max(len(k) for k in keys))  # space for the category names
        grid = {"top": 10, "bottom": 30, "containLabel": False,
                "left": 70 if rtl else label_room, "right": label_room if rtl else 70}
        return {**base, "grid": grid,
                "yAxis": {"type": "category", "data": keys[::-1], "position": "right" if rtl else "left",
                          "axisLabel": {"fontSize": 10, "width": label_room - 12, "overflow": "truncate"},
                          "axisTick": {"show": False}},
                "xAxis": {**value_axis, "inverse": rtl},
                "series": [{"type": "bar", "data": vals[::-1], "barMaxWidth": 18,
                            "label": {"show": True, "position": "left" if rtl else "right",
                                      "formatter": "__compact_label__", "fontSize": 9, "color": "#374151"}}]}
    return {**base, "xAxis": {"type": "category", "data": keys, "axisLabel": {"interval": 0, "fontSize": 10}},
            "yAxis": value_axis,
            "series": [{"type": "bar", "data": vals, "barMaxWidth": 46,
                        "label": {"show": True, "position": "top", "formatter": "__compact_label__", "fontSize": 9}}]}


def forecast_option(s: dict, lang: str) -> dict:
    hist = s["history"][-24:]
    keys = [h["key"] for h in hist] + [p["key"] for p in s["forecast"]]
    n = len(hist)
    actual = [h["value"] for h in hist] + [None] * len(s["forecast"])
    fc = [None] * (n - 1) + [hist[-1]["value"]] + [p["value"] for p in s["forecast"]]
    lo = [None] * n + [p["lo80"] for p in s["forecast"]]
    band = [None] * n + [p["hi80"] - p["lo80"] for p in s["forecast"]]
    t = _t(lang)
    return {
        "animation": False, "color": ["#2563eb", "#f59e0b"],
        "textStyle": {"fontFamily": "Noto Sans Arabic, Inter, sans-serif"},
        "legend": {"data": [t("فعلي", "Actual"), t("متوقع", "Forecast")], "top": 0, "itemGap": 24,
                   "align": "right" if lang == "ar" else "left", "textStyle": {"padding": [0, 6, 0, 6]}},
        "grid": {"left": 70, "right": 30, "top": 30, "bottom": 50, "containLabel": True},
        "xAxis": {"type": "category", "data": keys, "axisLabel": {"rotate": 45 if len(keys) > 12 else 0}},
        "yAxis": {"type": "value", "axisLabel": {"formatter": "__compact__"}, "splitLine": {"lineStyle": {"color": "#e5e7eb"}}},
        "series": [
            {"name": "lo", "type": "line", "data": lo, "stack": "band", "lineStyle": {"opacity": 0}, "symbol": "none"},
            {"name": "band", "type": "line", "data": band, "stack": "band", "lineStyle": {"opacity": 0}, "symbol": "none",
             "areaStyle": {"color": "rgba(245,158,11,0.18)"}},
            {"name": t("فعلي", "Actual"), "type": "line", "data": actual, "symbolSize": 4},
            {"name": t("متوقع", "Forecast"), "type": "line", "data": fc, "lineStyle": {"type": "dashed", "width": 2},
             "symbolSize": 6},
        ],
    }


LABELS = {
    "ar": {
        "toc": "المحتويات", "exec": "الملخص التنفيذي", "overview": "نظرة على البيانات", "quality": "جودة البيانات",
        "kpis": "مؤشرات الأداء الرئيسية", "analysis": "التحليل التفصيلي", "forecast": "التوقعات",
        "recs": "التوصيات", "advisor": "توصيات المستشار",
        "advisor_note": "أرقامها محسوبة من البيانات ومتحقق منها؛ الأثر المتوقع سيناريو وليس وعداً.", "finding": "ما تظهره البيانات",
        "confidence": {"high": "ثقة عالية", "medium": "ثقة متوسطة", "low": "ثقة منخفضة"}, "appendix": "ملحق: المنهجية وتعريف المقاييس", "findings": "أهم النتائج",
        "source": "الملف", "rows": "السجلات", "columns": "الأعمدة", "period": "فترة البيانات", "report_period": "فترة التقرير",
        "unfiltered": "جداول بلا عمود تاريخ (أرقامها عن كامل البيانات):",
        "domain": "المجال المكتشف", "confidence": "درجة الثقة", "table": "الجدول", "excluded": "مستبعدة",
        "clean": "مستخدمة في التحليل", "score": "نسبة الجودة", "critical": "حرجة", "warning": "تنبيه", "note": "ملاحظة",
        "issue": "المشكلة", "count": "العدد", "examples": "أمثلة", "fix": "الإجراء المقترح",
        "next": "الفترة القادمة", "range": "النطاق المرجح (80%)", "model": "النموذج", "accuracy": "الدقة على الفترات السابقة",
        "action": "الإجراء", "why": "السبب", "impact": "الأثر المتوقع",
        "priority": {"high": "أولوية عالية", "medium": "أولوية متوسطة", "low": "أولوية منخفضة"},
        "kpi": "المقياس", "how": "طريقة الحساب", "rows_used": "سجلات", "verified": "تحقق مزدوج",
        "generated": "تاريخ الإنشاء", "verified_note": "كل رقم في هذه الصفحة حُسب مرتين بطريقتين مستقلتين وتطابقت النتيجتان.", "page": "صفحة", "of": "من",
        "method": [
            "قُرئت الملفات وحُدد نوع كل عمود تلقائياً، ثم فهم وكيل الذكاء الاصطناعي معنى الأعمدة ومجال البيانات.",
            "فُحصت جودة البيانات بقواعد ثابتة وقواعد تحقق منطقية. السجلات ذات الأخطاء الحرجة استُبعدت من كل الحسابات.",
            "كل رقم في هذا التقرير حُسب مرتين بطريقتين مستقلتين (SQL وpandas)، ولا يُعرض إلا إذا تطابقت النتيجتان.",
            "النموذج اللغوي لم يكتب أي رقم: النصوص تشير إلى حقائق محسوبة مسبقاً، ويُرفض أي رقم يكتبه النموذج بنفسه.",
            "التوقعات إحصائية: قورنت عدة نماذج على الفترات الأخيرة، واختير الأدق، والنطاق المرجح مبني على أخطائه السابقة.",
        ],
    },
    "en": {
        "toc": "Contents", "exec": "Executive summary", "overview": "Data overview", "quality": "Data quality",
        "kpis": "Key performance indicators", "analysis": "Detailed analysis", "forecast": "Forecasts",
        "recs": "Recommendations", "advisor": "Advisor recommendations",
        "advisor_note": "Numbers computed from the data and verified; expected effects are scenarios, not promises.", "finding": "What the data shows",
        "confidence": {"high": "High confidence", "medium": "Medium confidence", "low": "Low confidence"}, "appendix": "Appendix: methodology and KPI definitions", "findings": "Key findings",
        "source": "File", "rows": "Records", "columns": "Columns", "period": "Data period", "report_period": "Report period",
        "unfiltered": "Tables without a date column (their figures cover all data):",
        "domain": "Detected domain", "confidence": "Confidence", "table": "Table", "excluded": "Excluded",
        "clean": "Used in analysis", "score": "Quality score", "critical": "Critical", "warning": "Warning", "note": "Note",
        "issue": "Issue", "count": "Count", "examples": "Examples", "fix": "Suggested action",
        "next": "Next period", "range": "Likely range (80%)", "model": "Model", "accuracy": "Past accuracy",
        "action": "Action", "why": "Why", "impact": "Expected impact",
        "priority": {"high": "High priority", "medium": "Medium priority", "low": "Low priority"},
        "kpi": "KPI", "how": "How it is computed", "rows_used": "Records", "verified": "Double-checked",
        "generated": "Generated", "verified_note": "Every number on this page was computed twice, independently, and both results matched.", "page": "Page", "of": "of",
        "method": [
            "Files were read and every column's type detected automatically; an AI agent then identified the meaning of the columns and the business domain.",
            "Data quality was checked with fixed checks and logical validation rules. Records with critical errors were excluded from every calculation.",
            "Every number in this report was computed twice by two independent engines (SQL and pandas) and is shown only if both agree.",
            "The language model did not write any number: its texts cite pre-computed facts, and any number it types itself is rejected.",
            "Forecasts are statistical: several models were compared on recent periods, the most accurate was chosen, and the likely range is based on its past errors.",
        ],
    },
}


# ======================================================================= render


def rich_text(text) -> Markup:
    """Escape LLM text and turn its number markers into explicit direction spans, so signs and percent
    marks stay in place inside Arabic sentences ("+24.7%", "-93.07"), while a value that contains an
    Arabic word ("2.39 يوم") follows that word."""
    import re

    from markupsafe import escape

    def span(m):
        inner = m.group(2)
        d = "auto" if m.group(1) == "⁨" or re.search("[؀-ۿ]", inner) else "ltr"
        return f'<span class="num" dir="{d}">{inner}</span>'
    return Markup(re.sub("([⁦⁨])([^⁩]*)⁩", span, str(escape(text or ""))))


def render_html(context: dict) -> str:
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(["html", "j2"]))
    # JSON embedded in <script>: not HTML-escaped, but "</" is escaped so data cannot close the tag
    env.filters["rich"] = rich_text
    env.filters["tojson_safe"] = lambda v: Markup(json.dumps(v, ensure_ascii=False).replace("</", "<\\/"))
    return env.get_template("report.html.j2").render(**context)


def render_dashboard_html(project: Project, lang: str = "ar", period: tuple | None = None) -> str:
    """A single self-contained, interactive HTML file of the dashboard (charts, fonts and data inlined),
    that opens in any browser without the platform or an internet connection."""
    import base64
    context = build_context(project, lang, "full", period=period)
    fonts = {k: base64.b64encode((VENDOR / "fonts" / f).read_bytes()).decode("ascii") for k, f in {
        "ar400": "noto-sans-arabic-arabic-400-normal.woff2", "ar700": "noto-sans-arabic-arabic-700-normal.woff2",
        "en400": "inter-latin-400-normal.woff2", "en700": "inter-latin-700-normal.woff2"}.items()}
    js = (VENDOR / "echarts.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    context.update(fonts=fonts, echarts_js=Markup(js))
    for c in context["charts"] + context["forecasts"]:  # interactive: hover tooltips instead of print labels
        if "option" in c:
            c["option"]["animation"] = True
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(["html", "j2"]))
    env.filters["rich"] = rich_text
    env.filters["tojson_safe"] = lambda v: Markup(json.dumps(v, ensure_ascii=False).replace("</", "<\\/"))
    return env.get_template("dashboard_export.html.j2").render(**context)


def _launch(p):
    errors = []
    for kw in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(**kw)
        except Exception as exc:  # try the next browser
            errors.append(str(exc).splitlines()[0])
    raise RuntimeError("No Chromium-based browser found (Edge, Chrome, or `playwright install chromium`): "
                       + " | ".join(errors))


def html_to_pdf(html_path: Path, pdf_path: Path, context: dict) -> None:
    from playwright.sync_api import sync_playwright
    lab = context["labels"]
    footer = (f'<div style="width:100%;font-size:8px;color:#6b7280;padding:0 14mm;direction:{context["dir"]};'
              f'display:flex;justify-content:space-between;font-family:Tahoma,Arial,sans-serif">'
              f'<span>{context["title"]}</span>'
              f'<span>{lab["page"]} <span class="pageNumber"></span> {lab["of"]} <span class="totalPages"></span></span></div>')
    with sync_playwright() as p:
        browser = _launch(p)
        page = browser.new_page()
        page.goto(html_path.as_uri(), wait_until="load")
        page.wait_for_function("window.__chartsReady === true", timeout=60000)
        page.evaluate("document.fonts.ready")
        page.pdf(path=str(pdf_path), format="A4", print_background=True, display_header_footer=True,
                 header_template="<div></div>", footer_template=footer,
                 margin={"top": "14mm", "bottom": "16mm", "left": "12mm", "right": "12mm"})
        browser.close()


def generate_report(project: Project, lang: str = "ar", kind: str = "full", period: tuple | None = None,
                    llm=None) -> Path:
    """PDF report for all the data, or for `period` = (start, end): KPIs recomputed for the period and,
    when an LLM client is given, findings and recommendations written for that period."""
    if lang not in ("ar", "en") or kind not in ("full", "summary"):
        raise ValueError("lang must be ar|en and kind full|summary")
    insights = None
    if period and llm is not None:
        from app.agents.insights import period_insights
        from app.agents.periodview import period_metrics
        pm = period_metrics(project, *period)
        forecast = project.load("forecast") if project.has("forecast") else {"series": []}
        last = max((h["key"] for s in forecast["series"] for h in s["history"][-1:]), default="")
        insights = period_insights(project, {"kpis": pm["kpis"]}, pm["period"]["label"],
                                   include_forecast=period[1].isoformat()[:7] >= last[:7], llm=llm)
    context = build_context(project, lang, kind, period=period, insights=insights)
    out_dir = project.root / "reports"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tag = f"_{period[0]}_{period[1]}" if period else ""
    html_path = out_dir / f"report_{kind}_{lang}{tag}_{stamp}.html"
    pdf_path = html_path.with_suffix(".pdf")
    html_path.write_text(render_html(context), encoding="utf-8")
    html_to_pdf(html_path, pdf_path, context)
    index_path = out_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    index.append({"file": pdf_path.name, "lang": lang, "kind": kind, "created": stamp})
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return pdf_path
