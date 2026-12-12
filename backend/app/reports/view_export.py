"""Export of the interactive dashboard AS THE USER SEES IT (table, period, filters): one self-contained HTML file
(fonts, charts library and data inlined - opens offline in any browser, with tooltips and legends) and the same
page printed to PDF. Every number comes from the explorer, which checks totals against their parts."""

from __future__ import annotations

import base64
import html
import json
from datetime import datetime
from pathlib import Path

from app.engine.explore import explore, meta
from app.engine.storage import Project
from app.reports.builder import VENDOR, html_to_pdf

L = {
    "ar": {"dir": "rtl", "title": "لوحة التحكم", "period": "الفترة", "filters": "الفلاتر", "none": "بدون فلاتر", "all": "كل البيانات",
           "vsPrev": "عن الفترة السابقة", "vsYoy": "عن نفس الفترة العام الماضي", "trend": "الاتجاه", "cur": "الفترة الحالية",
           "ly": "العام الماضي", "by": "حسب", "value": "القيمة", "share": "الحصة", "change": "التغير", "others": "أخرى",
           "heat": "النشاط حسب اليوم والساعة", "weekday": "حسب يوم الأسبوع", "generated": "أُنشئ في",
           "verified": "✓ تحقق: الإجمالي = مجموع الفترات = مجموع كل تفصيل", "failed": "⚠ لم يتطابق الإجمالي مع مجموع التفاصيل",
           "alerts": "التنبيهات المفتوحة", "page": "صفحة", "of": "من",
           "days": ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]},
    "en": {"dir": "ltr", "title": "Dashboard", "period": "Period", "filters": "Filters", "none": "No filters", "all": "All data",
           "vsPrev": "vs previous period", "vsYoy": "vs same period last year", "trend": "Trend", "cur": "This period",
           "ly": "Last year", "by": "by", "value": "Value", "share": "Share", "change": "Change", "others": "Others",
           "heat": "Activity by day and hour", "weekday": "By weekday", "generated": "Generated",
           "verified": "✓ Checked: total = sum of periods = sum of every breakdown", "failed": "⚠ The total did not match its parts",
           "alerts": "Open alerts", "page": "Page", "of": "of",
           "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]},
}


def render_view_html(project: Project, project_name: str, table: str, filters: dict, start: str | None, end: str | None,
                     lang: str = "ar", grain: str | None = None) -> str:
    T = L[lang]
    data = explore(project, table, filters=filters, start=start, end=end, grain=grain)
    tmeta = next((t for t in meta(project)["tables"] if t["table"] == table), None)
    dims = {d["column"]: d["label"][lang] for d in (tmeta or {}).get("dimensions", [])}
    alerts = []
    if project.has("alerts"):
        from app.alerts import load_alerts
        alerts = [a for a in load_alerts(project)["alerts"] if a.get("table") in (None, table)][:8]
    fonts = {k: base64.b64encode((VENDOR / "fonts" / f).read_bytes()).decode("ascii") for k, f in {
        "ar400": "noto-sans-arabic-arabic-400-normal.woff2", "ar700": "noto-sans-arabic-arabic-700-normal.woff2",
        "en400": "inter-latin-400-normal.woff2", "en700": "inter-latin-700-normal.woff2"}.items()}
    js = (VENDOR / "echarts.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")
    period = (f"{data['period']['start']} → {data['period']['end']}" if data.get("period") else T["all"])
    flt = " · ".join(f"{dims.get(c, c)}: {', '.join(v)}" for c, v in (filters or {}).items() if v) or T["none"]
    label = (tmeta or {}).get("label", {}).get(lang, table)
    payload = json.dumps({"d": data, "T": T, "lang": lang, "alerts": [
        {"sev": a["severity"], "title": a["title"][lang], "text": a["text"][lang]} for a in alerts]},
        ensure_ascii=False, default=str).replace("</", "<\\/")
    e = html.escape
    return f"""<!doctype html>
<html lang="{lang}" dir="{T['dir']}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(project_name)} — {e(T['title'])}</title>
<style>
@font-face {{ font-family: NA; src: url(data:font/woff2;base64,{fonts['ar400']}) format("woff2"); font-weight: 400; }}
@font-face {{ font-family: NA; src: url(data:font/woff2;base64,{fonts['ar700']}) format("woff2"); font-weight: 700; }}
@font-face {{ font-family: IN; src: url(data:font/woff2;base64,{fonts['en400']}) format("woff2"); font-weight: 400; }}
@font-face {{ font-family: IN; src: url(data:font/woff2;base64,{fonts['en700']}) format("woff2"); font-weight: 700; }}
:root {{ --p:#2563eb; --ok:#0f8a5f; --bad:#c62828; --warn:#b26b00; --mut:#5f6b7d; --bd:#e2e7ef; --bg:#f5f7fb; }}
* {{ box-sizing: border-box; }} body {{ margin:0; font-family: {'NA, IN' if lang == 'ar' else 'IN, NA'}, system-ui, sans-serif; background:var(--bg); color:#1c2433; }}
.wrap {{ max-width: 1280px; margin: 0 auto; padding: 18px; }}
header {{ background:#fff; border:1px solid var(--bd); border-radius:12px; padding:14px 18px; margin-bottom:12px; }}
h1 {{ margin:0 0 4px; font-size:22px; }} .meta {{ color:var(--mut); font-size:13px; }} .meta b {{ color:#1c2433; }}
.kpis {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(190px,1fr)); gap:10px; margin-bottom:12px; }}
.k {{ background:#fff; border:1px solid var(--bd); border-radius:12px; padding:10px 14px; }} .k.main {{ border-top:3px solid var(--p); }}
.kn {{ font-size:12.5px; color:var(--mut); font-weight:700; }} .kv {{ font-size:24px; font-weight:800; }}
.kd {{ font-size:12px; color:var(--mut); }} .up {{ color:var(--ok); font-weight:700; }} .down {{ color:var(--bad); font-weight:700; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(460px,1fr)); gap:12px; margin-bottom:12px; }}
.card {{ background:#fff; border:1px solid var(--bd); border-radius:12px; padding:12px 14px; break-inside: avoid; }}
.ct {{ font-weight:700; margin-bottom:6px; }} .chart {{ width:100%; height:300px; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }} th {{ text-align:start; color:var(--mut); font-size:12px; border-bottom:1px solid var(--bd); padding:5px 6px; }}
td {{ padding:5px 6px; border-bottom:1px solid #f0f3f9; }} td.n {{ text-align:end; white-space:nowrap; direction:ltr; }}
.al {{ border-inline-start:4px solid var(--p); padding:6px 10px; margin:6px 0; background:#f8faff; border-radius:6px; font-size:13px; }}
.al.urgent {{ border-color:var(--bad); }} .al.warn {{ border-color:var(--warn); }}
.foot {{ color:var(--ok); font-size:12px; margin-top:8px; }}
@media print {{ body {{ background:#fff; }} .wrap {{ padding:0; }} .grid {{ grid-template-columns:1fr 1fr; }} }}
</style></head><body><div class="wrap">
<header><h1>{e(project_name)} — {e(label)}</h1>
<div class="meta"><b>{e(T['period'])}:</b> <bdi dir="ltr">{e(period)}</bdi> · <b>{e(T['filters'])}:</b> {e(flt)} · {e(T['generated'])} {datetime.now():%Y-%m-%d %H:%M}</div></header>
<div id="kpis" class="kpis"></div><div id="body"></div><div id="foot" class="foot"></div>
</div>
<script>{js}</script>
<script>
const P = {payload};
const d = P.d, T = P.T, loc = P.lang === "ar" ? "ar-u-nu-latn" : "en";
const nf = (v, f) => v == null ? "—" : f === "percent" ? v.toLocaleString(loc, {{maximumFractionDigits: 1}}) + "%" :
  f === "integer" ? Math.round(v).toLocaleString(loc) : v.toLocaleString(loc, {{maximumFractionDigits: 2}});
const cf = (v) => new Intl.NumberFormat(loc, {{notation: "compact", maximumFractionDigits: 1}}).format(v);
const esc = (s) => String(s ?? "—").replace(/[&<>"]/g, (c) => ({{"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}})[c]);
const delta = (v, pts, lab) => v == null ? "" : `<div class="kd"><span class="${{v >= 0 ? "up" : "down"}}" dir="ltr">${{v >= 0 ? "▲" : "▼"}} ${{Math.abs(v).toLocaleString(loc, {{maximumFractionDigits: 1}})}}${{pts ? "" : "%"}}</span> ${{lab}}</div>`;
document.getElementById("kpis").innerHTML = d.kpis.map((k) => `<div class="k${{k.id === d.measure.id ? " main" : ""}}"><div class="kn">${{esc(k.label[P.lang])}}</div>
  <div class="kv">${{nf(k.value, k.fmt)}}</div>${{delta(k.change, k.points, T.vsPrev)}}${{delta(k.change_yoy, k.points, T.vsYoy)}}</div>`).join("");
const charts = [];
const body = document.getElementById("body");
const card = (title, h = 300) => {{ const c = document.createElement("div"); c.className = "card"; c.innerHTML = `<div class="ct">${{esc(title)}}</div><div class="chart" style="height:${{h}}px"></div>`; return c; }};
const draw = (el, opt) => {{ const ch = echarts.init(el, null, {{renderer: "canvas"}}); ch.setOption(Object.assign({{animation: false, tooltip: {{trigger: "axis", confine: true}}}}, opt)); charts.push(ch); }};
const mname = d.measure.label[P.lang];
if (d.trend.length > 1) {{
  const g = document.createElement("div"); g.className = "grid"; const c = card(`${{T.trend}}: ${{mname}}`, 320); g.appendChild(c); body.appendChild(g);
  const ly = d.trend_last_year.some((x) => x != null);
  draw(c.querySelector(".chart"), {{ legend: {{top: 0, itemGap: 28}}, grid: {{left: 8, right: 8, top: 30, bottom: 6, containLabel: true}},
    xAxis: {{type: "category", data: d.trend.map((x) => x.key)}}, yAxis: {{type: "value", axisLabel: {{formatter: cf}}}},
    series: [{{name: T.cur, type: "line", smooth: true, data: d.trend.map((x) => x.value), areaStyle: {{opacity: .08}}}},
      ...(ly ? [{{name: T.ly, type: "line", smooth: true, symbol: "none", lineStyle: {{type: "dashed"}}, data: d.trend_last_year}}] : [])] }});
}}
const g2 = document.createElement("div"); g2.className = "grid"; body.appendChild(g2);
const colors = ["#2563eb", "#0f8a5f", "#f59e0b", "#7c3aed", "#db2777", "#0891b2"];
d.breakdowns.slice(0, 6).forEach((b, i) => {{
  const c = card(`${{mname}} ${{T.by}} ${{b.label[P.lang]}}`, Math.max(220, 26 * b.items.length + 30)); g2.appendChild(c);
  const it = [...b.items].reverse();
  draw(c.querySelector(".chart"), {{ tooltip: {{trigger: "item", confine: true}}, grid: {{left: 8, right: 40, top: 6, bottom: 6, containLabel: true}},
    xAxis: {{type: "value", axisLabel: {{formatter: cf}}}}, yAxis: {{type: "category", data: it.map((x) => x.key ?? "—"), axisLabel: {{width: 140, overflow: "truncate"}}}},
    series: [{{type: "bar", data: it.map((x) => x.value), itemStyle: {{color: colors[i % colors.length], borderRadius: [0, 4, 4, 0]}},
      label: {{show: true, position: "right", fontSize: 11, formatter: (p) => cf(p.value)}}}}] }});
  const t = document.createElement("table");
  t.innerHTML = `<tr><th>${{esc(b.label[P.lang])}}</th><th>${{T.value}}</th><th>${{T.share}}</th><th>${{T.change}}</th></tr>` +
    b.items.map((x) => `<tr><td>${{esc(x.key)}}</td><td class="n">${{nf(x.value, d.measure.fmt)}}</td><td class="n">${{nf(x.share, "percent")}}</td>
      <td class="n ${{x.change == null ? "" : x.change >= 0 ? "up" : "down"}}">${{x.change == null ? "—" : (x.change >= 0 ? "▲ " : "▼ ") + nf(Math.abs(x.change), "percent")}}</td></tr>`).join("") +
    (b.others != null ? `<tr><td>${{T.others}} (+${{b.others_count}})</td><td class="n">${{nf(b.others, d.measure.fmt)}}</td><td></td><td></td></tr>` : "");
  c.appendChild(t);
}});
if (d.heat) {{
  const g = document.createElement("div"); g.className = "grid"; body.appendChild(g);
  const c = card(T.heat, 320); g.appendChild(c);
  draw(c.querySelector(".chart"), {{ tooltip: {{trigger: "item"}}, grid: {{left: 8, right: 8, top: 10, bottom: 50, containLabel: true}},
    xAxis: {{type: "category", data: [...Array(24).keys()].map(String)}}, yAxis: {{type: "category", data: T.days}},
    visualMap: {{min: 0, max: Math.max(...d.heat.map((x) => x[2])), orient: "horizontal", left: "center", bottom: 0, calculable: true,
      inRange: {{color: ["#eef4ff", "#93b4f5", "#2563eb", "#1e3a8a"]}}}},
    series: [{{type: "heatmap", data: d.heat.map((x) => [x[1], x[0], x[2]])}}] }});
  const c2 = card(T.weekday, 320); g.appendChild(c2);
  draw(c2.querySelector(".chart"), {{ grid: {{left: 8, right: 8, top: 10, bottom: 6, containLabel: true}},
    xAxis: {{type: "category", data: d.weekday.map((x) => T.days[x[0]])}}, yAxis: {{type: "value", axisLabel: {{formatter: cf}}}},
    series: [{{type: "bar", data: d.weekday.map((x) => x[1]), itemStyle: {{color: "#0f8a5f"}}}}] }});
}}
if (P.alerts.length) {{
  const c = document.createElement("div"); c.className = "card";
  c.innerHTML = `<div class="ct">${{T.alerts}}</div>` + P.alerts.map((a) => `<div class="al ${{a.sev}}"><b>${{esc(a.title)}}</b><br>${{esc(a.text)}}</div>`).join("");
  body.appendChild(c);
}}
document.getElementById("foot").textContent = d.verification.status === "verified" ? T.verified : T.failed;
window.addEventListener("resize", () => charts.forEach((c) => c.resize()));
window.__chartsReady = true;
</script></body></html>"""


def render_view_pdf(project: Project, project_name: str, table: str, filters: dict, start: str | None, end: str | None,
                    lang: str = "ar", grain: str | None = None) -> Path:
    page = render_view_html(project, project_name, table, filters, start, end, lang, grain)
    out = project.root / "reports"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    html_path = (out / f"view_{lang}_{stamp}.html").resolve()
    html_path.write_text(page, encoding="utf-8")
    pdf_path = html_path.with_suffix(".pdf")
    T = L[lang]
    html_to_pdf(html_path, pdf_path, {"labels": {"page": T["page"], "of": T["of"]}, "dir": T["dir"],
                                      "title": html.escape(f"{project_name} — {T['title']}")})
    return pdf_path
