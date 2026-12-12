import { useEffect, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import Chart from "../../components/Chart";
import PeriodPicker, { Period } from "../../components/PeriodPicker";
import { Card, DataTable, ErrorBox, iso, Ltr, RichText, Spinner } from "../../components/ui";

export default function InsightsView({ project }: { project: Project }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const [d, setD] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  const [period, setPeriod] = useState<Period>(null);

  useEffect(() => {
    setD(null);
    setError(null);
    api.dashboard(project.id, lang, period).then(setD).catch(setError);
  }, [project.id, lang, period]);

  const toolbar = (
    <div className="row between wrap dash-toolbar">
      <PeriodPicker projectId={project.id} value={period} onChange={setPeriod} />
      <div className="row gap">
        <a className="btn" href={api.exportUrl(project.id, lang, period)} download><Icon name="download" size={15} /> {t("dashboard.exportHtml")}</a>
      </div>
    </div>
  );
  if (error) return <>{toolbar}<ErrorBox error={error} /></>;
  if (!d) return <>{toolbar}<Spinner /></>;
  const L = d.labels;
  const q = d.quality;
  const critical = q.issues.filter((i: any) => i.severity === "critical");
  return (
    <div className="stack dashboard">
      {toolbar}
      {period && (
        <div className="alert info small">
          {t("dashboard.periodNote", { period: period.label })}
          {d.unfiltered_tables?.length > 0 && <> {t("dashboard.unfiltered", { tables: d.unfiltered_tables.join(", ") })}</>}
        </div>
      )}
      <div className="meta-row muted small">
        {d.period && <span>{L.period}: <Ltr>{d.period[0]} → {d.period[1]}</Ltr></span>}
        {d.sources.map((s: any) => <span key={s.file} className="title-ico"><Icon name="report" size={14} /> {s.file} · <Ltr>{s.rows}</Ltr> {L.rows}</span>)}
      </div>

      {d.executive_summary.length > 0 && (
        <Card title={L.exec} className="summary">
          <ul className="bullets">{d.executive_summary.map((s: string, i: number) => <li key={i}><RichText text={s} /></li>)}</ul>
        </Card>
      )}

      <div className="grid cards">
        {d.cards.map((c: any) => (
          <div key={c.name} className="card kpi">
            <div className="kpi-name">{c.name}</div>
            <div className="kpi-value"><Ltr>{c.value}</Ltr></div>
            {c.change && (
              <div className={`kpi-change ${c.change.up ? "up" : "down"}`} title={c.change.label}>
                <Ltr>{c.change.up ? "▲" : "▼"} {c.change.text}</Ltr>
                <span className="muted small"> {c.change.label}</span>
              </div>
            )}
          </div>
        ))}
      </div>

      {(critical.length > 0 || q.tables.some((x: any) => x.excluded !== "0")) && (
        <div className="alert warn">
          <b>⚠ {t("dashboard.qualityAlert")}</b>{" "}
          {q.tables.map((x: any) => (
            <span key={x.table}><RichText text={t("dashboard.excluded", { table: iso(x.table), excluded: iso(x.excluded), rows: iso(x.rows), score: iso(x.score) })} /> </span>
          ))}
        </div>
      )}

      {d.forecasts.length > 0 && (
        <>
          <h2>{L.forecast}</h2>
          <div className="grid two">
            {d.forecasts.map((f: any) => (
              <Card key={f.id} title={f.title}>
                <div className="fc-head">
                  <div><div className="muted small">{L.next} (<Ltr>{f.next_key}</Ltr>)</div><div className="kpi-value"><Ltr>{f.next}</Ltr></div></div>
                  <div><div className="muted small">{L.range}</div><Ltr>{f.range80}</Ltr></div>
                  <div><div className="muted small">{L.accuracy}</div><Ltr>{f.accuracy}</Ltr></div>
                </div>
                <Chart option={f.option} height={260} />
                <div className="muted small">{L.model}: {f.model}</div>
                {f.warnings.map((w: string) => <div key={w} className="alert warn small">{w}</div>)}
              </Card>
            ))}
          </div>
        </>
      )}

      <h2>{L.analysis}</h2>
      <div className="grid two">
        {d.charts.map((c: any) => (
          <Card key={c.id} title={c.title} className={c.type === "hbar" ? "tall" : ""}>
            {c.type === "table" ? <DataTable columns={c.columns} rows={c.rows} /> :
              <Chart option={c.option} height={c.type === "hbar" ? Math.max(260, 26 * (c.option.yAxis?.data?.length ?? 8) + 40) : 280} />}
            {c.note && <p className="note"><RichText text={c.note} /></p>}
          </Card>
        ))}
      </div>

      {d.findings.length > 0 && (
        <>
          <h2>{L.findings}</h2>
          <div className="grid two">
            {d.findings.map((f: any, i: number) => (
              <div key={i} className={`card finding tone-${f.tone}`}>
                <h4>{f.title}</h4>
                <p><RichText text={f.text} /></p>
              </div>
            ))}
          </div>
        </>
      )}

      {d.recommendations.length > 0 && (
        <>
          <h2>{L.recs}</h2>
          <div className="stack">
            {d.recommendations.map((r: any, i: number) => (
              <div key={i} className={`card rec prio-${r.priority}`}>
                <div className="row between"><h4>{r.title}</h4><span className={`badge prio-${r.priority}`}>{L.priority[r.priority]}</span></div>
                <p><b>{L.action}:</b> <RichText text={r.action} /></p>
                <p><b>{L.why}:</b> <RichText text={r.rationale} /></p>
                <p className="muted"><b>{L.impact}:</b> <RichText text={r.impact} /></p>
              </div>
            ))}
          </div>
        </>
      )}
      <p className="muted small verified-note">✓ {t("dashboard.verifiedNote")}</p>
    </div>
  );
}
