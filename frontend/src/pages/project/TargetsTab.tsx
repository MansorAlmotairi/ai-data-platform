import { useEffect, useMemo, useRef, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import { Card, ErrorBox, RichText, Spinner } from "../../components/ui";
import { fmt } from "./DashboardTab";

const TXT = {
  ar: {
    intro: "حدد ما يعنيه «الأداء الجيد» لكل عنصر تديره، مثل هامش كل منتج، أو متوسط الانتظار لكل قسم، أو نسبة الرفض لكل شركة. "
      + "الهدف يُؤخذ من الأدق: هدف العنصر نفسه، ثم هدف مجموعته (كالفئة أو القسم)، ثم الهدف الافتراضي للجميع. "
      + "تستخدمه التنبيهات ولوحة التحكم والمحادثة، وهامش كل منتج يُستخدم في التسعير والعروض.",
    suggested: "أهداف مقترحة لبياناتك", suggestedNote: "القيمة المقترحة هي الوضع الحالي، فعدّلها إلى ما تريده ثم أضف الهدف.",
    now: "الحالي", add: "إضافة", yours: "أهدافك", none: "لا توجد أهداف بعد. أضف هدفاً مقترحاً أو أنشئ هدفاً جديداً.",
    newT: "＋ هدف جديد", create: "حفظ الهدف", cancel: "إلغاء",
    name: "اسم الهدف", table: "البيانات", agg: "المقياس", column: "العمود", value: "القيمة", group: "لكل",
    overall: "— الإجمالي —", level: "مستوى مجموعة (اختياري)", noLevel: "— بدون —", direction: "الاتجاه",
    at_least: "لا يقل عن", at_most: "لا يزيد على", default: "الهدف الافتراضي للجميع", window: "آخر (أيام)",
    allPeriod: "كل الفترة", severity: "أهمية التنبيه", urgent: "عاجل", warn: "انتبه", info: "للعلم",
    aggs: { margin: "هامش الربح %", sales: "المبيعات", avg: "متوسط", sum: "مجموع", count: "عدد السجلات", share: "نسبة قيمة %", min: "أقل قيمة", max: "أعلى قيمة" },
    met: "حققوه", missed: "لم يحققوه", members: "عنصر", noTarget: "بلا هدف",
    excel: "تنزيل Excel للتعديل", upload: "رفع Excel المعدّل", del: "حذف الهدف", confirmDel: "حذف هذا الهدف؟",
    saveDefault: "حفظ", groupsTitle: "أهداف المجموعات", groupsNote: "تُطبّق على كل عناصر المجموعة ما لم يكن للعنصر هدف خاص.",
    membersTitle: "العناصر", search: "بحث…", onlyMissed: "من لم يحقق الهدف فقط", actual: "الفعلي", applied: "الهدف المطبّق",
    own: "هدف خاص", status: "الحالة", src: { own: "خاص", default: "افتراضي" } as Record<string, string>,
    saveChanges: "حفظ التعديلات", changes: "تعديلات غير محفوظة", records: "سجل", few: "سجلات قليلة",
    imported: "تم الاستيراد: {m} هدف خاص، {g} هدف مجموعة.", prev: "السابق", next: "التالي", period: "الفترة",
    addLevel: "إضافة مستوى",
    goalTitle: "اكتب هدفك ويساعدك الذكاء الاصطناعي",
    goalNote: "اكتب الهدف بكلماتك، وستعرف هل هو واقعي، والقيمة الواقعية له، والطريقة الصحيحة لتحقيقه، وأي ملاحظات عليه. كل الأرقام محسوبة من بياناتك.",
    goalPh: "مثال: أبغى أرفع هامش الألبان إلى 20% خلال 3 أشهر، أو: أبغى أقلل الانتظار في الطوارئ إلى 15 دقيقة",
    analyse: "حلّل الهدف", analysing: "جارٍ التحليل…", understood: "فهمت هدفك هكذا", facts: "هل هو واقعي؟",
    stepsT: "الطريقة لتحقيقه", notesT: "ملاحظات", saveGoal: "احفظه كهدف", saveReal: "احفظ القيمة الواقعية ({v}) بدلاً منه",
    saved: "حُفظ الهدف، وستتابعه التنبيهات ولوحة التحكم.", deadline: "الموعد", start: "البداية", fileHint: "املأ العمود الأصفر (الهدف الخاص) أو أوراق المجموعات، واترك الخانة فارغة لإلغاء الهدف.",
  },
  en: {
    intro: "Set what good looks like for each thing you manage: each product's margin, each department's waiting time, each insurer's rejection rate. "
      + "The most specific target wins: the member's own, then its group's (category, department), then the default for everyone. "
      + "Alerts, the dashboard and the chat use them, and each product's margin drives pricing and offers.",
    suggested: "Suggested targets for your data", suggestedNote: "The suggested value is today's level: change it to what you want, then add.",
    now: "Now", add: "Add", yours: "Your targets", none: "No targets yet. Add a suggested one or create a new one.",
    newT: "＋ New target", create: "Save target", cancel: "Cancel",
    name: "Target name", table: "Data", agg: "Measure", column: "Column", value: "Value", group: "For each",
    overall: "— overall —", level: "Group level (optional)", noLevel: "— none —", direction: "Direction",
    at_least: "At least", at_most: "At most", default: "Default target for everyone", window: "Last (days)",
    allPeriod: "Whole period", severity: "Alert severity", urgent: "Urgent", warn: "Watch", info: "FYI",
    aggs: { margin: "Gross margin %", sales: "Sales", avg: "Average", sum: "Sum", count: "Number of records", share: "Share of a value %", min: "Minimum", max: "Maximum" },
    met: "met it", missed: "missed it", members: "members", noTarget: "no target",
    excel: "Download Excel to edit", upload: "Upload edited Excel", del: "Delete target", confirmDel: "Delete this target?",
    saveDefault: "Save", groupsTitle: "Group targets", groupsNote: "Apply to every member of the group unless the member has its own.",
    membersTitle: "Members", search: "Search…", onlyMissed: "Only those who missed", actual: "Actual", applied: "Target applied",
    own: "Own target", status: "Status", src: { own: "own", default: "default" } as Record<string, string>,
    saveChanges: "Save changes", changes: "unsaved changes", records: "records", few: "too few records",
    imported: "Imported: {m} own targets, {g} group targets.", prev: "Previous", next: "Next", period: "Period",
    addLevel: "Add level",
    goalTitle: "Write your goal and let AI help",
    goalNote: "Write the goal in your own words: you get whether it is realistic, a realistic value, the right way to reach it and any notes. Every number comes from your data.",
    goalPh: "e.g. Raise the dairy margin to 20% in 3 months, or: cut the emergency waiting time to 15 minutes",
    analyse: "Analyse goal", analysing: "Analysing…", understood: "Understood as", facts: "Is it realistic?",
    stepsT: "How to reach it", notesT: "Notes", saveGoal: "Save as a target", saveReal: "Save the realistic value ({v}) instead",
    saved: "Goal saved; alerts and the dashboard will follow it.", deadline: "Deadline", start: "Start", fileHint: "Fill the yellow column (own target) or the group sheets; leave a cell blank to remove a target.",
  },
};

const PAGE = 50;
const EMPTY = { name: "", table: "", agg: "margin", column: "", value: "", group_by: "", level: "", direction: "", default: "", window_days: "", severity: "warn" };

export default function TargetsTab({ project }: { project: Project }) {
  const { i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const T = TXT[lang];
  const [targets, setTargets] = useState<any[] | null>(null);
  const [sugg, setSugg] = useState<any[]>([]);
  const [suggVals, setSuggVals] = useState<Record<number, string>>({});
  const [meta, setMeta] = useState<any>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [ev, setEv] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [form, setForm] = useState<any>(null);
  const [own, setOwn] = useState<Record<string, string>>({});
  const [grp, setGrp] = useState<Record<string, Record<string, string>>>({});
  const [def, setDef] = useState("");
  const [q, setQ] = useState("");
  const [onlyMissed, setOnlyMissed] = useState(false);
  const [page, setPage] = useState(0);
  const [newLevel, setNewLevel] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const [goalText, setGoalText] = useState("");
  const [goal, setGoal] = useState<any>(null);
  const [goalBusy, setGoalBusy] = useState(false);

  useEffect(() => {
    api.targets(project.id).then((t) => { setTargets(t); if (t[0]) setSel(t[0].id); }).catch(setError);
    api.targetSuggestions(project.id).then((s) => { setSugg(s); setSuggVals(Object.fromEntries(s.map((x: any, i: number) => [i, String(x.default ?? "")]))); }).catch(() => null);
    api.exploreMeta(project.id).then(setMeta).catch(() => null);
  }, [project.id]);

  const loadEval = (tid: string) => {
    setEv(null); setOwn({}); setGrp({}); setPage(0);
    api.targetEval(project.id, tid).then((e) => { setEv(e); setDef(e.target.default ?? ""); }).catch(setError);
  };
  useEffect(() => { if (sel) loadEval(sel); }, [sel]); // eslint-disable-line react-hooks/exhaustive-deps

  const after = (r: any) => {
    setTargets(r.targets);
    if (r.evaluation) { setEv(r.evaluation); setDef(r.evaluation.target.default ?? ""); setSel(r.evaluation.target.id); }
    setOwn({}); setGrp({});
    window.dispatchEvent(new Event("alerts-changed"));
  };
  const run = async (f: () => Promise<void>) => {
    setBusy(true); setError(null); setNote(null);
    try { await f(); } catch (e) { setError(e); }
    setBusy(false);
  };

  const addSuggestion = (i: number) => run(async () => {
    const s = sugg[i];
    const body = { name: s.name, name_en: s.name_en, table: s.table, agg: s.agg, column: s.column, value: s.value, group_by: s.group_by,
      direction: s.direction, default: suggVals[i] === "" ? null : Number(suggVals[i]), window_days: s.window_days,
      level_columns: s.levels_hint ? [s.levels_hint] : [] };
    after(await api.saveTarget(project.id, body));
    setSugg(sugg.filter((_, j) => j !== i));
  });
  const createTarget = () => run(async () => {
    const body = { name: form.name, table: form.table, agg: form.agg, column: form.column || null, value: form.value || null,
      group_by: form.group_by || null, level_columns: form.level ? [form.level] : [], direction: form.direction || null,
      default: form.default === "" ? null : Number(form.default), window_days: form.window_days ? Number(form.window_days) : null,
      severity: form.severity };
    after(await api.saveTarget(project.id, body));
    setForm(null);
  });
  const saveLevels = (column: string, values: Record<string, string>) => run(async () => {
    const v = Object.fromEntries(Object.entries(values).map(([k, x]) => [k, x === "" ? null : Number(x)]));
    after(await api.targetLevels(project.id, sel!, { column, values: v }));
  });
  const saveDefault = () => run(async () => after(await api.targetLevels(project.id, sel!, { default: def === "" ? null : Number(def) })));
  const addLevel = () => run(async () => {
    const t = ev.target;
    after(await api.saveTarget(project.id, { ...t, level_columns: [...(t.level_columns ?? []), newLevel] }));
    setNewLevel("");
  });
  const remove = () => { if (confirm(T.confirmDel)) run(async () => {
    const r = await api.deleteTarget(project.id, sel!);
    setTargets(r.targets); setEv(null); setSel(r.targets[0]?.id ?? null);
    window.dispatchEvent(new Event("alerts-changed"));
  }); };
  const upload = (f: File) => run(async () => {
    const r = await api.importTarget(project.id, sel!, f);
    after(r);
    setNote(T.imported.replace("{m}", String(r.imported.members)).replace("{g}", String(r.imported.groups)));
  });

  const askGoal = async (text?: string) => {
    const q = (text ?? goalText).trim();
    if (q.length < 3) return;
    if (text) setGoalText(text);
    setGoalBusy(true); setError(null); setGoal(null); setNote(null);
    try { setGoal(await api.goalHelp(project.id, q)); } catch (e) { setError(e); }
    setGoalBusy(false);
  };
  const saveGoal = (value?: number) => run(async () => {
    const t = JSON.parse(JSON.stringify(goal.target));
    if (value !== undefined) {
      if (t.default !== null && t.default !== undefined) t.default = value;
      for (const c of Object.keys(t.levels ?? {})) for (const k of Object.keys(t.levels[c])) t.levels[c][k] = value;
    }
    after(await api.saveTarget(project.id, t));
    setGoal(null); setGoalText(""); setNote(T.saved);
  });

  const t = ev?.target;
  const tmeta = meta?.tables.find((x: any) => x.table === (form?.table || t?.table));
  const dimLabel = (c: string | null) => (c && tmeta?.dimensions.find((d: any) => d.column === c)?.label[lang]) || c || "";
  const rows = useMemo(() => {
    if (!ev) return [];
    let r = ev.rows as any[];
    if (onlyMissed) r = r.filter((x) => x.met === false);
    if (q) r = r.filter((x) => String(x.key ?? "").toLowerCase().includes(q.toLowerCase()));
    return [...r].sort((a, b) => (a.met === false ? 0 : 1) - (b.met === false ? 0 : 1) || Math.abs(b.gap_pct ?? 0) - Math.abs(a.gap_pct ?? 0));
  }, [ev, q, onlyMissed]);
  const levelCols: string[] = t ? Array.from(new Set([...(t.level_columns ?? []), ...Object.keys(t.levels ?? {}).filter((c) => c !== t.group_by)])) : [];
  const groupValues = (c: string) => Array.from(new Set((ev?.rows ?? []).map((x: any) => x.groups?.[c]).filter((v: any) => v != null))).sort() as string[];
  const ownLevel = t?.levels?.[t?.group_by] ?? {};
  const dirty = Object.keys(own).length;
  const srcLabel = (s: string | null, x: any) => !s ? T.noTarget : T.src[s] ?? `${dimLabel(s)}: ${x.groups?.[s]}`;

  if (!targets) return error ? <ErrorBox error={error} /> : <Spinner />;
  return (
    <div className="stack targets-page">
      <p className="muted">{T.intro}</p>
      <ErrorBox error={error} />
      {note && <div className="alert-action">{note}</div>}

      <Card title={<span className="title-ico"><Icon name="spark" size={18} /> {T.goalTitle}</span>} className="goal-hero">
        <p className="muted small">{T.goalNote}</p>
        <div className="goal-box">
          <textarea rows={2} value={goalText} placeholder={T.goalPh} onChange={(e) => setGoalText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); askGoal(); } }} />
          <button className="btn primary" disabled={goalBusy || goalText.trim().length < 3} onClick={() => askGoal()}>
            {goalBusy ? T.analysing : T.analyse}</button>
        </div>
        {goal && goal.status !== "ok" && (
          <div className="alert-action goal-msg">
            {goal.message?.[lang]}
            {goal.options?.length > 0 && <div className="row gap wrap">{goal.options.map((o: any, i: number) =>
              <button key={i} className="btn small" onClick={() => askGoal(o[lang])}>{o[lang]}</button>)}</div>}
          </div>
        )}
        {goal?.status === "ok" && (() => {
          const c = goal.card;
          return (
            <div className={`goal-card tone-${c.verdict.tone}`}>
              <div className="row between wrap">
                <div><span className="muted small">{T.understood}:</span> <b><RichText text={c.understood[lang]} /></b></div>
                <span className={`goal-verdict tone-${c.verdict.tone}`}>{c.verdict[lang]}</span>
              </div>
              <p className="goal-summary"><RichText text={c.summary[lang]} /></p>
              {c.plan && (
                <div className="goal-plan">
                  <ol className="goal-list">{c.plan.steps.map((st: any, i: number) => (
                    <li key={i}><b><RichText text={st.title[lang]} /></b>: <RichText text={st.detail[lang]} />
                      <div className="goal-impact"><RichText text={st.impact[lang]} /></div></li>))}</ol>
                  {c.plan.milestones.length > 0 && <p className="small"><b>{c.plan.path_label?.[lang]}:</b> {c.plan.milestones.map((m: any) => m[lang]).join(lang === "ar" ? "، " : ", ")}</p>}
                  <p className="muted small">{c.plan.note[lang]}</p>
                </div>
              )}
              <h5>{T.facts}</h5>
              <ul className="goal-list">{c.facts.map((f: any, i: number) => <li key={i}><RichText text={f[lang]} /></li>)}</ul>
              {!c.plan && c.steps.length > 0 && <><h5>{T.stepsT}</h5>
                <ol className="goal-list">{c.steps.map((x: any, i: number) => <li key={i}><RichText text={x[lang]} /></li>)}</ol></>}
              {c.levers_table && (
                <div className="table-wrap alert-plan">
                  <table className="data">
                    <thead><tr>{c.levers_table.columns.map((x: any, i: number) => <th key={i}>{x[lang]}</th>)}</tr></thead>
                    <tbody>{c.levers_table.rows.map((row: any[], i: number) => (
                      <tr key={i}>{row.map((v: any, j: number) => <td key={j} dir="auto"><RichText text={(typeof v === "string" ? v : v?.[lang]) ?? ""} /></td>)}</tr>))}</tbody>
                  </table>
                </div>
              )}
              {c.notes.length > 0 && <><h5>{T.notesT}</h5>
                <ul className="goal-notes">{c.notes.map((x: any, i: number) => <li key={i}>⚠ <RichText text={x[lang]} /></li>)}</ul></>}
              <div className="row gap wrap">
                <button className="btn primary" disabled={busy} onClick={() => saveGoal()}><Icon name="target" size={15} /> {T.saveGoal}</button>
                {goal.assessment.realistic != null && (
                  <button className="btn" disabled={busy} onClick={() => saveGoal(Math.round(goal.assessment.realistic * 100) / 100)}>
                    {T.saveReal.replace("{v}", fmt(goal.assessment.realistic, goal.assessment.fmt, lang))}</button>
                )}
              </div>
            </div>
          );
        })()}
      </Card>

      {sugg.length > 0 && (
        <Card title={T.suggested}>
          <p className="muted small">{T.suggestedNote}</p>
          <div className="tg-sugg">
            {sugg.map((s, i) => (
              <div key={i} className="tg-sugg-row">
                <div><b>{lang === "ar" ? s.name : s.name_en}</b>
                  <div className="muted small">{T.now}: <bdi dir="ltr">{fmt(s.current, s.agg === "margin" || s.agg === "share" ? "percent" : "number", lang)}</bdi> · {T[s.direction as "at_least" | "at_most"]}</div></div>
                <input type="number" value={suggVals[i] ?? ""} onChange={(e) => setSuggVals({ ...suggVals, [i]: e.target.value })} />
                <button className="btn small primary" disabled={busy} onClick={() => addSuggestion(i)}>＋ {T.add}</button>
              </div>
            ))}
          </div>
        </Card>
      )}

      <Card title={T.yours} actions={!form && meta && <button className="btn small" onClick={() => setForm({ ...EMPTY, table: meta.tables[0]?.table ?? "" })}>{T.newT}</button>}>
        {targets.length === 0 && !form && <p className="muted">{T.none}</p>}
        <div className="row gap wrap">
          {targets.map((x) => (
            <button key={x.id} className={`chip tg-chip ${x.id === sel ? "active" : ""}`} onClick={() => setSel(x.id)}><Icon name="target" size={14} /> {lang === "ar" ? x.name : x.name_en || x.name}</button>
          ))}
        </div>
        {form && (
          <div className="rule-form tg-form">
            <label className="field"><span>{T.name}</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field"><span>{T.table}</span>
              <select value={form.table} onChange={(e) => setForm({ ...form, table: e.target.value, column: "", group_by: "", level: "" })}>
                {meta.tables.map((x: any) => <option key={x.table} value={x.table}>{x.label[lang]}</option>)}
              </select></label>
            <label className="field"><span>{T.agg}</span>
              <select value={form.agg} onChange={(e) => setForm({ ...form, agg: e.target.value })}>
                {Object.entries(T.aggs).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}
              </select></label>
            {!["count", "margin"].includes(form.agg) && (
              <label className="field"><span>{T.column}</span>
                <select value={form.column} onChange={(e) => setForm({ ...form, column: e.target.value })}>
                  <option value="">—</option>
                  {(form.agg === "share" ? tmeta?.dimensions.map((d: any) => d.column) : tmeta?.numeric ?? []).map((c: string) => <option key={c} value={c}>{dimLabel(c)}</option>)}
                </select></label>
            )}
            {form.agg === "share" && <label className="field"><span>{T.value}</span><input value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} /></label>}
            <label className="field"><span>{T.group}</span>
              <select value={form.group_by} onChange={(e) => setForm({ ...form, group_by: e.target.value })}>
                <option value="">{T.overall}</option>
                {(tmeta?.dimensions ?? []).map((d: any) => <option key={d.column} value={d.column}>{d.label[lang]}</option>)}
              </select></label>
            {form.group_by && <label className="field"><span>{T.level}</span>
              <select value={form.level} onChange={(e) => setForm({ ...form, level: e.target.value })}>
                <option value="">{T.noLevel}</option>
                {(tmeta?.dimensions ?? []).filter((d: any) => d.column !== form.group_by).map((d: any) => <option key={d.column} value={d.column}>{d.label[lang]}</option>)}
              </select></label>}
            <label className="field"><span>{T.direction}</span>
              <select value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}>
                <option value="">{form.agg === "margin" || form.agg === "sum" || form.agg === "count" ? T.at_least : T.at_most}</option>
                <option value="at_least">{T.at_least}</option><option value="at_most">{T.at_most}</option>
              </select></label>
            <label className="field"><span>{T.default}</span><input type="number" value={form.default} onChange={(e) => setForm({ ...form, default: e.target.value })} /></label>
            {tmeta?.date && <label className="field"><span>{T.window}</span><input type="number" min={0} placeholder={T.allPeriod} value={form.window_days} onChange={(e) => setForm({ ...form, window_days: e.target.value })} /></label>}
            <label className="field"><span>{T.severity}</span>
              <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {["urgent", "warn", "info"].map((s) => <option key={s} value={s}>{(T as any)[s]}</option>)}
              </select></label>
            <div className="row gap">
              <button className="btn primary" disabled={busy || !form.name} onClick={createTarget}>{T.create}</button>
              <button className="btn ghost" onClick={() => setForm(null)}>{T.cancel}</button>
            </div>
          </div>
        )}
      </Card>

      {sel && !ev && !error && <Spinner />}
      {ev && t && (
        <Card title={<span className="title-ico"><Icon name="target" size={18} /> {lang === "ar" ? t.name : t.name_en || t.name}</span>} actions={
          <div className="row gap wrap">
            <a className="btn small" href={api.targetExportUrl(project.id, t.id, lang)}><Icon name="download" size={14} /> {T.excel}</a>
            <button className="btn small" disabled={busy} onClick={() => fileRef.current?.click()}><Icon name="upload" size={14} /> {T.upload}</button>
            <input ref={fileRef} type="file" accept=".xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f); e.target.value = ""; }} />
            <button className="btn small danger-ghost" onClick={remove}>{T.del}</button>
          </div>}>
          <div className="tg-summary">
            <span className="tg-stat pos"><b>{ev.summary.met}</b> {T.met}</span>
            <span className="tg-stat neg"><b>{ev.summary.missed}</b> {T.missed}</span>
            <span className="tg-stat"><b>{ev.summary.members}</b> {T.members}</span>
            <span className="muted small">{T[t.direction as "at_least" | "at_most"]} · {(T.aggs as any)[t.agg]} {t.column ? dimLabel(t.column) : ""}{t.value ? ` = ${t.value}` : ""}
              {t.group_by ? ` · ${T.group} ${dimLabel(t.group_by)}` : ""}{ev.period ? ` · ${T.period}: ${ev.period[0]} – ${ev.period[1]}` : ""}
              {t.goal?.deadline ? ` · ${T.deadline}: ${t.goal.deadline} · ${T.start}: ${fmt(t.goal.start, ev.fmt, lang)}` : ""}</span>
          </div>
          <p className="muted small">{T.fileHint}</p>

          <div className="row gap wrap tg-default">
            <label className="field"><span>{T.default}</span><input type="number" value={def} onChange={(e) => setDef(e.target.value)} /></label>
            <button className="btn small" disabled={busy || String(def) === String(t.default ?? "")} onClick={saveDefault}>{T.saveDefault}</button>
          </div>

          {t.group_by && (
            <div className="tg-levels">
              <h4>{T.groupsTitle}</h4>
              <p className="muted small">{T.groupsNote}</p>
              {levelCols.map((c) => (
                <div key={c} className="tg-level">
                  <b>{dimLabel(c)}</b>
                  <div className="tg-level-grid">
                    {groupValues(c).map((g) => (
                      <label key={g} className="tg-level-item"><span dir="auto">{g}</span>
                        <input type="number" placeholder={String(t.default ?? "")} value={grp[c]?.[g] ?? (t.levels?.[c]?.[g] ?? "")}
                          onChange={(e) => setGrp({ ...grp, [c]: { ...(grp[c] ?? {}), [g]: e.target.value } })} /></label>
                    ))}
                  </div>
                  {grp[c] && <button className="btn small primary" disabled={busy} onClick={() => saveLevels(c, grp[c])}>{T.saveChanges}</button>}
                </div>
              ))}
              <div className="row gap">
                <select value={newLevel} onChange={(e) => setNewLevel(e.target.value)}>
                  <option value="">{T.level}</option>
                  {(tmeta?.dimensions ?? []).filter((d: any) => d.column !== t.group_by && !levelCols.includes(d.column)).map((d: any) =>
                    <option key={d.column} value={d.column}>{d.label[lang]}</option>)}
                </select>
                <button className="btn small" disabled={!newLevel || busy} onClick={addLevel}>＋ {T.addLevel}</button>
              </div>
            </div>
          )}

          <h4>{T.membersTitle}</h4>
          <div className="row gap wrap">
            <input className="tg-search" placeholder={T.search} value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} />
            <label className="check"><input type="checkbox" checked={onlyMissed} onChange={(e) => { setOnlyMissed(e.target.checked); setPage(0); }} /> {T.onlyMissed}</label>
            {dirty > 0 && t.group_by && <button className="btn small primary" disabled={busy} onClick={() => saveLevels(t.group_by, own)}>{T.saveChanges} ({dirty})</button>}
          </div>
          <div className="table-wrap">
            <table className="data tg-table">
              <thead><tr><th>{dimLabel(t.group_by) || T.overall}</th>{levelCols.map((c) => <th key={c}>{dimLabel(c)}</th>)}
                <th>{T.actual}</th><th>{T.applied}</th><th>{T.status}</th>{t.group_by && <th>{T.own}</th>}</tr></thead>
              <tbody>
                {rows.slice(page * PAGE, page * PAGE + PAGE).map((x: any) => (
                  <tr key={String(x.key)} className={x.met === false ? "tg-miss" : ""}>
                    <td dir="auto">{x.key ?? T.overall}</td>
                    {levelCols.map((c) => <td key={c} dir="auto">{x.groups?.[c] ?? "—"}</td>)}
                    <td className="num"><bdi dir="ltr">{fmt(x.actual, ev.fmt, lang)}</bdi> <small className="muted">({x.n} {T.records})</small></td>
                    <td className="num"><bdi dir="ltr">{fmt(x.target, ev.fmt, lang)}</bdi> <small className="muted">{srcLabel(x.source, x)}</small></td>
                    <td className={x.met === true ? "pos" : x.met === false ? "neg" : "muted"} title={x.advice?.[lang] ?? ""}>
                      {x.met === true ? "✓" : x.met === false ? "✗" : x.judged ? "—" : T.few}
                      {x.met === false && x.advice && <div className="small tg-advice">{x.advice[lang]}</div>}</td>
                    {t.group_by && <td><input type="number" className="tg-input" value={own[x.key] ?? (ownLevel[x.key] ?? "")}
                      onChange={(e) => setOwn({ ...own, [x.key]: e.target.value })} /></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > PAGE && (
            <div className="pager">
              <button className="btn small" disabled={page === 0} onClick={() => setPage(page - 1)}>{T.prev}</button>
              <span>{page + 1} / {Math.ceil(rows.length / PAGE)}</span>
              <button className="btn small" disabled={(page + 1) * PAGE >= rows.length} onClick={() => setPage(page + 1)}>{T.next}</button>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
