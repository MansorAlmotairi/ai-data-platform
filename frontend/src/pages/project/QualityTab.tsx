import { useEffect, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import { Card, ErrorBox, Ltr, Spinner } from "../../components/ui";

const DECISION_TYPES = ["duplicate_row", "duplicate_block", "identical_rows", "filled_value"];

export default function QualityTab({ project, onShowRows, onChangeDecision }: {
  project: Project; onShowRows: (table: string, issue: string) => void; onChangeDecision: () => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [q, setQ] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { api.artifact(project.id, "quality_report").then(setQ).catch(setError); }, [project.id]);
  if (error) return <ErrorBox error={error} />;
  if (!q) return <Spinner />;
  const nf = (n: number) => n.toLocaleString(lang === "ar" ? "ar-u-nu-latn" : "en");
  return (
    <div className="stack">
      <div className="grid cards">
        {q.summary.tables.map((x: any) => (
          <div key={x.table} className="card kpi">
            <div className="kpi-name">{x.table}</div>
            <div className="kpi-value"><Ltr>{x.quality_score}%</Ltr></div>
            <div className="muted small">
              {t("quality.rows")}: <Ltr>{nf(x.rows)}</Ltr> · {t("quality.excluded")}: <Ltr>{nf(x.excluded_rows)}</Ltr> · {t("quality.clean")}: <Ltr>{nf(x.clean_rows)}</Ltr>
              {x.blanked_cells > 0 && <> · {t("quality.blanked")}: <Ltr>{nf(x.blanked_cells)}</Ltr></>}
            </div>
          </div>
        ))}
      </div>
      <div className="alert info">{q.policy[lang]}</div>
      <Card title={t("quality.issues")}>
        {q.issues.length === 0 && <p className="muted">{t("quality.none")}</p>}
        <ul className="issues">
          {q.issues.map((i: any) => (
            <li key={i.id} className={`issue ${i.severity}`}>
              <div className="row between wrap">
                <div>
                  <span className={`badge sev-${i.severity}`}>{t(`quality.${i.severity}`)}</span>{" "}
                  <b>{i.message[lang]}</b>
                </div>
                <div className="row gap">
                  <span className="muted small">{t("quality.affected")}: <Ltr>{nf(i.rows_affected)}</Ltr> (<Ltr>{i.pct}%</Ltr>)</span>
                  <button className="btn small" onClick={() => onShowRows(i.table, i.id)}>{t("quality.showRows")}</button>
                  {DECISION_TYPES.includes(i.type) && (
                    <button className="btn small ghost" onClick={onChangeDecision}>{t("quality.changeDecision")}</button>
                  )}
                </div>
              </div>
              <div className="muted small tip"><Icon name="info" size={14} /> {i.suggestion[lang]}</div>
              {i.keys_sample?.length > 0 && <div className="muted small">{t("quality.examples")}: <Ltr>{i.keys_sample.slice(0, 6).join(", ")}</Ltr></div>}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
