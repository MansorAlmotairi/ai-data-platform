"""Agent 5 - Insights, recommendations and dashboard layout.

Numbers never come from the LLM:
1. Code builds a numbered *fact sheet* from verified KPIs, forecasts and the quality report
   (values, shares, growth rates, top/bottom items - all computed in Python).
2. The LLM writes findings and recommendations that cite facts as {F12} placeholders.
3. A validator rejects any digit the LLM typed itself, unknown fact ids and recommendations
   without evidence; one repair round, then invalid items are dropped.
4. Placeholders are replaced by the formatted numbers (Arabic and English).
Output: insights.json + dashboard_spec.json
"""

from __future__ import annotations

import json
import re

from app.engine.formatting import fmt_change, fmt_number
from app.engine.storage import Project
from app.kpi_library import load_library
from app.llm import LLMClient

LRI, PDI = "⁦", "⁩"  # keep numbers left-to-right inside Arabic text
FSI = "⁨"  # first-strong isolate: for values that contain a word (e.g. "2.39 يوم")
_ARABIC = re.compile("[\u0600-\u06FF]")
_FACT = re.compile(r"\{(F\d+)\}")
_DIGIT = re.compile(r"[0-9٠-٩۰-۹]")
MAX_CARDS, MAX_CHARTS = 8, 12


# =================================================================== fact sheet


class FactSheet:
    def __init__(self):
        self.facts: list[dict] = []
        self.names: set[str] = set()  # category names quoted in facts (may contain digits, e.g. E1001)

    def add(self, kpi_id, label_ar, label_en, value, fmt, key=None) -> str:
        fid = f"F{len(self.facts) + 1}"
        text = {"ar": fmt_number(value, fmt, "ar"), "en": fmt_number(value, fmt, "en")} if fmt != "change" else \
            {"ar": fmt_change(value, "ar"), "en": fmt_change(value, "en")}
        self.facts.append({"id": fid, "kpi_id": kpi_id, "label": {"ar": label_ar, "en": label_en},
                           "value": value, "format": fmt, "text": text, "key": key})
        if key is not None:
            self.add_name(key)
        return fid

    def add_name(self, key) -> None:
        k = str(key)
        self.names.add(k)
        m = re.match(r"^(\d{4})(-(Q[1-4]|W\d{2}|\d{2}))?", k)  # periods: allow the year on its own too
        if m:
            self.names.add(m.group(1))

    def by_id(self) -> dict:
        return {f["id"]: f for f in self.facts}


def _pct_change(new, old):
    if new is None or old in (None, 0):
        return None
    return (new - old) / abs(old) * 100


def build_facts(metrics: dict, forecast: dict | None, quality: dict, library: dict | None) -> FactSheet:
    fs = FactSheet()
    compare = {k["id"]: k.get("compare_with") for k in (library or {}).get("kpis", [])}
    by_id = {m["id"]: m for m in metrics["kpis"] if m["verification"]["status"] == "verified"}

    for m in by_id.values():
        n_ar, n_en, fmt, kid = m["name"]["ar"], m["name"]["en"], m["format"], m["id"]
        if m["shape"] == "scalar":
            fs.add(kid, n_ar, n_en, m["value"], fmt)
            ts = by_id.get(compare.get(kid) or "")
            if ts:
                ch = period_change(ts)
                if ch:
                    fs.add(kid, f"{n_ar}: التغير ({ch['label']['ar']})", f"{n_en}: change ({ch['label']['en']})",
                           ch["pct"], "change")
        elif m["shape"] in ("breakdown", "timeseries"):
            items = [i for i in m["items"] if i["value"] is not None]
            if not items:
                continue
            if m["shape"] == "timeseries":
                first, last = items[0], items[-1]
                fs.add(kid, f"{n_ar} - أول فترة ({first['key']})", f"{n_en} - first period ({first['key']})",
                       first["value"], fmt, first["key"])
                fs.add(kid, f"{n_ar} - آخر فترة ({last['key']})", f"{n_en} - last period ({last['key']})",
                       last["value"], fmt, last["key"])
                hi = max(items, key=lambda i: i["value"])
                lo = min(items, key=lambda i: i["value"])
                fs.add(kid, f"{n_ar} - أعلى فترة ({hi['key']})", f"{n_en} - highest period ({hi['key']})", hi["value"], fmt, hi["key"])
                fs.add(kid, f"{n_ar} - أدنى فترة ({lo['key']})", f"{n_en} - lowest period ({lo['key']})", lo["value"], fmt, lo["key"])
                ch = period_change(m)
                if ch:
                    fs.add(kid, f"{n_ar} - التغير ({ch['label']['ar']})", f"{n_en} - change ({ch['label']['en']})", ch["pct"], "change")
                continue
            total = m.get("total")
            additive = m["spec"].get("measure", {}).get("agg") in ("sum", "count") and total
            named = [i for i in items if i["key"] is not None]
            for rank, i in enumerate(named[:3], 1):
                fs.add(kid, f"{n_ar} - المرتبة {rank}: {i['key']}", f"{n_en} - #{rank}: {i['key']}", i["value"], fmt, i["key"])
                if additive and rank == 1:
                    fs.add(kid, f"{n_ar} - حصة {i['key']} من الإجمالي", f"{n_en} - share of {i['key']} in total",
                           i["value"] / total * 100, "percent", i["key"])
            if len(named) > 3:
                last = named[-1]
                fs.add(kid, f"{n_ar} - الأخير في الترتيب: {last['key']}", f"{n_en} - last in ranking: {last['key']}",
                       last["value"], fmt, last["key"])
            negatives = [i for i in named if i["value"] < 0]
            if negatives and len(negatives) < len(named):
                for i in negatives[:3]:
                    fs.add(kid, f"{n_ar} - قيمة سالبة: {i['key']}", f"{n_en} - negative value: {i['key']}", i["value"], fmt, i["key"])
            if m.get("groups_count", 0) > len(m["items"]):
                fs.add(kid, f"{n_ar} - عدد الفئات", f"{n_en} - number of groups", m["groups_count"], "integer")
        elif m["shape"] == "rank":
            for rank, row in enumerate(m["rows"][:3], 1):
                label = " / ".join(str(x) for x in row[:-1] if x is not None)
                fs.add(kid, f"{n_ar} - {rank}: {label}", f"{n_en} - #{rank}: {label}", row[-1], fmt, label)
                for x in row[:-1]:
                    if x is not None:
                        fs.add_name(x)

    for s in (forecast or {}).get("series", []):
        if s["verification"]["status"] != "verified":
            continue
        nxt = s["forecast"][0]
        n_ar, n_en = s["name"]["ar"], s["name"]["en"]
        fs.add(s["kpi_id"], f"توقع {n_ar} للفترة {nxt['key']}", f"Forecast of {n_en} for {nxt['key']}", nxt["value"], s["format"], nxt["key"])
        fs.add(s["kpi_id"], f"توقع {n_ar} - الحد الأدنى المرجح (80%)", f"Forecast of {n_en} - likely low (80%)", nxt["lo80"], s["format"])
        fs.add(s["kpi_id"], f"توقع {n_ar} - الحد الأعلى المرجح (80%)", f"Forecast of {n_en} - likely high (80%)", nxt["hi80"], s["format"])
        if s["accuracy"]["accuracy_pct"] is not None:
            fs.add(s["kpi_id"], f"دقة نموذج توقع {n_ar} على الفترات السابقة", f"Past accuracy of the {n_en} forecast model",
                   s["accuracy"]["accuracy_pct"], "percent")
        last = s["history"][-1]
        fs.add(s["kpi_id"], f"توقع {n_ar}: التغير عن آخر فترة فعلية", f"Forecast of {n_en}: change vs last actual period",
               _pct_change(nxt["value"], last["value"]), "change")

    for t in quality["summary"]["tables"]:
        fs.add("quality", f"عدد السجلات في {t['table']}", f"Records in {t['table']}", t["rows"], "integer")
        fs.add("quality", f"السجلات المستبعدة لأخطاء حرجة في {t['table']}", f"Records excluded for critical errors in {t['table']}",
               t["excluded_rows"], "integer")
        fs.add("quality", f"نسبة جودة البيانات في {t['table']}", f"Data quality score of {t['table']}", t["quality_score"], "percent")
    for i in quality["issues"][:8]:
        fs.add("quality", f"مشكلة جودة: {i['message']['ar']}", f"Quality issue: {i['message']['en']}", i["rows_affected"], "integer")
    return fs


def period_change(ts: dict) -> dict | None:
    """Growth of a time series: last 12 months vs previous 12, else last period vs previous."""
    items = [i for i in ts["items"] if i["key"] is not None and i["value"] is not None]
    grain = ts["spec"].get("time", {}).get("grain")
    if grain == "month" and len(items) >= 24:
        a = sum(i["value"] for i in items[-12:])
        b = sum(i["value"] for i in items[-24:-12])
        return {"pct": _pct_change(a, b),
                "label": {"ar": f"آخر 12 شهراً ({items[-12]['key']} إلى {items[-1]['key']}) مقارنة بالـ12 السابقة",
                          "en": f"last 12 months ({items[-12]['key']} to {items[-1]['key']}) vs previous 12"}}
    if len(items) >= 2:
        return {"pct": _pct_change(items[-1]["value"], items[-2]["value"]),
                "label": {"ar": f"{items[-1]['key']} مقارنة بـ {items[-2]['key']}",
                          "en": f"{items[-1]['key']} vs {items[-2]['key']}"}}
    return None


# ======================================================================== LLM


SYSTEM = """You are the Insights agent of a data-analysis platform. You write for business managers.
You receive a FACT SHEET: numbered, verified facts (F1, F2, ...) computed from the data.

ABSOLUTE RULE: never type a digit. Every number must be cited as a fact placeholder like {F12},
which will be replaced by the exact verified value. Do not compute new numbers (no sums,
differences or ratios of your own). Names of products/departments are fine as words.

Return ONE JSON object:
{
  "executive_summary": [{"ar": "...", "en": "..."}],          // 3-5 key messages
  "findings": [{"id": "snake_case", "tone": "positive|negative|neutral",
                "title": {"ar": "...", "en": "..."}, "text": {"ar": "...", "en": "..."},
                "facts": ["F1", ...]}],                          // 4-8 findings
  "recommendations": [{"id": "snake_case", "priority": "high|medium|low",
                "title": {"ar": "...", "en": "..."},
                "action": {"ar": "concrete action", "en": "..."},
                "rationale": {"ar": "why, citing facts", "en": "..."},
                "expected_impact": {"ar": "qualitative expected effect", "en": "..."},
                "facts": ["F3", ...]}],                          // 3-6 recommendations
  "chart_notes": {"<kpi_id>": {"ar": "one sentence explaining what the chart shows", "en": "..."}},
  "data_quality_note": {"ar": "...", "en": "..."}
}
Guidelines:
- Every finding text and every recommendation rationale must cite at least one fact.
- Recommendations must be specific and actionable for this domain (e.g. discounts or bundles for
  slow-moving products, price review for products sold at a loss, moving staff to the busiest
  department, reviewing low performers, salary equity checks). Base them only on the facts.
- State only what the facts show. Never claim a cause, or the absence of something
  (e.g. "no products are sold at a loss", "growth was not due to discounts"), unless a fact
  proves it. Totals over the whole period can hide problems in a recent period.
- If a forecast's accuracy is low or history is short, say so.
- Mention data quality only as it affects trust in the numbers.
- chart_notes: for the most important KPIs (use the kpi_id shown in the fact sheet).
- Arabic must be natural Modern Standard Arabic, not a translation of the English.
"""


def generate_insights(project: Project, llm: LLMClient, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    semantic, metrics, quality = project.load("semantic_model"), project.load("metrics"), project.load("quality_report")
    forecast = project.load("forecast") if project.has("forecast") else None
    library = load_library(semantic["domain"])
    out, clean = write_insights(semantic, metrics, forecast, quality, library, llm, say)
    project.save("insights", out)
    project.save("dashboard_spec", build_dashboard_spec(metrics, forecast, library, clean))
    return out


def period_insights(project: Project, metrics: dict, period_label: dict, include_forecast: bool, llm: LLMClient) -> dict:
    """Findings and recommendations written for one period's verified KPIs (period reports); not saved."""
    semantic, quality = project.load("semantic_model"), project.load("quality_report")
    forecast = project.load("forecast") if include_forecast and project.has("forecast") else None
    out, _ = write_insights(semantic, metrics, forecast, quality, load_library(semantic["domain"]), llm,
                            lambda *a, **k: None, period_label=period_label)
    return out


def write_insights(semantic, metrics, forecast, quality, library, llm, say, period_label: dict | None = None):
    fs = build_facts(metrics, forecast, quality, library)
    say("insights", f"writing findings and recommendations from {len(fs.facts)} verified facts")
    sheet = "\n".join(f"{f['id']} | {f['kpi_id']} | {f['label']['en']} | {f['text']['en']}" for f in fs.facts)
    context = {"domain": semantic["domain"], "summary": semantic["summary"]["en"],
               "tables": [{"name": t["name"], "description": t["description"]["en"]} for t in semantic["tables"]]}
    if period_label:
        fs.add_name(period_label["en"])
        fs.add_name(period_label["ar"])
        context["period"] = (f"All facts cover only the period {period_label['en']}; write about this period. "
                             "Tables without a date column are not limited to the period.")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "Dataset: " + json.dumps(context, ensure_ascii=False)
                 + "\n\nFACT SHEET (id | kpi_id | meaning | value):\n" + sheet}]
    raw = llm.chat_json(messages, reasoning=True, max_tokens=16000, purpose="insights")
    problems = validate_insights(raw, fs)
    repaired = False
    if problems:
        say("insights", f"fixing {len(problems)} problems in the generated text")
        messages += [{"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
                     {"role": "user", "content": "Fix these problems and return the full JSON again:\n- "
                      + "\n- ".join(problems[:40])}]
        raw = llm.chat_json(messages, reasoning=False, max_tokens=16000, purpose="insights_repair")
        repaired = True
    clean, dropped = sanitize_insights(raw, fs)
    out = {**render_insights(clean, fs), "facts": fs.facts, "validation": {
        "repaired": repaired, "problems_first_pass": problems, "dropped": dropped}}
    return out, clean


# ================================================================== validation


def _texts(item: dict, fields) -> list[tuple[str, str]]:
    out = []
    for f in fields:
        v = item.get(f)
        if isinstance(v, dict):
            out += [(f"{f}.{lang}", str(v.get(lang) or "")) for lang in ("ar", "en")]
    return out


def text_problems(text: str, fs: FactSheet, where: str) -> list[str]:
    probs = []
    known = fs.by_id()
    for fid in _FACT.findall(text):
        if fid not in known:
            probs.append(f"{where}: unknown fact {{{fid}}}")
    stripped = _FACT.sub("", text)
    for name in sorted(fs.names, key=len, reverse=True):
        stripped = stripped.replace(name, "")
    if _DIGIT.search(stripped):
        probs.append(f"{where}: contains a typed number ({stripped.strip()[:80]!r}); use a {{F..}} placeholder instead")
    return probs


ITEM_FIELDS = {
    "findings": ("title", "text"),
    "recommendations": ("title", "action", "rationale", "expected_impact"),
}


def validate_insights(raw: dict, fs: FactSheet) -> list[str]:
    probs = []
    for i, s in enumerate(raw.get("executive_summary") or []):
        for where, t in _texts({"s": s}, ["s"]):
            probs += text_problems(t, fs, f"executive_summary[{i}].{where}")
    for section, fields in ITEM_FIELDS.items():
        for item in raw.get(section) or []:
            iid = item.get("id", "?")
            for where, t in _texts(item, fields):
                probs += text_problems(t, fs, f"{section}[{iid}].{where}")
            cite_field = "text" if section == "findings" else "rationale"
            if not _FACT.search(str((item.get(cite_field) or {}).get("ar", ""))) or \
                    not _FACT.search(str((item.get(cite_field) or {}).get("en", ""))):
                probs.append(f"{section}[{iid}].{cite_field}: must cite at least one fact in both languages")
    for kid, note in (raw.get("chart_notes") or {}).items():
        for where, t in _texts({"n": note}, ["n"]):
            probs += text_problems(t, fs, f"chart_notes[{kid}].{where}")
    for where, t in _texts({"q": raw.get("data_quality_note")}, ["q"]):
        probs += text_problems(t, fs, f"data_quality_note.{where}")
    return probs


def sanitize_insights(raw: dict, fs: FactSheet) -> tuple[dict, list[str]]:
    """Keep only valid parts after the repair round."""
    dropped = []

    def ok(item, fields, where):
        bad = [p for w, t in _texts(item, fields) for p in text_problems(t, fs, where)]
        if bad:
            dropped.append(f"{where}: {bad[0]}")
        return not bad

    summary = [s for i, s in enumerate(raw.get("executive_summary") or [])
               if isinstance(s, dict) and ok({"s": s}, ["s"], f"executive_summary[{i}]")]
    sections = {}
    for section, fields in ITEM_FIELDS.items():
        keep = []
        for item in raw.get(section) or []:
            if not isinstance(item, dict):
                continue
            cite = item.get("text" if section == "findings" else "rationale") or {}
            if ok(item, fields, f"{section}[{item.get('id')}]") and _FACT.search(str(cite.get("ar", ""))) \
                    and _FACT.search(str(cite.get("en", ""))):
                item["facts"] = sorted(set(_FACT.findall(json.dumps(item, ensure_ascii=False))), key=lambda f: int(f[1:]))
                keep.append(item)
            elif not any(d.startswith(f"{section}[{item.get('id')}]") for d in dropped):
                dropped.append(f"{section}[{item.get('id')}]: no fact cited")
        sections[section] = keep
    notes = {k: v for k, v in (raw.get("chart_notes") or {}).items()
             if isinstance(v, dict) and ok({"n": v}, ["n"], f"chart_notes[{k}]")}
    dq = raw.get("data_quality_note")
    dq = dq if isinstance(dq, dict) and ok({"q": dq}, ["q"], "data_quality_note") else None
    priority = {"high": 0, "medium": 1, "low": 2}
    sections["recommendations"].sort(key=lambda r: priority.get(r.get("priority"), 1))
    return {"executive_summary": summary, **sections, "chart_notes": notes, "data_quality_note": dq}, dropped


def render_text(text: str, fs: FactSheet, lang: str) -> str:
    facts = fs.by_id()

    def iso(value: str) -> str:  # "+7.5%" stays left-to-right; "2.39 يوم" follows its Arabic word
        return (FSI if _ARABIC.search(value) else LRI) + value + PDI
    return _FACT.sub(lambda m: iso(facts[m.group(1)]["text"][lang]), text)


def render_insights(clean: dict, fs: FactSheet) -> dict:
    def r(v):
        if isinstance(v, dict) and set(v) >= {"ar", "en"}:
            return {lang: render_text(str(v[lang]), fs, lang) for lang in ("ar", "en")}
        if isinstance(v, dict):
            return {k: r(x) for k, x in v.items()}
        if isinstance(v, list):
            return [r(x) for x in v]
        return v
    return r(clean)


# ============================================================== dashboard spec


def build_dashboard_spec(metrics: dict, forecast: dict | None, library: dict | None, insights: dict) -> dict:
    verified = [m for m in metrics["kpis"] if m["verification"]["status"] == "verified"]
    order = {k["id"]: i for i, k in enumerate((library or {}).get("kpis", []))}
    verified.sort(key=lambda m: (m["source"] == "custom", order.get(m["id"], 999)))
    compare = {k["id"]: k.get("compare_with") for k in (library or {}).get("kpis", [])}

    cards = [{"kpi_id": m["id"], "compare_with": compare.get(m["id"])} for m in verified if m["shape"] == "scalar"][:MAX_CARDS]
    charts = []
    for shape in ("timeseries", "breakdown", "rank"):
        for m in verified:
            if m["shape"] != shape:
                continue
            if shape == "timeseries":
                kind = "line"
            elif shape == "rank":
                kind = "table"
            else:
                n = len(m["items"])
                long_labels = any(len(str(i["key"] or "")) > 12 for i in m["items"])
                kind = "hbar" if (n > 6 or long_labels) else "bar"
            charts.append({"kpi_id": m["id"], "type": kind})
    charts = charts[:MAX_CHARTS]
    noted = set((insights.get("chart_notes") or {}).keys())
    charts.sort(key=lambda c: (c["kpi_id"] not in noted,))  # charts the analyst commented on first
    return {
        "cards": cards,
        "charts": charts,
        "forecasts": [s["kpi_id"] for s in (forecast or {}).get("series", []) if s["verification"]["status"] == "verified"],
        "sections": ["summary", "cards", "forecasts", "charts", "recommendations", "quality"],
    }
