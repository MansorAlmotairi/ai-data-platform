import { FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { api, Project } from "../api";
import { ErrorBox, StatusBadge } from "../components/ui";
import Icon from "../components/Icon";

/* The projects list - only the projects. Each project's own data, alerts, targets and the rest open inside it. */

const TXT = {
  ar: {
    title: "المشاريع", sub: "كل مشروع يضم ملفات بياناته وتحليله: افتح المشروع لترى لوحة التحكم والتنبيهات والأهداف الخاصة به.",
    newProject: "مشروع جديد", create: "إنشاء", cancel: "إلغاء", namePh: "اسم المشروع، مثل: مبيعات 2025",
    search: "بحث في المشاريع…", empty: "لا توجد مشاريع بعد. أنشئ أول مشروع وارفع ملف بياناتك.", noMatch: "لا يوجد مشروع بهذا الاسم.",
    name: "المشروع", status: "الحالة", files: "الملفات", created: "تاريخ الإنشاء", updated: "آخر تحديث", count: "مشروع",
  },
  en: {
    title: "Projects", sub: "Each project holds its data files and analysis: open a project to see its dashboard, alerts and targets.",
    newProject: "New project", create: "Create", cancel: "Cancel", namePh: "Project name, e.g. Sales 2025",
    search: "Search projects…", empty: "No projects yet. Create the first one and upload your data.", noMatch: "No project with this name.",
    name: "Project", status: "Status", files: "Files", created: "Created", updated: "Last update", count: "projects",
  },
};

export default function ProjectsPage() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as "ar" | "en";
  const T = TXT[lang];
  const nav = useNavigate();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [q, setQ] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { api.projects().then(setProjects).catch(setError); }, []);

  async function create(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      const p = await api.createProject(name.trim());
      window.dispatchEvent(new Event("projects-changed"));
      nav(`/projects/${p.id}`);
    } catch (err) { setError(err); setBusy(false); }
  }

  const loc = lang === "ar" ? "ar-u-nu-latn" : "en";
  const date = (s: string) => new Date(s).toLocaleDateString(loc, { day: "numeric", month: "short", year: "numeric" });
  const shown = (projects ?? []).filter((p) => !q || p.name.toLowerCase().includes(q.toLowerCase()));

  return (
    <div className="stack home">
      <div className="home-head">
        <div>
          <h1>{T.title}</h1>
          <p className="muted">{T.sub}</p>
        </div>
        {!creating ? (
          <button className="btn primary" onClick={() => setCreating(true)}><Icon name="plus" size={16} /> {T.newProject}</button>
        ) : (
          <form className="new-inline" onSubmit={create}>
            <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={T.namePh} maxLength={120} aria-label={T.newProject} />
            <button className="btn primary" disabled={busy || !name.trim()}>{T.create}</button>
            <button type="button" className="btn ghost" onClick={() => { setCreating(false); setName(""); }}>{T.cancel}</button>
          </form>
        )}
      </div>
      <ErrorBox error={error} />

      <section className="card home-projects">
        <div className="card-head">
          <h3>{T.title}{projects && <span className="muted small"> · {projects.length} {T.count}</span>}</h3>
          <label className="mini-search"><Icon name="search" size={15} /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder={T.search} /></label>
        </div>
        {projects === null && !error && <div className="stack">{[0, 1, 2, 3].map((i) => <div key={i} className="skel" style={{ height: 52 }} />)}</div>}
        {projects?.length === 0 && <p className="muted empty">{T.empty}</p>}
        {projects && projects.length > 0 && shown.length === 0 && <p className="muted empty">{T.noMatch}</p>}
        {shown.length > 0 && (
          <div className="table-wrap plain">
            <table className="data ptable">
              <thead><tr><th>{T.name}</th><th>{T.status}</th><th>{T.files}</th><th>{T.created}</th><th>{T.updated}</th><th /></tr></thead>
              <tbody>
                {shown.map((p) => (
                  <tr key={p.id} onClick={() => nav(`/projects/${p.id}`)}>
                    <td>
                      <Link to={`/projects/${p.id}`} className="pname" onClick={(e) => e.stopPropagation()} dir="auto">{p.name}</Link>
                      {p.domain && <div className="muted small">{t(`domain.${p.domain}`, { defaultValue: p.domain })}</div>}
                    </td>
                    <td><StatusBadge status={p.status} /></td>
                    <td className="muted">{t("projects.files", { count: p.files.length })}</td>
                    <td className="muted small">{date(p.created_at)}</td>
                    <td className="muted small">{date(p.updated_at)}</td>
                    <td className="go"><Icon name="chevron" size={16} className="icon-flip" /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
