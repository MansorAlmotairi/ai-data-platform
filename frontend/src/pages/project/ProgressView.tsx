import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { followJob, Job, JobEvent } from "../../api";
import { Card, Ltr } from "../../components/ui";
import { agentMessage } from "../../locales/agent";

const STEPS = ["understanding", "quality", "analyst", "forecaster", "insights", "advisor"];

export default function ProgressView({ jobId, onEnd }: { jobId: string; onEnd: (job: Job) => void }) {
  const { t, i18n } = useTranslation();
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    setEvents([]);
    const stop = followJob(jobId, (e) => setEvents((x) => [...x, e]), (job) => {
      if (job.status === "failed") setFailed(job.error ?? "failed");
      onEnd(job);
    });
    return stop;
  }, [jobId, onEnd]);

  const progress = events.length ? events[events.length - 1].progress : 0;
  const first = STEPS.findIndex((s) => events.some((e) => e.step === s));
  const state = (step: string) => {
    const evs = events.filter((e) => e.step === step);
    if (first > 0 && STEPS.indexOf(step) < first) return "done"; // ran in an earlier job (e.g. before the review)
    if (evs.some((e) => e.message.startsWith("done"))) return "done";
    return evs.length ? "running" : "pending";
  };
  const current = [...events].reverse().find((e) => STEPS.includes(e.step));

  return (
    <Card title={t("progress.title")}>
      <div className="progress-big">
        <div className="bar"><div style={{ width: `${progress}%` }} /></div>
        <Ltr>{Math.round(progress)}%</Ltr>
      </div>
      <ol className="steps">
        {STEPS.map((s) => {
          const st = state(s);
          return (
            <li key={s} className={`step ${st}`}>
              <span className="dot" aria-hidden>{st === "done" ? "✓" : st === "running" ? <span className="spinner small" /> : ""}</span>
              <div>
                <b>{t(`steps.${s}`)}</b>
                <div className="muted small">{t(`steps.${s}_desc`)}</div>
                {st === "running" && current?.step === s && <div className="small live">{agentMessage(current.message, i18n.language)}</div>}
              </div>
            </li>
          );
        })}
      </ol>
      {failed && <div className="alert danger">{failed}</div>}
      <p className="muted small">{t("progress.note")}</p>
    </Card>
  );
}
