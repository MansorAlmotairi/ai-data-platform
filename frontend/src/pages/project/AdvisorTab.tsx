import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import { Card, ErrorBox, RichText, Spinner } from "../../components/ui";
import { formatValue } from "./ChatPanel";

type Bi = { ar: string; en: string };

function cell(v: any, fmt: string | null | undefined, lang: Lang, currency: string): string {
  if (v && typeof v === "object" && "ar" in v) return (v as Bi)[lang];
  if (typeof v === "number" && fmt === "money") return formatValue(v, "currency", lang) + " " + currency;
  if (typeof v === "number" && fmt === "change") return (v >= 0 ? "+" : "−") + formatValue(Math.abs(v), "percent", lang);
  return formatValue(v, fmt ?? "number", lang);
}

/** One recommendation; also used inside chat answers. */
export function AdvisorCard({ card, projectId, onChange, compact = false, currency }: {
  card: any; projectId?: string; onChange?: (c: any) => void; compact?: boolean; currency: string;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [vals, setVals] = useState<Record<string, number>>(() =>
    Object.fromEntries((card.assumptions ?? []).map((a: any) => [a.key, a.value])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [open, setOpen] = useState(!compact);

  async function recompute() {
    if (!projectId || !onChange) return;
    setBusy(true);
    setError(null);
    try { onChange(await api.advisorRecompute(projectId, card.id, vals)); } catch (e) { setError(e); }
    setBusy(false);
  }
  const conf = card.confidence as "high" | "medium" | "low";
  return (
    <div className={`card advice conf-${conf}`}>
      <div className="row between wrap">
        <h4><RichText text={card.title[lang]} /></h4>
        <span className={`badge conf-${conf}`}>{t(`advisor.confidence.${conf}`)}</span>
      </div>
      <p><RichText text={card.finding[lang]} /></p>
      <p className="advice-action"><b>{t("advisor.action")}:</b> <RichText text={card.action[lang]} /></p>
      {card.why && <p className="muted"><RichText text={card.why[lang]} /></p>}
      {card.impact && (
        <div className={`impact kind-${card.impact.kind}`}>
          <span className="muted small">{t(`advisor.impact.${card.impact.kind}`)}</span>
          <div><RichText text={card.impact.text[lang]} /></div>
        </div>
      )}
      {(card.table || card.assumptions?.length > 0) && (
        <button className="link small" onClick={() => setOpen(!open)}>{open ? t("advisor.less") : t("advisor.more")}</button>
      )}
      {open && card.assumptions?.length > 0 && projectId && onChange && (
        <div className="assumptions">
          <b className="small">{t("advisor.assumptions")}</b>
          <div className="row gap wrap">
            {card.assumptions.map((a: any) => (
              <label key={a.key} className="field">
                <span>{a.label[lang]}{a.unit ? ` (${a.unit})` : ""}</span>
                <input type="number" min={a.min} max={a.max} step={a.step} value={vals[a.key] ?? a.value}
                  onChange={(e) => setVals((v) => ({ ...v, [a.key]: Number(e.target.value) }))} />
              </label>
            ))}
            <button className="btn primary" disabled={busy} onClick={recompute}>{busy ? t("advisor.computing") : t("advisor.recompute")}</button>
          </div>
          <ErrorBox error={error} />
        </div>
      )}
      {open && card.table && (
        <div className="table-wrap">
          <table className="data">
            <thead><tr>{card.table.columns.map((c: Bi, i: number) => <th key={i}>{c[lang]}</th>)}</tr></thead>
            <tbody>
              {card.table.rows.slice(0, 20).map((row: any[], i: number) => (
                <tr key={i}>{row.map((v, j) => (
                  <td key={j} className={typeof v === "number" ? "num" : ""}>{cell(v, card.table.formats?.[j], lang, currency)}</td>
                ))}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && (card.extra_tables ?? []).map((tb: any, k: number) => (
        <div key={k}>
          <b className="small">{tb.title[lang]}</b>
          <div className="table-wrap">
            <table className="data">
              <thead><tr>{tb.columns.map((c: Bi, i: number) => <th key={i}>{c[lang]}</th>)}</tr></thead>
              <tbody>
                {tb.rows.map((row: any[], i: number) => (
                  <tr key={i}>{row.map((v, j) => (
                    <td key={j} className={typeof v === "number" ? "num" : ""}>{cell(v, tb.formats?.[j], lang, currency)}</td>
                  ))}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      {open && card.checks?.length > 0 && <div className="muted small verified">✓ {t("advisor.verified")}</div>}
    </div>
  );
}

const SETTINGS = [
  { key: "target_margin_pct", unit: "%", min: 1, max: 80, step: 1 },
  { key: "offer_days", unit: "", min: 1, max: 14, step: 1 },
  { key: "lead_time_days", unit: "", min: 1, max: 120, step: 1 },
  { key: "safety_stock_pct", unit: "%", min: 0, max: 100, step: 5 },
] as const;
const CURRENCIES = ["SAR", "USD", "AED", "EUR"];
const SYMBOL: Record<string, Bi> = { SAR: { ar: "ر.س", en: "SAR" }, USD: { ar: "$", en: "USD" }, AED: { ar: "د.إ", en: "AED" }, EUR: { ar: "€", en: "EUR" } };

export default function AdvisorTab({ project }: { project: Project }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [data, setData] = useState<any>(null);
  const [settings, setSettings] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    api.advisor(project.id).then((d) => { setData(d); setSettings(d.settings); }).catch(setError);
  }, [project.id]);

  async function saveSettings() {
    setBusy(true);
    setError(null);
    try { const d = await api.advisorSettings(project.id, settings); setData(d); setSettings(d.settings); } catch (e) { setError(e); }
    setBusy(false);
  }
  async function refresh() {
    setBusy(true);
    try { const d = await api.advisorRefresh(project.id); setData(d); } catch (e) { setError(e); }
    setBusy(false);
  }
  if (error && !data) return <ErrorBox error={error} />;
  if (!data) return <Spinner label={t("advisor.loading")} />;
  const currency = SYMBOL[settings?.currency ?? "SAR"][lang];
  return (
    <div className="stack">
      <div className="alert info small">{t("advisor.intro")}</div>
      <Card title={t("advisor.settings")}>
        <div className="row gap wrap toolbar">
          <label className="field"><span>{t("advisor.set.currency")}</span>
            <select value={settings.currency} onChange={(e) => setSettings({ ...settings, currency: e.target.value })}>
              {CURRENCIES.map((c) => <option key={c} value={c}>{SYMBOL[c][lang]} — {c}</option>)}
            </select>
          </label>
          {SETTINGS.map((s) => (
            <label key={s.key} className="field"><span>{t(`advisor.set.${s.key}`)}</span>
              <input type="number" min={s.min} max={s.max} step={s.step} value={settings[s.key]}
                onChange={(e) => setSettings({ ...settings, [s.key]: Number(e.target.value) })} />
            </label>
          ))}
          <button className="btn primary" disabled={busy} onClick={saveSettings}>{t("advisor.apply")}</button>
          <button className="btn" disabled={busy} onClick={refresh}>{t("advisor.refresh")}</button>
        </div>
        {busy && <Spinner label={t("advisor.computing")} />}
        <ErrorBox error={error} />
      </Card>
      {data.cards.length === 0 && <p className="muted empty">{t("advisor.none")}</p>}
      {data.cards.map((c: any) => (
        <AdvisorCard key={c.id} card={c} projectId={project.id} currency={currency}
          onChange={(n) => setData((d: any) => ({ ...d, cards: d.cards.map((x: any) => (x.id === n.id ? n : x)) }))} />
      ))}
    </div>
  );
}
