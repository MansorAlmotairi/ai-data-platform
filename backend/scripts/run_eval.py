"""Phase-2 evaluation: run the full pipeline on the 3 sample datasets and grade it.

1. Domain detection         - must equal the true domain
2. Error detection          - every error in ground_truth.json must be found (recall per error),
                              and critical flags on clean records are counted as false positives
3. KPI accuracy             - key KPIs are recomputed here by hand (plain pandas, reading the
                              original files, removing exactly the rows the answer key says are
                              wrong) and must match the system's numbers exactly

Usage:  python scripts/run_eval.py [--fresh]     (--fresh ignores cached LLM answers)
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.engine.db import qi, raw_table, safe_conn  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.engine.formatting import fmt_number  # noqa: E402
from app.orchestrator import run_pipeline  # noqa: E402
from app.reports.builder import generate_report  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "sample_data"
KEEP_TYPES = {"missing_value", "referential_integrity", "duplicate_key"}  # warnings: rows are kept

DATASETS = {
    "retail": {"files": ["retail_sales_ar.csv"], "keys": {"retail_sales_ar": "رقم_الفاتورة"}},
    "healthcare": {"files": ["hospital_en.xlsx"], "keys": {"visits": "visit_id", "staff": "staff_id"}},
    "hr": {"files": ["hr_employees_ar.csv"], "keys": {"hr_employees_ar": "الرقم_الوظيفي"}},
}


# --------------------------------------------------------------------- reference


CELL_TYPES = {"out_of_range", "negative_value", "negative_or_zero_value", "invalid_type", "outlier"}


def _apply_policy(df: pd.DataFrame, errors: list[dict], key: str, rule_cols: set[str]) -> pd.DataFrame:
    """Same policy as the platform: single-column errors blank the cell (unless the column is part of a
    rule between columns), every other critical error removes the row."""
    df = df.copy()
    drop = set()
    for e in errors:
        if e["type"] in KEEP_TYPES or e["type"] == "duplicate_row":
            continue
        if e["type"] in CELL_TYPES and e["column"] not in rule_cols:
            df[e["column"]] = df[e["column"]].astype(object)
            df.loc[df[key].astype(str).isin(e["ids"]), e["column"]] = None
        else:
            drop |= set(e["ids"])
    return df[~df[key].astype(str).isin(drop)]


def _critical_ids(errors: list[dict]) -> set[str]:
    return {i for e in errors if e["type"] not in KEEP_TYPES | {"duplicate_row"} for i in e["ids"]}


def reference_retail(truth: dict) -> dict:
    df = pd.read_csv(SAMPLES / "retail_sales_ar.csv", encoding="utf-8-sig", dtype=str, keep_default_na=False,
                     na_values=[""])
    df = df[~df.duplicated(keep="first")]
    df = df[~df["رقم_الفاتورة"].isin(_critical_ids(truth["errors"]))]
    qty = pd.to_numeric(df["الكمية"])
    cost = pd.to_numeric(df["تكلفة_الوحدة"])
    total = pd.to_numeric(df["الإجمالي"])
    month = df["التاريخ"].str[:7]
    return {
        "total_revenue": total.sum(),
        "gross_profit": (total - qty * cost).sum(),
        "units_sold": qty.sum(),
        "transactions_count": df["رقم_الفاتورة"].nunique(),
        "revenue_by_month": total.groupby(month).sum().to_dict(),
        "revenue_by_store": total.groupby(df["الفرع"], dropna=False).sum().to_dict(),
        "revenue_by_category": total.groupby(df["الفئة"]).sum().to_dict(),
        "top_products_by_revenue": total.groupby(df["المنتج"]).sum().sort_values(ascending=False).head(10).to_dict(),
    }


def reference_healthcare(truth: dict) -> dict:
    v = pd.read_excel(SAMPLES / "hospital_en.xlsx", sheet_name="visits")
    s = pd.read_excel(SAMPLES / "hospital_en.xlsx", sheet_name="staff")
    v = v[~v.duplicated(keep="first")]
    v = _apply_policy(v, truth["errors"]["visits"], "visit_id", {"admission_date", "discharge_date", "length_of_stay_days"})
    v["total_cost"] = pd.to_numeric(v["total_cost"])
    doctors = s[s["role"] == "Doctor"].groupby("department").size()
    visits_dep = v.groupby("department", dropna=False).size()
    return {
        "total_visits": len(v),
        "unique_patients": v["patient_id"].nunique(),
        "avg_length_of_stay": v["length_of_stay_days"].mean(),
        "avg_cost_per_visit": v["total_cost"].mean(),
        "total_revenue": v["total_cost"].sum(),
        "visits_by_department": visits_dep.to_dict(),
        "doctors_by_department": doctors.to_dict(),
        "visits_per_doctor_by_department": (visits_dep.dropna() / doctors).dropna().to_dict(),
        "staff_total": len(s),
    }


def reference_hr(truth: dict) -> dict:
    df = pd.read_csv(SAMPLES / "hr_employees_ar.csv", encoding="cp1256", sep=";")
    df = _apply_policy(df, truth["errors"], "الرقم_الوظيفي", set())
    for c in ("الراتب_الشهري", "تقييم_الأداء"):
        df[c] = pd.to_numeric(df[c])
    return {
        "headcount_total": len(df),
        "active_headcount": int((df["الحالة"] == "على رأس العمل").sum()),
        "attrition_rate": (df["الحالة"] == "مستقيل").mean() * 100,
        "avg_salary": df["الراتب_الشهري"].mean(),
        "total_payroll": df["الراتب_الشهري"].sum(),
        "avg_rating": df["تقييم_الأداء"].mean(),
        "headcount_by_department": df.groupby("القسم", dropna=False).size().to_dict(),
        "avg_salary_by_department": df.groupby("القسم", dropna=False)["الراتب_الشهري"].mean().to_dict(),
    }


REFERENCE = {"retail": reference_retail, "healthcare": reference_healthcare, "hr": reference_hr}


# -------------------------------------------------------------------- comparison


def _norm_key(k):
    if k is None or (isinstance(k, float) and math.isnan(k)):
        return None
    return str(k)


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-6)


def compare_kpis(metrics: dict, ref: dict) -> list[dict]:
    by_id = {m["id"]: m for m in metrics["kpis"]}
    out = []
    for kid, expected in ref.items():
        m = by_id.get(kid)
        if m is None:
            out.append({"kpi": kid, "ok": False, "detail": "not computed"})
            continue
        if isinstance(expected, dict):
            got = {_norm_key(i["key"]): i["value"] for i in m["items"]}
            exp = {_norm_key(k): v for k, v in expected.items()}
            bad = [k for k in set(got) | set(exp) if not _close(got.get(k), exp.get(k))]
            out.append({"kpi": kid, "ok": not bad, "detail": f"{len(exp)} groups" + (f", differ: {bad[:5]}" if bad else "")})
        else:
            ok = _close(m.get("value"), expected)
            out.append({"kpi": kid, "ok": ok, "detail": f"system={m.get('value')} reference={expected}"})
    return out


def grade_errors(project, truth_errors: dict[str, list[dict]], keys: dict[str, str]) -> dict:
    report = project.load("quality_report")
    issues = {i["id"]: i for i in report["issues"]}
    with safe_conn(project) as con:
        flagged: dict[str, set] = {}
        for table, key in keys.items():
            rows = con.execute(f"""
                SELECT i.issue_id, CAST(r.{qi(key)} AS VARCHAR) FROM __issue_rows i
                JOIN {qi(raw_table(table))} r ON r.__row_id = i.__row_id WHERE i.table_name = ?""", [table]).fetchall()
            for iid, k in rows:
                flagged.setdefault(iid, set()).add(k)

    results, all_truth = [], {}
    for table, errors in truth_errors.items():
        all_truth[table] = {i for e in errors for i in e["ids"]}
        for e in errors:
            cands = [iid for iid, i in issues.items() if i["table"] == table and (
                (e["column"] is None and i["type"] == "duplicate_row") or (e["column"] in i["columns"]))]
            found = set().union(*(flagged.get(c, set()) for c in cands)) & set(e["ids"])
            results.append({"table": table, "type": e["type"], "column": e["column"], "expected": len(e["ids"]),
                            "found": len(found), "recall": round(len(found) / len(e["ids"]), 4),
                            "matched_issues": [issues[c]["type"] for c in cands]})

    false_pos, extra_warn = [], []
    for iid, i in issues.items():
        extra = flagged.get(iid, set()) - all_truth.get(i["table"], set())
        if extra:
            (false_pos if i["severity"] == "critical" else extra_warn).append(
                {"issue": iid, "count": len(extra), "examples": sorted(extra)[:5]})
    return {"errors": results, "false_positive_critical": false_pos, "unexpected_warnings": extra_warn}


def grade_phase3(project) -> dict:
    """Forecasts verified, recommendations grounded in facts, PDF numbers identical to the KPIs."""
    from pypdf import PdfReader
    forecast, ins, metrics = project.load("forecast"), project.load("insights"), project.load("metrics")
    spec = project.load("dashboard_spec")
    by_id = {m["id"]: m for m in metrics["kpis"]}
    facts_ok = all(by_id[f["kpi_id"]]["value"] == f["value"] for f in ins["facts"]
                   if f["kpi_id"] in by_id and by_id[f["kpi_id"]]["shape"] == "scalar" and f["format"] != "change"
                   and f["label"]["en"] == by_id[f["kpi_id"]]["name"]["en"])
    pdf = {}
    for lang in ("ar", "en"):
        path = generate_report(project, lang, "full")
        reader = PdfReader(path)
        text = "".join((pg.extract_text() or "") for pg in reader.pages)
        cards = [by_id[c["kpi_id"]] for c in spec["cards"] if c["kpi_id"] in by_id]
        missing = [m["id"] for m in cards if fmt_number(m["value"], m["format"], lang).replace(" يوم", "") not in text]
        pdf[lang] = {"file": str(path), "pages": len(reader.pages), "card_numbers_missing": missing}
    return {
        "forecasts": [{"kpi": s["kpi_id"], "model": s["model"], "mape": round(s["accuracy"]["mape"] or 0, 2),
                       "verified": s["verification"]["status"] == "verified"} for s in forecast["series"]],
        "findings": len(ins["findings"]), "recommendations": len(ins["recommendations"]),
        "recs_with_facts": sum(bool(r.get("facts")) for r in ins["recommendations"]),
        "dropped_by_number_guard": ins["validation"]["dropped"], "facts_match_kpis": facts_ok, "pdf": pdf,
    }


def phase3_ok(p3: dict) -> bool:
    return (all(f["verified"] for f in p3["forecasts"]) and p3["recommendations"] >= 3
            and p3["recs_with_facts"] == p3["recommendations"] and p3["facts_match_kpis"]
            and all(not v["card_numbers_missing"] for v in p3["pdf"].values()))


# ----------------------------------------------------------------------------- main


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if "--fresh" in sys.argv:
        shutil.rmtree(get_settings().data_dir / "cache", ignore_errors=True)
    truth = {d["domain"]: d for d in json.loads((SAMPLES / "ground_truth.json").read_text(encoding="utf-8"))["datasets"]}
    llm = LLMClient()
    summary = {}
    for domain, cfg in DATASETS.items():
        t0 = time.perf_counter()
        project = run_pipeline([SAMPLES / f for f in cfg["files"]], llm=llm)
        elapsed = round(time.perf_counter() - t0, 1)
        semantic, metrics = project.load("semantic_model"), project.load("metrics")
        t = truth[domain]
        errs = t["errors"] if isinstance(t["errors"], dict) else {next(iter(cfg["keys"])): t["errors"]}
        errors = grade_errors(project, errs, cfg["keys"])
        kpis = compare_kpis(metrics, REFERENCE[domain](t))
        summary[domain] = {
            "project": project.id, "seconds": elapsed,
            "domain_detected": semantic["domain"], "domain_ok": semantic["domain"] == domain,
            "errors_expected": len(errors["errors"]),
            "errors_fully_found": sum(e["recall"] == 1 for e in errors["errors"]),
            "false_positive_critical": errors["false_positive_critical"],
            "unexpected_warnings": errors["unexpected_warnings"],
            "kpis_checked": len(kpis), "kpis_match": sum(k["ok"] for k in kpis),
            "kpis_verified_by_system": f"{metrics['summary']['verified']}/{metrics['summary']['computed']}",
            "error_detail": errors["errors"], "kpi_detail": kpis,
        }
        p3 = grade_phase3(project)
        summary[domain]["phase3"] = p3
        s = summary[domain]
        print(f"\n=== {domain} ({elapsed}s, project {project.id})")
        print(f"  domain:   {s['domain_detected']} {'OK' if s['domain_ok'] else 'WRONG'}")
        print(f"  errors:   {s['errors_fully_found']}/{s['errors_expected']} fully detected")
        for e in errors["errors"]:
            mark = "OK " if e["recall"] == 1 else "MISS"
            print(f"     {mark} {e['type']:<22} {str(e['column']):<22} {e['found']}/{e['expected']}")
        print(f"  false positives (critical): {s['false_positive_critical'] or 'none'}")
        print(f"  unexpected warnings:        {s['unexpected_warnings'] or 'none'}")
        print(f"  KPIs vs manual reference: {s['kpis_match']}/{s['kpis_checked']} identical; "
              f"system verification {s['kpis_verified_by_system']}")
        for k in kpis:
            print(f"     {'OK ' if k['ok'] else 'DIFF'} {k['kpi']:<34} {k['detail'][:90]}")
        print("  forecasts: " + ", ".join(f"{f['kpi']} ({f['model']}, error {f['mape']}%, "
                                        f"{'verified' if f['verified'] else 'NOT verified'})" for f in p3["forecasts"]))
        print(f"  insights: {p3['findings']} findings, {p3['recommendations']} recommendations "
              f"({p3['recs_with_facts']} backed by facts), dropped by number guard: {len(p3['dropped_by_number_guard'])}, "
              f"facts identical to KPIs: {p3['facts_match_kpis']}")
        for lang, v in p3["pdf"].items():
            print(f"  PDF {lang}: {v['pages']} pages, KPI card numbers missing from PDF text: {v['card_numbers_missing'] or 'none'}")
        print(f"  PHASE 3: {'PASS' if phase3_ok(p3) else 'FAIL'}")

    out = get_settings().data_dir / "eval" / "phase2_eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    ok = all(s["domain_ok"] and s["errors_fully_found"] == s["errors_expected"] and not s["false_positive_critical"]
             and s["kpis_match"] == s["kpis_checked"] and phase3_ok(s["phase3"]) for s in summary.values())
    print(f"\nOVERALL: {'PASS' if ok else 'FAIL'}   (details: {out})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
