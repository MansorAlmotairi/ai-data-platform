import { DragEvent, useRef, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, fmtBytes, Project, uploadFile } from "../../api";
import { Card, ErrorBox, Ltr } from "../../components/ui";

const ACCEPT = ".csv,.tsv,.txt,.xlsx,.xls,.db,.sqlite,.sqlite3";

export default function SetupView({ project, onChange }: { project: Project; onChange: () => void }) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const [uploads, setUploads] = useState<Record<string, number>>({});
  const [error, setError] = useState<unknown>(null);
  const [review, setReview] = useState(true);
  const [drag, setDrag] = useState(false);
  const [starting, setStarting] = useState(false);
  const uploading = Object.keys(uploads).length > 0;

  async function addFiles(files: FileList | File[]) {
    setError(null);
    for (const f of Array.from(files)) {
      setUploads((u) => ({ ...u, [f.name]: 0 }));
      try {
        await uploadFile(project.id, f, (pct) => setUploads((u) => ({ ...u, [f.name]: pct })));
      } catch (e) {
        setError(`${f.name}: ${e instanceof Error ? e.message : e}`);
      }
      setUploads((u) => { const c = { ...u }; delete c[f.name]; return c; });
      onChange();
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDrag(false);
    if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
  }

  async function analyze() {
    setStarting(true);
    try {
      await api.analyze(project.id, review);
      onChange();
    } catch (e) { setError(e); setStarting(false); }
  }

  async function removeFile(fid: string) {
    try { await api.deleteFile(project.id, fid); onChange(); } catch (e) { setError(e); }
  }

  const reanalyze = project.status === "done";
  return (
    <div className="stack">
      {project.status === "failed" && (
        <div className="alert danger"><b>{t("setup.failed")}</b> {project.error}</div>
      )}
      <Card title={t("setup.filesTitle")}>
        <div
          className={`dropzone ${drag ? "drag" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={onDrop}
          onClick={() => input.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
        >
          <div className="drop-icon" aria-hidden><Icon name="upload" size={30} /></div>
          <b>{t("setup.drop")}</b>
          <span className="muted">{t("setup.types")}</span>
          <input ref={input} type="file" accept={ACCEPT} multiple hidden
            onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
        </div>
        {Object.entries(uploads).map(([name, pct]) => (
          <div key={name} className="upload-row">
            <span>{name}</span>
            <div className="bar"><div style={{ width: `${pct}%` }} /></div>
            <Ltr>{pct}%</Ltr>
          </div>
        ))}
        {project.files.length > 0 && (
          <ul className="file-list">
            {project.files.map((f) => (
              <li key={f.id}>
                <span className="file-icon" aria-hidden><Icon name={/\.(db|sqlite3?)$/i.test(f.filename) ? "database" : /\.xlsx?$/i.test(f.filename) ? "table" : "report"} size={20} /></span>
                <span className="grow">{f.filename}</span>
                <span className="muted"><Ltr>{fmtBytes(f.size)}</Ltr></span>
                <button className="btn small ghost" onClick={() => removeFile(f.id)} aria-label={t("setup.remove")}>✕</button>
              </li>
            ))}
          </ul>
        )}
        <ErrorBox error={error} />
      </Card>

      <Card title={reanalyze ? t("setup.reanalyzeTitle") : t("setup.analyzeTitle")}>
        {reanalyze && <p className="muted">{t("setup.reanalyzeNote")}</p>}
        <label className="check">
          <input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} />
          <span>{t("setup.review")}<br /><span className="muted small">{t("setup.reviewHint")}</span></span>
        </label>
        <button className="btn primary big" disabled={!project.files.length || uploading || starting} onClick={analyze}>
          {t("setup.start")}
        </button>
      </Card>
    </div>
  );
}
