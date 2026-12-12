// Thin typed client for the FastAPI backend (/api).

export type Lang = "ar" | "en";
export type Bi = { ar: string; en: string };

export interface ProjectFile { id: string; filename: string; size: number; created_at: string }
export interface Job {
  id: string; project_id: string; kind: "analysis" | "report"; status: "queued" | "running" | "done" | "failed";
  progress: number; params?: Record<string, unknown>; result?: Record<string, unknown> | null; error?: string | null;
  created_at: string; finished_at?: string | null;
}
export interface JobEvent { id: number; ts: string; step: string; message: string; progress: number; step_name?: Bi }
export interface Project {
  id: string; name: string; status: "new" | "ready" | "analyzing" | "review" | "done" | "failed";
  error?: string | null; created_at: string; updated_at: string; files: ProjectFile[];
  last_analysis?: Job | null; domain?: string; summary?: Bi;
}
export interface ChatAnswer {
  type: "answer" | "clarification" | "unsupported" | "no_data" | "error";
  text: string; lang: Lang; assumptions: string[]; warnings: string[]; source: string;
  options?: string[]; queries: string[];
  details: any; facts: any[]; verification: { status: string; method?: string };
  sections?: { blocks: AnswerBlock[] };
}
export interface AnswerBlock {
  tone: "good" | "warn" | "bad" | "info"; summary: string; points: string[]; action: string | null;
  cautions: string[]; points_title?: string;
}
export interface Message {
  id: number; conversation_id: string; question: string; answer: ChatAnswer; created_at: string;
  feedback?: { verdict: "up" | "down"; comment: string | null } | null;
}
export interface Conversation { id: string; project_id: string; title: string | null; created_at: string; updated_at: string; messages?: Message[] }
export interface Report {
  id: string; project_id: string; lang: Lang; kind: "full" | "summary"; file: string; size: number; created_at: string;
  period?: { start: string; end: string; label: Bi } | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch("/api" + path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* not JSON */ }
    throw new ApiError(res.status, msg);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const api = {
  projects: () => req<Project[]>("GET", "/projects"),
  project: (id: string) => req<Project>("GET", `/projects/${id}`),
  createProject: (name: string) => req<Project>("POST", "/projects", { name }),
  renameProject: (id: string, name: string) => req<Project>("PATCH", `/projects/${id}`, { name }),
  deleteProject: (id: string) => req<void>("DELETE", `/projects/${id}`),
  deleteFile: (pid: string, fid: string) => req<void>("DELETE", `/projects/${pid}/files/${fid}`),
  analyze: (id: string, review: boolean) => req<Job>("POST", `/projects/${id}/analyze`, { review }),
  continueAnalysis: (id: string) => req<Job>("POST", `/projects/${id}/continue`),
  saveSemantic: (id: string, semantic: unknown) => req<any>("PUT", `/projects/${id}/semantic`, semantic),
  job: (id: string, after = 0) => req<Job & { events: JobEvent[] }>("GET", `/jobs/${id}?after=${after}`),
  artifact: <T = any>(id: string, name: string) => req<T>("GET", `/projects/${id}/artifacts/${name}`),
  dashboard: (id: string, lang: Lang, period?: { start: string; end: string } | null) =>
    req<any>("GET", `/projects/${id}/dashboard?lang=${lang}${period ? `&start=${period.start}&end=${period.end}` : ""}`),
  periods: (id: string) => req<any>("GET", `/projects/${id}/periods`),
  exploreMeta: (id: string) => req<any>("GET", `/projects/${id}/explore/meta`),
  exploreValues: (id: string, table: string, column: string, q = "") =>
    req<{ value: string; count: number }[]>("GET", `/projects/${id}/explore/values?table=${encodeURIComponent(table)}&column=${encodeURIComponent(column)}&q=${encodeURIComponent(q)}`),
  explore: (id: string, body: any) => req<any>("POST", `/projects/${id}/explore`, body),
  feedback: (pid: string, cid: string, mid: number, verdict: "up" | "down", comment?: string) =>
    req<any>("POST", `/projects/${pid}/conversations/${cid}/messages/${mid}/feedback`, { verdict, comment }),
  feedbackList: (verdict?: "up" | "down") => req<any[]>("GET", `/feedback${verdict ? `?verdict=${verdict}` : ""}`),
  feedbackStatus: (mid: number, status: string) => req<any>("PATCH", `/feedback/${mid}`, { status }),
  alerts: (id: string) => req<any>("GET", `/projects/${id}/alerts`),
  refreshAlerts: (id: string) => req<any>("POST", `/projects/${id}/alerts/refresh`),
  alertState: (id: string, body: { action: string; id?: string; type?: string }) => req<any>("POST", `/projects/${id}/alerts/state`, body),
  alertsSummary: () => req<{ total: number; projects: { project_id: string; name: string; new: number; urgent: number }[] }>("GET", "/alerts/summary"),
  alertRules: (id: string) => req<any[]>("GET", `/projects/${id}/alert-rules`),
  saveRule: (id: string, rule: any) => req<any>("POST", `/projects/${id}/alert-rules`, rule),
  deleteRule: (id: string, rid: string) => req<any>("DELETE", `/projects/${id}/alert-rules/${rid}`),
  targets: (id: string) => req<any[]>("GET", `/projects/${id}/targets`),
  goalHelp: (id: string, text: string) => req<any>("POST", `/projects/${id}/goals/help`, { text }),
  targetSuggestions: (id: string) => req<any[]>("GET", `/projects/${id}/targets/suggestions`),
  saveTarget: (id: string, t: any) => req<any>("POST", `/projects/${id}/targets`, t),
  deleteTarget: (id: string, tid: string) => req<any>("DELETE", `/projects/${id}/targets/${tid}`),
  targetEval: (id: string, tid: string) => req<any>("GET", `/projects/${id}/targets/${tid}`),
  targetLevels: (id: string, tid: string, body: any) => req<any>("PATCH", `/projects/${id}/targets/${tid}/levels`, body),
  targetExportUrl: (id: string, tid: string, lang: string) => `/api/projects/${id}/targets/${tid}/export.xlsx?lang=${lang}`,
  importTarget: async (id: string, tid: string, file: File) => {
    const r = await fetch(`/api/projects/${id}/targets/${tid}/import`, { method: "POST", body: file,
      headers: { "Content-Type": "application/octet-stream" } });
    if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).detail ?? r.statusText);
    return r.json();
  },
  exportView: async (id: string, kind: "html" | "pdf", body: any, filename: string) => {
    const r = await fetch(`/api/projects/${id}/explore/${kind === "html" ? "export.html" : "report.pdf"}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).detail ?? r.statusText);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  },
  views: (id: string) => req<any[]>("GET", `/projects/${id}/views`),
  saveView: (id: string, view: any) => req<any[]>("POST", `/projects/${id}/views`, view),
  deleteView: (id: string, name: string) => req<any[]>("DELETE", `/projects/${id}/views/${encodeURIComponent(name)}`),
  exportUrl: (id: string, lang: Lang, period?: { start: string; end: string } | null) =>
    `/api/projects/${id}/export/html?lang=${lang}${period ? `&start=${period.start}&end=${period.end}` : ""}`,
  tables: (id: string) => req<any[]>("GET", `/projects/${id}/tables`),
  rows: (id: string, table: string, q: { view?: string; issue?: string; limit?: number; offset?: number }) => {
    const p = new URLSearchParams();
    Object.entries(q).forEach(([k, v]) => v !== undefined && v !== "" && p.set(k, String(v)));
    return req<{ columns: string[]; rows: unknown[][]; total: number }>("GET", `/projects/${id}/tables/${encodeURIComponent(table)}/rows?${p}`);
  },
  conversations: (pid: string) => req<Conversation[]>("GET", `/projects/${pid}/conversations`),
  conversation: (pid: string, cid: string) => req<Conversation>("GET", `/projects/${pid}/conversations/${cid}`),
  newConversation: (pid: string) => req<Conversation>("POST", `/projects/${pid}/conversations`, {}),
  deleteConversation: (pid: string, cid: string) => req<void>("DELETE", `/projects/${pid}/conversations/${cid}`),
  ask: (pid: string, cid: string, question: string) => req<Message>("POST", `/projects/${pid}/conversations/${cid}/messages`, { question }),
  reports: (pid: string) => req<Report[]>("GET", `/projects/${pid}/reports`),
  createReport: (pid: string, lang: Lang, kind: string, period?: { start: string; end: string } | null) =>
    req<Job>("POST", `/projects/${pid}/reports`, { lang, kind, ...(period ? { start: period.start, end: period.end } : {}) }),
  deleteReport: (pid: string, rid: string) => req<void>("DELETE", `/projects/${pid}/reports/${rid}`),
  reportUrl: (pid: string, rid: string, download = false) => `/api/projects/${pid}/reports/${rid}/file${download ? "?download=true" : ""}`,
  advisor: (pid: string) => req<any>("GET", `/projects/${pid}/advisor`),
  advisorRefresh: (pid: string) => req<any>("POST", `/projects/${pid}/advisor/refresh`),
  advisorRecompute: (pid: string, cid: string, assumptions: Record<string, number>) =>
    req<any>("POST", `/projects/${pid}/advisor/cards/${encodeURIComponent(cid)}/recompute`, { assumptions }),
  advisorSettings: (pid: string, s: Record<string, unknown>) => req<any>("PUT", `/projects/${pid}/advisor/settings`, s),
  settings: () => req<any>("GET", "/settings"),
  saveSettings: (llm_model: string) => req<any>("PUT", "/settings", { llm_model }),
  testLLM: () => req<{ ok: boolean; model?: string; latency_s?: number; error?: string }>("POST", "/settings/test"),
  usage: () => req<any>("GET", "/usage"),
};

/** Upload a file in chunks; resumes from the server's received offset if a chunk fails. */
export async function uploadFile(pid: string, file: File, onProgress: (pct: number) => void): Promise<void> {
  const start = await req<{ id: string; chunk_size: number }>("POST", `/projects/${pid}/uploads`, { filename: file.name, size: file.size });
  let offset = 0;
  let failures = 0;
  while (offset < file.size) {
    const chunk = file.slice(offset, offset + start.chunk_size);
    try {
      const res = await fetch(`/api/uploads/${start.id}?offset=${offset}`, { method: "PUT", body: chunk });
      if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail ?? res.statusText);
      offset = (await res.json()).received;
      failures = 0;
      onProgress(Math.round((offset / file.size) * 100));
    } catch (e) {
      if (++failures > 3) throw e;
      offset = (await req<{ received: number }>("GET", `/uploads/${start.id}`)).received; // resume
    }
  }
  await req("POST", `/uploads/${start.id}/complete`);
}

/** Follow a job's progress over a WebSocket (falls back to polling). Returns a stop function. */
export function followJob(jobId: string, onEvent: (e: JobEvent) => void, onEnd: (job: Job) => void): () => void {
  let stopped = false;
  let lastId = 0;
  const emit = (e: JobEvent) => { if (e.id > lastId) { lastId = e.id; onEvent(e); } };
  const poll = async () => {
    while (!stopped) {
      try {
        const j = await api.job(jobId, lastId);
        j.events.forEach(emit);
        if (j.status === "done" || j.status === "failed") { onEnd(j); return; }
      } catch { /* retry */ }
      await new Promise((r) => setTimeout(r, 800));
    }
  };
  const proto = location.protocol === "https:" ? "wss" : "ws";
  let ws: WebSocket | null = null;
  try {
    ws = new WebSocket(`${proto}://${location.host}/api/jobs/${jobId}/ws`);
    ws.onmessage = (m) => {
      const d = JSON.parse(m.data);
      if (d.type === "event") emit(d);
      else if (d.type === "end") { stopped = true; onEnd(d.job); }
    };
    ws.onerror = () => { ws = null; if (!stopped) poll(); };
  } catch {
    poll();
  }
  return () => { stopped = true; ws?.close(); };
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}
