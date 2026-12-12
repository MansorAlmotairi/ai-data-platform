import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, Lang } from "../api";

export type Period = { start: string; end: string; label: string } | null;

/** All data / a year / a quarter / a month that has data / a custom range. */
export default function PeriodPicker({ projectId, value, onChange }: { projectId: string; value: Period; onChange: (p: Period) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [opts, setOpts] = useState<any>(null);
  const [custom, setCustom] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  useEffect(() => {
    api.periods(projectId).then((o) => { setOpts(o); if (o.available) { setFrom(o.start); setTo(o.end); } }).catch(() => setOpts({ available: false }));
  }, [projectId]);
  if (!opts?.available) return null;

  const all = [...opts.years.map((y: any) => ({ ...y, label: { ar: y.key, en: y.key } })), ...opts.quarters, ...opts.months];
  const selected = custom ? "custom" : value ? `${value.start}|${value.end}` : "";
  function pick(v: string) {
    if (v === "custom") { setCustom(true); return; }
    setCustom(false);
    if (!v) return onChange(null);
    const o = all.find((x: any) => `${x.start}|${x.end}` === v);
    onChange({ start: o.start, end: o.end, label: o.label[lang] });
  }
  return (
    <div className="row gap wrap period-picker">
      <label className="field">
        <span>{t("period.label")}</span>
        <select value={selected} onChange={(e) => pick(e.target.value)}>
          <option value="">{t("period.all")} ({opts.start} → {opts.end})</option>
          <optgroup label={t("period.years")}>{opts.years.map((y: any) => <option key={y.key} value={`${y.start}|${y.end}`}>{y.key}</option>)}</optgroup>
          <optgroup label={t("period.quarters")}>{opts.quarters.map((q: any) => <option key={q.key} value={`${q.start}|${q.end}`}>{q.label[lang]}</option>)}</optgroup>
          <optgroup label={t("period.months")}>{opts.months.map((m: any) => <option key={m.key} value={`${m.start}|${m.end}`}>{m.label[lang]}</option>)}</optgroup>
          <option value="custom">{t("period.custom")}</option>
        </select>
      </label>
      {custom && (
        <>
          <label className="field"><span>{t("period.from")}</span><input type="date" value={from} min={opts.start} max={opts.end} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="field"><span>{t("period.to")}</span><input type="date" value={to} min={opts.start} max={opts.end} onChange={(e) => setTo(e.target.value)} /></label>
          <button className="btn" disabled={!from || !to || to < from} onClick={() => onChange({ start: from, end: to, label: `${from} → ${to}` })}>{t("period.apply")}</button>
        </>
      )}
    </div>
  );
}
