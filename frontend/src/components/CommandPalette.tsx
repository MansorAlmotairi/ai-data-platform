import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Project } from "../api";
import Icon from "./Icon";
import { SECTIONS } from "./Shell";

/* Ctrl+K: jump to any project, any section of the current project, or run a command - by typing. */

type Item = { id: string; label: string; hint?: string; icon: string; run: () => void };

export default function CommandPalette({ projects, pid, onClose, go, onTheme, onLang }: {
  projects: Project[]; pid: string | null; onClose: () => void; go: (to: string) => void; onTheme: () => void; onLang: () => void;
}) {
  const { t, i18n } = useTranslation();
  const ar = i18n.language === "ar";
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const list = useRef<HTMLDivElement>(null);

  const items: Item[] = useMemo(() => {
    const out: Item[] = [{ id: "home", label: ar ? "كل المشاريع" : "All projects", icon: "folder", run: () => go("/") }];
    const cur = projects.find((p) => p.id === pid);
    if (cur?.status === "done") {
      for (const g of SECTIONS) for (const it of g.items.filter((x) => x.tab !== "chat")) {
        out.push({ id: `sec-${it.tab}`, label: t(`tabs.${it.tab}`), hint: cur.name, icon: it.icon, run: () => go(`/projects/${pid}?tab=${it.tab}`) });
      }
      out.push({ id: "chat", label: ar ? "المستشار (اسأل بياناتك)" : "Advisor (ask your data)", hint: cur.name, icon: "spark",
        run: () => { onClose(); window.dispatchEvent(new Event("open-chat")); } });
    }
    for (const p of projects) {
      out.push({ id: `p-${p.id}`, label: p.name, hint: ar ? "مشروع" : "Project", icon: "folder", run: () => go(`/projects/${p.id}`) });
      if (p.status === "done" && p.id !== pid) {
        out.push({ id: `pd-${p.id}`, label: `${p.name} · ${t("tabs.dashboard")}`, hint: ar ? "لوحة التحكم" : "Dashboard", icon: "dashboard",
          run: () => go(`/projects/${p.id}?tab=dashboard`) });
        out.push({ id: `pt-${p.id}`, label: `${p.name} · ${t("tabs.targets")}`, hint: ar ? "الأهداف" : "Targets", icon: "target",
          run: () => go(`/projects/${p.id}?tab=targets`) });
      }
    }
    out.push({ id: "settings", label: ar ? "الإعدادات" : "Settings", icon: "settings", run: () => go("/settings") });
    out.push({ id: "theme", label: ar ? "تبديل المظهر (فاتح / داكن / حسب الجهاز)" : "Switch theme (light / dark / system)", icon: "moon",
      run: () => { onTheme(); onClose(); } });
    out.push({ id: "lang", label: ar ? "English" : "العربية", icon: "globe", run: () => { onLang(); onClose(); } });
    return out;
  }, [projects, pid, ar, t, go, onClose, onTheme, onLang]);

  const shown = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return items.filter((it) => words.every((w) => `${it.label} ${it.hint ?? ""}`.toLowerCase().includes(w))).slice(0, 40);
  }, [items, q]);
  useEffect(() => setSel(0), [q]);
  useEffect(() => { list.current?.querySelector(".cp-item.on")?.scrollIntoView({ block: "nearest" }); }, [sel]);

  const key = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, shown.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
    else if (e.key === "Enter") { e.preventDefault(); shown[sel]?.run(); }
    else if (e.key === "Escape") onClose();
  };
  return (
    <div className="cp-scrim" onMouseDown={onClose}>
      <div className="cp" role="dialog" aria-modal onMouseDown={(e) => e.stopPropagation()}>
        <div className="cp-input"><Icon name="search" />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={key}
            placeholder={ar ? "اكتب اسم مشروع أو صفحة أو أمر…" : "Type a project, page or command…"} />
          <kbd>Esc</kbd>
        </div>
        <div className="cp-list" ref={list}>
          {shown.length === 0 && <p className="muted small cp-empty">{ar ? "لا نتائج" : "No results"}</p>}
          {shown.map((it, i) => (
            <button key={it.id} className={`cp-item${i === sel ? " on" : ""}`} onMouseEnter={() => setSel(i)} onClick={it.run}>
              <Icon name={it.icon} /><span className="cp-label" dir="auto">{it.label}</span>
              {it.hint && <span className="cp-hint" dir="auto">{it.hint}</span>}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
