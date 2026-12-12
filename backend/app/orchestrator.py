"""The orchestrator (plain code, not an AI agent): runs the agents in order and reports progress."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from app.agents.analyst import run_analyst
from app.agents.forecaster import run_forecaster
from app.agents.insights import generate_insights
from app.agents.quality import run_quality
from app.agents.understanding import run_understanding
from app.engine.storage import Project, create_project
from app.llm import LLMClient

Progress = Callable[[str, str], None]
STEPS = ("understanding", "quality", "analyst", "forecaster", "insights", "advisor")


def run_pipeline(paths: list[Path], project: Project | None = None, llm: LLMClient | None = None,
                 progress: Progress | None = None, start_at: str = "understanding",
                 stop_after: str = "advisor") -> Project:
    """Run the agents in order. `start_at` / `stop_after` allow pausing after understanding so the
    user can review and correct it, then continuing from quality with the corrected model."""
    if start_at not in STEPS or stop_after not in STEPS or STEPS.index(start_at) > STEPS.index(stop_after):
        raise ValueError(f"invalid steps {start_at}..{stop_after}")
    selected = STEPS[STEPS.index(start_at): STEPS.index(stop_after) + 1]
    project = project or create_project()
    say = progress or (lambda step, msg: None)
    own_llm = llm is None
    llm = llm or LLMClient()
    timings = {}
    try:
        for step, fn in (
            ("understanding", lambda: run_understanding(project, paths, llm, say)),
            ("quality", lambda: run_quality(project, say)),
            ("analyst", lambda: run_analyst(project, llm, say)),
            ("forecaster", lambda: run_forecaster(project, say)),
            ("insights", lambda: generate_insights(project, llm, say)),
            ("advisor", lambda: _advise(project, say)),
        ):
            if step not in selected:
                continue
            t0 = time.perf_counter()
            say(step, "started")
            fn()
            timings[step] = round(time.perf_counter() - t0, 2)
            say(step, f"done in {timings[step]}s")
        status = "done" if stop_after == STEPS[-1] else f"paused_after_{stop_after}"
        project.save("run", {"status": status, "timings_s": timings, "files": [str(p) for p in paths]})
    except Exception as exc:
        project.save("run", {"status": "failed", "error": str(exc), "timings_s": timings})
        raise
    finally:
        if own_llm:
            llm.close()
    return project


def _advise(project: Project, say) -> None:
    """Advisor recommendations (pure computation, no LLM). Never fails the analysis."""
    from app.advisor.runner import advise
    try:
        say("advisor", "looking for opportunities and risks")
        advise(project, say)
    except Exception as exc:  # the analysis is complete even if the advisor cannot run on this data
        project.save("advisor", {"cards": [], "skipped": [{"tool": "advisor", "error": str(exc)[:300]}]})
    try:
        from app.alerts import compute_alerts
        say("advisor", "checking alerts")
        compute_alerts(project)
    except Exception as exc:  # alerts are a bonus; the analysis is complete without them
        project.save("alerts", {"generated": None, "alerts": [], "errors": [{"check": "alerts", "error": str(exc)[:300]}]})
