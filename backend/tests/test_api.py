"""The web API end to end, with a fake LLM (no network): upload -> analysis -> dashboard -> chat -> report."""

import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


class FakeLLM:
    """Minimal answers: the agents fall back to their deterministic defaults."""

    def __init__(self):
        self.plan = None

    def chat_json(self, messages, **kw):
        purpose = kw.get("purpose", "")
        if purpose.startswith("chat_plan"):
            return FakeLLM.next_plan
        if purpose == "chat_answer":
            return {"answer": "{F1}"}
        if purpose == "analyst":  # bind the retail library to the test file's columns
            return {"table_bindings": {"sales": "sales"},
                    "column_bindings": {"date": "date", "revenue": "amount", "quantity": "quantity", "product": "product"}}
        return {}

    def chat(self, messages, **kw):
        class R:
            model = "fake"
        return R()

    def close(self):
        pass


FakeLLM.next_plan = {}


def _csv() -> bytes:
    lines = ["date,product,quantity,amount"]
    for m in range(1, 19):
        y, mo = 2024 + (m - 1) // 12, (m - 1) % 12 + 1
        for d, (prod, q) in enumerate([("tea", 2), ("coffee", 1), ("milk", 3)], start=1):
            lines.append(f"{y}-{mo:02d}-{d * 7:02d},{prod},{q},{q * (10 + m):.2f}")
    lines.append("2024-02-10,tea,-4,-40")  # an impossible negative line -> excluded as critical
    return ("\n".join(lines) + "\n").encode("utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    from app.main import create_app
    with TestClient(create_app(llm_factory=FakeLLM)) as c:
        yield c
    get_settings.cache_clear()


def wait(client, jid, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = client.get(f"/api/jobs/{jid}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.2)
    raise TimeoutError(jid)


def upload(client, pid, data: bytes, name="sales.csv", chunk=150):
    f = client.post(f"/api/projects/{pid}/uploads", json={"filename": name, "size": len(data)}).json()
    for off in range(0, len(data), chunk):
        r = client.put(f"/api/uploads/{f['id']}?offset={off}", content=data[off:off + chunk])
        assert r.status_code == 200, r.text
    r = client.post(f"/api/uploads/{f['id']}/complete")
    assert r.status_code == 200, r.text
    return r.json()


def test_settings_and_health(client, monkeypatch):
    import app.api.jobs as jobs
    monkeypatch.setattr(jobs, "llm_client", lambda st: FakeLLM())   # the connection test never calls the real model
    assert client.get("/api/health").json()["status"] == "ok"
    s = client.get("/api/settings").json()
    key = get_settings().llm_api_key
    assert key not in json.dumps(s)  # the key is never returned
    assert client.put("/api/settings", json={"llm_model": "x; rm -rf"}).status_code == 422
    assert client.put("/api/settings", json={"llm_model": "deepseek/other-model"}).json()["llm_model"] == "deepseek/other-model"
    assert client.put("/api/settings", json={"llm_model": ""}).json()["llm_model"] == s["llm_model_default"]
    assert client.post("/api/settings/test").json()["ok"]


def test_chunked_upload_rules(client):
    pid = client.post("/api/projects", json={"name": "Shop"}).json()["id"]
    assert client.get(f"/api/projects/{pid}").json()["status"] == "new"
    assert client.post(f"/api/projects/{pid}/uploads", json={"filename": "x.exe", "size": 10}).status_code == 415
    data = _csv()
    f = client.post(f"/api/projects/{pid}/uploads", json={"filename": "../../evil.csv", "size": len(data)}).json()
    assert f["filename"] == "evil.csv"
    assert client.put(f"/api/uploads/{f['id']}?offset=5", content=data[:10]).status_code == 409  # wrong offset
    client.put(f"/api/uploads/{f['id']}?offset=0", content=data[:100])
    assert client.get(f"/api/uploads/{f['id']}").json()["received"] == 100  # resume point
    assert client.post(f"/api/uploads/{f['id']}/complete").status_code == 409  # incomplete
    assert client.put(f"/api/uploads/{f['id']}?offset=100", content=data[100:] + b"extra").status_code == 413
    client.put(f"/api/uploads/{f['id']}?offset=100", content=data[100:])
    assert client.post(f"/api/uploads/{f['id']}/complete").json()["status"] == "complete"
    p = client.get(f"/api/projects/{pid}").json()
    assert p["status"] == "ready" and p["files"][0]["filename"] == "evil.csv"
    assert (get_settings().data_dir / "projects" / pid / "source" / "evil.csv").read_bytes() == data


def test_full_flow(client):
    pid = client.post("/api/projects", json={"name": "Shop"}).json()["id"]
    assert client.post(f"/api/projects/{pid}/analyze").status_code == 400  # no files yet
    upload(client, pid, _csv())
    assert client.get(f"/api/projects/{pid}/dashboard").status_code == 409

    job = client.post(f"/api/projects/{pid}/analyze", json={"review": True}).json()
    with client.websocket_connect(f"/api/jobs/{job['id']}/ws") as ws:  # live progress
        msgs = []
        while True:
            m = ws.receive_json()
            msgs.append(m)
            if m["type"] == "end":
                break
    assert msgs[-1]["job"]["status"] == "done", msgs[-1]
    assert any(m.get("step") == "understanding" for m in msgs)
    assert client.get(f"/api/projects/{pid}").json()["status"] == "review"

    # the user corrects the understanding, then continues
    sem = client.get(f"/api/projects/{pid}/artifacts/semantic_model").json()
    sem["domain"] = "retail"
    for c in sem["tables"][0]["columns"]:
        c["display_name"] = {"ar": c["name"], "en": c["name"].title()}
        c["role"] = {"quantity": "quantity", "amount": "amount", "product": "entity_name"}.get(c["name"], c["role"])
        c["must_be_positive"] = c["name"] in ("quantity", "amount")
    assert client.put(f"/api/projects/{pid}/semantic", json=sem).json()["corrected_by_user"]
    assert client.put(f"/api/projects/{pid}/semantic", json={"domain": "space"}).status_code == 422
    job = client.post(f"/api/projects/{pid}/continue").json()
    job = wait(client, job["id"])
    assert job["status"] == "done", job
    assert client.get(f"/api/projects/{pid}").json()["status"] == "done"
    events = client.get(f"/api/jobs/{job['id']}").json()["events"]
    assert [e["progress"] for e in events] == sorted(e["progress"] for e in events)

    dash = client.get(f"/api/projects/{pid}/dashboard?lang=en").json()
    assert dash["dir"] == "ltr" and dash["cards"]
    q = client.get(f"/api/projects/{pid}/artifacts/quality_report").json()
    assert q["summary"]["tables"][0]["excluded_rows"] + q["summary"]["tables"][0]["blanked_cells"] >= 1
    issue = q["issues"][0]
    table = issue["table"]
    rows = client.get(f"/api/projects/{pid}/tables/{table}/rows?view=typed&issue={issue['id']}").json()
    assert rows["total"] == issue["rows_affected"]
    clean = client.get(f"/api/projects/{pid}/tables/{table}/rows?limit=5").json()
    assert clean["total"] == q["summary"]["tables"][0]["clean_rows"] and len(clean["rows"]) == 5
    assert client.get(f"/api/projects/{pid}/artifacts/secrets").status_code == 404

    # chat: answers are stored with the conversation, the history feeds follow-ups
    cid = client.post(f"/api/projects/{pid}/conversations").json()["id"]
    FakeLLM.next_plan = {"intent": "metric", "format": "number",
                         "spec": {"shape": "scalar", "table": table, "measure": {"agg": "sum", "expr": "{quantity}"}}}
    msg = client.post(f"/api/projects/{pid}/conversations/{cid}/messages", json={"question": "total quantity?"}).json()
    assert msg["answer"]["type"] == "answer" and msg["answer"]["details"]["results"][0]["value"] == 18 * 6
    conv = client.get(f"/api/projects/{pid}/conversations/{cid}").json()
    assert conv["title"] == "total quantity?" and len(conv["messages"]) == 1
    assert client.get(f"/api/projects/{pid}/conversations").json()[0]["id"] == cid

    # feedback: a wrong answer is logged with the user's note, shown with the conversation and in the review list
    mid = msg["id"]
    fb = client.post(f"/api/projects/{pid}/conversations/{cid}/messages/{mid}/feedback",
                     json={"verdict": "down", "comment": "should be 100"}).json()
    assert fb["verdict"] == "down" and fb["status"] == "open"
    assert client.get(f"/api/projects/{pid}/conversations/{cid}").json()["messages"][0]["feedback"]["comment"] == "should be 100"
    log = client.get("/api/feedback?verdict=down").json()
    assert log[0]["question"] == "total quantity?" and log[0]["comment"] == "should be 100"
    assert client.patch(f"/api/feedback/{mid}", json={"status": "fixed"}).status_code == 200
    assert client.get("/api/feedback").json()[0]["status"] == "fixed"
    assert client.post(f"/api/projects/{pid}/conversations/{cid}/messages/99999/feedback", json={"verdict": "up"}).status_code == 404

    # interactive dashboard: tables, filters and a checked live query
    em = client.get(f"/api/projects/{pid}/explore/meta").json()
    assert em["tables"]
    tb = em["tables"][0]
    ex = client.post(f"/api/projects/{pid}/explore", json={"table": tb["table"]}).json()
    assert ex["verification"]["status"] == "verified" and ex["kpis"]

    # alerts: computed after the analysis; a user rule adds its own alert; state is remembered
    al = client.get(f"/api/projects/{pid}/alerts").json()
    assert "alerts" in al and "new" in al
    bad = client.post(f"/api/projects/{pid}/alert-rules", json={"name": "x", "table": tb["table"], "agg": "avg",
                                                                 "column": "no_such_column", "op": ">", "threshold": 1})
    assert bad.status_code == 422
    r = client.post(f"/api/projects/{pid}/alert-rules", json={"name": "many rows", "table": tb["table"], "agg": "count",
                                                               "op": ">", "threshold": 0}).json()
    assert len(r["rules"]) == 1 and any(a["type"] == "rule" for a in r["alerts"]["alerts"])
    rule_alert = next(a for a in r["alerts"]["alerts"] if a["type"] == "rule")
    after = client.post(f"/api/projects/{pid}/alerts/state", json={"action": "dismiss_type", "type": "rule"}).json()
    assert not any(a["type"] == "rule" for a in after["alerts"]) and "rule" in after["dismissed_types"]
    assert client.get("/api/alerts/summary").status_code == 200
    assert client.delete(f"/api/projects/{pid}/alert-rules/{r['rules'][0]['id']}").json()["rules"] == []
    assert rule_alert["title"]["en"].startswith("Your rule")

    # targets: saved after checking on the data, evaluated per member, editable per member, Excel round trip
    assert client.get(f"/api/projects/{pid}/targets/suggestions").status_code == 200
    assert client.post(f"/api/projects/{pid}/targets", json={"name": "x", "table": tb["table"], "agg": "avg",
                                                             "column": "nope", "group_by": "product"}).status_code == 422
    tg = client.post(f"/api/projects/{pid}/targets", json={"name": "units", "table": tb["table"], "agg": "sum",
                                                           "column": "quantity", "group_by": "product", "default": 30}).json()
    tid = tg["targets"][0]["id"]
    rows = {x["key"]: x for x in tg["evaluation"]["rows"]}
    assert rows["milk"]["actual"] == 54 and rows["milk"]["met"] is True and rows["coffee"]["met"] is False
    assert any(a["type"] == "target" for a in client.get(f"/api/projects/{pid}/alerts").json()["alerts"])  # coffee missed
    ed = client.patch(f"/api/projects/{pid}/targets/{tid}/levels", json={"column": "product", "values": {"coffee": 10}}).json()
    assert next(x for x in ed["evaluation"]["rows"] if x["key"] == "coffee")["met"] is True
    xl = client.get(f"/api/projects/{pid}/targets/{tid}/export.xlsx")
    assert xl.status_code == 200 and xl.content[:2] == b"PK"
    imp = client.post(f"/api/projects/{pid}/targets/{tid}/import", content=xl.content).json()
    assert imp["imported"]["members"] == 1 and imp["targets"][0]["levels"]["product"] == {"coffee": 10}
    assert client.post(f"/api/projects/{pid}/targets/{tid}/import", content=b"junk").status_code == 422
    assert client.delete(f"/api/projects/{pid}/targets/{tid}").json()["targets"] == []

    # export of the dashboard as filtered on screen: self-contained HTML (and PDF where a browser exists)
    page = client.post(f"/api/projects/{pid}/explore/export.html", json={"table": tb["table"], "lang": "en"})
    assert page.status_code == 200 and "window.__chartsReady" in page.text and "echarts" in page.text
    assert client.post(f"/api/projects/{pid}/explore/export.html", json={"table": "nope"}).status_code == 422
    # the analytical report: written findings computed from the same view
    from app.engine.storage import open_project
    from app.reports.analytic import build_report, render_html
    rep = build_report(open_project(pid), "Shop", tb["table"], {}, None, None, "en")
    assert rep["summary"] and rep["kpis"] and rep["breakdowns"] and rep["sections"][0][0] == "exec"
    page = render_html(rep)
    assert "window.__chartsReady" in page and "Executive summary" in page and "http://" not in page.split("<script>")[0]
    if _browser():
        pdf = client.post(f"/api/projects/{pid}/explore/report.pdf", json={"table": tb["table"], "lang": "ar"})
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"

    # PDF report in the background, then served from the archive
    if _browser():
        job = wait(client, client.post(f"/api/projects/{pid}/reports", json={"lang": "en", "kind": "summary"}).json()["id"])
        assert job["status"] == "done", job
        rep = client.get(f"/api/projects/{pid}/reports").json()[0]
        pdf = client.get(f"/api/projects/{pid}/reports/{rep['id']}/file")
        assert pdf.headers["content-type"] == "application/pdf" and pdf.content[:4] == b"%PDF"

    # period filter: KPIs recomputed (and verified) for one quarter only
    per = client.get(f"/api/projects/{pid}/periods").json()
    assert per["available"] and per["start"] == "2024-01-07" and len(per["years"]) == 2
    q = next(x for x in per["quarters"] if x["key"] == "2024-Q2")
    dq = client.get(f"/api/projects/{pid}/dashboard", params={"lang": "ar", "start": q["start"], "end": q["end"]}).json()
    assert dq["period"] == ["2024-04-01", "2024-06-30"] and dq["period_label"] == "الربع 2 من 2024"
    assert dq["executive_summary"] == []  # texts are written for all data, so they are left out of a period view
    assert client.get(f"/api/projects/{pid}/dashboard", params={"start": "2024-05-01", "end": "x"}).status_code == 422
    from datetime import date

    from app.agents.periodview import period_metrics
    from app.engine.db import safe_conn
    from app.engine.storage import open_project
    with safe_conn(open_project(pid)) as con:
        n_q2 = con.execute(f"SELECT count(*) FROM \"clean__{table}\" WHERE date BETWEEN DATE '2024-04-01' AND DATE '2024-06-30'").fetchone()[0]
    pm = period_metrics(open_project(pid), date(2024, 4, 1), date(2024, 6, 30))
    assert pm["kpis"] and all(k["verification"]["status"] == "verified" and k["rows_used"] == n_q2 for k in pm["kpis"])
    whole = {m["id"]: m.get("value") for m in client.get(f"/api/projects/{pid}/artifacts/metrics").json()["kpis"]}
    assert any(k["shape"] == "scalar" and k["value"] != whole[k["id"]] for k in pm["kpis"])

    # standalone interactive HTML export
    html = client.get(f"/api/projects/{pid}/export/html", params={"lang": "en"})
    assert html.status_code == 200 and "attachment" in html.headers["content-disposition"]
    body = html.text
    assert body.startswith("<!doctype html>") and "echarts" in body and "base64" in body and 'dir="ltr"' in body
    assert "http://" not in body.split("<script>")[0]  # no external resources: works offline

    # usage is attributed to the project
    get_settings().usage_log_path.write_text(json.dumps({"purpose": "x", "project_id": pid, "cost_usd": 0.5}) + "\n")
    u = client.get("/api/usage").json()
    assert u["by_project"][0]["name"] == "Shop" and u["total"]["cost_usd"] == 0.5

    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert not (get_settings().data_dir / "projects" / pid).exists()


def test_busy_project_is_locked(client):
    pid = client.post("/api/projects", json={"name": "x"}).json()["id"]
    upload(client, pid, _csv())
    client.app.state.runner._busy.add(pid)
    assert client.post(f"/api/projects/{pid}/analyze").status_code == 409
    assert client.delete(f"/api/projects/{pid}").status_code == 409
    client.app.state.runner._busy.discard(pid)


def _browser() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        from app.reports.builder import _launch
        with sync_playwright() as p:
            _launch(p).close()
        return True
    except Exception:
        return False
