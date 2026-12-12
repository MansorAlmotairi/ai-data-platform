"""Run the platform on the downloaded Kaggle datasets (data/kaggle/<name>/...): real data, no ground truth.

Reports per dataset: crash or not, time, detected domain, tables and rows, share of rows excluded,
issues by type and severity, KPIs verified / failed, forecasts. Very high exclusion shares or
failed KPIs on real data point at false positives or engine gaps to investigate.

    python -m benchmark.kaggle_run                 # all
    python -m benchmark.kaggle_run telco-customer-churn
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.engine.storage import create_project  # noqa: E402
from app.orchestrator import run_pipeline  # noqa: E402

ROOT = get_settings().data_dir / "kaggle"
EXT = {".csv", ".xlsx", ".xls", ".tsv", ".txt"}


def run(name: str) -> dict:
    files = sorted(p for p in (ROOT / name).iterdir() if p.suffix.lower() in EXT)
    project = create_project()
    t0 = time.time()
    try:
        run_pipeline(files, project)
    except Exception as exc:
        return {"name": name, "project": project.id, "crash": repr(exc), "trace": traceback.format_exc()[-2500:]}
    q, m, sem = project.load("quality_report"), project.load("metrics"), project.load("semantic_model")
    fc = project.load("forecast") if project.has("forecast") else {"series": []}
    ins = project.load("insights")
    issues = Counter(f"{i['severity']}:{i['type']}" for i in q["issues"])
    return {
        "name": name, "project": project.id, "seconds": round(time.time() - t0, 1), "domain": sem["domain"],
        "tables": [{"table": t["table"], "rows": t["rows"], "excluded": t["excluded_rows"],
                    "excluded_pct": round(100 * t["excluded_rows"] / max(1, t["rows"]), 2)} for t in q["summary"]["tables"]],
        "issues": dict(issues),
        "issue_list": [{"sev": i["severity"], "type": i["type"], "cols": i["columns"], "rows": i["rows_affected"],
                        "msg": i["message"]["en"][:140]} for i in q["issues"]],
        "kpis": {"computed": len(m["kpis"]), "verified": sum(k["verification"]["status"] == "verified" for k in m["kpis"]),
                 "failed": [k["id"] for k in m["kpis"] if k["verification"]["status"] == "failed"]},
        "kpi_names": [k["name"]["en"] for k in m["kpis"]],
        "forecasts": [(s["kpi_id"], s["model"], round(s["accuracy"]["mape"] or 0, 1)) for s in fc["series"]],
        "recommendations": len(ins.get("recommendations", [])),
    }


def main() -> int:
    names = sys.argv[1:] or sorted(p.name for p in ROOT.iterdir() if p.is_dir())
    out = []
    for n in names:
        print(f"=== {n}", flush=True)
        r = run(n)
        out.append(r)
        if "crash" in r:
            print("   CRASH", r["crash"][:300], flush=True)
            continue
        print(f"   {r['seconds']}s domain={r['domain']} kpis {r['kpis']['verified']}/{r['kpis']['computed']} verified, "
              f"failed={r['kpis']['failed']} forecasts={r['forecasts']} recs={r['recommendations']}", flush=True)
        for t in r["tables"]:
            print(f"   table {t['table']}: {t['rows']:,} rows, excluded {t['excluded']:,} ({t['excluded_pct']}%)", flush=True)
        for i in r["issue_list"]:
            print(f"     {i['sev']:8s} {i['type']:20s} {i['rows']:>7} {i['msg']}", flush=True)
    path = get_settings().data_dir / "benchmark" / "results" / f"kaggle_{datetime.now():%Y%m%d-%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("->", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
