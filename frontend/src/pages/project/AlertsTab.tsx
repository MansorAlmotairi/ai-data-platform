import { useEffect, useState } from "react";
import Icon from "../../components/Icon";
import { useTranslation } from "react-i18next";
import { api, Lang, Project } from "../../api";
import { Card, ErrorBox, RichText, Spinner } from "../../components/ui";

const TXT = {
  ar: {
    intro: "يفحص النظام بياناتك بعد كل تحليل وينبهك بما تغيّر أو يحتاج انتباهك، حسب نوع بياناتك.",
    refresh: "إعادة الفحص", allSeen: "تعليم الكل كمقروء", none: "لا توجد تنبيهات حالياً. ✓",
    urgent: "عاجل", warn: "انتبه", info: "للعلم", good: "فرصة", neutral: "ملاحظة", open: "عرض في اللوحة", seen: "تم الاطلاع", hide: "إخفاء",
    muteType: "تجاهل هذا النوع", muted: "أنواع متجاهلة", restore: "إعادة", new: "جديد", action: "التوصية",
    rules: "قواعدك الخاصة", rulesIntro: "أضف شرطاً بنفسك، مثل: «هامش أي منتج أقل من 10%» أو «متوسط الانتظار لأي طبيب أكثر من 45 دقيقة».",
    name: "اسم القاعدة", table: "البيانات", agg: "الحساب", column: "العمود", value: "القيمة", group: "لكل", none_: "— الإجمالي —",
    op: "الشرط", threshold: "الحد", window: "آخر (أيام)", severity: "الأهمية", add: "إضافة القاعدة", del: "حذف",
    aggs: { sum: "مجموع", avg: "متوسط", min: "أقل قيمة", max: "أعلى قيمة", count: "عدد السجلات", margin: "هامش الربح %", share: "نسبة القيمة %", sales: "المبيعات" },
    types: { metric_change: "تغيّر المؤشر الرئيسي", forecast_miss: "خروج عن التوقع", outcome_rise: "نتيجة سلبية ترتفع",
      peer_outlier: "عنصر خرج عن نظرائه", workload: "ضغط عمل", loss_items: "أصناف بخسارة", stock_reorder: "مخزون يقترب من النفاد", data_quality: "جودة البيانات", rule: "قواعدك", target: "أهدافك" },
    errorsNote: "تعذّر بعض الفحص:", allWindow: "كل الفترة",
  },
  en: {
    intro: "After every analysis the platform checks your data and tells you what changed or needs attention, for your kind of data.",
    refresh: "Check again", allSeen: "Mark all as read", none: "No alerts right now. ✓",
    urgent: "Urgent", warn: "Watch", info: "FYI", good: "Opportunity", neutral: "Note", open: "Show on dashboard", seen: "Mark as read", hide: "Hide",
    muteType: "Mute this type", muted: "Muted types", restore: "Restore", new: "New", action: "What to do",
    rules: "Your own rules", rulesIntro: "Add a condition yourself, e.g. 'margin of any product below 10%' or 'average waiting time of any doctor above 45 minutes'.",
    name: "Rule name", table: "Data", agg: "Compute", column: "Column", value: "Value", group: "For each", none_: "— overall —",
    op: "Condition", threshold: "Limit", window: "Last (days)", severity: "Severity", add: "Add rule", del: "Delete",
    aggs: { sum: "Sum", avg: "Average", min: "Minimum", max: "Maximum", count: "Number of records", margin: "Gross margin %", share: "Share of a value %", sales: "Sales" },
    types: { metric_change: "Main measure change", forecast_miss: "Outside forecast", outcome_rise: "Rising negative outcome",
      peer_outlier: "Unit far from peers", workload: "Workload", loss_items: "Items at a loss", stock_reorder: "Stock running low", data_quality: "Data quality", rule: "Your rules", target: "Your targets" },
    errorsNote: "Some checks could not run:", allWindow: "Whole period",
  },
};

export default function AlertsTab({ project, onOpen }: { project: Project; onOpen: (link: any) => void }) {
  const { i18n } = useTranslation();
  const lang = i18n.language as Lang;
  const T = TXT[lang];
  const [data, setData] = useState<any>(null);
  const [rules, setRules] = useState<any[]>([]);
  const [meta, setMeta] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [form, setForm] = useState<any>({ name: "", table: "", agg: "avg", column: "", value: "", group_by: "", op: ">", threshold: "", window_days: "", severity: "warn" });

  useEffect(() => {
    api.alerts(project.id).then(setData).catch(setError);
    api.alertRules(project.id).then(setRules).catch(() => setRules([]));
    api.exploreMeta(project.id).then((m) => { setMeta(m); if (m.tables[0]) setForm((f: any) => ({ ...f, table: m.tables[0].table })); }).catch(() => null);
  }, [project.id]);

  const state = async (action: string, id?: string, type?: string) => {
    try { setData(await api.alertState(project.id, { action, id, type })); window.dispatchEvent(new Event("alerts-changed")); } catch (e) { setError(e); }
  };
  const refresh = async () => {
    setBusy(true);
    try { setData(await api.refreshAlerts(project.id)); window.dispatchEvent(new Event("alerts-changed")); } catch (e) { setError(e); }
    setBusy(false);
  };
  const addRule = async () => {
    setError(null);
    setBusy(true);
    try {
      const body = { ...form, threshold: Number(form.threshold), window_days: form.window_days ? Number(form.window_days) : null,
        column: form.column || null, value: form.value || null, group_by: form.group_by || null };
      const r = await api.saveRule(project.id, body);
      setRules(r.rules); setData(r.alerts);
      setForm((f: any) => ({ ...f, name: "", threshold: "" }));
      window.dispatchEvent(new Event("alerts-changed"));
    } catch (e) { setError(e); }
    setBusy(false);
  };
  const delRule = async (id: string) => {
    try { const r = await api.deleteRule(project.id, id); setRules(r.rules); setData(r.alerts); } catch (e) { setError(e); }
  };

  if (!data) return error ? <ErrorBox error={error} /> : <Spinner />;
  const tmeta = meta?.tables.find((t: any) => t.table === form.table);
  const columns: string[] = tmeta ? Object.keys(Object.fromEntries([...tmeta.dimensions.map((d: any) => [d.column, 1])])) : [];

  return (
    <div className="stack">
      <div className="row between wrap">
        <p className="muted">{T.intro}</p>
        <div className="row gap">
          {data.new > 0 && <button className="btn small" onClick={() => state("seen_all")}>✓ {T.allSeen}</button>}
          <button className="btn small" disabled={busy} onClick={refresh}><Icon name="refresh" size={15} /> {T.refresh}</button>
        </div>
      </div>
      <ErrorBox error={error} />
      {data.alerts.length === 0 && <p className="muted empty">{T.none}</p>}
      <div className="stack">
        {data.alerts.map((a: any) => (
          <div key={a.id} className={`card alert-card sev-${a.severity}${a.tone === "good" ? " tone-good" : ""}${a.seen ? " seen" : ""}`}>
            <div className="row between wrap">
              <div className="row gap">
                {/* the badge says which way it goes: in our favour (opportunity), to check (note), or a problem (by severity) */}
                {a.tone === "good" || a.tone === "neutral"
                  ? <span className={`badge tone-${a.tone}`}>{(T as any)[a.tone]}</span>
                  : <span className={`badge sev-${a.severity}`}>{(T as any)[a.severity]}</span>}
                <span className="chip small">{(T.types as any)[a.type] ?? a.type}</span>
                {!a.seen && <span className="badge new">{T.new}</span>}
              </div>
            </div>
            <h4 className="alert-title"><RichText text={a.title[lang]} /></h4>
            <p><RichText text={a.text[lang]} /></p>
            {a.details?.length > 0 && (
              <ul className="alert-details">
                {a.details.map((d: any, i: number) => <li key={i}><RichText text={d[lang]} /></li>)}
              </ul>
            )}
            {a.action && <div className="alert-action"><b>{T.action}:</b> <RichText text={a.action[lang]} /></div>}
            {a.plan?.rows?.length > 0 && (
              <div className="table-wrap alert-plan">
                <table className="data">
                  <thead><tr>{a.plan.columns.map((c: any, i: number) => <th key={i}>{c[lang]}</th>)}</tr></thead>
                  <tbody>{a.plan.rows.map((row: any[], i: number) => (
                    <tr key={i}>{row.map((v: any, j: number) => (
                      <td key={j} className={j === row.length - 1 ? "alert-fix" : undefined}><RichText text={(typeof v === "string" ? v : v?.[lang]) ?? ""} /></td>
                    ))}</tr>
                  ))}</tbody>
                </table>
              </div>
            )}
            <div className="row gap wrap alert-buttons">
              {a.link && <button className="btn small primary" onClick={() => { state("seen", a.id); onOpen(a.link); }}><Icon name="dashboard" size={15} /> {T.open}</button>}
              {!a.seen && <button className="btn small" onClick={() => state("seen", a.id)}>✓ {T.seen}</button>}
              <button className="btn small ghost" onClick={() => state("dismiss", a.id)}>{T.hide}</button>
              <button className="btn small ghost" onClick={() => state("dismiss_type", undefined, a.type)}><Icon name="x" size={14} /> {T.muteType}</button>
            </div>
          </div>
        ))}
      </div>
      {data.dismissed_types.length > 0 && (
        <p className="muted small">{T.muted}: {data.dismissed_types.map((x: string) => (
          <button key={x} className="link small" onClick={() => state("restore_type", undefined, x)}>{(T.types as any)[x] ?? x} ({T.restore})</button>
        ))}</p>
      )}
      {data.errors?.length > 0 && <p className="muted small">{T.errorsNote} {data.errors.map((e: any) => e.check).join("، ")}</p>}

      <Card title={T.rules}>
        <p className="muted small">{T.rulesIntro}</p>
        {rules.length > 0 && (
          <ul className="rule-list">
            {rules.map((r) => (
              <li key={r.id}>
                <b>{r.name}</b> — <span className="muted small">{(T.aggs as any)[r.agg]} {r.column ?? ""}{r.value ? ` = ${r.value}` : ""}
                  {r.group_by ? ` · ${T.group} ${r.group_by}` : ""} {r.op} {r.threshold}{r.window_days ? ` · ${T.window} ${r.window_days}` : ""}</span>
                <button className="link small danger-text" onClick={() => delRule(r.id)}>{T.del}</button>
              </li>
            ))}
          </ul>
        )}
        {meta && meta.tables.length > 0 && (
          <div className="rule-form">
            <label className="field"><span>{T.name}</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field"><span>{T.table}</span>
              <select value={form.table} onChange={(e) => setForm({ ...form, table: e.target.value, column: "", group_by: "" })}>
                {meta.tables.map((t: any) => <option key={t.table} value={t.table}>{t.label[lang]}</option>)}
              </select></label>
            <label className="field"><span>{T.agg}</span>
              <select value={form.agg} onChange={(e) => setForm({ ...form, agg: e.target.value })}>
                {Object.entries(T.aggs).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}
              </select></label>
            {!["count", "margin"].includes(form.agg) && (
              <label className="field"><span>{T.column}</span>
                <select value={form.column} onChange={(e) => setForm({ ...form, column: e.target.value })}>
                  <option value="">—</option>
                  {(form.agg === "share" ? columns : tmeta?.numeric ?? []).map((c: string) => <option key={c} value={c}>{c}</option>)}
                </select></label>
            )}
            {form.agg === "share" && <label className="field"><span>{T.value}</span><input value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} /></label>}
            <label className="field"><span>{T.group}</span>
              <select value={form.group_by} onChange={(e) => setForm({ ...form, group_by: e.target.value })}>
                <option value="">{T.none_}</option>
                {(tmeta?.dimensions ?? []).map((d: any) => <option key={d.column} value={d.column}>{d.label[lang]}</option>)}
              </select></label>
            <label className="field"><span>{T.op}</span>
              <select value={form.op} onChange={(e) => setForm({ ...form, op: e.target.value })}>
                {[">", ">=", "<", "<="].map((o) => <option key={o} value={o}>{o}</option>)}
              </select></label>
            <label className="field"><span>{T.threshold}</span><input type="number" value={form.threshold} onChange={(e) => setForm({ ...form, threshold: e.target.value })} /></label>
            {tmeta?.date && <label className="field"><span>{T.window}</span><input type="number" min={0} placeholder={T.allWindow} value={form.window_days} onChange={(e) => setForm({ ...form, window_days: e.target.value })} /></label>}
            <label className="field"><span>{T.severity}</span>
              <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                {["urgent", "warn", "info"].map((s) => <option key={s} value={s}>{(T as any)[s]}</option>)}
              </select></label>
            <button className="btn primary" disabled={busy || !form.name || form.threshold === ""} onClick={addRule}>＋ {T.add}</button>
          </div>
        )}
      </Card>
    </div>
  );
}
