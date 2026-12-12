import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import Chart, { useThemeVersion } from "../../components/Chart";
import { ErrorBox } from "../../components/ui";
import Icon from "../../components/Icon";
import { fmtN, KpiCard, KpiTable, Movers, Multiples, TargetBullets, Val } from "../../components/dash";
import { RIYAL_HTML } from "../../components/Riyal";
import { cssVar, seriesColors } from "../../theme";
import InsightsView from "./InsightsView";

/* Interactive dashboard: pages, live filters, cross-filtering by clicking charts, KPI cards with comparisons.
   Everything is computed by the backend explorer on the clean data and checked (total = sum of its parts). */

type Filters = Record<string, string[]>;
type Page = "overview" | "time" | "detail" | "insights";

const TXT = {
  ar: {
    overview: "نظرة عامة", time: "التحليل الزمني", detail: "التفصيل", insights: "الملخص والتوقعات",
    period: "الفترة", all: "كل البيانات", lastYear: "آخر سنة كاملة", last12: "آخر 12 شهراً", lastQ: "آخر ربع", last3: "آخر 3 أشهر",
    custom: "مخصصة", from: "من", to: "إلى", filters: "الفلاتر", clear: "مسح الكل", search: "بحث…", table: "البيانات",
    vsPrev: "عن الفترة السابقة", vsYoy: "عن نفس الفترة العام الماضي", trend: "الاتجاه", thisPeriod: "الفترة الحالية",
    lastYearSeries: "العام الماضي", by: "حسب", others: "أخرى", share: "الحصة", change: "التغير", value: "القيمة",
    grain: { day: "يوم", week: "أسبوع", month: "شهر", quarter: "ربع", year: "سنة" }, heat: "النشاط حسب اليوم والساعة",
    weekday: "حسب يوم الأسبوع", pareto: "منحنى التركّز (باريتو)", paretoNote: "أعلى 20% من العناصر تحقق {x} من الإجمالي",
    clickHint: "اضغط على أي عنصر في الرسوم لتصفية اللوحة كلها", verified: "تحقق: الإجمالي = مجموع الفترات = مجموع كل تفصيل",
    failed: "تنبيه: لم يتطابق الإجمالي مع مجموع التفاصيل", noData: "لا توجد بيانات لهذه الفلاتر", measure: "المؤشر",
    days: ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"], items: "عنصراً", export: "تصدير HTML",
    selected: "محدد", none: "—",
    back: "رجوع", drillHint: "اضغط على أي فترة في الرسم للتعمق فيها", waterfall: "من أين جاء التغير عن الفترة السابقة",
    previous: "السابقة", current: "الحالية", views: "طرق العرض", saveView: "حفظ العرض الحالي…", viewName: "اسم طريقة العرض:",
    deleteView: "حذف", noViews: "لا توجد طرق عرض محفوظة", csv: "تصدير Excel", print: "طباعة", exportHtml: "تصدير HTML تفاعلي", exportPdf: "تقرير تحليلي PDF", exporting: "جارٍ إعداد التقرير…",
    exportMenu: "تصدير", present: "وضع العرض", exitPresent: "إنهاء العرض", dataUntil: "البيانات حتى", movers: "أكبر التغيرات",
    multiples: "المقارنة عبر", targetsOf: "مقابل الأهداف", targetLine: "الهدف الشهري", summary: "الملخص التنفيذي", kpis: "المؤشرات الرئيسية",
    autoRefresh: "يتحدث تلقائياً كل 5 دقائق",
  },
  en: {
    overview: "Overview", time: "Time analysis", detail: "Breakdown", insights: "Summary & forecasts",
    period: "Period", all: "All data", lastYear: "Last full year", last12: "Last 12 months", lastQ: "Last quarter", last3: "Last 3 months",
    custom: "Custom", from: "From", to: "To", filters: "Filters", clear: "Clear all", search: "Search…", table: "Data",
    vsPrev: "vs previous period", vsYoy: "vs same period last year", trend: "Trend", thisPeriod: "This period",
    lastYearSeries: "Last year", by: "by", others: "Others", share: "Share", change: "Change", value: "Value",
    grain: { day: "Day", week: "Week", month: "Month", quarter: "Quarter", year: "Year" }, heat: "Activity by day and hour",
    weekday: "By weekday", pareto: "Concentration (Pareto)", paretoNote: "The top 20% of items bring {x} of the total",
    clickHint: "Click anything in a chart to filter the whole dashboard", verified: "Checked: total = sum of periods = sum of every breakdown",
    failed: "Warning: the total did not match the sum of its parts", noData: "No data for these filters", measure: "Measure",
    days: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], items: "items", export: "Export HTML",
    selected: "selected", none: "—",
    back: "Back", drillHint: "Click any period in the chart to drill into it", waterfall: "Where the change vs the previous period came from",
    previous: "Previous", current: "Current", views: "Saved views", saveView: "Save current view…", viewName: "Name of the view:",
    deleteView: "Delete", noViews: "No saved views", csv: "Export to Excel", print: "Print", exportHtml: "Interactive HTML", exportPdf: "Analytical PDF report", exporting: "Preparing the report…",
    exportMenu: "Export", present: "Presentation mode", exitPresent: "Exit presentation", dataUntil: "Data until", movers: "Biggest changes",
    multiples: "Compare across", targetsOf: "vs targets", targetLine: "Monthly target", summary: "Executive summary", kpis: "Key indicators",
    autoRefresh: "Refreshes every 5 minutes",
  },
};

export function fmt(v: number | null | undefined, f: string, lang: Lang, compact = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const loc = lang === "ar" ? "ar-u-nu-latn" : "en";
  if (compact && Math.abs(v) >= 10000) return new Intl.NumberFormat(loc, { notation: "compact", maximumFractionDigits: 1 }).format(v);
  if (f === "percent") return v.toLocaleString(loc, { maximumFractionDigits: 1 }) + "%";
  if (f === "integer") return Math.round(v).toLocaleString(loc);
  if (f === "money") return v.toLocaleString(loc, { minimumFractionDigits: Math.abs(v) < 1000 ? 2 : 0, maximumFractionDigits: 2 });
  return v.toLocaleString(loc, { maximumFractionDigits: 2 });
}

function FilterMenu({ project, table, dim, value, onChange, lang }: {
  project: Project; table: string; dim: any; value: string[]; onChange: (v: string[]) => void; lang: Lang;
}) {
  const T = TXT[lang];
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [opts, setOpts] = useState<{ value: string; count: number }[]>([]);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = setTimeout(() => api.exploreValues(project.id, table, dim.column, q).then(setOpts).catch(() => setOpts([])), 150);
    return () => clearTimeout(h);
  }, [open, q, project.id, table, dim.column]);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const toggle = (v: string) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v]);
  return (
    <div className="fmenu" ref={box}>
      <button className={`fbtn${value.length ? " on" : ""}`} onClick={() => setOpen(!open)}>
        {dim.label[lang]}{value.length > 0 && <span className="fcount">{value.length}</span>} <Icon name="chevronDown" size={14} />
      </button>
      {open && (
        <div className="fpop">
          <input autoFocus placeholder={T.search} value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="flist">
            {[...value.filter((v) => !opts.some((o) => o.value === v)).map((v) => ({ value: v, count: 0 })), ...opts].map((o) => (
              <label key={o.value} className="fitem">
                <input type="checkbox" checked={value.includes(o.value)} onChange={() => toggle(o.value)} />
                <span className="fname" dir="auto">{o.value}</span>
                {o.count > 0 && <span className="muted small"><bdi dir="ltr">{o.count.toLocaleString()}</bdi></span>}
              </label>
            ))}
          </div>
          {value.length > 0 && <button className="link small" onClick={() => onChange([])}>{T.clear}</button>}
        </div>
      )}
    </div>
  );
}

function presets(start: string, end: string) {
  const e = new Date(end + "T00:00:00");
  // local calendar date (toISOString would shift it to UTC: 1 Sep at midnight in Riyadh is 31 Aug in UTC)
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const add = (d: Date, m: number) => { const x = new Date(d); x.setMonth(x.getMonth() + m); return x; };
  const lastFullYear = e.getMonth() === 11 && e.getDate() >= 28 ? e.getFullYear() : e.getFullYear() - 1;
  const qEnd = new Date(e.getFullYear(), Math.floor(e.getMonth() / 3) * 3, 0);
  const isFullQ = e.getDate() >= 28 && e.getMonth() % 3 === 2;
  const qe = isFullQ ? e : qEnd;
  const qs = new Date(qe.getFullYear(), qe.getMonth() - 2, 1);
  // data that ends on a month's last day: "last 3 / 12 months" are whole calendar months (Sep-Nov, not 31 Aug -
  // 30 Nov), so the previous period of the same length still falls inside the data and can be compared
  const monthEnd = new Date(e.getFullYear(), e.getMonth() + 1, 0).getDate() === e.getDate();
  // every period is clipped to the data; a period that holds no data at all (e.g. "last full year" for half a
  // year of data) is left out instead of asking for an end before its start
  const fit = (s: string, en: string) => {
    const a = s < start ? start : s, b = en > end ? end : en;
    return a <= b ? { start: a, end: b } : null;
  };
  const out: Record<string, { start: string; end: string } | null> = {
    all: { start, end },
    lastYear: fit(`${lastFullYear}-01-01`, `${lastFullYear}-12-31`),
    last12: fit(monthEnd ? iso(new Date(e.getFullYear(), e.getMonth() - 11, 1)) : iso(new Date(add(e, -12).getTime() + 86400000)), end),
    lastQ: fit(iso(qs), iso(qe)),
    last3: fit(monthEnd ? iso(new Date(e.getFullYear(), e.getMonth() - 2, 1)) : iso(new Date(add(e, -3).getTime() + 86400000)), end),
  };
  // "last full year" only when the data really has a whole calendar year
  if (out.lastYear && !(out.lastYear.start.endsWith("-01-01") && out.lastYear.end.endsWith("-12-31"))) out.lastYear = null;
  return out;
}

/** The period a dashboard opens on: all the data when it spans about a year or less, else the last full year. */
function defaultPreset(r: Record<string, any>, start: string, end: string) {
  const months = (new Date(end).getTime() - new Date(start).getTime()) / (30.44 * 86400000);
  if (months <= 13) return "all";
  return r.lastYear ? "lastYear" : "last12";
}

/** The date range of a period key from the trend ("2025", "2025-Q2", "2025-03", "2025-W07"), and the finer grain. */
function drill(key: string): { start: string; end: string; grain: string } | null {
  const pad = (n: number) => String(n).padStart(2, "0");
  const last = (y: number, m: number) => new Date(Date.UTC(y, m, 0)).getUTCDate();
  let m: RegExpMatchArray | null;
  if ((m = key.match(/^(\d{4})$/))) return { start: `${m[1]}-01-01`, end: `${m[1]}-12-31`, grain: "month" };
  if ((m = key.match(/^(\d{4})-Q([1-4])$/))) {
    const y = +m[1], q = +m[2], m1 = (q - 1) * 3 + 1, m3 = m1 + 2;
    return { start: `${y}-${pad(m1)}-01`, end: `${y}-${pad(m3)}-${last(y, m3)}`, grain: "month" };
  }
  if ((m = key.match(/^(\d{4})-(\d{2})$/))) return { start: `${m[1]}-${m[2]}-01`, end: `${m[1]}-${m[2]}-${last(+m[1], +m[2])}`, grain: "day" };
  if ((m = key.match(/^(\d{4})-W(\d{2})$/))) {
    const y = +m[1], w = +m[2];
    const jan4 = new Date(Date.UTC(y, 0, 4));
    const mon = new Date(jan4.getTime() - ((jan4.getUTCDay() + 6) % 7) * 86400000 + (w - 1) * 7 * 86400000);
    const sun = new Date(mon.getTime() + 6 * 86400000);
    return { start: mon.toISOString().slice(0, 10), end: sun.toISOString().slice(0, 10), grain: "day" };
  }
  return null;
}

function downloadCsv(name: string, header: string[], rows: (string | number | null)[][]) {
  const esc = (v: any) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  const text = "\ufeff" + [header, ...rows].map((r) => r.map(esc).join(",")).join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  a.download = name.replace(/[\\/:*?"<>|]+/g, "_") + ".csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export default function DashboardTab({ project, link }: { project: Project; link?: any }) {
  const { i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const T = TXT[lang];
  const [meta, setMeta] = useState<any>(null);
  const [table, setTable] = useState<string>("");
  const [page, setPage] = useState<Page>("overview");
  const [preset, setPreset] = useState<string>("");
  const presetFor = useRef<string | null>(null);
  const [selKpi, setSelKpi] = useState<string>("");
  const [allKpis, setAllKpis] = useState(false);
  const [range, setRange] = useState<{ start: string; end: string } | null>(null);
  const [filters, setFilters] = useState<Filters>({});
  const [grain, setGrain] = useState<string | null>(null);
  const [detailDim, setDetailDim] = useState<string>("");
  const [data, setData] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<{ range: { start: string; end: string } | null; grain: string | null; preset: string }[]>([]);
  const [views, setViews] = useState<any[]>([]);
  const pending = useRef<any>(link ?? null);  // a view to open (from an alert): table, period and filters
  useEffect(() => { if (link) pending.current = link; }, [link]);
  const [viewsOpen, setViewsOpen] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [present, setPresent] = useState(false);
  const [tick, setTick] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  useThemeVersion();
  useEffect(() => {
    const h = () => { if (!document.fullscreenElement) setPresent(false); };
    document.addEventListener("fullscreenchange", h);
    return () => document.removeEventListener("fullscreenchange", h);
  }, []);
  useEffect(() => {
    if (!present) return;
    const h = setInterval(() => setTick((x) => x + 1), 5 * 60 * 1000);
    return () => clearInterval(h);
  }, [present]);
  const togglePresent = async () => {
    if (!present) {
      setPresent(true);
      try { await root.current?.requestFullscreen?.(); } catch { /* fullscreen blocked: the layout still switches */ }
    } else {
      setPresent(false);
      try { if (document.fullscreenElement) await document.exitFullscreen(); } catch { /* */ }
    }
  };

  useEffect(() => { api.views(project.id).then(setViews).catch(() => setViews([])); }, [project.id]);
  useEffect(() => {
    api.exploreMeta(project.id).then((m) => {
      setMeta(m);
      const want = pending.current?.table && m.tables.find((t: any) => t.table === pending.current.table);
      if (m.tables.length) setTable(want ? want.table : m.tables[0].table);
      else setPage("insights");
    }).catch(setError);
  }, [project.id]);
  const tmeta = meta?.tables.find((t: any) => t.table === table);
  const dated = !!tmeta?.start;
  const ranges = useMemo(() => (tmeta?.start ? presets(tmeta.start, tmeta.end) : null), [tmeta]);
  useEffect(() => {
    if (!ranges) { if (tmeta && !tmeta.start) setRange({ start: "", end: "" }); return; }
    // a newly opened table starts on the period that fits its data (an alert's own period wins: it sets "custom")
    if (presetFor.current !== tmeta.table) {
      presetFor.current = tmeta.table;
      if (preset !== "custom" || !pending.current) {
        const p = defaultPreset(ranges, tmeta.start, tmeta.end);
        if (p !== preset) { setPreset(p); return; }
      }
    }
    if (!preset || (preset !== "custom" && !(ranges as any)[preset])) { setPreset(defaultPreset(ranges, tmeta.start, tmeta.end)); return; }
    if (preset !== "custom") setRange((ranges as any)[preset]);
  }, [ranges, preset]);
  useEffect(() => { setFilters({}); setGrain(null); setDetailDim(""); setHistory([]); }, [table]);
  useEffect(() => { if (tmeta && !tmeta.start && page === "time") setPage("overview"); }, [tmeta, page]);
  useEffect(() => {
    const l = pending.current;
    if (!l || !tmeta || (l.table && l.table !== tmeta.table)) return;
    pending.current = null;
    if (l.start && l.end) { setPreset("custom"); setRange({ start: l.start, end: l.end }); }
    setFilters(l.filters ?? {});
    setPage("overview");
  }, [tmeta]);
  useEffect(() => {
    if (!table || !range || page === "insights") return;
    setBusy(true);
    setError(null);
    api.explore(project.id, { table, filters, start: range.start || undefined, end: range.end || undefined, grain })
      .then((d) => { setData(d); if (!detailDim && d.breakdowns[0]) setDetailDim(d.breakdowns[0].column); })
      .catch(setError).finally(() => setBusy(false));
  }, [project.id, table, range, filters, grain, page, tick]);  // eslint-disable-line react-hooks/exhaustive-deps

  const setFilter = (col: string, vals: string[]) => setFilters((f) => {
    const n = { ...f, [col]: vals };
    if (!vals.length) delete n[col];
    return n;
  });
  const toggleValue = (col: string, v: string) => {
    const cur = filters[col] ?? [];
    setFilter(col, cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]);
  };
  const activeCount = Object.values(filters).reduce((n, v) => n + v.length, 0);
  const drillInto = (key: string) => {
    const r = key && drill(key);
    if (!r || !tmeta) return;
    const start = r.start < tmeta.start ? tmeta.start : r.start, end = r.end > tmeta.end ? tmeta.end : r.end;
    if (range && start === range.start && end === range.end) return;
    setHistory((h) => [...h, { range, grain, preset }]);
    setPreset("custom");
    setRange({ start, end });
    setGrain(r.grain);
  };
  const back = () => setHistory((h) => {
    const last = h[h.length - 1];
    if (last) { setPreset(last.preset); setRange(last.range); setGrain(last.grain); }
    return h.slice(0, -1);
  });
  const applyView = (v: any) => {
    setViewsOpen(false);
    if (v.table && v.table !== table) setTable(v.table);
    setTimeout(() => {
      setPage(v.page === "insights" ? "insights" : "overview"); setPreset(v.preset || "custom");
      if (v.range) setRange(v.range);
      setFilters(v.filters || {}); setGrain(v.grain ?? null); setHistory([]);
    }, 0);
  };
  const saveCurrent = async () => {
    const name = window.prompt(T.viewName);
    if (!name) return;
    setViews(await api.saveView(project.id, { name, table, page, preset, range, filters, grain }));
    setViewsOpen(false);
  };
  const removeView = async (name: string) => setViews(await api.deleteView(project.id, name));
  const doExport = async (kind: "html" | "pdf") => {
    setExporting(true);
    setError(null);
    try {
      await api.exportView(project.id, kind, { table, filters, start: range?.start || null, end: range?.end || null, grain, lang },
        `${project.name}_${range?.start ?? ""}_${range?.end ?? ""}.${kind}`);
    } catch (e) { setError(e); }
    setExporting(false);
  };

  if (error && !meta) return <ErrorBox error={error} />;
  if (!meta) return <DashSkeleton />;
  const S = seriesColors();

  const header = (
    <div className="dx-head">
      <div className="dx-titlebar">
        <div className="dx-title" />
        {page !== "insights" && tmeta && (
          <div className="dx-actions no-print">
            <div className="fmenu">
              <button className="btn small" onClick={() => { setViewsOpen(!viewsOpen); setExportOpen(false); }}><Icon name="star" size={15} /> {T.views}</button>
              {viewsOpen && (
                <div className="fpop">
                  {views.length === 0 && <p className="muted small">{T.noViews}</p>}
                  {views.map((v) => (
                    <div key={v.name} className="fitem">
                      <button className="link fname" onClick={() => applyView(v)}>{v.name}</button>
                      <button className="link small danger-text" onClick={() => removeView(v.name)}>{T.deleteView}</button>
                    </div>
                  ))}
                  <button className="btn small primary" onClick={saveCurrent}><Icon name="plus" size={14} /> {T.saveView}</button>
                </div>
              )}
            </div>
            <div className="fmenu">
              <button className="btn small" disabled={exporting} onClick={() => { setExportOpen(!exportOpen); setViewsOpen(false); }}>
                <Icon name="download" size={15} /> {exporting ? T.exporting : T.exportMenu} <Icon name="chevronDown" size={13} /></button>
              {exportOpen && (
                <div className="fpop menu">
                  <button className="menu-item" onClick={() => { setExportOpen(false); doExport("html"); }}><Icon name="globe" size={15} /> {T.exportHtml}</button>
                  <button className="menu-item" onClick={() => { setExportOpen(false); doExport("pdf"); }}><Icon name="report" size={15} /> {T.exportPdf}</button>
                  <button className="menu-item" onClick={() => { setExportOpen(false); window.print(); }}><Icon name="printer" size={15} /> {T.print}</button>
                </div>
              )}
            </div>
            <button className={`btn small${present ? " primary" : ""}`} onClick={togglePresent} title={T.autoRefresh}>
              <Icon name={present ? "collapse" : "play"} size={15} /> {present ? T.exitPresent : T.present}</button>
          </div>
        )}
      </div>
      <div className="dx-toolbar">
        <div className="seg" role="tablist">
          {(meta.tables.length ? ["overview", "insights"] : ["insights"]).map((p) => (
            <button key={p} role="tab" aria-selected={page === p} className={page === p ? "on" : ""} onClick={() => setPage(p as Page)}>{(T as any)[p]}</button>
          ))}
        </div>
        {page !== "insights" && tmeta && (
          <div className="dx-controls">
            {meta.tables.length > 1 && (
              <label className="dx-field"><span>{T.table}</span>
                <select value={table} onChange={(e) => setTable(e.target.value)}>
                  {meta.tables.map((t: any) => <option key={t.table} value={t.table}>{t.label[lang]}</option>)}
                </select>
              </label>
            )}
            {dated && <div className="seg small" role="group" aria-label={T.period}>
              {["last3", "lastQ", "last12", "lastYear", "all", "custom"].filter((k) => k === "custom" || (ranges as any)?.[k]).map((k) => (
                <button key={k} className={preset === k ? "on" : ""} onClick={() => setPreset(k)}>{(T as any)[k]}</button>
              ))}
            </div>}
            {dated && preset === "custom" && range && (
              <>
                <label className="dx-field"><span>{T.from}</span><input type="date" min={tmeta.start} max={tmeta.end} value={range.start}
                  onChange={(e) => e.target.value && setRange({ ...range, start: e.target.value })} /></label>
                <label className="dx-field"><span>{T.to}</span><input type="date" min={tmeta.start} max={tmeta.end} value={range.end}
                  onChange={(e) => e.target.value && setRange({ ...range, end: e.target.value })} /></label>
              </>
            )}
          </div>
        )}
      </div>
      {page !== "insights" && tmeta && dated && range?.start && (
        <div className="dx-period">
          <span className="dx-period-range"><Icon name="layers" size={14} />
            <b>{(T as any)[preset] ?? T.period}:</b> {longDate(range.start, lang)} – {longDate(range.end, lang)}
            <span className="muted">({daysBetween(range.start, range.end)} {lang === "ar" ? "يوماً" : "days"})</span></span>
          <span className="fresh"><Icon name="clock" size={13} /> {T.dataUntil} {longDate(tmeta.end, lang)}</span>
          {busy && <span className="dx-loading"><span className="spinner small" /></span>}
        </div>
      )}
    </div>
  );

  if (page === "insights") return <div className="stack">{header}<InsightsView project={project} /></div>;
  if (!tmeta) return <div className="stack">{header}<DashSkeleton /></div>;

  const filterBar = (
    <div className="dx-filters">
      <span className="dx-flabel"><Icon name="filter" size={14} /> {T.filters}</span>
      {tmeta.dimensions.slice(0, 12).map((d: any) => (
        <FilterMenu key={d.column} project={project} table={table} dim={d} value={filters[d.column] ?? []}
          onChange={(v) => setFilter(d.column, v)} lang={lang} />
      ))}
      {activeCount > 0 && (
        <div className="dx-chips">
          {Object.entries(filters).flatMap(([c, vs]) => vs.map((v) => {
            const d = tmeta.dimensions.find((x: any) => x.column === c);
            return <span key={c + v} className="chip-f">{d?.label[lang] ?? c}: <b dir="auto">{v}</b>
              <button aria-label="remove" onClick={() => toggleValue(c, v)}><Icon name="x" size={12} /></button></span>;
          }))}
          <button className="link small" onClick={() => setFilters({})}>{T.clear}</button>
        </div>
      )}
    </div>
  );

  const d = data;
  const mfmt = d?.measure.fmt ?? "number";
  const empty = d && !(d.kpis.find((k: any) => k.id === "rows")?.value > 0);

  // the trend of the KPI picked on the cards, drawn on a true scale: totals from zero (a 4% rise looks like 4%),
  // the highest and lowest periods labelled, the average and the target as reference lines
  const selK = d && (d.kpis.find((k: any) => k.id === selKpi) ?? d.kpis.find((k: any) => k.id === d.measure.id));
  const isMain = d && selK && selK.id === d.measure.id;
  const hasLy = d && isMain && d.trend_last_year.some((x: any) => x != null);
  const tKeys: string[] = d ? (isMain ? d.trend.map((x: any) => x.key) : (d.spark_keys ?? [])) : [];
  const tVals: (number | null)[] = d && selK ? (isMain ? d.trend.map((x: any) => x.value) : (selK.spark ?? [])) : [];
  const tTarget = d && selK?.target ? (selK.target.monthly ? (d.target_line && isMain ? d.target_line.target : null) : selK.target.target) : null;
  // a period cut by the selected range (a week holding one day, a month that started on the 20th) is not a real
  // low: it is shown faded, said so in the tooltip, and kept out of the highest / lowest and the average
  const partial = new Set<number>(d && d.period ? partialIdx(tKeys, d.grain, d.period.start, d.period.end) : []);
  const full = tVals.map((v, i) => (v != null && !partial.has(i) ? i : -1)).filter((i) => i >= 0);
  const nums = full.map((i) => tVals[i] as number);
  const avg = nums.length ? nums.reduce((a, b) => a + b, 0) / nums.length : null;
  const iMax = full.length ? full.reduce((a, i) => ((tVals[i] as number) > (tVals[a] as number) ? i : a), full[0]) : -1;
  const iMin = full.length ? full.reduce((a, i) => ((tVals[i] as number) < (tVals[a] as number) ? i : a), full[0]) : -1;
  const partLabel = lang === "ar" ? "فترة غير مكتملة" : "incomplete period";
  const fmtSel = selK?.fmt ?? "number";
  const lab = (v: number) => fmtN(v, fmtSel, lang, true);
  const trendOption = d && selK && {
    animation: false, color: [S[0], cssVar("--axis"), cssVar("--danger")],
    legend: { top: 0, data: [T.thisPeriod, ...(hasLy ? [T.lastYearSeries] : []), ...(tTarget != null ? [T.targetLine] : [])] },
    grid: { left: 8, right: 24, top: 36, bottom: 6, containLabel: true },
    tooltip: { trigger: "axis", confine: true, formatter: (ps: any[]) => {
      const list = ps.filter((p) => p.value != null);
      if (!list.length) return "";
      const part = partial.has(list[0].dataIndex) ? ` <span style="color:${cssVar("--warn")}">(${partLabel})</span>` : "";
      const cur = fmtSel === "money" ? RIYAL_HTML + "&nbsp;" : "";   // the riyal symbol to the left of the amount
      return `<b>${list[0].axisValueLabel}</b>${part}` + list.map((p) => `<br/>${p.marker}${p.seriesName}: <b dir="ltr">${cur}${fmtN(p.value, fmtSel, lang)}</b>`).join("");
    } },
    xAxis: { type: "category", data: tKeys, boundaryGap: !!selK.additive },
    yAxis: { type: "value", min: selK.additive ? 0 : undefined, scale: !selK.additive, axisLabel: { formatter: (v: number) => lab(v) } },
    series: [
      selK.additive
        ? { name: T.thisPeriod, type: "bar", barMaxWidth: 26,
            data: tVals.map((v, i) => ({ value: v, itemStyle: { color: S[0], opacity: partial.has(i) ? 0.3 : 1, borderRadius: [3, 3, 0, 0] } })),
            markPoint: { symbolSize: 1, label: { show: true, position: "top", fontWeight: 700, fontSize: 11, color: cssVar("--text"),
              formatter: (p: any) => `${p.name === "max" ? "▲" : "▼"} ${lab(p.value)}` },
              data: [iMax, iMin].filter((i, k, a) => i >= 0 && a.indexOf(i) === k)
                .map((i) => ({ name: i === iMax ? "max" : "min", coord: [i, tVals[i]], value: tVals[i] })) },
            markLine: avg != null ? { silent: true, symbol: "none", lineStyle: { type: "dashed", color: cssVar("--ink-2") },
              label: { position: "insideStartTop", formatter: () => `${lang === "ar" ? "المتوسط" : "Average"} ${lab(avg)}`, color: cssVar("--ink-2"), fontSize: 11 },
              data: [{ yAxis: avg }] } : undefined }
        : { name: T.thisPeriod, type: "line", smooth: 0.15, symbol: "circle", symbolSize: 6, showSymbol: tVals.length <= 40,
            data: tVals.map((v, i) => (partial.has(i) ? { value: v, symbol: "emptyCircle", itemStyle: { opacity: 0.45 } } : v)),
            connectNulls: false, lineStyle: { width: 2.5 }, itemStyle: { borderColor: cssVar("--surface"), borderWidth: 2 },
            areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: S[0] + "26" }, { offset: 1, color: S[0] + "00" }] } },
            markPoint: { symbol: "circle", symbolSize: 9, label: { show: true, position: "top", fontWeight: 700, fontSize: 11, color: cssVar("--text"),
              formatter: (p: any) => `${p.name === "max" ? "▲" : "▼"} ${lab(p.value)}` },
              itemStyle: { color: S[0], borderColor: cssVar("--surface"), borderWidth: 2 },
              data: [iMax, iMin].filter((i, k, a) => i >= 0 && a.indexOf(i) === k)
                .map((i) => ({ name: i === iMax ? "max" : "min", coord: [i, tVals[i]], value: tVals[i] })) },
            markLine: avg != null ? { silent: true, symbol: "none", lineStyle: { type: "dashed", color: cssVar("--ink-2") },
              label: { position: "insideStartTop", formatter: () => `${lang === "ar" ? "المتوسط" : "Average"} ${lab(avg)}`, color: cssVar("--ink-2"), fontSize: 11 },
              data: [{ yAxis: avg }] } : undefined },
      ...(hasLy ? [{ name: T.lastYearSeries, type: "line", smooth: 0.15, symbol: "none", lineStyle: { type: "dashed", width: 1.6 }, data: d.trend_last_year }] : []),
      ...(tTarget != null ? [{ name: T.targetLine, type: "line", symbol: "none", lineStyle: { type: [6, 4], width: 1.6 }, data: tKeys.map(() => tTarget) }] : []),
    ],
  };

  const barOption = (b: any, color: string) => {
    const items = [...b.items].reverse();
    return {
      animation: false, grid: { left: 8, right: 40, top: 6, bottom: 6, containLabel: true },
      xAxis: { type: "value", axisLabel: { formatter: "__compact__" } },
      yAxis: { type: "category", data: items.map((x: any) => x.key ?? T.none), axisLabel: { width: 130, overflow: "truncate" } },
      series: [{ type: "bar", barMaxWidth: 18, data: items.map((x: any) => ({ value: x.value, itemStyle: {
          color: (filters[b.column] ?? []).length && !(filters[b.column] ?? []).includes(x.key) ? cssVar("--axis") : color, borderRadius: [0, 4, 4, 0] } })),
        label: { show: true, position: "right", formatter: "__compact_label__", fontSize: 11, color: cssVar("--ink-2") } }],
    };
  };

  const [kMain, ...kRest] = d ? [d.kpis.find((k: any) => k.id === d.measure.id), ...d.kpis.filter((k: any) => k.id !== d.measure.id)] : [];
  // the most important cards first (the server orders them); the rest one click away - all of them are always in
  // the comparison table below
  const CARDS = 7;
  const shownRest = allKpis ? kRest : kRest.slice(0, CARDS);
  const kpiCards = d && (
    <>
      <section className="kpis" aria-label={T.kpis}>
        {kMain && <KpiCard k={kMain} lang={lang} hero active={selK?.id === kMain.id} onClick={() => setSelKpi(kMain.id)} />}
        {shownRest.map((k: any) => <KpiCard key={k.id} k={k} lang={lang} active={selK?.id === k.id} onClick={() => setSelKpi(k.id)} />)}
      </section>
      {kRest.length > CARDS && (
        <button className="link small kpi-more" onClick={() => setAllKpis(!allKpis)}>
          <Icon name={allKpis ? "collapse" : "plus"} size={13} />
          {allKpis ? (lang === "ar" ? "عرض المؤشرات الرئيسية فقط" : "Show the main indicators only")
            : (lang === "ar" ? `عرض كل المؤشرات (${kRest.length - CARDS} أخرى)` : `Show all indicators (${kRest.length - CARDS} more)`)}
        </button>
      )}
    </>
  );

  const verifyNote = d && (
    <p className={`dx-verify ${d.verification.status === "verified" ? "verified" : "danger-text"}`}>
      <Icon name={d.verification.status === "verified" ? "shield" : "alert"} size={14} />
      {d.verification.status === "verified" ? T.verified : T.failed} · {T.clickHint}
    </p>
  );

  const breakdownCard = (b: any) => (
    <div key={b.column} className="card dx-card">
      <div className="dx-ctitle row between"><span>{d.measure.label[lang]} {T.by} {b.label[lang]}
        {b.others != null && <span className="muted small"> · +{b.others_count} {T.items}</span>}</span>{csvBtn(b)}</div>
      <Chart option={barOption(b, S[0])} height={Math.max(200, 26 * b.items.length + 30)} tooltip="item"
        onClick={(p) => p.name && toggleValue(b.column, p.name)} />
    </div>
  );

  const csvBtn = (what: any) => d && (
    <button className="link small no-print" title={T.csv} onClick={() => {
      const title = `${project.name}_${what === "trend" ? T.trend : what.label[lang]}_${range?.start ?? ""}_${range?.end ?? ""}`;
      if (what === "trend") downloadCsv(title, [lang === "ar" ? "الفترة" : "Period", d.measure.label[lang], T.lastYearSeries],
        d.trend.map((x: any, i: number) => [x.key, x.value, d.trend_last_year[i] ?? null]));
      else downloadCsv(title, [what.label[lang], T.value, T.share + " %", T.change + " %"],
        [...what.items.map((x: any) => [x.key, x.value, x.share, x.change]), ...(what.others != null ? [[T.others, what.others, null, null]] : [])]);
    }}><Icon name="download" size={13} /> {T.csv}</button>
  );

  const mainKpi = d?.kpis.find((k: any) => k.id === d.measure.id);
  const wfDim = d?.breakdowns.find((x: any) => x.column === (detailDim || d.breakdowns[0]?.column)) ?? d?.breakdowns[0];
  const waterfall = d && d.previous && mainKpi && mainKpi.prev != null && wfDim && !d.measure.fmt.startsWith("percent") && (() => {
    const parts = wfDim.items.map((x: any) => ({ k: x.key ?? T.none, v: (x.value ?? 0) - (x.prev ?? 0) }));
    const known = parts.reduce((a: number, x: any) => a + x.v, 0);
    const rest = (mainKpi.value - mainKpi.prev) - known;
    const top = [...parts].sort((a: any, b: any) => Math.abs(b.v) - Math.abs(a.v)).slice(0, 8);
    const restAll = rest + parts.filter((x: any) => !top.includes(x)).reduce((a: number, x: any) => a + x.v, 0);
    if (Math.abs(restAll) > 1e-9) top.push({ k: T.others, v: restAll });
    const cats = [T.previous, ...top.map((x: any) => x.k), T.current];
    let run = mainKpi.prev;
    const base: (number | string)[] = ["-"], up: (number | string)[] = [mainKpi.prev], down: (number | string)[] = ["-"];
    up.length = 0; up.push(mainKpi.prev);
    for (const x of top) {
      if (x.v >= 0) { base.push(run); up.push(x.v); down.push("-"); run += x.v; }
      else { run += x.v; base.push(run); up.push("-"); down.push(-x.v); }
    }
    base.push("-"); up.push(mainKpi.value); down.push("-");
    const option = {
      animation: false, grid: { left: 8, right: 8, top: 10, bottom: 6, containLabel: true },
      xAxis: { type: "category", data: cats, axisLabel: { interval: 0, rotate: cats.length > 7 ? 30 : 0, width: 90, overflow: "truncate" } },
      yAxis: { type: "value", axisLabel: { formatter: "__compact__" }, scale: true },
      series: [
        { type: "bar", stack: "w", itemStyle: { color: "transparent" }, data: base, silent: true },
        { type: "bar", stack: "w", barMaxWidth: 34, data: up.map((v, i) => (v === "-" ? v : { value: v, itemStyle: {
          color: i === 0 || i === cats.length - 1 ? cssVar("--axis") : (d.measure.better === "down" ? cssVar("--st-critical") : cssVar("--st-good")), borderRadius: 3 } })) },
        { type: "bar", stack: "w", barMaxWidth: 34, data: down, itemStyle: { color: d.measure.better === "down" ? cssVar("--st-good") : cssVar("--st-critical"), borderRadius: 3 } },
      ],
    };
    return (
      <div className="card dx-card">
        <div className="dx-ctitle">{T.waterfall} · {T.by} {wfDim.label[lang]}</div>
        <Chart option={option} height={300} tooltip="none" onClick={(p) => p.name && ![T.previous, T.current, T.others].includes(p.name) && toggleValue(wfDim.column, p.name)} />
      </div>
    );
  })();

  let body = null;
  if (d && !empty && page === "overview") {
    const moverDim = d.breakdowns.find((x: any) => x.items.some((i: any) => i.prev != null)) ?? null;
    const tgDim = d.breakdowns.find((x: any) => (x.targets ?? []).length > 0 && x.items.some((i: any) => x.targets[0].values?.[i.key]));
    // time patterns (were the "time analysis" tab): activity by weekday x hour, and by weekday
    const heatOption = dated && d.heat && {
      animation: false, grid: { left: 8, right: 8, top: 10, bottom: 50, containLabel: true },
      xAxis: { type: "category", data: Array.from({ length: 24 }, (_, h) => `${h}`), splitArea: { show: true } },
      yAxis: { type: "category", data: T.days, splitArea: { show: true } },
      visualMap: { min: 0, max: Math.max(...d.heat.map((x: any) => x[2])), calculable: true, orient: "horizontal", left: "center", bottom: 0,
        inRange: { color: ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"] } },
      series: [{ type: "heatmap", data: d.heat.map((x: any) => [x[1], x[0], x[2]]) }],
    };
    const wdOption = dated && d.weekday?.length > 1 && {
      animation: false, grid: { left: 8, right: 8, top: 10, bottom: 6, containLabel: true },
      xAxis: { type: "category", data: d.weekday.map((x: any) => T.days[x[0]]) }, yAxis: { type: "value", axisLabel: { formatter: "__compact__" } },
      series: [{ type: "bar", barMaxWidth: 40, data: d.weekday.map((x: any) => x[1]), itemStyle: { color: S[0], borderRadius: [4, 4, 0, 0] } }],
    };
    // the detailed table (was the "breakdown" tab): any grouping, value / share / change / targets, Pareto
    const b = d.breakdowns.find((x: any) => x.column === detailDim) ?? d.breakdowns[0];
    const max = Math.max(...(b?.items ?? []).map((x: any) => x.value ?? 0), 1);
    const paretoOption = b?.pareto && {
      animation: false, grid: { left: 8, right: 8, top: 10, bottom: 6, containLabel: true },
      xAxis: { type: "value", max: 100, axisLabel: { formatter: "{value}%" } }, yAxis: { type: "value", max: 100, axisLabel: { formatter: "{value}%" } },
      series: [{ type: "line", smooth: true, symbol: "none", data: b.pareto.curve, areaStyle: { opacity: 0.1 } }],
    };
    body = (
      <>
        {kpiCards}
        {tKeys.length > 1 && (
          <div className="card dx-card">
            <div className="dx-ctitle row between wrap"><span>{T.trend}: {selK.label[lang]}</span>
              <span className="row gap">
                {dated && <span className="seg small" role="group" aria-label={lang === "ar" ? "الدقة الزمنية" : "Time grain"}>
                  {["day", "week", "month", "quarter", "year"].map((g) => (
                    <button key={g} className={(grain ?? d.grain) === g ? "on" : ""} onClick={() => setGrain(g)}>{(T.grain as any)[g]}</button>
                  ))}
                </span>}
                {isMain && csvBtn("trend")}
              </span>
            </div>
            <Chart option={trendOption} height={330} onAxisClick={drillInto} />
            <p className="muted small">{selK.additive ? (lang === "ar" ? "المحور يبدأ من الصفر، فارتفاع العمود يطابق القيمة الفعلية." : "The axis starts at zero, so each column's height matches its real value.")
              : (lang === "ar" ? "كل نقطة قيمة الفترة الفعلية؛ الخط المتقطع متوسط الفترة المختارة." : "Each point is the period's real value; the dashed line is the average of the selected period.")} {T.drillHint}</p>
          </div>
        )}
        <div className="card dx-card">
          <div className="dx-ctitle">{lang === "ar" ? "مقارنة المؤشرات" : "Indicators compared"}</div>
          <KpiTable kpis={d.kpis} lang={lang} prev={d.previous} yoy={d.last_year} selected={selK?.id ?? ""} onPick={setSelKpi} />
        </div>
        <div className="dx-row">
          {moverDim && (
            <div className="card dx-card">
              <div className="dx-ctitle">{T.movers} · {T.by} {moverDim.label[lang]}</div>
              <Movers b={moverDim} fmt={mfmt} better={d.measure.better} lang={lang} onPick={(k) => toggleValue(moverDim.column, k)} />
            </div>
          )}
        </div>
        {d.multiples && (
          <div className="card dx-card">
            <div className="dx-ctitle">{T.multiples} {d.multiples.label[lang]} · {d.measure.label[lang]}</div>
            <Multiples m={d.multiples} fmt={mfmt} lang={lang} selected={filters[d.multiples.column] ?? []}
              skip={d.period ? partialIdx(d.multiples.keys, d.grain, d.period.start, d.period.end) : []}
              onPick={(k) => toggleValue(d.multiples.column, k)} />
          </div>
        )}
        <div className="dx-row">
          {waterfall}
          {tgDim ? (
            <div className="card dx-card">
              <div className="dx-ctitle"><Icon name="target" size={15} /> {tgDim.targets[0].name} · {T.by} {tgDim.label[lang]}</div>
              <TargetBullets b={tgDim} tg={tgDim.targets[0]} lang={lang} onPick={(k) => toggleValue(tgDim.column, k)} />
            </div>
          ) : d.breakdowns[0] && breakdownCard(d.breakdowns[0])}
        </div>
        <div className="dx-grid">{d.breakdowns.slice(tgDim ? 0 : 1, tgDim ? 4 : 5).map((x: any) => breakdownCard(x))}</div>
        {(heatOption || wdOption) && (
          <>
            <h3 className="dx-section">{lang === "ar" ? "الأنماط الزمنية" : "Time patterns"}</h3>
            <div className="dx-grid">
              {heatOption && <div className="card dx-card"><div className="dx-ctitle">{T.heat}</div>
                <Chart option={heatOption} height={320} tooltip="keep" /></div>}
              {wdOption && <div className="card dx-card"><div className="dx-ctitle">{T.weekday}</div><Chart option={wdOption} height={300} /></div>}
            </div>
          </>
        )}
        {b && (
          <>
            <div className="dx-section-head">
              <h3 className="dx-section">{lang === "ar" ? "الجدول التفصيلي" : "Detailed table"}</h3>
              <label className="dx-field inline"><span>{T.by}</span>
                <select value={b.column} onChange={(e) => setDetailDim(e.target.value)}>
                  {d.breakdowns.map((x: any) => <option key={x.column} value={x.column}>{x.label[lang]}</option>)}
                </select>
              </label>
            </div>
            <div className={`dx-grid${paretoOption ? " wide" : ""}`}>
              <div className="card dx-card">
                <div className="row between"><span className="muted small">{b.count} {T.items}</span> {csvBtn(b)}</div>
                <table className="dx-table">
                  <thead><tr><th>{b.label[lang]}</th><th>{T.value}</th><th>{T.share}</th><th>{T.change}</th>
                    {(b.targets ?? []).map((tg: any) => <th key={tg.id} title={tg.name}><Icon name="target" size={13} /> {tg.name}</th>)}</tr></thead>
                  <tbody>
                    {b.items.map((x: any) => (
                      <tr key={x.key} className={(filters[b.column] ?? []).includes(x.key) ? "sel" : ""} onClick={() => x.key && toggleValue(b.column, x.key)}>
                        <td dir="auto">{x.key ?? T.none}</td>
                        <td className="num"><div className="dx-bar"><i style={{ width: `${((x.value ?? 0) / max) * 100}%` }} /></div><Val v={x.value} f={mfmt} lang={lang} /></td>
                        <td className="num"><bdi dir="ltr">{fmt(x.share, "percent", lang)}</bdi></td>
                        <td className={`num ${x.change == null ? "" : x.change >= 0 ? "pos" : "neg"}`}><bdi dir="ltr">{x.change == null ? "—" : (x.change >= 0 ? "▲ " : "▼ ") + fmt(Math.abs(x.change), "percent", lang)}</bdi></td>
                        {(b.targets ?? []).map((tg: any) => {
                          const v = tg.values?.[x.key];
                          return <td key={tg.id} className={`num tg-cell ${v?.met === true ? "pos" : v?.met === false ? "neg" : ""}`}>
                            {v ? <><bdi dir="ltr">{fmt(v.actual, tg.fmt, lang)}</bdi><small> / <bdi dir="ltr">{fmt(v.target, tg.fmt, lang)}</bdi> {v.met === true ? "✓" : v.met === false ? "✗" : ""}</small></> : "—"}
                          </td>;
                        })}
                      </tr>
                    ))}
                    {b.others != null && <tr className="muted"><td>{T.others} (+{b.others_count})</td><td className="num"><Val v={b.others} f={mfmt} lang={lang} /></td><td /><td />{(b.targets ?? []).map((tg: any) => <td key={tg.id} />)}</tr>}
                  </tbody>
                </table>
              </div>
              {paretoOption && (
                <div className="card dx-card">
                  <div className="dx-ctitle">{T.pareto}</div>
                  <Chart option={paretoOption} height={260} />
                  <p className="muted small">{T.paretoNote.replace("{x}", fmt(b.pareto.top20_share, "percent", lang))} · {b.pareto.items} {T.items}</p>
                </div>
              )}
            </div>
          </>
        )}
      </>
    );
  }

  return (
    <div className={`stack dashboard dx${present ? " presenting" : ""}`} ref={root}>
      {header}
      <div className="dx-sticky no-print">{filterBar}</div>
      <ErrorBox error={error} />
      {history.length > 0 && (
        <div className="dx-crumb no-print">
          <button className="btn small" onClick={back}><Icon name="chevron" size={14} className="icon-flip back" /> {T.back}</button>
          {range && <span className="muted small"><bdi dir="ltr">{range.start} → {range.end}</bdi></span>}
        </div>
      )}
      {busy && !d && <DashSkeleton />}
      <div className={busy ? "dx-busy" : ""}>
        {empty ? <p className="muted empty">{T.noData}</p> : body}
      </div>
      {d && !empty && verifyNote}
    </div>
  );
}

function DashSkeleton() {
  return (
    <div className="stack" aria-busy>
      <div className="skel" style={{ height: 44 }} />
      <div className="kpis">{Array.from({ length: 6 }, (_, i) => <div key={i} className={`skel${i === 0 ? " hero-skel" : ""}`} style={{ height: 150 }} />)}</div>
      <div className="dx-row"><div className="skel span-2" style={{ height: 320 }} /><div className="skel" style={{ height: 320 }} /></div>
    </div>
  );
}

/** Indices of the first / last trend periods that the selected range cuts (week, month, quarter, year keys). */
function partialIdx(keys: string[], grain: string, start: string, end: string): number[] {
  if (!keys.length || grain === "day") return [];
  const span = (k: string): [string, string] | null => {
    const r = drill(k);
    if (r) return [r.start, r.end];
    return null;
  };
  const out: number[] = [];
  const a = span(keys[0]), b = span(keys[keys.length - 1]);
  if (a && a[0] < start) out.push(0);
  if (b && b[1] > end) out.push(keys.length - 1);
  return out;
}

/** «1 يونيو 2025» - the date as people read it (local calendar date, no UTC shift). */
function longDate(iso: string, lang: Lang): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(lang === "ar" ? "ar-u-nu-latn" : "en-GB", { day: "numeric", month: "long", year: "numeric" });
}

function daysBetween(a: string, b: string): number {
  const [y1, m1, d1] = a.split("-").map(Number), [y2, m2, d2] = b.split("-").map(Number);
  return Math.round((Date.UTC(y2, m2 - 1, d2) - Date.UTC(y1, m1 - 1, d1)) / 86400000) + 1;
}
