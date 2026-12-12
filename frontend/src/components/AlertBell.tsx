import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { api } from "../api";
import Icon from "./Icon";

/** The bell in the top bar: the alerts of the project you are in (none outside a project), refreshed every
    minute and whenever alerts change. */
export default function AlertBell({ pid }: { pid: string | null }) {
  const { i18n } = useTranslation();
  const lang = i18n.language as "ar" | "en";
  const ar = lang === "ar";
  const nav = useNavigate();
  const [data, setData] = useState<{ alerts: any[]; new: number } | null>(null);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setData(null);
    setOpen(false);
    if (!pid) return;
    const load = () => api.alerts(pid).then(setData).catch(() => setData(null));
    load();
    const h = setInterval(load, 60000);
    window.addEventListener("alerts-changed", load);
    return () => { clearInterval(h); window.removeEventListener("alerts-changed", load); };
  }, [pid]);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  if (!pid || !data) return null;
  const unseen = data.alerts.filter((a) => !a.seen);
  const urgent = unseen.some((a) => a.severity === "urgent");
  const goAlerts = () => { setOpen(false); nav(`/projects/${pid}?tab=alerts`); };
  return (
    <div className="bell" ref={box}>
      <button className="icon-btn bell-btn" aria-label={ar ? "تنبيهات المشروع" : "Project alerts"} onClick={() => setOpen(!open)}>
        <Icon name="bell" />{data.new > 0 && <span className={`bell-count${urgent ? " urgent" : ""}`}>{data.new}</span>}
      </button>
      {open && (
        <div className="bell-pop">
          <div className="bell-head">{ar ? "تنبيهات هذا المشروع" : "This project's alerts"}</div>
          {unseen.length === 0 && <p className="muted small bell-empty">{ar ? "لا توجد تنبيهات جديدة" : "No new alerts"}</p>}
          {unseen.slice(0, 8).map((a) => (
            <button key={a.id} className={`bell-item sev-${a.severity}${a.tone === "good" ? " tone-good" : ""}`} onClick={goAlerts}>
              <span className="bell-ico"><Icon name={a.tone === "good" ? "trend" : a.severity === "urgent" ? "alert" : a.severity === "warn" ? "bell" : "info"} size={14} /></span>
              <span className="bell-title" dir="auto">{a.title[lang]}</span>
            </button>
          ))}
          <button className="link small bell-all" onClick={goAlerts}>
            {ar ? `عرض كل التنبيهات (${data.alerts.length})` : `View all alerts (${data.alerts.length})`}
          </button>
        </div>
      )}
    </div>
  );
}
