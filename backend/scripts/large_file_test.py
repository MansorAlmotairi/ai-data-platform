"""Large-file test: generate a sales CSV with millions of rows (with known errors) and run the whole
pipeline on it, measuring time and peak memory per step, then a period dashboard and a chat question.

    python scripts/large_file_test.py              # 3,000,000 rows
    python scripts/large_file_test.py 5000000

The generated file and project go to data/large/ (ignored by git). Uses the real LLM (it only ever
sees summaries, so the cost does not grow with the file size).
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import date
from pathlib import Path

import duckdb
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.chat import answer_question  # noqa: E402
from app.agents.periodview import period_metrics  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.engine.db import safe_conn  # noqa: E402
from app.engine.storage import create_project  # noqa: E402
from app.orchestrator import run_pipeline  # noqa: E402
from app.reports.builder import build_context  # noqa: E402

N_ERR = 1000  # rows of each injected error type


def generate(path: Path, n: int) -> dict:
    """Vectorised generation inside DuckDB (seconds, not minutes). Errors are injected on known row numbers."""
    con = duckdb.connect()
    con.execute("SELECT setseed(0.42)")
    con.execute(f"""
        CREATE TABLE s AS
        WITH base AS (
          SELECT i,
                 DATE '2023-01-01' + CAST(floor(random() * 1095) AS INTEGER) AS d,
                 CAST(floor(random() * 40) AS INTEGER) AS p,
                 CAST(floor(random() * 12) AS INTEGER) AS b,
                 1 + CAST(floor(random() * 5) AS INTEGER) AS q
          FROM range({n}) t(i))
        SELECT i,
               'L' || lpad(CAST(i AS VARCHAR), 9, '0') AS line_id,
               d AS sale_date,
               'Branch ' || CAST(b AS VARCHAR) AS branch,
               'Product ' || CAST(p AS VARCHAR) AS product,
               'Category ' || CAST(p % 8 AS VARCHAR) AS category,
               q AS quantity,
               round(2.5 + p * 1.75, 2) AS unit_price,
               round(q * (2.5 + p * 1.75), 2) AS total
        FROM base""")
    # injected errors on known rows
    con.execute(f"UPDATE s SET quantity = -quantity, total = -total WHERE i < {N_ERR}")                      # negative
    con.execute(f"UPDATE s SET total = total + 50 WHERE i >= {N_ERR} AND i < {2 * N_ERR}")                   # mismatch
    con.execute(f"UPDATE s SET sale_date = DATE '2099-01-01' WHERE i >= {2 * N_ERR} AND i < {3 * N_ERR}")   # future
    con.execute(f"UPDATE s SET branch = NULL WHERE i >= {3 * N_ERR} AND i < {4 * N_ERR}")                    # missing
    dup = f"SELECT * FROM s WHERE i >= {4 * N_ERR} AND i < {5 * N_ERR}"                                      # copies
    con.execute(f"COPY (SELECT line_id, sale_date, branch, product, category, quantity, unit_price, total FROM "
                f"(SELECT * FROM s UNION ALL {dup}) ORDER BY i, line_id) TO '{path.as_posix()}' (HEADER, DELIMITER ',')")
    truth = {
        "rows": n + N_ERR,
        "clean_total": con.execute(f"SELECT CAST(round(sum(total), 2) AS DOUBLE) FROM s WHERE i >= {3 * N_ERR} OR i < 0").fetchone()[0],
        "clean_rows": n - 3 * N_ERR,
        "total_2024": con.execute(f"SELECT CAST(round(sum(total), 2) AS DOUBLE) FROM s WHERE (i >= {3 * N_ERR}) "
                                  "AND year(sale_date) = 2024").fetchone()[0],
    }
    con.close()
    return truth


class PeakMemory:
    def __init__(self):
        self.proc, self.peak, self._stop = psutil.Process(), 0, False

    def __enter__(self):
        def watch():
            while not self._stop:
                self.peak = max(self.peak, self.proc.memory_info().rss)
                time.sleep(0.2)
        self.t = threading.Thread(target=watch, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self._stop = True
        self.t.join()


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3_000_000
    out = get_settings().data_dir / "large"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"sales_{n}.csv"
    t0 = time.perf_counter()
    truth = generate(path, n)
    print(f"generated {path.name}: {truth['rows']:,} rows, {path.stat().st_size / 1e6:,.0f} MB in {time.perf_counter() - t0:.0f}s")

    project = create_project()
    steps: dict[str, dict] = {}
    current = {"step": None, "t": 0.0}

    def progress(step, msg):
        if msg == "started":
            current.update(step=step, t=time.perf_counter())
        elif msg.startswith("done"):
            steps[step] = {"seconds": round(time.perf_counter() - current["t"], 1)}
            print(f"  {step:14s} {steps[step]['seconds']:7.1f}s")

    with PeakMemory() as mem:
        t0 = time.perf_counter()
        run_pipeline([path], project, progress=progress)
        total = time.perf_counter() - t0
    print(f"pipeline: {total:.0f}s, peak memory {mem.peak / 2**30:.2f} GB")

    report = json.loads(project.artifact_path("quality_report").read_text(encoding="utf-8"))
    metrics = {m["id"]: m for m in project.load("metrics")["kpis"]}
    table = report["summary"]["tables"][0]
    found = {i["type"]: i["rows_affected"] for i in report["issues"]}
    print("quality:", table["excluded_rows"], "excluded;", found)
    revenue = metrics.get("total_revenue", {}).get("value")
    checks = {
        "excluded_rows == injected critical errors": table["excluded_rows"] == 4 * N_ERR,
        "clean rows": table["clean_rows"] == truth["clean_rows"],
        "total revenue matches": revenue is not None and abs(revenue - truth["clean_total"]) < 0.01,
        "all KPIs verified": all(m["verification"]["status"] == "verified" for m in metrics.values()),
    }

    with PeakMemory() as mem2:
        t1 = time.perf_counter()
        pm = period_metrics(project, date(2024, 1, 1), date(2024, 12, 31))
        t_period = time.perf_counter() - t1
        t1 = time.perf_counter()
        build_context(project, "ar", "full")
        t_dash = time.perf_counter() - t1
        t1 = time.perf_counter()
        ans = answer_question(project, "What were total sales in 2024?")
        t_chat = time.perf_counter() - t1
    p_rev = next((k["value"] for k in pm["kpis"] if k["id"] == "total_revenue"), None)
    chat_val = (ans.get("details", {}).get("results") or [{}])[0].get("value")
    checks["period KPIs (2024) match"] = p_rev is not None and abs(p_rev - truth["total_2024"]) < 0.01
    checks["chat answer (2024) matches"] = chat_val is not None and abs(chat_val - truth["total_2024"]) < 0.01
    print(f"period dashboard: {t_period:.1f}s, dashboard: {t_dash:.1f}s, chat: {t_chat:.1f}s, peak {mem2.peak / 2**30:.2f} GB")
    for k, v in checks.items():
        print(f"  [{'OK' if v else 'FAIL'}] {k}")

    with safe_conn(project) as con:
        db_mb = project.db_path.stat().st_size / 1e6
    result = {"rows": truth["rows"], "file_mb": round(path.stat().st_size / 1e6), "db_mb": round(db_mb),
              "pipeline_seconds": round(total, 1), "steps": steps, "peak_memory_gb": round(mem.peak / 2**30, 2),
              "period_seconds": round(t_period, 1), "dashboard_seconds": round(t_dash, 1), "chat_seconds": round(t_chat, 1),
              "checks": checks, "project": project.id}
    (get_settings().data_dir / "eval" / f"large_file_{n}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    ok = all(checks.values())
    print("LARGE FILE TEST:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
