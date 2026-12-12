import { useCallback, useEffect, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, fmtBytes, followJob, Lang, Project, Report } from "../../api";
import { Card, ErrorBox, Ltr, Spinner } from "../../components/ui";
import PeriodPicker, { Period } from "../../components/PeriodPicker";

export default function ReportsTab({ project }: { project: Project }) {
  const { t, i18n } = useTranslation();
  const [reports, setReports] = useState<Report[] | null>(null);
  const [lang, setLang] = useState<Lang>(i18n.language as Lang);
  const [kind, setKind] = useState<"full" | "summary">("full");
  const [running, setRunning] = useState(false);
  const [period, setPeriod] = useState<Period>(null);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(() => api.reports(project.id).then(setReports).catch(setError), [project.id]);
  useEffect(() => { load(); }, [load]);

  async function create() {
    setRunning(true);
    setError(null);
    try {
      const job = await api.createReport(project.id, lang, kind, period);
      followJob(job.id, () => {}, (j) => {
        setRunning(false);
        if (j.status === "failed") setError(j.error);
        load();
      });
    } catch (e) { setError(e); setRunning(false); }
  }

  async function remove(r: Report) {
    if (!confirm(t("reports.confirmDelete"))) return;
    try { await api.deleteReport(project.id, r.id); load(); } catch (e) { setError(e); }
  }

  return (
    <div className="stack">
      <Card title={t("reports.create")}>
        <div className="row gap wrap">
          <label className="field"><span>{t("reports.lang")}</span>
            <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
              <option value="ar">العربية</option><option value="en">English</option>
            </select>
          </label>
          <label className="field"><span>{t("reports.kind")}</span>
            <select value={kind} onChange={(e) => setKind(e.target.value as "full" | "summary")}>
              <option value="full">{t("reports.full")}</option><option value="summary">{t("reports.summary")}</option>
            </select>
          </label>
          <PeriodPicker projectId={project.id} value={period} onChange={setPeriod} />
          <button className="btn primary" disabled={running} onClick={create}>{running ? t("reports.creating") : t("reports.generate")}</button>
        </div>
        <p className="muted small">{t("reports.hint")}{period && <> {t("reports.periodHint")}</>}</p>
        {running && <Spinner label={t("reports.creating")} />}
        <ErrorBox error={error} />
      </Card>
      <Card title={t("reports.archive")}>
        {reports === null ? <Spinner /> : reports.length === 0 ? <p className="muted">{t("reports.empty")}</p> : (
          <ul className="file-list">
            {reports.map((r) => (
              <li key={r.id}>
                <span aria-hidden className="file-ico"><Icon name="report" size={20} /></span>
                <span className="grow">
                  {r.kind === "full" ? t("reports.full") : t("reports.summary")} · {r.lang === "ar" ? "العربية" : "English"}
                  {r.period && <> · <span className="chip">{r.period.label[i18n.language as Lang]}</span></>}
                  <div className="muted small"><Ltr>{new Date(r.created_at).toLocaleString(i18n.language === "ar" ? "ar-u-nu-latn" : "en")}</Ltr> · <Ltr>{fmtBytes(r.size)}</Ltr></div>
                </span>
                <a className="btn small" href={api.reportUrl(project.id, r.id)} target="_blank" rel="noreferrer">{t("reports.open")}</a>
                <a className="btn small" href={api.reportUrl(project.id, r.id, true)}>{t("reports.download")}</a>
                <button className="btn small ghost" onClick={() => remove(r)} aria-label={t("reports.delete")}>✕</button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
