import { Lang } from "../api";
import { cssVar } from "../theme";
import Chart from "./Chart";
import Icon from "./Icon";
import { Money } from "./Riyal";

/* Executive dashboard pieces. Colors carry meaning only through tokens: a change is "good" or "bad" by the
   measure's polarity (more sales = good, more waiting = bad), always with an arrow and words, never color alone. */

/** A number as text: a pure number stays left-to-right; a short form with a word («643.9 ألف») reads right-to-left,
    so the word sits on the left of the number as Arabic reads it. */
/** A value in its format: money with the official riyal symbol on its left, anything else as a number. */
export function Val({ v, f, lang, compact = false }: { v: number | null | undefined; f: string; lang: Lang; compact?: boolean }) {
  const t = fmtN(v, f, lang, compact);
  return f === "money" && v != null ? <Money text={t} /> : <Num s={t} />;
}

export function Num({ s }: { s: string }) {
  return <bdi dir={/[؀-ۿ]/.test(s) ? "rtl" : "ltr"}>{s}</bdi>;
}

export function fmtN(v: number | null | undefined, f: string, lang: Lang, compact = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const loc = lang === "ar" ? "ar-u-nu-latn" : "en";
  if (compact && Math.abs(v) >= 10000) return new Intl.NumberFormat(loc, { notation: "compact", maximumFractionDigits: 1 }).format(v);
  if (f === "percent") return v.toLocaleString(loc, { maximumFractionDigits: 1 }) + "%";
  if (f === "integer") return Math.round(v).toLocaleString(loc);
  if (f === "money") return v.toLocaleString(loc, { minimumFractionDigits: Math.abs(v) < 1000 ? 2 : 0, maximumFractionDigits: 2 });
  return v.toLocaleString(loc, { maximumFractionDigits: 2 });
}

const W = {
  ar: { vsPrev: "عن الفترة السابقة", vsYoy: "عن العام الماضي", pts: "نقطة", target: "الهدف", met: "محقق", missing: "متبقٍ",
    over: "أعلى من الحد بـ", info: "يُحسب على البيانات النظيفة للفترة والفلاتر المختارة", gainers: "الأكثر صعوداً", losers: "الأكثر هبوطاً",
    noChange: "لا توجد فترة سابقة للمقارنة", vsPrevShort: "مقابل السابقة", last: "آخر قيمة", from: "من", noMovers: "لا تغيرات" },
  en: { vsPrev: "vs previous period", vsYoy: "vs last year", pts: "pts", target: "Target", met: "Met", missing: "to go",
    over: "over the limit by", info: "Computed on the clean data for the selected period and filters", gainers: "Top gainers", losers: "Top decliners",
    noChange: "No previous period to compare", vsPrevShort: "vs previous", last: "Latest", from: "from", noMovers: "No changes" },
};

/** ▲ 15.1% vs previous period - green when the move is good for this measure, red when bad. */
export function DeltaPill({ v, points, better = "up", label, lang }: { v: number | null; points?: boolean; better?: string; label: string; lang: Lang }) {
  if (v === null || v === undefined || Number.isNaN(v)) return null;
  const up = v > 0, flat = Math.abs(v) < 0.05;
  const good = flat ? "flat" : (up === (better !== "down")) ? "good" : "bad";
  const txt = Math.abs(v).toLocaleString(lang === "ar" ? "ar-u-nu-latn" : "en", { maximumFractionDigits: 1 }) + (points ? "" : "%");
  return (
    <div className="kpi-delta">
      <span className={`pill ${good}`}><Icon name={flat ? "chevron" : up ? "up" : "down"} size={12} stroke={2.4} />
        <bdi dir="ltr">{txt}</bdi>{points && <span> {W[lang].pts}</span>}</span>
      <span className="kpi-dlabel">{label}</span>
    </div>
  );
}

/** Actual vs target as a bullet: the bar is the actual, the tick is the target; status in words. */
export function TargetBar({ value, t, fmt, lang }: { value: number | null; t: any; fmt: string; lang: Lang }) {
  if (value == null || !t) return null;
  const up = t.direction === "at_least";
  const met = up ? value >= t.target - 1e-9 : value <= t.target + 1e-9;
  const max = Math.max(Math.abs(value), Math.abs(t.target)) * 1.18 || 1;
  const w = Math.max(0, Math.min(100, (Math.abs(value) / max) * 100));
  const tick = Math.max(0, Math.min(100, (Math.abs(t.target) / max) * 100));
  const gap = Math.abs(value - t.target);
  const L = W[lang];
  return (
    <div className="kpi-target" title={lang === "ar" ? t.name : t.name_en}>
      <div className="tb"><i className={met ? "good" : "bad"} style={{ width: `${w}%` }} /><b style={{ insetInlineStart: `${tick}%` }} /></div>
      <div className="tb-legend">
        <span><Icon name="target" size={12} /> {L.target} <Val v={t.target} f={fmt} lang={lang} /></span>
        <span className={met ? "ok" : "no"}>{met ? <><Icon name="check" size={12} stroke={2.4} /> {L.met}</> :
          <>{up ? L.missing : L.over} <Val v={gap} f={fmt} lang={lang} /></>}</span>
      </div>
    </div>
  );
}

/** A KPI card: what it is and its number - nothing else. Click it to see its trend and comparisons below. */
export function KpiCard({ k, lang, hero, onClick, active }: { k: any; lang: Lang; hero?: boolean; onClick?: () => void; active?: boolean }) {
  return (
    <button type="button" className={`kpi${hero ? " hero" : ""}${active ? " active" : ""}`} onClick={onClick}
      title={`${k.label[lang]}: ${fmtN(k.value, k.fmt, lang)}`}>
      <span className="kpi-name">{k.label[lang]}</span>
      <span className="kpi-value"><Val v={k.value} f={k.fmt} lang={lang} compact /></span>
    </button>
  );
}

/** Every KPI against the previous period, the same period last year and its target - the supporting numbers,
    in one table, with good / bad by each measure's own direction (more waiting is bad). */
export function KpiTable({ kpis, lang, prev, yoy, selected, onPick }: {
  kpis: any[]; lang: Lang; prev: any; yoy: any; selected: string; onPick: (id: string) => void;
}) {
  const ar = lang === "ar";
  const cell = (k: any, other: number | null | undefined, ch: number | null | undefined) => {
    if (other == null) return <><td className="num muted">—</td><td className="num muted">—</td></>;
    const good = ch == null || Math.abs(ch) < 0.05 ? "flat" : (ch > 0) === (k.better !== "down") ? "good" : "bad";
    return (
      <>
        <td className="num"><Val v={other} f={k.fmt} lang={lang} /></td>
        <td className="num">{ch == null ? "—" : <span className={`pill ${good}`}><Icon name={Math.abs(ch) < 0.05 ? "chevron" : ch > 0 ? "up" : "down"} size={11} stroke={2.4} />
          <bdi dir="ltr">{fmtN(Math.abs(ch), k.points ? "number" : "percent", lang)}</bdi>{k.points && <span> {ar ? "نقطة" : "pts"}</span>}</span>}</td>
      </>
    );
  };
  return (
    <div className="table-wrap plain">
      <table className="data kpi-table">
        <thead><tr>
          <th>{ar ? "المؤشر" : "Measure"}</th><th>{ar ? "الفترة المختارة" : "Selected period"}</th>
          <th>{ar ? "الفترة السابقة" : "Previous period"}</th><th>{ar ? "التغيّر" : "Change"}</th>
          <th>{ar ? "نفس الفترة العام الماضي" : "Same period last year"}</th><th>{ar ? "التغيّر" : "Change"}</th>
          <th>{ar ? "الهدف" : "Target"}</th>
        </tr></thead>
        <tbody>
          {kpis.map((k) => {
            const t = k.target && !k.target.monthly ? k.target : null;
            const met = t && k.value != null ? (t.direction === "at_least" ? k.value >= t.target - 1e-9 : k.value <= t.target + 1e-9) : null;
            return (
              <tr key={k.id} className={selected === k.id ? "sel" : ""} onClick={() => onPick(k.id)}>
                <td className="kname">{k.label[lang]}</td>
                <td className="num strong"><Val v={k.value} f={k.fmt} lang={lang} /></td>
                {cell(k, k.prev, k.change)}
                {cell(k, k.yoy, k.change_yoy)}
                <td>{t ? <span className={`tg-status ${met ? "ok" : "no"}`}>
                  <Icon name={met ? "check" : "x"} size={12} stroke={2.4} /> <Val v={t.target} f={k.fmt} lang={lang} /></span> : <span className="muted">—</span>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {(prev || yoy) && <p className="muted small kpi-note">
        {prev && <>{ar ? "الفترة السابقة: " : "Previous period: "}<bdi dir="ltr">{prev.start} → {prev.end}</bdi></>}
        {prev && yoy && " · "}
        {yoy && <>{ar ? "العام الماضي: " : "Last year: "}<bdi dir="ltr">{yoy.start} → {yoy.end}</bdi></>}
      </p>}
    </div>
  );
}

/** The biggest moves vs the previous period in one breakdown, as a diverging list. */
export function Movers({ b, fmt, better, lang, onPick }: { b: any; fmt: string; better: string; lang: Lang; onPick: (k: string) => void }) {
  const L = W[lang];
  const rows = (b.items ?? []).filter((x: any) => x.key != null && x.prev != null && x.value != null)
    .map((x: any) => ({ key: x.key, d: x.value - x.prev, pct: x.change }));
  if (!rows.length) return <p className="muted small">{L.noChange}</p>;
  const ups = rows.filter((x: any) => x.d > 0).sort((a: any, c: any) => c.d - a.d).slice(0, 5);
  const downs = rows.filter((x: any) => x.d < 0).sort((a: any, c: any) => a.d - c.d).slice(0, 5);
  const max = Math.max(...rows.map((x: any) => Math.abs(x.d)), 1);
  const row = (x: any, kind: "up" | "down") => {
    const good = (kind === "up") === (better !== "down");
    return (
      <button key={x.key} className="mv-row" onClick={() => onPick(x.key)} title={x.key}>
        <span className="mv-name" dir="auto">{x.key}</span>
        <span className="mv-bar"><i className={good ? "good" : "bad"} style={{ width: `${(Math.abs(x.d) / max) * 100}%` }} /></span>
        <span className={`mv-val ${good ? "good" : "bad"}`}><Icon name={kind} size={11} stroke={2.4} />
          <Val v={Math.abs(x.d)} f={fmt} lang={lang} compact />
          {x.pct != null && <small> (<bdi dir="ltr">{fmtN(Math.abs(x.pct), "percent", lang)}</bdi>)</small>}</span>
      </button>
    );
  };
  return (
    <div className="movers">
      <div className="mv-col"><div className="mv-title"><Icon name="up" size={13} /> {L.gainers}</div>
        {ups.length ? ups.map((x: any) => row(x, "up")) : <p className="muted small">{L.noMovers}</p>}</div>
      <div className="mv-col"><div className="mv-title"><Icon name="down" size={13} /> {L.losers}</div>
        {downs.length ? downs.map((x: any) => row(x, "down")) : <p className="muted small">{L.noMovers}</p>}</div>
    </div>
  );
}

/** One small chart per branch / department, all on the same scale so they compare at a glance. */
export function Multiples({ m, fmt, lang, onPick, selected, skip = [] }: {
  m: any; fmt: string; lang: Lang; onPick: (k: string) => void; selected: string[]; skip?: number[];
}) {
  // periods cut by the selected range (a one-day week) are left out: they would fake a jump
  const drop = new Set(skip);
  const keys: string[] = m.keys.filter((_: string, i: number) => !drop.has(i));
  m = { ...m, keys, items: m.items.map((x: any) => ({ ...x, values: x.values.filter((_: any, i: number) => !drop.has(i)) })) };
  const all = m.items.flatMap((x: any) => x.values.filter((v: any) => v != null));
  const max = Math.max(...all, 0), min = Math.min(...all, 0);
  const color = cssVar("--s1"), muted = cssVar("--axis");
  return (
    <div className="multiples">
      {m.items.map((it: any) => {
        const vals = it.values;
        const last = [...vals].reverse().find((v: any) => v != null);
        const first = vals.find((v: any) => v != null);
        const ch = first ? ((last - first) / Math.abs(first)) * 100 : null;
        const option = {
          animation: false, grid: { left: 0, right: 0, top: 6, bottom: 2 },
          xAxis: { type: "category", show: false, data: m.keys }, yAxis: { type: "value", show: false, min, max },
          series: [{ type: "line", data: vals, symbol: "none", smooth: 0.3, lineStyle: { width: 2, color: selected.length && !selected.includes(it.key) ? muted : color },
            areaStyle: { opacity: 0.08, color } }],
        };
        return (
          <button key={it.key} className={`mult${selected.includes(it.key) ? " on" : ""}`} onClick={() => onPick(it.key)}>
            <div className="mult-head"><span dir="auto">{it.key}</span><b><Val v={last} f={fmt} lang={lang} compact /></b></div>
            <Chart option={option} height={46} tooltip="none" />
            {ch != null && <div className={`mult-ch ${ch >= 0 ? "up" : "down"}`}><bdi dir="ltr">{ch >= 0 ? "+" : "−"}{fmtN(Math.abs(ch), "percent", lang)}</bdi>
              <span> {W[lang].from} {m.keys[0]}</span></div>}
          </button>
        );
      })}
    </div>
  );
}

/** Members vs their own targets (from the Targets page), as bullets. */
export function TargetBullets({ b, tg, lang, onPick }: { b: any; tg: any; lang: Lang; onPick: (k: string) => void }) {
  const rows = (b.items ?? []).filter((x: any) => x.key != null && tg.values?.[x.key]?.target != null)
    .map((x: any) => ({ key: x.key, ...tg.values[x.key] }));
  const max = Math.max(...rows.map((r: any) => Math.max(Math.abs(r.actual ?? 0), Math.abs(r.target))), 1) * 1.1;
  return (
    <div className="bullets">
      {rows.map((r: any) => (
        <button key={r.key} className="bl-row" onClick={() => onPick(r.key)}>
          <span className="bl-name" dir="auto">{r.key}</span>
          <span className="bl-track"><i className={r.met === false ? "bad" : r.met === true ? "good" : ""} style={{ width: `${(Math.abs(r.actual ?? 0) / max) * 100}%` }} />
            <b style={{ insetInlineStart: `${(Math.abs(r.target) / max) * 100}%` }} /></span>
          <span className={`bl-val ${r.met === false ? "bad" : r.met === true ? "good" : ""}`}>
            {r.met === true ? <Icon name="check" size={12} stroke={2.4} /> : r.met === false ? <Icon name="x" size={12} stroke={2.4} /> : null}
            <Val v={r.actual} f={tg.fmt} lang={lang} /><small> / <Val v={r.target} f={tg.fmt} lang={lang} /></small></span>
        </button>
      ))}
    </div>
  );
}

/** One plain sentence on top of the dashboard, from the numbers shown below it. */
const ltr = (s: string) => `⁦${s}⁩`;   // numbers and dates keep their own order inside Arabic text

export function summarySentence(d: any, lang: Lang): string | null {
  const k = d.kpis.find((x: any) => x.id === d.measure.id);
  if (!k || k.value == null) return null;
  const ar = lang === "ar";
  const f = (v: number, ff = k.fmt) => ltr(fmtN(v, ff, lang, true));
  const ch = (v: number | null, pts: boolean) => v == null ? null : ltr(`${v >= 0 ? "+" : "−"}${fmtN(Math.abs(v), pts ? "number" : "percent", lang)}`) + (pts ? (ar ? " نقطة" : " pts") : "");
  const parts: string[] = [];
  const p = d.period ? (ar ? ` بين ${ltr(d.period.start)} و${ltr(d.period.end)}` : ` from ${d.period.start} to ${d.period.end}`) : "";
  parts.push(ar ? `${k.label.ar}${p}: ${f(k.value)}` : `${k.label.en}${p}: ${f(k.value)}`);
  const c1 = ch(k.change, k.points), c2 = ch(k.change_yoy, k.points);
  if (c1 || c2) parts.push(ar ? `(${[c1 && `${c1} عن الفترة السابقة`, c2 && `${c2} عن العام الماضي`].filter(Boolean).join("، ")})` :
    `(${[c1 && `${c1} vs previous period`, c2 && `${c2} vs last year`].filter(Boolean).join(", ")})`);
  let s = parts.join(" ") + (ar ? "." : ".");
  const b = d.breakdowns.find((x: any) => x.items.some((i: any) => i.prev != null));
  if (b && k.change != null && !d.measure.fmt.startsWith("percent")) {
    const top = [...b.items].filter((i: any) => i.prev != null && i.value != null && i.key != null)
      .sort((x: any, y: any) => Math.abs(y.value - y.prev) - Math.abs(x.value - x.prev))[0];
    if (top) {
      const dlt = top.value - top.prev;
      s += ar ? ` أكبر أثر في التغير من «${top.key}» (${dlt >= 0 ? "+" : "−"}${f(Math.abs(dlt))}).`
        : ` The biggest single contributor: «${top.key}» (${dlt >= 0 ? "+" : "−"}${f(Math.abs(dlt))}).`;
    }
  }
  const tk = d.kpis.filter((x: any) => x.target && !x.target.monthly && x.value != null);
  if (tk.length) {
    const met = tk.filter((x: any) => (x.target.direction === "at_least" ? x.value >= x.target.target - 1e-9 : x.value <= x.target.target + 1e-9));
    s += ar ? ` المؤشرات ذات الأهداف: ${ltr(String(met.length))} من ${ltr(String(tk.length))} تحقق هدفها.` : ` KPIs with targets: ${met.length} of ${tk.length} on target.`;
  }
  return s;
}
