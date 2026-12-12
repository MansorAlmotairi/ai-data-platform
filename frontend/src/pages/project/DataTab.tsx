import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, Project } from "../../api";
import { Card, DataTable, ErrorBox, Spinner } from "../../components/ui";

const VIEWS = ["clean", "typed", "excluded", "raw"] as const;
const LIMIT = 50;

export default function DataTab({ project, initialTable, initialIssue }: { project: Project; initialTable: string | null; initialIssue: string | null }) {
  const { t } = useTranslation();
  const [tables, setTables] = useState<any[] | null>(null);
  const [table, setTable] = useState<string | null>(initialTable);
  const [view, setView] = useState<string>(initialIssue ? "typed" : "clean");
  const [issue, setIssue] = useState<string | null>(initialIssue);
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<{ columns: string[]; rows: unknown[][]; total: number } | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    api.tables(project.id).then((ts) => { setTables(ts); setTable((x) => x ?? ts[0]?.name ?? null); }).catch(setError);
  }, [project.id]);

  useEffect(() => {
    if (!table) return;
    setData(null);
    api.rows(project.id, table, { view, issue: issue ?? undefined, limit: LIMIT, offset }).then(setData).catch(setError);
  }, [project.id, table, view, issue, offset]);

  if (error) return <ErrorBox error={error} />;
  if (!tables) return <Spinner />;
  return (
    <Card>
      <div className="row gap wrap toolbar">
        <label className="field">
          <span>{t("data.table")}</span>
          <select value={table ?? ""} onChange={(e) => { setTable(e.target.value); setOffset(0); setIssue(null); }}>
            {tables.map((x) => <option key={x.name} value={x.name}>{x.name}</option>)}
          </select>
        </label>
        <div className="segmented" role="group">
          {VIEWS.map((v) => (
            <button key={v} className={view === v && !issue ? "active" : ""} onClick={() => { setView(v); setIssue(null); setOffset(0); }}>
              {t(`data.view.${v}`)}
            </button>
          ))}
        </div>
        {issue && <span className="chip">{t("data.issueFilter")} <button className="link" onClick={() => setIssue(null)}>✕</button></span>}
      </div>
      <p className="muted small">{t(`data.viewHint.${issue ? "issue" : view}`)}</p>
      {!data ? <Spinner /> : (
        <DataTable columns={data.columns.filter((c) => c !== "__row_id")}
          rows={data.rows.map((r) => r.filter((_, i) => data.columns[i] !== "__row_id"))}
          total={data.total} offset={offset} limit={LIMIT} onPage={setOffset} />
      )}
    </Card>
  );
}
