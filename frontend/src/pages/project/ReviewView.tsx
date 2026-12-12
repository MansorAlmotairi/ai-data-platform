import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import { Card, ErrorBox, Spinner } from "../../components/ui";

export const DOMAINS = ["retail", "healthcare", "hr", "inventory", "finance", "education", "logistics", "real_estate",
  "subscriptions", "other"];
export const ROLES = ["id", "foreign_key", "date", "datetime", "amount", "price", "cost", "quantity", "count",
  "percentage", "rating", "age", "duration", "salary", "category", "entity_name", "person_name", "contact", "geo",
  "boolean", "text", "other"];
const FLAGS = ["must_be_positive", "non_negative", "can_be_future", "is_pii"] as const;

/** Review and correct the system's understanding of the data, then continue the analysis. */
export default function ReviewView({ project, onContinue }: { project: Project; onContinue: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [sem, setSem] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [detected, setDetected] = useState<string | null>(null);

  useEffect(() => {
    api.artifact(project.id, "semantic_model").then((s) => { setSem(s); setDetected((d) => d ?? s.detected_domain ?? s.domain); }).catch(setError);
  }, [project.id]);
  if (error && !sem) return <ErrorBox error={error} />;
  if (!sem) return <Spinner />;

  const update = (fn: (s: any) => void) => {
    const copy = structuredClone(sem);
    fn(copy);
    setSem(copy);
    setDirty(true);
  };

  async function save(andContinue: boolean) {
    if (detected && sem.domain !== detected &&
        !confirm(t("review.domainConfirm", { from: t(`domain.${detected}`), to: t(`domain.${sem.domain}`) }))) return;
    setSaving(true);
    setError(null);
    try {
      if (dirty || project.status === "done") setSem(await api.saveSemantic(project.id, sem));
      setDirty(false);
      if (andContinue) {
        await api.continueAnalysis(project.id);
        onContinue();
      }
    } catch (e) { setError(e); }
    setSaving(false);
  }

  const isReview = project.status === "review";
  return (
    <div className="stack">
      <Card>
        <h3>{isReview ? t("review.title") : t("review.titleDone")}</h3>
        <p className="muted">{isReview ? t("review.intro") : t("review.introDone")}</p>
        <div className="row gap wrap">
          <label className="field">
            <span>{t("review.domain")}</span>
            <select value={sem.domain} onChange={(e) => update((s) => { s.domain = e.target.value; })}>
              {DOMAINS.map((d) => <option key={d} value={d}>{t(`domain.${d}`)}</option>)}
            </select>
          </label>
          {sem.domain_confidence != null && (
            <span className="muted small">{t("review.confidence")}: <bdi dir="ltr">{Math.round(sem.domain_confidence * 100)}%</bdi></span>
          )}
        </div>
        {detected && sem.domain !== detected && (
          <div className="alert warn small">{t("review.domainChanged", { from: t(`domain.${detected}`), to: t(`domain.${sem.domain}`) })}</div>
        )}
        {sem.summary?.[lang] && <p>{sem.summary[lang]}</p>}
      </Card>

      {sem.tables.map((tb: any, ti: number) => (
        <Card key={tb.name} title={<>{tb.name} <span className="muted small">· {tb.description?.[lang]}</span></>}>
          <div className="table-wrap">
            <table className="data review">
              <thead>
                <tr>
                  <th>{t("review.column")}</th><th>{t("review.type")}</th><th>{t("review.role")}</th>
                  <th>{t("review.nameAr")}</th><th>{t("review.nameEn")}</th>
                  {FLAGS.map((f) => <th key={f} title={t(`review.flag.${f}_hint`)}>{t(`review.flag.${f}`)}</th>)}
                </tr>
              </thead>
              <tbody>
                {tb.columns.map((c: any, ci: number) => (
                  <tr key={c.name}>
                    <td><b>{c.name}</b>{c.description?.[lang] && <div className="muted small">{c.description[lang]}</div>}</td>
                    <td className="muted">{t(`type.${c.type}`, { defaultValue: c.type })}</td>
                    <td>
                      <select value={c.role} onChange={(e) => update((s) => { s.tables[ti].columns[ci].role = e.target.value; })}>
                        {ROLES.map((r) => <option key={r} value={r}>{t(`role.${r}`)}</option>)}
                      </select>
                    </td>
                    {(["ar", "en"] as const).map((l) => (
                      <td key={l}>
                        <input dir={l === "ar" ? "rtl" : "ltr"} value={c.display_name[l]}
                          onChange={(e) => update((s) => { s.tables[ti].columns[ci].display_name[l] = e.target.value; })} />
                      </td>
                    ))}
                    {FLAGS.map((f) => (
                      <td key={f} className="center">
                        <input type="checkbox" checked={!!c[f]} aria-label={t(`review.flag.${f}`)}
                          onChange={(e) => update((s) => { s.tables[ti].columns[ci][f] = e.target.checked; })} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="table-options">
            <label className="field">
              <span>{t("review.dup.label")}</span>
              <select value={tb.duplicates?.policy ?? "auto"}
                onChange={(e) => update((s) => { s.tables[ti].duplicates = { ...(s.tables[ti].duplicates ?? {}), policy: e.target.value }; })}>
                {["auto", "keep", "exclude"].map((p) => <option key={p} value={p}>{t(`review.dup.${p}`)}</option>)}
              </select>
            </label>
            <div className="muted small dup-hint">
              <b>{t("review.dup.suggestion")}:</b> {t(`review.dup.judgment.${tb.duplicates?.judgment ?? "uncertain"}`)}
              {tb.duplicates?.reason?.[lang] && <> — {tb.duplicates.reason[lang]}</>}
              <br />{t("review.dup.autoRule")}
            </div>
            <label className="check">
              <input type="checkbox" checked={tb.fill_derivable ?? true}
                onChange={(e) => update((s) => { s.tables[ti].fill_derivable = e.target.checked; })} />
              <span>{t("review.fill.label")}<br /><span className="muted small">{t("review.fill.hint")}</span></span>
            </label>
          </div>
          {tb.rules?.length > 0 && (
            <div className="rules">
              <b>{t("review.rules")}</b>
              <ul>
                {tb.rules.map((r: any, ri: number) => (
                  <li key={r.id}>
                    <span>{r.description?.[lang]}</span> <code dir="ltr">{r.condition_sql}</code>
                    <button className="btn small ghost" onClick={() => update((s) => { s.tables[ti].rules.splice(ri, 1); })}>{t("review.removeRule")}</button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </Card>
      ))}

      <ErrorBox error={error} />
      <div className="row gap sticky-actions">
        <button className="btn primary big" disabled={saving} onClick={() => save(true)}>
          {isReview ? t("review.continue") : t("review.saveRerun")}
        </button>
      </div>
    </div>
  );
}
