import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { api, Project } from "../api";
import { ErrorBox, Spinner, StatusBadge } from "../components/ui";
import Icon from "../components/Icon";
import SetupView from "./project/SetupView";
import ProgressView from "./project/ProgressView";
import ReviewView from "./project/ReviewView";
import DashboardTab from "./project/DashboardTab";
import QualityTab from "./project/QualityTab";
import DataTab from "./project/DataTab";
import ReportsTab from "./project/ReportsTab";
import ChatPanel from "./project/ChatPanel";
import AlertsTab from "./project/AlertsTab";
import TargetsTab from "./project/TargetsTab";

const TABS = ["dashboard", "alerts", "targets", "quality", "data", "reports", "understanding", "files"] as const;
type Tab = (typeof TABS)[number];

function safeJson(s: string) { try { return JSON.parse(s); } catch { return null; } }

export default function ProjectPage() {
  const { id = "" } = useParams();
  const { t } = useTranslation();
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);

  const reload = useCallback(() => api.project(id).then((p) => { setProject(p); window.dispatchEvent(new Event("projects-changed")); }).catch(setError), [id]);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => {
    const open = () => setChatOpen(true);
    window.addEventListener("open-chat", open);
    return () => window.removeEventListener("open-chat", open);
  }, []);

  const tab = (TABS as readonly string[]).includes(params.get("tab") ?? "") ? (params.get("tab") as Tab) : "dashboard";
  const setTab = (x: Tab) => setParams({ tab: x }, { replace: true });

  if (error) return <ErrorBox error={error} />;
  if (!project) return <Spinner />;

  async function remove() {
    if (!project || !confirm(t("project.confirmDelete", { name: project.name }))) return;
    try {
      await api.deleteProject(project.id);
      window.dispatchEvent(new Event("projects-changed"));
      nav("/");
    } catch (e) { setError(e); }
  }

  async function rename() {
    if (renaming === null || !renaming.trim()) return setRenaming(null);
    try {
      setProject(await api.renameProject(id, renaming.trim()));
    } catch (e) { setError(e); }
    setRenaming(null);
  }

  const done = project.status === "done";
  return (
    <div className={`stack project-page ${chatOpen ? "with-chat" : ""}`}>
      <div className="page-head">
        <div className="row gap">
          {renaming === null ? (
            <h1 onDoubleClick={() => setRenaming(project.name)} title={t("project.renameHint")}>{project.name}</h1>
          ) : (
            <input className="title-input" autoFocus value={renaming} onChange={(e) => setRenaming(e.target.value)}
              onBlur={rename} onKeyDown={(e) => { if (e.key === "Enter") rename(); if (e.key === "Escape") setRenaming(null); }} />
          )}
          <StatusBadge status={project.status} />
          {project.domain && <span className="chip">{t(`domain.${project.domain}`, { defaultValue: project.domain })}</span>}
        </div>
        <div className="row gap">
          {done && <button className="btn primary" onClick={() => setChatOpen(!chatOpen)}><Icon name="spark" size={16} /> {t("chat.open")}</button>}
          <button className="icon-btn danger" onClick={remove} disabled={project.status === "analyzing"} title={t("project.delete")} aria-label={t("project.delete")}>
            <Icon name="trash" /></button>
        </div>
      </div>

      {project.status === "analyzing" && project.last_analysis && (
        <ProgressView jobId={project.last_analysis.id} onEnd={reload} />
      )}
      {["new", "ready", "failed"].includes(project.status) && <SetupView project={project} onChange={reload} />}
      {project.status === "review" && <ReviewView project={project} onContinue={reload} />}

      {done && (
        <>
          {tab === "dashboard" && <DashboardTab project={project} link={params.get("dl") ? safeJson(params.get("dl")!) : null} />}
          {tab === "alerts" && <AlertsTab project={project} onOpen={(link) => setParams({ tab: "dashboard", dl: JSON.stringify(link) })} />}
          {tab === "targets" && <TargetsTab project={project} />}
          {tab === "quality" && <QualityTab project={project} onShowRows={(table, issue) => setParams({ tab: "data", table, issue })}
            onChangeDecision={() => setTab("understanding")} />}
          {tab === "data" && <DataTab project={project} initialTable={params.get("table")} initialIssue={params.get("issue")} />}
          {tab === "reports" && <ReportsTab project={project} />}
          {tab === "understanding" && <ReviewView project={project} onContinue={reload} />}
          {tab === "files" && <SetupView project={project} onChange={reload} />}
        </>
      )}
      {done && chatOpen && <ChatPanel project={project} onClose={() => setChatOpen(false)} />}
    </div>
  );
}
