import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { AnswerBlock, api, ChatAnswer, Conversation, Lang, Message, Project } from "../../api";
import Chart from "../../components/Chart";
import { DataTable, ErrorBox, RichText } from "../../components/ui";

export function formatValue(v: unknown, fmt: string, lang: Lang): string {
  if (v === null || v === undefined) return "—";
  if (typeof v !== "number") return String(v);
  const loc = lang === "ar" ? "ar-u-nu-latn" : "en";
  if (fmt === "integer") return Math.round(v).toLocaleString(loc);
  if (fmt === "currency") return v.toLocaleString(loc, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (fmt === "percent") return v.toLocaleString(loc, { maximumFractionDigits: Math.abs(v) < 1 ? 2 : 1 }) + "%";
  const s = v.toLocaleString(loc, { maximumFractionDigits: 2 });
  return fmt === "days" ? `${s} ${lang === "ar" ? "يوم" : "days"}` : s;
}

function ResultView({ a, lang }: { a: ChatAnswer; lang: Lang }) {
  const { t } = useTranslation();
  const d = a.details ?? {};
  const fmt = d.format ?? "number";
  const f = (v: unknown) => formatValue(v, fmt, lang);
  if (d.kind === "forecast") {
    const hist = d.history.slice(-18);
    const keys = [...hist.map((h: any) => h.key), ...d.forecast.map((p: any) => p.key)];
    const n = hist.length;
    const option = {
      animation: false, color: ["#2563eb", "#f59e0b"], grid: { left: 10, right: 10, top: 24, bottom: 10, containLabel: true },
      legend: { top: 0, data: [t("chat.actual"), t("chat.forecast")] },
      xAxis: { type: "category", data: keys }, yAxis: { type: "value", axisLabel: { formatter: "__compact__" } },
      series: [
        { name: "lo", type: "line", stack: "b", symbol: "none", lineStyle: { opacity: 0 }, data: [...Array(n).fill(null), ...d.forecast.map((p: any) => p.lo80)] },
        { name: "band", type: "line", stack: "b", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: "rgba(245,158,11,.2)" },
          data: [...Array(n).fill(null), ...d.forecast.map((p: any) => p.hi80 - p.lo80)] },
        { name: t("chat.actual"), type: "line", data: [...hist.map((h: any) => h.value), ...Array(d.forecast.length).fill(null)] },
        { name: t("chat.forecast"), type: "line", lineStyle: { type: "dashed" },
          data: [...Array(n - 1).fill(null), hist[n - 1].value, ...d.forecast.map((p: any) => p.value)] },
      ],
    };
    return (
      <>
        <Chart option={option} height={200} />
        <DataTable columns={[t("chat.period"), t("chat.forecast"), t("chat.range80")]}
          rows={d.forecast.map((p: any) => [p.key, f(p.value), `${f(p.lo80)} – ${f(p.hi80)}`])} />
      </>
    );
  }
  if (d.kind === "table") return <DataTable columns={d.columns} rows={d.rows.slice(0, 50)} />;
  if (d.kind === "advice") return null;  // the advice text is the answer; the full cards are on the Advisor page
  const results: any[] = d.results ?? [];
  if (!results.length) return null;
  if (d.kind === "comparison" && "value" in results[0]) {
    return <DataTable columns={[t("chat.period"), d.metric?.[lang] ?? ""]} rows={results.map((r) => [r.period?.label?.[lang] ?? "—", f(r.value)])} />;
  }
  return (
    <>
      {results.map((r, i) => {
        const label = results.length > 1 && r.period ? <div className="muted small">{r.period.label[lang]}</div> : null;
        if (r.rows) return <div key={i}>{label}<DataTable columns={r.columns} rows={r.rows.map((row: any[]) => [...row.slice(0, -1), f(row[row.length - 1])])} /></div>;
        if (!r.items || r.items.length <= 1) return null;
        const items = r.items.filter((x: any) => x.value !== null);
        const chart = d.kind === "timeseries" && items.length > 2 ? (
          <Chart height={180} option={{
            animation: false, grid: { left: 10, right: 10, top: 10, bottom: 10, containLabel: true },
            xAxis: { type: "category", data: items.map((x: any) => x.key) }, yAxis: { type: "value", axisLabel: { formatter: "__compact__" } },
            series: [{ type: "line", data: items.map((x: any) => x.value), areaStyle: { opacity: 0.08 } }],
          }} />
        ) : null;
        return (
          <div key={i}>
            {label}{chart}
            <DataTable columns={[t("chat.item"), d.metric?.[lang] ?? ""]}
              rows={items.slice(0, 30).map((x: any) => [x.key ?? t("chat.unspecified"), f(x.value)])} />
          </div>
        );
      })}
    </>
  );
}

const TONE_ICON: Record<AnswerBlock["tone"], string> = { good: "✓", warn: "!", bad: "✕", info: "i" };

/** One answer block: the direct answer first, then the numbers, what to do, and what to watch. */
function BlockView({ b, lang }: { b: AnswerBlock; lang: Lang }) {
  const { t } = useTranslation();
  return (
    <div className={`ans-block tone-${b.tone}`}>
      <div className="ans-summary">
        <span className="ans-icon" aria-hidden>{TONE_ICON[b.tone]}</span>
        <div>
          {b.tone !== "info" && <span className={`ans-verdict v-${b.tone}`}>{t(`chat.tone.${b.tone}`, { lng: lang })}</span>}
          <RichText text={b.summary} />
        </div>
      </div>
      {b.points.length > 0 && (
        <div className="ans-section">
          <div className="ans-label">{b.points_title ?? t("chat.numbers", { lng: lang })}</div>
          <ul className="ans-points">{b.points.map((x, i) => <li key={i}><RichText text={x} /></li>)}</ul>
        </div>
      )}
      {b.action && (
        <div className="ans-section ans-action">
          <div className="ans-label">{t("chat.whatToDo", { lng: lang })}</div>
          <div><RichText text={b.action} /></div>
        </div>
      )}
      {b.cautions.length > 0 && (
        <div className="ans-section ans-cautions">
          <div className="ans-label">{t("chat.watchOut", { lng: lang })}</div>
          <ul>{b.cautions.map((x, i) => <li key={i}><RichText text={x} /></li>)}</ul>
        </div>
      )}
    </div>
  );
}

function FeedbackBar({ m, projectId, lang }: { m: Message; projectId: string; lang: Lang }) {
  const { t } = useTranslation();
  const [fb, setFb] = useState(m.feedback ?? null);
  const [writing, setWriting] = useState(false);
  const [comment, setComment] = useState(m.feedback?.comment ?? "");
  const [sent, setSent] = useState(false);
  async function send(verdict: "up" | "down", c?: string) {
    const r = await api.feedback(projectId, m.conversation_id, m.id, verdict, c);
    setFb({ verdict: r.verdict, comment: r.comment });
    setSent(true);
  }
  return (
    <div className="fb-bar">
      <span className="muted small">{t("chat.fb.ask", { lng: lang })}</span>
      <button className={`fb-btn${fb?.verdict === "up" ? " on" : ""}`} aria-label="👍" onClick={() => { setWriting(false); send("up"); }}>👍</button>
      <button className={`fb-btn${fb?.verdict === "down" ? " on down" : ""}`} aria-label="👎" onClick={() => { setWriting(true); send("down"); }}>👎</button>
      {sent && !writing && <span className="muted small">{t("chat.fb.thanks", { lng: lang })}</span>}
      {writing && (
        <div className="fb-form">
          <textarea dir="auto" rows={2} value={comment} placeholder={t("chat.fb.placeholder", { lng: lang })} maxLength={2000}
            onChange={(e) => setComment(e.target.value)} />
          <button className="btn small primary" onClick={() => { send("down", comment); setWriting(false); }}>{t("chat.fb.send", { lng: lang })}</button>
        </div>
      )}
    </div>
  );
}

function AnswerView({ m, onAsk, projectId }: { m: Message; onAsk: (q: string) => void; projectId: string }) {
  const { t } = useTranslation();
  const a = m.answer;
  const lang = a.lang;
  return (
    <div className={`bubble bot type-${a.type}`} dir={lang === "ar" ? "rtl" : "ltr"} lang={lang}>
      {a.sections?.blocks?.length
        ? <div className="ans-blocks">{a.sections.blocks.map((b, i) => <BlockView key={i} b={b} lang={lang} />)}</div>
        : <div className="answer-text"><RichText text={a.text} /></div>}
      {a.options && a.options.length > 0 && (
        <div className="options">{a.options.map((o) => <button key={o} className="chip action" onClick={() => onAsk(o)}>{o}</button>)}</div>
      )}
      {a.type === "answer" && <ResultView a={a} lang={lang} />}
      {a.warnings.map((w) => <div key={w} className="alert warn small">⚠ {w}</div>)}
      {a.assumptions.length > 0 && (
        <details className="small"><summary>{t("chat.assumptions", { lng: lang })}</summary>
          <ul>{a.assumptions.map((x) => <li key={x}>{x}</li>)}</ul>
        </details>
      )}
      {a.queries.length > 0 && (
        <details className="small"><summary>{t("chat.showQuery", { lng: lang })}</summary>
          {a.queries.map((q, i) => <pre key={i} dir="ltr">{q}</pre>)}
        </details>
      )}
      <div className="bubble-foot muted small">
        {a.verification.status === "verified" && <span className="verified">✓ {t("chat.verified", { lng: lang })}</span>}
        {a.source && <span>{a.source}</span>}
      </div>
      <FeedbackBar m={m} projectId={projectId} lang={lang} />
    </div>
  );
}

export default function ChatPanel({ project, onClose }: { project: Project; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [cid, setCid] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.conversations(project.id).then((cs) => { setConvs(cs); if (cs[0]) setCid(cs[0].id); }).catch(setError);
  }, [project.id]);
  useEffect(() => {
    if (!cid) { setMessages([]); return; }
    api.conversation(project.id, cid).then((c) => setMessages(c.messages ?? [])).catch(setError);
  }, [project.id, cid]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, pending]);

  async function ask(q: string) {
    q = q.trim();
    if (!q || pending) return;
    setError(null);
    setPending(q);
    setText("");
    try {
      let id = cid;
      if (!id) {
        const c = await api.newConversation(project.id);
        id = c.id;
        setCid(id);
        setConvs((x) => [c, ...x]);
      }
      const m = await api.ask(project.id, id, q);
      setMessages((x) => [...x, m]);
      setConvs((x) => x.map((c) => (c.id === id && !c.title ? { ...c, title: q.slice(0, 80) } : c)));
    } catch (e) { setError(e); setText(q); }
    setPending(null);
  }

  async function newChat() { setCid(null); setMessages([]); }
  async function removeChat() {
    if (!cid || !confirm(t("chat.confirmDelete"))) return;
    await api.deleteConversation(project.id, cid);
    const rest = convs.filter((c) => c.id !== cid);
    setConvs(rest);
    setCid(rest[0]?.id ?? null);
  }

  const examples = useMemo(() => t("chat.examples", { returnObjects: true }) as string[], [t, i18n.language]);
  return (
    <aside className="chat-panel" aria-label={t("chat.title")}>
      <div className="chat-head">
        <b className="title-ico"><Icon name="spark" size={17} /> {t("chat.title")}</b>
        <select value={cid ?? ""} onChange={(e) => setCid(e.target.value || null)} aria-label={t("chat.history")}>
          <option value="">{t("chat.newConversation")}</option>
          {convs.map((c) => <option key={c.id} value={c.id}>{c.title ?? t("chat.untitled")}</option>)}
        </select>
        <button className="btn small ghost" onClick={newChat} title={t("chat.newConversation")}>＋</button>
        {cid && <button className="btn small ghost" onClick={removeChat} title={t("chat.delete")}><Icon name="trash" size={15} /></button>}
        <button className="btn small ghost" onClick={onClose} aria-label={t("common.close")}>✕</button>
      </div>
      <div className="chat-body">
        {messages.length === 0 && !pending && (
          <div className="chat-empty">
            <p className="muted">{t("chat.intro")}</p>
            {examples.map((q) => <button key={q} className="chip action" onClick={() => ask(q)}>{q}</button>)}
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className="turn">
            <div className="bubble user" dir="auto">{m.question}</div>
            <AnswerView m={m} onAsk={ask} projectId={project.id} />
          </div>
        ))}
        {pending && (
          <div className="turn">
            <div className="bubble user" dir="auto">{pending}</div>
            <div className="bubble bot"><span className="typing"><i /><i /><i /></span> <span className="muted small">{t("chat.thinking")}</span></div>
          </div>
        )}
        <ErrorBox error={error} />
        <div ref={end} />
      </div>
      <form className="chat-input" onSubmit={(e: FormEvent) => { e.preventDefault(); ask(text); }}>
        <textarea dir="auto" rows={2} value={text} placeholder={t("chat.placeholder")} maxLength={2000}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(text); } }} />
        <button className="btn primary" disabled={!text.trim() || !!pending}>{t("chat.send")}</button>
      </form>
    </aside>
  );
}
