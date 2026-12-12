import { ReactNode, useEffect, useMemo, useState } from "react";
import { Link, NavLink, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { api, Project } from "../api";
import { applyTheme, getChoice, ThemeChoice } from "../theme";
import AlertBell from "./AlertBell";
import CommandPalette from "./CommandPalette";
import Icon from "./Icon";

/* The platform frame: a sidebar (workspace, current project's sections, all projects), a top bar (where you
   are, search, alerts, theme, language) and the page. On small screens the sidebar becomes a drawer. */

export const SECTIONS: { group: string; items: { tab: string; icon: string }[] }[] = [
  { group: "analysis", items: [{ tab: "dashboard", icon: "dashboard" }, { tab: "chat", icon: "spark" }, { tab: "alerts", icon: "bell" },
    { tab: "targets", icon: "target" }] },
  { group: "data", items: [{ tab: "quality", icon: "shield" }, { tab: "data", icon: "table" }, { tab: "understanding", icon: "book" },
    { tab: "files", icon: "folder" }] },
  { group: "output", items: [{ tab: "reports", icon: "report" }] },
];

const TXT = {
  ar: { home: "المشاريع", projects: "آخر المشاريع", groups: { analysis: "التحليل", data: "البيانات", output: "المخرجات" },
    ask: "المستشار", search: "بحث أو انتقال سريع…", collapse: "طي القائمة", expand: "توسيع القائمة",
    theme: { light: "فاتح", dark: "داكن", system: "حسب الجهاز" }, menu: "القائمة", all: "كل المشاريع", settings: "الإعدادات" },
  en: { home: "Projects", projects: "Recent projects", groups: { analysis: "Analysis", data: "Data", output: "Output" },
    ask: "Advisor", search: "Search or jump to…", collapse: "Collapse menu", expand: "Expand menu",
    theme: { light: "Light", dark: "Dark", system: "System" }, menu: "Menu", all: "All projects", settings: "Settings" },
};

export default function Shell({ children }: { children: ReactNode }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as "ar" | "en";
  const T = TXT[lang];
  const loc = useLocation();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const [projects, setProjects] = useState<Project[]>([]);
  const [collapsed, setCollapsed] = useState(() => { try { return localStorage.getItem("side") === "min"; } catch { return false; } });
  const [drawer, setDrawer] = useState(false);
  const [palette, setPalette] = useState(false);
  const [theme, setTheme] = useState<ThemeChoice>(getChoice());
  const [counts, setCounts] = useState<{ alerts: number; urgent: number; targets: number } | null>(null);

  const pid = loc.pathname.match(/^\/projects\/([^/]+)/)?.[1] ?? null;
  const tab = params.get("tab") || "dashboard";
  const current = projects.find((p) => p.id === pid) ?? null;

  useEffect(() => {
    const load = () => api.projects().then(setProjects).catch(() => null);
    load();
    window.addEventListener("projects-changed", load);
    return () => window.removeEventListener("projects-changed", load);
  }, []);
  useEffect(() => { setDrawer(false); }, [loc.pathname, loc.search]);
  // the current project's own numbers next to its sections: new alerts, and targets that some members missed
  useEffect(() => {
    setCounts(null);
    if (!pid || current?.status !== "done") return;
    const load = () => api.alerts(pid).then((a) => setCounts({
      alerts: a.new, urgent: a.alerts.filter((x: any) => !x.seen && x.severity === "urgent").length,
      targets: a.alerts.filter((x: any) => x.type === "target").length,
    })).catch(() => setCounts(null));
    load();
    window.addEventListener("alerts-changed", load);
    return () => window.removeEventListener("alerts-changed", load);
  }, [pid, current?.status]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette((v) => !v); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  const toggleSide = () => setCollapsed((c) => { try { localStorage.setItem("side", c ? "full" : "min"); } catch { /* */ } return !c; });
  const cycleTheme = () => {
    const next: ThemeChoice = theme === "system" ? "light" : theme === "light" ? "dark" : "system";
    setTheme(next);
    applyTheme(next);
  };
  const other = lang === "ar" ? "en" : "ar";

  const crumbs = useMemo(() => {
    const c: { label: string; to?: string }[] = [{ label: T.home, to: "/" }];
    if (pid) {
      c.push({ label: current?.name ?? "…", to: `/projects/${pid}` });
      if (current?.status === "done") c.push({ label: t(`tabs.${tab}`) });
    } else if (loc.pathname.startsWith("/settings")) c.push({ label: T.settings });
    return c;
  }, [pid, current, tab, loc.pathname, T, t]);

  const done = current?.status === "done";
  return (
    <div className={`shell${collapsed ? " collapsed" : ""}${drawer ? " drawer-open" : ""}`}>
      <aside className="side" aria-label={T.menu}>
        <Link to="/" className="side-brand">
          <span className="logo" aria-hidden>
            <svg viewBox="0 0 32 32">{/* a microscope over a bar chart: looking closely at the data */}<rect className="logo-bg" width="32" height="32" rx="8" /><g fill="#9fd0ff"><rect x="18" y="15" width="3.6" height="11" rx=".8" /><rect x="23" y="9" width="3.6" height="17" rx=".8" /><rect x="13" y="19" width="3.6" height="7" rx=".8" /></g><g fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M6 26.5h16" /><path d="M12 26.5v-3" /><path d="M8 20.5h8" /><path d="M15.5 9.5c5 1.5 5.5 9.5 1 12.5" /></g><g fill="#fff"><rect x="9.2" y="4" width="4.2" height="12" rx="1.2" transform="rotate(-22 11.3 10)" /><rect x="7.6" y="3.2" width="5.4" height="2.4" rx="1" transform="rotate(-22 10.3 4.4)" /></g></svg>
          </span>
          <span className="side-label">{t("app.title")}</span>
        </Link>
        <nav className="side-nav">
          <NavLink to="/" end className="side-item" title={T.home}><Icon name="folder" /><span className="side-label">{T.home}</span></NavLink>
          {pid && current && (
            <div className="side-project">
              <div className="side-pname" title={current.name}><span className="dot" />{!collapsed && <span dir="auto">{current.name}</span>}</div>
              {done && SECTIONS.map((g) => (
                <div key={g.group} className="side-group">
                  <div className="side-gtitle">{(T.groups as any)[g.group]}</div>
                  {g.items.map((it) => it.tab === "chat" ? (
                    <button key="chat" className="side-item" title={T.ask} onClick={() => window.dispatchEvent(new Event("open-chat"))}>
                      <Icon name={it.icon} /><span className="side-label">{T.ask}</span>
                    </button>
                  ) : (
                    <Link key={it.tab} to={`/projects/${pid}?tab=${it.tab}`} title={t(`tabs.${it.tab}`)}
                      className={`side-item${tab === it.tab ? " active" : ""}`}>
                      <Icon name={it.icon} /><span className="side-label">{t(`tabs.${it.tab}`)}</span>
                      {it.tab === "alerts" && counts && counts.alerts > 0 &&
                        <span className={`side-badge${counts.urgent ? " urgent" : ""}`}>{counts.alerts}</span>}
                      {it.tab === "targets" && counts && counts.targets > 0 &&
                        <span className="side-badge warn" title={lang === "ar" ? "أهداف لم تتحقق" : "Targets missed"}>{counts.targets}</span>}
                    </Link>
                  ))}
                </div>
              ))}
            </div>
          )}
          <div className="side-group">
            <div className="side-gtitle">{T.projects}</div>
            <div className="side-projects">
              {projects.filter((p) => p.id !== pid).slice(0, 8).map((p) => (
                <Link key={p.id} to={`/projects/${p.id}`} className="side-item small" title={p.name}>
                  <span className={`pdot st-${p.status}`} /><span className="side-label" dir="auto">{p.name}</span>
                </Link>
              ))}
            </div>
          </div>
        </nav>
        <div className="side-foot">
          <NavLink to="/settings" className="side-item" title={T.settings}><Icon name="settings" /><span className="side-label">{T.settings}</span></NavLink>
          <button className="side-item side-toggle" onClick={toggleSide} title={collapsed ? T.expand : T.collapse}>
            <Icon name={collapsed ? "expand" : "collapse"} /><span className="side-label">{T.collapse}</span>
          </button>
        </div>
      </aside>
      <div className="side-scrim" onClick={() => setDrawer(false)} />

      <div className="main">
        <header className="top">
          <button className="icon-btn only-mobile" onClick={() => setDrawer(true)} aria-label={T.menu}><Icon name="menu" /></button>
          <nav className="crumbs" aria-label="breadcrumb">
            {crumbs.map((c, i) => (
              <span key={i} className="crumb">
                {i > 0 && <Icon name="chevron" size={14} className="crumb-sep" />}
                {c.to && i < crumbs.length - 1 ? <Link to={c.to} dir="auto">{c.label}</Link> : <b dir="auto">{c.label}</b>}
              </span>
            ))}
          </nav>
          <button className="search-btn" onClick={() => setPalette(true)}>
            <Icon name="search" size={16} /><span>{T.search}</span><kbd>Ctrl K</kbd>
          </button>
          <div className="top-actions">
            <AlertBell pid={pid && current?.status === "done" ? pid : null} />
            <button className="icon-btn" onClick={cycleTheme} title={T.theme[theme]} aria-label={T.theme[theme]}>
              <Icon name={theme === "light" ? "sun" : theme === "dark" ? "moon" : "monitor"} />
            </button>
            <button className="icon-btn lang" onClick={() => i18n.changeLanguage(other)} title={t("nav.switch")}>
              <Icon name="globe" size={16} /><span>{other === "ar" ? "ع" : "EN"}</span>
            </button>
          </div>
        </header>
        <main className="content">{children}</main>
      </div>
      {palette && <CommandPalette projects={projects} pid={pid} onClose={() => setPalette(false)}
        onTheme={cycleTheme} onLang={() => i18n.changeLanguage(other)} go={(to) => { setPalette(false); nav(to); }} />}
    </div>
  );
}
