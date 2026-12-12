"""REST + WebSocket API (all under /api)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from collections import defaultdict
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.api.jobs import STEP_NAMES, JobRunner
from app.api.store import Store, new_id, now
from app.config import get_settings
from app.engine.db import clean_view, qi, raw_table, safe_conn
from app.engine.metric_spec import norm
from app.engine.storage import Project, create_project, open_project
from app.llm.client import usage_project

router = APIRouter(prefix="/api")

ALLOWED_EXT = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
MAX_CHUNK = 32 * 1024 * 1024
ARTIFACTS = {"advisor", "profile", "semantic_model", "quality_report", "kpi_plan", "metrics", "forecast", "insights",
             "dashboard_spec", "run"}
_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_MODEL = re.compile(r"^[\w~./:@-]{1,120}$")


def store(request: Request) -> Store:
    return request.app.state.store


def runner(request: Request) -> JobRunner:
    return request.app.state.runner


# ------------------------------------------------------------------- helpers


def _project(pid: str, st: Store) -> tuple[dict, Project]:
    row = st.project(pid) if _ID.match(pid) else None
    if not row:
        raise HTTPException(404, "project not found")
    return row, open_project(pid)


def _ready(pid: str, st: Store, rn: JobRunner, need: str = "done") -> tuple[dict, Project]:
    """The project's data can be read (not being analysed, and analysed far enough)."""
    row, p = _project(pid, st)
    if rn.is_busy(pid) or row["status"] == "analyzing":
        raise HTTPException(409, "the project is being analysed; try again when it finishes")
    if need == "done" and row["status"] != "done":
        raise HTTPException(409, f"the analysis is not complete (status: {row['status']})")
    if need == "understood" and not p.has("semantic_model"):
        raise HTTPException(409, "the data has not been read yet")
    return row, p


def _project_view(row: dict, st: Store) -> dict:
    files = [f for f in st.files(row["id"]) if f["status"] == "complete"]
    jobs = st.jobs(row["id"])
    last = next((j for j in jobs if j["kind"] == "analysis"), None)
    out = dict(row, files=[{k: f[k] for k in ("id", "filename", "size", "created_at")} for f in files],
               last_analysis=_job_view(last) if last else None)
    p = open_project(row["id"])
    if p.has("semantic_model") and row["status"] != "analyzing":
        sem = p.load("semantic_model")
        out["domain"] = sem["domain"]
        out["summary"] = sem["summary"]
    return out


def _job_view(job: dict) -> dict:
    return {k: job[k] for k in ("id", "project_id", "kind", "status", "progress", "params", "result", "error",
                                "created_at", "finished_at") if k in job} | (
        {"result": {k: v for k, v in (job.get("result") or {}).items() if k != "traceback"}} if job.get("result") else {})


def _safe_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    base = re.sub(r"[^\w.\- ()؀-ۿ]", "_", base).strip(" .")
    return base[:120] or "file"


# ------------------------------------------------------------------- system


@router.get("/health")
def health():
    return {"status": "ok", "time": now()}


class SettingsIn(BaseModel):
    llm_model: str | None = None  # None / "" -> back to the default from .env


@router.get("/settings")
def get_app_settings(st: Store = Depends(store)):
    s = get_settings()
    key = s.llm_api_key
    return {
        "llm_model": st.setting("llm_model") or s.llm_model,
        "llm_model_default": s.llm_model,
        "llm_fallback_models": s.fallback_models,
        "llm_base_url": s.llm_base_url,
        "llm_key_configured": bool(key),
        "llm_key_hint": (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("set" if key else None),
        "languages": ["ar", "en"],
    }


@router.put("/settings")
def put_app_settings(body: SettingsIn, st: Store = Depends(store)):
    model = (body.llm_model or "").strip()
    if model and not _MODEL.match(model):
        raise HTTPException(422, "invalid model name")
    st.set_setting("llm_model", model or None)
    return get_app_settings(st)


@router.post("/settings/test")
def test_llm(st: Store = Depends(store)):
    from app.api.jobs import llm_client
    t0 = time.perf_counter()
    try:
        llm = llm_client(st)
        try:
            resp = llm.chat([{"role": "user", "content": "Reply with the single word: ok"}], max_tokens=200,
                            purpose="settings_test")
        finally:
            llm.close()
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}
    return {"ok": True, "model": resp.model, "latency_s": round(time.perf_counter() - t0, 2)}


@router.get("/usage")
def usage(project_id: str | None = None, st: Store = Depends(store)):
    path = get_settings().usage_log_path
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    if project_id:
        rows = [r for r in rows if r.get("project_id") == project_id]
    names = {p["id"]: p["name"] for p in st.projects()}

    def agg(key):
        out = defaultdict(lambda: {"calls": 0, "cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0})
        for r in rows:
            a = out[key(r)]
            a["calls"] += 1
            a["cost_usd"] += float(r.get("cost_usd") or 0)
            a["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
            a["completion_tokens"] += int(r.get("completion_tokens") or 0)
        return out

    total = agg(lambda r: "all").get("all", {"calls": 0, "cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0})
    by_project = [{"project_id": k, "name": names.get(k), **v} for k, v in agg(lambda r: r.get("project_id")).items()]
    return {
        "total": total,
        "by_project": sorted(by_project, key=lambda x: -x["cost_usd"]),
        "by_purpose": dict(sorted(agg(lambda r: r.get("purpose")).items(), key=lambda kv: -kv[1]["cost_usd"])),
        "by_model": dict(agg(lambda r: r.get("model"))),
        "by_day": dict(sorted(agg(lambda r: (r.get("ts") or "")[:10]).items())),
    }


# ------------------------------------------------------------------- projects


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.get("/projects")
def list_projects(st: Store = Depends(store)):
    return [_project_view(p, st) for p in st.projects()]


@router.post("/projects", status_code=201)
def new_project(body: ProjectIn, st: Store = Depends(store)):
    p = create_project()
    return _project_view(st.create_project(p.id, body.name.strip()), st)


@router.get("/projects/{pid}")
def get_project(pid: str, st: Store = Depends(store)):
    row, _ = _project(pid, st)
    return _project_view(row, st)


@router.patch("/projects/{pid}")
def rename_project(pid: str, body: ProjectIn, st: Store = Depends(store)):
    _project(pid, st)
    st.set_project(pid, name=body.name.strip())
    return get_project(pid, st)


@router.delete("/projects/{pid}", status_code=204)
def delete_project(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    _, p = _project(pid, st)
    if rn.is_busy(pid):
        raise HTTPException(409, "the project is being analysed")
    st.delete_project(pid)
    shutil.rmtree(p.root, ignore_errors=True)


# ------------------------------------------------------------- chunked upload


class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)


def _upload(fid: str, st: Store) -> dict:
    f = st.one("SELECT * FROM files WHERE id = ?", (fid,)) if _ID.match(fid) else None
    if not f:
        raise HTTPException(404, "upload not found")
    return f


def _partial(p: Project, fid: str) -> Path:
    return p.root / "uploads" / f"{fid}.part"


@router.post("/projects/{pid}/uploads", status_code=201)
def start_upload(pid: str, body: UploadIn, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    row, p = _project(pid, st)
    if rn.is_busy(pid):
        raise HTTPException(409, "the project is being analysed")
    name = _safe_filename(body.filename)
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(415, f"unsupported file type {ext or '(none)'}; allowed: {', '.join(sorted(ALLOWED_EXT))}")
    fid = new_id()
    _partial(p, fid).parent.mkdir(exist_ok=True)
    _partial(p, fid).write_bytes(b"")
    st.run("INSERT INTO files VALUES (?,?,?,?,?,?,?,?)", (fid, pid, name, None, body.size, 0, "uploading", now()))
    return {"id": fid, "filename": name, "size": body.size, "received": 0, "chunk_size": 8 * 1024 * 1024}


@router.get("/uploads/{fid}")
def upload_status(fid: str, st: Store = Depends(store)):
    f = _upload(fid, st)
    return {k: f[k] for k in ("id", "filename", "size", "received", "status")}


@router.put("/uploads/{fid}")
async def upload_chunk(fid: str, request: Request, offset: int = Query(ge=0), st: Store = Depends(store)):
    f = _upload(fid, st)
    if f["status"] != "uploading":
        raise HTTPException(409, "upload already completed")
    if offset != f["received"]:  # the client resumes from GET /uploads/{id}.received
        raise HTTPException(409, f"expected offset {f['received']}")
    p = open_project(f["project_id"])
    path = _partial(p, fid)
    written = 0
    with path.open("r+b") as out:
        out.seek(offset)
        async for chunk in request.stream():
            written += len(chunk)
            if written > MAX_CHUNK or offset + written > f["size"]:
                out.truncate(offset)
                raise HTTPException(413, "chunk too large or beyond the declared file size")
            out.write(chunk)
    st.run("UPDATE files SET received = ? WHERE id = ?", (offset + written, fid))
    return {"id": fid, "received": offset + written, "size": f["size"]}


@router.post("/uploads/{fid}/complete")
def complete_upload(fid: str, st: Store = Depends(store)):
    f = _upload(fid, st)
    if f["status"] == "complete":
        return {k: f[k] for k in ("id", "filename", "size", "status")}
    if f["received"] != f["size"]:
        raise HTTPException(409, f"received {f['received']} of {f['size']} bytes")
    p = open_project(f["project_id"])
    target = p.source_dir / f["filename"]
    i = 1
    while target.exists():
        target = p.source_dir / f"{Path(f['filename']).stem} ({i}){Path(f['filename']).suffix}"
        i += 1
    os.replace(_partial(p, fid), target)
    st.run("UPDATE files SET status = 'complete', stored_name = ? WHERE id = ?", (target.name, fid))
    row = st.project(f["project_id"])
    if row["status"] == "new":
        st.set_project(row["id"], status="ready")
    return {"id": fid, "filename": target.name, "size": f["size"], "status": "complete"}


@router.delete("/projects/{pid}/files/{fid}", status_code=204)
def delete_file(pid: str, fid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    _, p = _project(pid, st)
    f = _upload(fid, st)
    if f["project_id"] != pid:
        raise HTTPException(404, "file not found")
    if rn.is_busy(pid):
        raise HTTPException(409, "the project is being analysed")
    for path in (_partial(p, fid), p.source_dir / (f["stored_name"] or "\0")):
        if path.name != "\0" and path.exists():
            path.unlink()
    st.run("DELETE FROM files WHERE id = ?", (fid,))
    if not [x for x in st.files(pid) if x["status"] == "complete"]:
        st.set_project(pid, status="new")


# ------------------------------------------------------------------- analysis


class AnalyzeIn(BaseModel):
    review: bool = False  # stop after understanding so the user can check and correct it


@router.post("/projects/{pid}/analyze", status_code=202)
def analyze(pid: str, body: AnalyzeIn = Body(default_factory=AnalyzeIn), st: Store = Depends(store),
            rn: JobRunner = Depends(runner)):
    row, p = _project(pid, st)
    if rn.is_busy(pid):
        raise HTTPException(409, "an analysis is already running")
    if not any(x.is_file() for x in p.source_dir.iterdir()):
        raise HTTPException(400, "upload at least one CSV or Excel file first")
    job = rn.start_analysis(p, "understanding", "understanding" if body.review else "advisor")
    return _job_view(job)


@router.post("/projects/{pid}/continue", status_code=202)
def continue_analysis(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Run quality checks and everything after them with the (possibly corrected) understanding."""
    row, p = _ready(pid, st, rn, need="understood")
    return _job_view(rn.start_analysis(p, "quality", "advisor"))


@router.put("/projects/{pid}/semantic")
def correct_semantic(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """The user's corrections to the understanding (domain, column roles and names, rules).
    Validated against the real data; the analysis must then be continued to apply them."""
    from app.agents.understanding import DOMAINS, validate_semantic
    row, p = _ready(pid, st, rn, need="understood")
    if body.get("domain") is not None and body["domain"] not in DOMAINS:
        raise HTTPException(422, f"domain must be one of {DOMAINS}")
    old = p.load("semantic_model")
    fixed = validate_semantic(body, p.load("profile"))
    if body.get("domain") and body["domain"] != old["domain"]:
        fixed["domain_confidence"] = 1.0
    fixed["corrected_by_user"] = True
    fixed["detected_domain"] = old.get("detected_domain") or (old["domain"] if not old.get("corrected_by_user") else None)
    p.save("semantic_model", fixed)
    st.set_project(pid, status="review")
    return fixed


@router.get("/jobs/{jid}")
def get_job(jid: str, after: int = 0, st: Store = Depends(store)):
    job = st.job(jid) if _ID.match(jid) else None
    if not job:
        raise HTTPException(404, "job not found")
    return dict(_job_view(job), events=[_event_view(e) for e in st.events(jid, after)])


def _event_view(e: dict) -> dict:
    out = {k: e[k] for k in ("id", "ts", "step", "message", "progress")}
    if e["step"] in STEP_NAMES:
        out["step_name"] = STEP_NAMES[e["step"]]
    return out


@router.websocket("/jobs/{jid}/ws")
async def job_events_ws(websocket: WebSocket, jid: str):
    st: Store = websocket.app.state.store
    await websocket.accept()
    if not _ID.match(jid) or not st.job(jid):
        await websocket.send_json({"type": "error", "error": "job not found"})
        await websocket.close()
        return
    last = 0
    try:
        while True:
            for e in st.events(jid, last):
                last = e["id"]
                await websocket.send_json({"type": "event", **_event_view(e)})
            job = st.job(jid)
            if job["status"] in ("done", "failed"):
                await websocket.send_json({"type": "end", "job": _job_view(job)})
                break
            await asyncio.sleep(0.3)
        await websocket.close()
    except WebSocketDisconnect:
        pass


@router.get("/projects/{pid}/jobs")
def project_jobs(pid: str, st: Store = Depends(store)):
    _project(pid, st)
    return [_job_view(j) for j in st.jobs(pid)]


# ------------------------------------------------------------------- results


@router.get("/projects/{pid}/artifacts/{name}")
def artifact(pid: str, name: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    if name not in ARTIFACTS:
        raise HTTPException(404, "unknown artifact")
    _, p = _ready(pid, st, rn, need="any")
    if not p.has(name):
        raise HTTPException(404, f"{name} is not available yet")
    return p.load(name)


def _period(start: str | None, end: str | None):
    from app.agents.periodview import PeriodError, parse_period
    try:
        return parse_period(start, end)
    except PeriodError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/projects/{pid}/periods")
def periods(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Years, quarters and months that have data (for the period picker)."""
    from app.agents.periodview import available_periods
    _, p = _ready(pid, st, rn)
    return available_periods(p)


@router.get("/projects/{pid}/dashboard")
def dashboard(pid: str, lang: Literal["ar", "en"] = "ar", start: str | None = None, end: str | None = None,
              st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Everything the dashboard page shows: cards, ECharts options, forecasts, insights, quality.
    With start/end, the KPIs are recomputed and verified for that period (texts are for all data and are left out)."""
    from app.reports.builder import build_context
    _, p = _ready(pid, st, rn)
    ctx = build_context(p, lang, "full", period=_period(start, end))
    ctx.pop("vendor", None)
    ctx["dir"] = "rtl" if lang == "ar" else "ltr"
    return ctx


@router.get("/projects/{pid}/explore/meta")
def explore_meta(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Tables that can be explored, with their dimensions (filters) and measures (KPIs)."""
    from app.engine.explore import meta
    _, p = _ready(pid, st, rn)
    return meta(p)


@router.get("/projects/{pid}/explore/values")
def explore_values(pid: str, table: str, column: str, q: str = "", st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Values of one column for a filter list (most frequent first; `q` searches inside)."""
    from app.engine.explore import ExploreError, values
    _, p = _ready(pid, st, rn)
    try:
        return values(p, table, column, q)
    except ExploreError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/projects/{pid}/explore")
def explore_query(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """KPIs with comparisons, trend, breakdowns and heat map for a set of filters - computed live and checked."""
    from app.engine.explore import ExploreError, explore
    _, p = _ready(pid, st, rn)
    try:
        return explore(p, body.get("table"), filters=body.get("filters") or {}, start=body.get("start"), end=body.get("end"),
                       grain=body.get("grain"), measure=body.get("measure") or "value", dims=body.get("dims"))
    except ExploreError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/projects/{pid}/views")
def list_views(pid: str, st: Store = Depends(store)):
    """Saved dashboard views (a name + table, period, filters, page)."""
    _, p = _project(pid, st)
    return p.load("dashboard_views") if p.has("dashboard_views") else []


@router.post("/projects/{pid}/views")
def save_view(pid: str, body: dict = Body(...), st: Store = Depends(store)):
    _, p = _project(pid, st)
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        raise HTTPException(422, "name is required")
    view = {k: body.get(k) for k in ("table", "page", "preset", "range", "filters", "grain")}
    views = [v for v in (p.load("dashboard_views") if p.has("dashboard_views") else []) if v["name"] != name]
    views.append({"name": name, **view})
    p.save("dashboard_views", views[-50:])
    return views[-50:]


@router.delete("/projects/{pid}/views/{name}")
def delete_view(pid: str, name: str, st: Store = Depends(store)):
    _, p = _project(pid, st)
    views = [v for v in (p.load("dashboard_views") if p.has("dashboard_views") else []) if v["name"] != name]
    p.save("dashboard_views", views)
    return views


def _view_args(body: dict) -> dict:
    flt = body.get("filters") or {}
    if isinstance(flt, str):
        try:
            flt = json.loads(flt)
        except ValueError:
            raise HTTPException(422, "filters must be JSON") from None
    return {"table": body.get("table"), "filters": flt, "start": body.get("start") or None, "end": body.get("end") or None,
            "lang": body.get("lang") if body.get("lang") in ("ar", "en") else "ar", "grain": body.get("grain") or None}


@router.post("/projects/{pid}/explore/export.html")
def export_view_html(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """The dashboard exactly as it is filtered on screen, as one self-contained interactive HTML file."""
    from app.engine.explore import ExploreError
    from app.reports.view_export import render_view_html
    row, p = _ready(pid, st, rn)
    a = _view_args(body)
    try:
        page = render_view_html(p, row["name"], **a)
    except ExploreError as exc:
        raise HTTPException(422, str(exc)) from None
    safe = re.sub(r"[^\w\-]+", "_", row["name"], flags=re.ASCII).strip("_") or "dashboard"
    return Response(page, media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{safe}_view_{a["lang"]}.html"'})


@router.post("/projects/{pid}/explore/report.pdf")
def export_view_pdf(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """The analytical PDF report of the dashboard view (same table, period and filters): written findings, every
    indicator, trend, breakdowns, rates, time patterns, recommendations, targets, alerts and data quality."""
    from app.engine.explore import ExploreError
    from app.reports.analytic import render_report_pdf
    row, p = _ready(pid, st, rn)
    try:
        pdf = render_report_pdf(p, row["name"], **_view_args(body))
    except ExploreError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    safe = re.sub(r"[^\w\-]+", "_", row["name"], flags=re.ASCII).strip("_") or "report"
    return Response(pdf.read_bytes(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{safe}_report.pdf"'})


@router.get("/projects/{pid}/export/html")
def export_html(pid: str, lang: Literal["ar", "en"] = "ar", start: str | None = None, end: str | None = None,
                st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """The dashboard as one self-contained interactive HTML file (download)."""
    from app.reports.builder import render_dashboard_html
    row, p = _ready(pid, st, rn)
    per = _period(start, end)
    html = render_dashboard_html(p, lang, per)
    safe = re.sub(r"[^\w\-]+", "_", row["name"], flags=re.ASCII).strip("_") or "dashboard"
    name = f"{safe}_{lang}" + (f"_{per[0]}_{per[1]}" if per else "") + ".html"
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/projects/{pid}/tables")
def tables(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    _, p = _ready(pid, st, rn, need="understood")
    sem = p.load("semantic_model")
    return [{"name": t["name"], "rows": t["rows"], "description": t["description"],
             "columns": [{k: c[k] for k in ("name", "type", "role", "display_name")} for c in t["columns"]]}
            for t in sem["tables"]]


@router.get("/projects/{pid}/tables/{table}/rows")
def table_rows(pid: str, table: str, view: Literal["clean", "typed", "raw", "excluded"] = "clean",
               issue: str | None = None, limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0),
               st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Browse the data: cleaned rows, original text rows, rows excluded for critical errors,
    or the rows behind one quality issue (?issue=<issue id>)."""
    _, p = _ready(pid, st, rn, need="understood")
    names = [t["name"] for t in p.load("semantic_model")["tables"]]
    if table not in names:
        raise HTTPException(404, "unknown table")
    has_quality = p.has("quality_report")
    if (view in ("clean", "excluded") or issue) and not has_quality:
        raise HTTPException(409, "quality checks have not run yet")
    src = {"clean": clean_view(table), "typed": table, "raw": raw_table(table), "excluded": table}[view]
    where, args = [], []
    if view == "excluded":
        where.append("__row_id IN (SELECT __row_id FROM __excluded WHERE table_name = ?)")
        args.append(table)
    if issue:
        where.append("__row_id IN (SELECT __row_id FROM __issue_rows WHERE table_name = ? AND issue_id = ?)")
        args += [table, issue]
    w = (" WHERE " + " AND ".join(where)) if where else ""
    with safe_conn(p) as con:
        total = con.execute(f"SELECT count(*) FROM {qi(src)}{w}", args).fetchone()[0]
        cur = con.execute(f"SELECT * FROM {qi(src)}{w} ORDER BY __row_id LIMIT {limit} OFFSET {offset}", args)
        cols = [d[0] for d in cur.description]
        rows = [[norm(v) for v in r] for r in cur.fetchall()]
    return {"table": table, "view": view, "columns": cols, "rows": rows, "total": total, "limit": limit, "offset": offset}


# ----------------------------------------------------------------------- chat

_chat_ctx: dict[str, tuple[float, dict]] = {}


def _chat_context(p: Project) -> dict:
    from app.agents.chat import build_context
    stamp = p.artifact_path("metrics").stat().st_mtime + p.artifact_path("semantic_model").stat().st_mtime
    hit = _chat_ctx.get(p.id)
    if not hit or hit[0] != stamp:
        _chat_ctx[p.id] = (stamp, build_context(p))
    return _chat_ctx[p.id][1]


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


def _conversation(pid: str, cid: str, st: Store) -> dict:
    c = st.conversation(cid) if _ID.match(cid) else None
    if not c or c["project_id"] != pid:
        raise HTTPException(404, "conversation not found")
    return c


@router.get("/projects/{pid}/conversations")
def list_conversations(pid: str, st: Store = Depends(store)):
    _project(pid, st)
    return st.conversations(pid)


@router.post("/projects/{pid}/conversations", status_code=201)
def new_conversation(pid: str, body: ConversationIn = Body(default_factory=ConversationIn), st: Store = Depends(store)):
    _project(pid, st)
    return st.create_conversation(pid, body.title)


@router.get("/projects/{pid}/conversations/{cid}")
def get_conversation(pid: str, cid: str, st: Store = Depends(store)):
    c = _conversation(pid, cid, st)
    fb = st.message_feedback(cid)
    return dict(c, messages=[dict(m, feedback=fb.get(m["id"])) for m in st.messages(cid)])


@router.delete("/projects/{pid}/conversations/{cid}", status_code=204)
def delete_conversation(pid: str, cid: str, st: Store = Depends(store)):
    _conversation(pid, cid, st)
    st.delete_conversation(cid)


@router.post("/projects/{pid}/conversations/{cid}/messages")
def ask(pid: str, cid: str, body: QuestionIn, request: Request, st: Store = Depends(store),
        rn: JobRunner = Depends(runner)):
    from app.agents.chat import answer_question
    _conversation(pid, cid, st)
    _, p = _ready(pid, st, rn)
    history = [{"question": m["question"], "plan": m["answer"].get("plan")} for m in st.messages(cid)][-4:]
    token = usage_project.set(pid)
    llm = request.app.state.llm_factory()
    try:
        answer = answer_question(p, body.question.strip(), history=history, llm=llm, ctx=_chat_context(p))
    finally:
        usage_project.reset(token)
        llm.close()
    return st.add_message(cid, body.question.strip(), answer)


class FeedbackIn(BaseModel):
    verdict: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/projects/{pid}/conversations/{cid}/messages/{mid}/feedback")
def message_feedback(pid: str, cid: str, mid: int, body: FeedbackIn, st: Store = Depends(store)):
    """A user's verdict on one answer (and, for a wrong one, what was wrong) - reviewed later and turned into tests."""
    _conversation(pid, cid, st)
    if not any(m["id"] == mid for m in st.messages(cid)):
        raise HTTPException(404, "message not found")
    return st.set_feedback(pid, mid, body.verdict, (body.comment or "").strip() or None)


@router.get("/feedback")
def all_feedback(verdict: Literal["up", "down"] | None = None, project_id: str | None = None, st: Store = Depends(store)):
    """Rated answers across projects (newest first): the question, the answer given and the user's comment."""
    out = []
    for f in st.feedback_list(project_id, verdict):
        a = f.pop("answer") or {}
        out.append(dict(f, answer_text=a.get("text", ""), answer_type=a.get("type"),
                        plan=a.get("plan"), queries=a.get("queries", [])))
    return out


@router.patch("/feedback/{mid}")
def feedback_status(mid: int, body: dict = Body(...), st: Store = Depends(store)):
    status = body.get("status")
    if status not in ("open", "fixed", "not_a_bug"):
        raise HTTPException(422, "status must be open, fixed or not_a_bug")
    st.set_feedback_status(mid, status)
    return {"ok": True}


# --------------------------------------------------------------------- alerts


@router.get("/projects/{pid}/alerts")
def project_alerts(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.alerts import load_alerts
    _, p = _ready(pid, st, rn)
    return load_alerts(p)


@router.post("/projects/{pid}/alerts/refresh")
def refresh_alerts(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.alerts import compute_alerts, load_alerts
    _, p = _ready(pid, st, rn)
    compute_alerts(p)
    return load_alerts(p)


@router.post("/projects/{pid}/alerts/state")
def alerts_state(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.alerts import update_state
    _, p = _ready(pid, st, rn)
    try:
        return update_state(p, body.get("action"), body.get("id"), body.get("type"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/alerts/summary")
def alerts_summary(st: Store = Depends(store)):
    """New alerts per project (for the bell)."""
    from app.alerts import load_alerts
    from app.engine.storage import open_project
    out = []
    for row in st.projects():
        if row["status"] != "done":
            continue
        try:
            p = open_project(row["id"])
            if not p.has("alerts"):
                continue
            a = load_alerts(p)
        except Exception:
            continue
        urgent = sum(1 for x in a["alerts"] if not x["seen"] and x["severity"] == "urgent")
        if a["new"]:
            out.append({"project_id": row["id"], "name": row["name"], "new": a["new"], "urgent": urgent})
    return {"total": sum(x["new"] for x in out), "projects": out}


class RuleIn(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1, max_length=120)
    table: str
    agg: Literal["sum", "avg", "min", "max", "count", "margin", "share"]
    column: str | None = None
    value: str | None = None
    group_by: str | None = None
    op: Literal[">", ">=", "<", "<="]
    threshold: float
    window_days: int | None = Field(default=None, ge=0, le=3650)
    severity: Literal["urgent", "warn", "info"] = "warn"
    enabled: bool = True


@router.get("/projects/{pid}/alert-rules")
def get_rules(pid: str, st: Store = Depends(store)):
    _, p = _project(pid, st)
    return p.load("alert_rules") if p.has("alert_rules") else []


@router.post("/projects/{pid}/alert-rules")
def save_rule(pid: str, body: RuleIn, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Add or update a rule after checking it runs on the data; returns the rules and the refreshed alerts."""
    from app.alerts import compute_alerts, evaluate_rule, load_alerts
    _, p = _ready(pid, st, rn)
    rule = body.model_dump()
    rule["id"] = rule["id"] or new_id()
    try:
        evaluate_rule(p, rule)
    except Exception as exc:
        raise HTTPException(422, f"rule cannot run on this data: {exc}") from None
    rules = [r for r in (p.load("alert_rules") if p.has("alert_rules") else []) if r["id"] != rule["id"]] + [rule]
    p.save("alert_rules", rules)
    compute_alerts(p)
    return {"rules": rules, "alerts": load_alerts(p)}


@router.delete("/projects/{pid}/alert-rules/{rid}")
def delete_rule(pid: str, rid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.alerts import compute_alerts, load_alerts
    _, p = _ready(pid, st, rn)
    rules = [r for r in (p.load("alert_rules") if p.has("alert_rules") else []) if r["id"] != rid]
    p.save("alert_rules", rules)
    compute_alerts(p)
    return {"rules": rules, "alerts": load_alerts(p)}


# -------------------------------------------------------------------- targets


class TargetIn(BaseModel):
    id: str | None = None
    name: str = Field(min_length=1, max_length=120)
    name_en: str | None = Field(default=None, max_length=120)
    table: str
    agg: Literal["sum", "avg", "min", "max", "count", "margin", "share", "sales"]
    column: str | None = None
    value: str | None = None
    group_by: str | None = None
    level_columns: list[str] = Field(default_factory=list, max_length=3)
    direction: Literal["at_least", "at_most"] | None = None
    default: float | None = None
    levels: dict[str, dict[str, float | None]] = Field(default_factory=dict)
    window_days: int | None = Field(default=None, ge=0, le=3650)
    severity: Literal["urgent", "warn", "info"] = "warn"
    enabled: bool = True
    goal: dict | None = None          # from the goal assistant: {deadline, start, months, text}


class GoalIn(BaseModel):
    text: str = Field(min_length=3, max_length=500)


def _later(fn, *args) -> None:
    """Slow follow-up work that the answer does not need to wait for."""
    import threading
    threading.Thread(target=lambda: _quiet(fn, *args), daemon=True).start()


def _quiet(fn, *args):
    try:
        fn(*args)
    except Exception:
        pass


def _target(p: Project, tid: str) -> dict:
    from app.targets import load_targets
    t = next((x for x in load_targets(p) if x["id"] == tid), None)
    if t is None:
        raise HTTPException(404, "target not found")
    return t


def _store_target(p: Project, t: dict) -> dict:
    """Validate on the data, save, refresh the alerts; returns the targets and the target's evaluation."""
    from app.advisor.core import open_advisor
    from app.alerts import refresh_target_alerts
    from app.targets import TargetError, evaluate, load_targets, save_targets, validate
    try:
        with open_advisor(p) as adv:
            t = validate(adv, t)
            ev = evaluate(p, t, adv)
    except TargetError as exc:
        raise HTTPException(422, str(exc)) from None
    old = next((x for x in load_targets(p) if x["id"] == t["id"]), None)
    targets = [x for x in load_targets(p) if x["id"] != t["id"]] + [t]
    save_targets(p, targets)
    refresh_target_alerts(p)
    if t["agg"] == "margin" or (old and old["agg"] == "margin"):
        _later(refresh_target_alerts, p, ("loss_items",))   # suggested prices of below-cost items
    return {"targets": targets, "evaluation": ev}


@router.get("/projects/{pid}/targets")
def get_targets(pid: str, st: Store = Depends(store)):
    from app.targets import load_targets
    _, p = _project(pid, st)
    return load_targets(p)


@router.post("/projects/{pid}/goals/help")
def goal_help(pid: str, body: GoalIn, request: Request, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """A goal in the user's words -> how it was understood, whether it is realistic, how to reach it, notes."""
    from app.goal_assistant import help_goal
    _, p = _ready(pid, st, rn)
    token = usage_project.set(pid)
    try:
        out = help_goal(p, body.text.strip(), _chat_context(p), request.app.state.llm_factory())
    finally:
        usage_project.reset(token)
    if out.get("target"):
        out["target"]["goal"]["text"] = body.text.strip()
    return out


@router.get("/projects/{pid}/targets/suggestions")
def target_suggestions(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.targets import suggestions
    _, p = _ready(pid, st, rn)
    return suggestions(p)


@router.post("/projects/{pid}/targets")
def save_target(pid: str, body: TargetIn, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    _, p = _ready(pid, st, rn)
    t = body.model_dump()
    t["id"] = t["id"] or new_id()
    return _store_target(p, t)


@router.get("/projects/{pid}/targets/{tid}")
def target_evaluation(pid: str, tid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.targets import TargetError, evaluate
    _, p = _ready(pid, st, rn)
    try:
        return evaluate(p, _target(p, tid))
    except TargetError as exc:
        raise HTTPException(422, str(exc)) from None


@router.patch("/projects/{pid}/targets/{tid}/levels")
def edit_target_levels(pid: str, tid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Set or clear targets of single members or groups: {"column": c, "values": {key: number | null}} and/or
    {"default": number}."""
    _, p = _ready(pid, st, rn)
    t = _target(p, tid)
    levels = {k: dict(v) for k, v in (t.get("levels") or {}).items()}
    col = body.get("column")
    if col:
        cur = levels.setdefault(col, {})
        for k, v in (body.get("values") or {}).items():
            if v is None or v == "":
                cur.pop(str(k), None)
            else:
                try:
                    cur[str(k)] = float(v)
                except (TypeError, ValueError):
                    raise HTTPException(422, f"not a number: {v}") from None
    t = dict(t, levels=levels)
    if "default" in body:
        t["default"] = body["default"]
    return _store_target(p, t)


@router.delete("/projects/{pid}/targets/{tid}")
def delete_target(pid: str, tid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.alerts import refresh_target_alerts
    from app.targets import load_targets, save_targets
    _, p = _ready(pid, st, rn)
    gone = next((x for x in load_targets(p) if x["id"] == tid), None)
    targets = [x for x in load_targets(p) if x["id"] != tid]
    save_targets(p, targets)
    refresh_target_alerts(p)
    if gone and gone["agg"] == "margin":
        _later(refresh_target_alerts, p, ("loss_items",))
    return {"targets": targets}


@router.get("/projects/{pid}/targets/{tid}/export.xlsx")
def export_target(pid: str, tid: str, lang: Literal["ar", "en"] = "ar", st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from urllib.parse import quote

    from app.targets import to_excel
    _, p = _ready(pid, st, rn)
    t = _target(p, tid)
    data = to_excel(p, t, lang)
    name = quote(f"{t['name']}.xlsx")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


@router.post("/projects/{pid}/targets/{tid}/import")
async def import_target(pid: str, tid: str, request: Request, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """The edited Excel sheet as the raw request body."""
    from app.targets import TargetError, from_excel
    _, p = _ready(pid, st, rn)
    t = _target(p, tid)
    data = await request.body()
    if not data or len(data) > 50 * 1024 * 1024:
        raise HTTPException(422, "empty or too large file")
    try:
        t, counts = from_excel(t, data)
    except TargetError as exc:
        raise HTTPException(422, str(exc)) from None
    out = await asyncio.to_thread(_store_target, p, t)
    return dict(out, imported=counts)


# -------------------------------------------------------------------- reports


class ReportIn(BaseModel):
    lang: Literal["ar", "en"] = "ar"
    kind: Literal["full", "summary"] = "full"
    start: str | None = None  # optional period (YYYY-MM-DD); KPIs and findings are then for that period
    end: str | None = None


@router.post("/projects/{pid}/reports", status_code=202)
def new_report(pid: str, body: ReportIn = Body(default_factory=ReportIn), st: Store = Depends(store),
               rn: JobRunner = Depends(runner)):
    _, p = _ready(pid, st, rn)
    return _job_view(rn.start_report(p, body.lang, body.kind, _period(body.start, body.end)))


@router.get("/projects/{pid}/reports")
def list_reports(pid: str, st: Store = Depends(store)):
    _project(pid, st)
    return st.q("SELECT * FROM reports WHERE project_id = ? ORDER BY created_at DESC", (pid,))


def _report(pid: str, rid: str, st: Store) -> tuple[dict, Path]:
    r = st.one("SELECT * FROM reports WHERE id = ? AND project_id = ?", (rid, pid)) if _ID.match(rid) else None
    if not r:
        raise HTTPException(404, "report not found")
    return r, open_project(pid).root / "reports" / Path(r["file"]).name


@router.get("/projects/{pid}/reports/{rid}/file")
def report_file(pid: str, rid: str, download: bool = False, st: Store = Depends(store)):
    r, path = _report(pid, rid, st)
    if not path.exists():
        raise HTTPException(404, "report file is missing")
    return FileResponse(path, media_type="application/pdf", filename=path.name,
                        content_disposition_type="attachment" if download else "inline")


@router.delete("/projects/{pid}/reports/{rid}", status_code=204)
def delete_report(pid: str, rid: str, st: Store = Depends(store)):
    r, path = _report(pid, rid, st)
    for f in (path, path.with_suffix(".html")):
        if f.exists():
            f.unlink()
    st.run("DELETE FROM reports WHERE id = ?", (rid,))


# -------------------------------------------------------------------- advisor


class AssumptionsIn(BaseModel):
    assumptions: dict = Field(default_factory=dict)


@router.get("/projects/{pid}/advisor")
def advisor(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    """Recommendations with verified numbers, editable assumptions and scenarios."""
    from app.advisor.runner import advise
    _, p = _ready(pid, st, rn)
    q = p.root / "quality_report.json"
    if p.has("advisor") and not (q.exists() and (p.root / "advisor.json").stat().st_mtime < q.stat().st_mtime):
        return p.load("advisor")
    return advise(p)  # none yet, or the data was re-checked after the advice was written


@router.post("/projects/{pid}/advisor/refresh")
def advisor_refresh(pid: str, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.advisor.runner import advise
    _, p = _ready(pid, st, rn)
    return advise(p)


@router.post("/projects/{pid}/advisor/cards/{cid}/recompute")
def advisor_recompute(pid: str, cid: str, body: AssumptionsIn, st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.advisor.core import AdvisorError
    from app.advisor.runner import recompute
    _, p = _ready(pid, st, rn)
    try:
        return recompute(p, cid, body.assumptions)
    except AdvisorError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/projects/{pid}/advisor/settings")
def advisor_settings(pid: str, st: Store = Depends(store)):
    from app.advisor.core import load_settings
    _, p = _project(pid, st)
    return load_settings(p)


@router.put("/projects/{pid}/advisor/settings")
def advisor_settings_put(pid: str, body: dict = Body(...), st: Store = Depends(store), rn: JobRunner = Depends(runner)):
    from app.advisor.core import AdvisorError, save_settings
    from app.advisor.runner import advise
    _, p = _ready(pid, st, rn)
    try:
        save_settings(p, body)
    except AdvisorError as exc:
        raise HTTPException(422, str(exc)) from None
    return advise(p)
