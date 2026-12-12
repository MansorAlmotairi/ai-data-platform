import { useEffect, useState } from "react";
import Icon from "../components/Icon";
import { useTranslation } from "react-i18next";
import { api } from "../api";
import { Card, DataTable, ErrorBox, Ltr, Spinner } from "../components/ui";

export default function SettingsPage() {
  const { t, i18n } = useTranslation();
  const [s, setS] = useState<any>(null);
  const [usage, setUsage] = useState<any>(null);
  const [model, setModel] = useState("");
  const [test, setTest] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const [fb, setFb] = useState<any[] | null>(null);
  useEffect(() => {
    api.settings().then((x) => { setS(x); setModel(x.llm_model); }).catch(setError);
    api.usage().then(setUsage).catch(setError);
    api.feedbackList("down").then(setFb).catch(() => setFb([]));
  }, []);
  async function mark(mid: number, status: string) {
    await api.feedbackStatus(mid, status);
    setFb((x) => (x ?? []).map((f) => (f.message_id === mid ? { ...f, status } : f)));
  }

  async function save() {
    setBusy(true);
    try { const x = await api.saveSettings(model); setS(x); setModel(x.llm_model); setTest(null); } catch (e) { setError(e); }
    setBusy(false);
  }
  async function runTest() {
    setBusy(true);
    setTest(null);
    try { setTest(await api.testLLM()); } catch (e) { setError(e); }
    setBusy(false);
  }

  const usd = (v: number) => `$${v.toFixed(4)}`;
  const n = (v: number) => v.toLocaleString(i18n.language === "ar" ? "ar-u-nu-latn" : "en");
  return (
    <div className="stack">
      <h1>{t("settings.title")}</h1>
      <ErrorBox error={error} />
      <Card title={t("settings.language")}>
        <div className="segmented">
          <button className={i18n.language === "ar" ? "active" : ""} onClick={() => i18n.changeLanguage("ar")}>العربية</button>
          <button className={i18n.language === "en" ? "active" : ""} onClick={() => i18n.changeLanguage("en")}>English</button>
        </div>
      </Card>
      <Card title={t("settings.model")}>
        {!s ? <Spinner /> : (
          <>
            <div className="row gap wrap">
              <input dir="ltr" className="grow" value={model} onChange={(e) => setModel(e.target.value)} />
              <button className="btn primary" disabled={busy || model === s.llm_model} onClick={save}>{t("settings.save")}</button>
              <button className="btn" disabled={busy} onClick={() => { setModel(s.llm_model_default); }}>{t("settings.default")}</button>
              <button className="btn" disabled={busy} onClick={runTest}>{t("settings.test")}</button>
            </div>
            <p className="muted small">
              {t("settings.provider")}: <Ltr>{s.llm_base_url}</Ltr> · {t("settings.key")}: {s.llm_key_configured ? <Ltr>{s.llm_key_hint}</Ltr> : <b className="danger-text">{t("settings.noKey")}</b>}
              <br />{t("settings.fallbacks")}: <Ltr>{s.llm_fallback_models.join(", ")}</Ltr>
            </p>
            {test && (test.ok
              ? <div className="alert ok">✓ {t("settings.testOk")} <Ltr>{test.model} · {test.latency_s}s</Ltr></div>
              : <div className="alert danger">{t("settings.testFail")}: {test.error}</div>)}
          </>
        )}
      </Card>
      <Card title={t("settings.feedback")}>
        <p className="muted small">{t("settings.feedbackIntro")}</p>
        {!fb ? <Spinner /> : fb.length === 0 ? <p className="muted">{t("settings.noFeedback")}</p> : (
          <div className="stack">
            {fb.map((f) => (
              <div key={f.message_id} className={`card fb-item st-${f.status}`}>
                <div className="row between wrap">
                  <b dir="auto">❓ {f.question}</b>
                  <span className="muted small">{f.project_name} · <Ltr>{f.updated_at.slice(0, 16).replace("T", " ")}</Ltr></span>
                </div>
                <div className="fb-answer" dir="auto">{f.answer_text}</div>
                {f.comment && <div className="fb-comment" dir="auto"><Icon name="chat" size={14} /> {f.comment}</div>}
                <div className="row gap">
                  <span className={`badge st-${f.status}`}>{t(`settings.fbStatus.${f.status}`)}</span>
                  {f.status !== "fixed" && <button className="btn small" onClick={() => mark(f.message_id, "fixed")}>✓ {t("settings.fbStatus.fixed")}</button>}
                  {f.status !== "not_a_bug" && <button className="btn small ghost" onClick={() => mark(f.message_id, "not_a_bug")}>{t("settings.fbStatus.not_a_bug")}</button>}
                  {f.status !== "open" && <button className="btn small ghost" onClick={() => mark(f.message_id, "open")}>{t("settings.fbStatus.open")}</button>}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
      <Card title={t("settings.usage")}>
        {!usage ? <Spinner /> : (
          <div className="stack">
            <div className="grid cards">
              <div className="card kpi"><div className="kpi-name">{t("settings.totalCost")}</div><div className="kpi-value"><Ltr>{usd(usage.total.cost_usd)}</Ltr></div></div>
              <div className="card kpi"><div className="kpi-name">{t("settings.calls")}</div><div className="kpi-value"><Ltr>{n(usage.total.calls)}</Ltr></div></div>
              <div className="card kpi"><div className="kpi-name">{t("settings.tokens")}</div><div className="kpi-value"><Ltr>{n(usage.total.prompt_tokens + usage.total.completion_tokens)}</Ltr></div></div>
            </div>
            <h4>{t("settings.byProject")}</h4>
            <DataTable columns={[t("settings.project"), t("settings.calls"), t("settings.cost")]}
              rows={usage.by_project.map((p: any) => [p.name ?? (p.project_id ? p.project_id : t("settings.other")), n(p.calls), usd(p.cost_usd)])} />
            <h4>{t("settings.byPurpose")}</h4>
            <DataTable columns={[t("settings.purpose"), t("settings.calls"), t("settings.cost")]}
              rows={Object.entries(usage.by_purpose).map(([k, v]: [string, any]) => [t(`purpose.${k}`, { defaultValue: k }), n(v.calls), usd(v.cost_usd)])} />
          </div>
        )}
      </Card>
    </div>
  );
}
