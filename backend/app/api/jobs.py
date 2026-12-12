"""Background jobs (analysis, PDF reports) run in worker threads inside the server process.

Progress messages from the agents are stored as job events; the browser receives them live
over a WebSocket (or by polling). One analysis per project at a time; while a project is being
analysed its DuckDB file is busy, so read endpoints answer 409 until it finishes.
"""

from __future__ import annotations

import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.api.store import Store, new_id, now
from app.config import get_settings
from app.engine.storage import Project
from app.llm import LLMClient
from app.llm.client import usage_project
from app.orchestrator import STEPS, run_pipeline

# share of the progress bar for each agent (their real durations are roughly in these proportions)
WEIGHTS = {"understanding": 20, "quality": 10, "analyst": 25, "forecaster": 10, "insights": 30, "advisor": 5}
ARTIFACTS_FROM = {  # files produced by each step and later (removed before a step is re-run)
    "understanding": ["profile", "semantic_model"],
    "quality": ["quality_report"],
    "analyst": ["kpi_plan", "metrics"],
    "forecaster": ["forecast"],
    "insights": ["insights", "dashboard_spec"],
    "advisor": ["advisor"],
}
STEP_NAMES = {
    "understanding": {"ar": "فهم البيانات", "en": "Understanding the data"},
    "quality": {"ar": "فحص الجودة", "en": "Checking data quality"},
    "analyst": {"ar": "حساب المؤشرات", "en": "Computing KPIs"},
    "forecaster": {"ar": "التوقعات", "en": "Forecasting"},
    "insights": {"ar": "التوصيات", "en": "Insights and recommendations"},
    "advisor": {"ar": "المستشار", "en": "Advisor"},
}


def llm_client(store: Store) -> LLMClient:
    settings = get_settings()
    model = store.setting("llm_model")
    if model:
        settings = settings.model_copy(update={"llm_model": model})
    return LLMClient(settings)


class JobRunner:
    def __init__(self, store: Store, workers: int = 2, llm_factory=None):
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self.llm_factory = llm_factory or (lambda: llm_client(store))
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def is_busy(self, pid: str) -> bool:
        with self._lock:
            return pid in self._busy

    # ------------------------------------------------------------------ analysis
    def start_analysis(self, project: Project, start_at: str = "understanding", stop_after: str = "advisor") -> dict:
        with self._lock:
            if project.id in self._busy:
                raise RuntimeError("an analysis is already running for this project")
            self._busy.add(project.id)
        job = self.store.create_job(project.id, "analysis", {"start_at": start_at, "stop_after": stop_after})
        self.store.set_project(project.id, status="analyzing", error=None)
        self.pool.submit(self._analysis, job["id"], project, start_at, stop_after)
        return job

    def _analysis(self, jid: str, project: Project, start_at: str, stop_after: str) -> None:
        steps = STEPS[STEPS.index(start_at): STEPS.index(stop_after) + 1]
        total = sum(WEIGHTS[s] for s in steps)
        base = {s: sum(WEIGHTS[x] for x in steps[: steps.index(s)]) for s in steps}
        state = {"progress": 0.0}

        def progress(step: str, message: str) -> None:
            if step not in base:
                return
            done = message.startswith("done")
            pct = 100.0 * (base[step] + (WEIGHTS[step] if done else WEIGHTS[step] * 0.1)) / total
            state["progress"] = max(state["progress"], round(pct, 1))
            self.store.add_event(jid, step, message, state["progress"])
            self.store.set_job(jid, progress=state["progress"])

        token = usage_project.set(project.id)
        llm = None
        try:
            self.store.set_job(jid, status="running")
            _clear_from(project, start_at)
            paths = sorted(p for p in project.source_dir.iterdir() if p.is_file())
            llm = self.llm_factory()
            run_pipeline(paths, project, llm=llm, progress=progress, start_at=start_at, stop_after=stop_after)
            paused = stop_after != STEPS[-1]
            self.store.set_job(jid, status="done", progress=100.0, finished_at=now(),
                               result={"paused_after": stop_after if paused else None})
            self.store.add_event(jid, "job", "paused for review" if paused else "finished", 100.0)
            self.store.set_project(project.id, status="review" if paused else "done", error=None)
        except Exception as exc:  # report the failure to the user instead of losing it in a thread
            msg = str(exc).splitlines()[0][:500] if str(exc) else type(exc).__name__
            self.store.set_job(jid, status="failed", error=msg, finished_at=now(),
                               result={"traceback": traceback.format_exc()[-4000:]})
            self.store.add_event(jid, "job", f"failed: {msg}", state["progress"])
            self.store.set_project(project.id, status="failed", error=msg)
        finally:
            usage_project.reset(token)
            if llm is not None:
                llm.close()
            with self._lock:
                self._busy.discard(project.id)

    # ------------------------------------------------------------------- reports
    def start_report(self, project: Project, lang: str, kind: str, period: tuple | None = None) -> dict:
        params = {"lang": lang, "kind": kind}
        if period:
            params.update(start=period[0].isoformat(), end=period[1].isoformat())
        job = self.store.create_job(project.id, "report", params)
        self.pool.submit(self._report, job["id"], project, lang, kind, period)
        return job

    def _report(self, jid: str, project: Project, lang: str, kind: str, period: tuple | None = None) -> None:
        import json

        from app.agents.periods import label
        from app.reports.builder import generate_report
        token = usage_project.set(project.id)
        llm = None
        try:
            self.store.set_job(jid, status="running")
            if period:  # KPIs recomputed for the period, and findings written for it
                self.store.add_event(jid, "report", "computing the period", 10.0)
                llm = self.llm_factory()
            self.store.add_event(jid, "report", "rendering", 40.0)
            pdf = generate_report(project, lang, kind, period=period, llm=llm)
            rid = new_id()
            per = json.dumps({"start": period[0].isoformat(), "end": period[1].isoformat(),
                              "label": label(*period)}, ensure_ascii=False) if period else None
            self.store.run("INSERT INTO reports (id, project_id, lang, kind, file, size, created_at, period) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           (rid, project.id, lang, kind, pdf.name, pdf.stat().st_size, now(), per))
            self.store.set_job(jid, status="done", progress=100.0, finished_at=now(), result={"report_id": rid})
            self.store.add_event(jid, "job", "finished", 100.0)
        except Exception as exc:
            msg = str(exc).splitlines()[0][:500] if str(exc) else type(exc).__name__
            self.store.set_job(jid, status="failed", error=msg, finished_at=now())
            self.store.add_event(jid, "job", f"failed: {msg}", 0.0)
        finally:
            usage_project.reset(token)
            if llm is not None:
                llm.close()


def _clear_from(project: Project, start_at: str) -> None:
    """Remove the outputs of the steps about to run (and later ones) so nothing stale survives."""
    for step in STEPS[STEPS.index(start_at):]:
        for name in ARTIFACTS_FROM[step]:
            p = project.artifact_path(name)
            if p.exists():
                p.unlink()
    for name in ("run",):
        p = project.artifact_path(name)
        if p.exists():
            p.unlink()
    if start_at == "understanding":
        for p in (project.db_path, Path(str(project.db_path) + ".wal")):
            if p.exists():
                p.unlink()  # earlier PDF reports are kept in the archive
