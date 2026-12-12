"""Forecasting, fact sheet / number guard, formatting and the PDF report."""

import json
import math
from datetime import date

import numpy as np
import pytest

from app.agents.forecaster import _period_complete, forecast_series, next_keys
from app.agents.insights import (LRI, PDI, FactSheet, build_facts, render_text, sanitize_insights,
                                 text_problems, validate_insights)
from app.engine.formatting import fmt_change, fmt_number

# ------------------------------------------------------------------- forecasting


def months(n, start=(2023, 1)):
    y, m = start
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def test_next_keys():
    assert next_keys("2025-11", "month", 3) == ["2025-12", "2026-01", "2026-02"]
    assert next_keys("2025-12-30", "day", 2) == ["2025-12-31", "2026-01-01"]
    assert next_keys("2025-W52", "week", 2) == ["2026-W01", "2026-W02"]


def test_partial_last_month():
    assert _period_complete("2025-12", "month", date(2025, 12, 31))
    assert not _period_complete("2025-12", "month", date(2025, 12, 15))


def test_linear_series_is_learned():
    vals = [100 + 10 * i for i in range(24)]
    fc = forecast_series(months(24), vals, "month")
    assert fc["accuracy"]["mape"] < 0.5
    assert fc["forecast"][0]["value"] == pytest.approx(340, rel=0.01)
    for p in fc["forecast"]:
        assert p["lo95"] <= p["lo80"] <= p["value"] <= p["hi80"] <= p["hi95"]


def test_seasonal_series_prefers_seasonal_model():
    rng = np.random.default_rng(1)
    season = [0, -5, 10, 25, 5, -10, -20, -15, 0, 5, 15, 30]
    vals = [200 + season[i % 12] + rng.normal(0, 1) for i in range(48)]
    fc = forecast_series(months(48), vals, "month")
    assert fc["model"] in ("seasonal_naive", "ets_seasonal")
    assert fc["accuracy"]["mape"] < 3


def test_counts_never_forecast_negative():
    fc = forecast_series(months(12), [50, 40, 30, 22, 15, 10, 6, 3, 2, 1, 1, 0], "month")
    assert all(p["value"] >= 0 and p["lo95"] >= 0 for p in fc["forecast"])


# ------------------------------------------------------------- facts & guard


@pytest.fixture
def facts():
    metrics = {"kpis": [
        {"id": "total_revenue", "name": {"ar": "إجمالي المبيعات", "en": "Total revenue"}, "format": "currency",
         "shape": "scalar", "value": 1234.5, "verification": {"status": "verified"}, "spec": {}},
        {"id": "revenue_by_month", "name": {"ar": "المبيعات الشهرية", "en": "Monthly revenue"}, "format": "currency",
         "shape": "timeseries", "spec": {"time": {"grain": "month"}, "measure": {"agg": "sum"}},
         "items": [{"key": k, "value": v} for k, v in zip(months(24), range(100, 124))],
         "verification": {"status": "verified"}},
        {"id": "by_product", "name": {"ar": "حسب المنتج", "en": "By product"}, "format": "currency", "shape": "breakdown",
         "spec": {"measure": {"agg": "sum"}}, "total": 100, "groups_count": 4,
         "items": [{"key": "E1001", "value": 60}, {"key": "شاي", "value": 30}, {"key": None, "value": 6}, {"key": "خبز", "value": 4}],
         "verification": {"status": "verified"}},
        {"id": "broken", "name": {"ar": "x", "en": "x"}, "format": "number", "shape": "scalar", "value": 999,
         "verification": {"status": "failed"}, "spec": {}},
    ]}
    quality = {"summary": {"tables": [{"table": "t", "rows": 10, "excluded_rows": 1, "quality_score": 90.0}]}, "issues": []}
    lib = {"kpis": [{"id": "total_revenue", "compare_with": "revenue_by_month"}]}
    return build_facts(metrics, None, quality, lib)


def test_fact_sheet(facts):
    values = {(f["kpi_id"], f["label"]["en"]): f["value"] for f in facts.facts}
    assert values[("total_revenue", "Total revenue")] == 1234.5
    growth = [f for f in facts.facts if f["kpi_id"] == "total_revenue" and f["format"] == "change"][0]
    assert growth["value"] == pytest.approx((sum(range(112, 124)) - sum(range(100, 112))) / sum(range(100, 112)) * 100)
    share = [f for f in facts.facts if "share of E1001" in f["label"]["en"]][0]
    assert share["value"] == 60
    assert not any(f["kpi_id"] == "broken" for f in facts.facts)  # unverified KPIs never become facts


def test_number_guard(facts):
    assert text_problems("المبيعات بلغت {F1}", facts, "x") == []
    assert text_problems("المنتج E1001 في 2024 بلغ {F1}", facts, "x") == []  # names and data years are fine
    assert text_problems("في 2031 بلغ {F1}", facts, "x")  # a year outside the data is not
    assert text_problems("المبيعات بلغت 1234", facts, "x")  # typed number
    assert text_problems("ارتفعت بنسبة ٢٠٪", facts, "x")  # Arabic-Indic digits too
    assert text_problems("بلغت {F999}", facts, "x")  # unknown fact


def test_validate_and_sanitize(facts):
    raw = {
        "executive_summary": [{"ar": "بلغت {F1}", "en": "Reached {F1}"}, {"ar": "نمو 25%", "en": "growth 25%"}],
        "findings": [{"id": "ok", "title": {"ar": "أ", "en": "a"}, "text": {"ar": "{F1}", "en": "{F1}"}},
                     {"id": "nofact", "title": {"ar": "ب", "en": "b"}, "text": {"ar": "جيد", "en": "good"}}],
        "recommendations": [{"id": "r", "priority": "low", "title": {"ar": "t", "en": "t"},
                             "action": {"ar": "افعل", "en": "do"}, "rationale": {"ar": "بسبب {F1}", "en": "due to {F1}"},
                             "expected_impact": {"ar": "زيادة 10%", "en": "10% more"}}],
    }
    probs = validate_insights(raw, facts)
    assert any("executive_summary[1]" in p for p in probs)
    assert any("findings[nofact]" in p for p in probs)
    assert any("recommendations[r].expected_impact" in p for p in probs)
    clean, dropped = sanitize_insights(raw, facts)
    assert len(clean["executive_summary"]) == 1
    assert [f["id"] for f in clean["findings"]] == ["ok"]
    assert clean["recommendations"] == []  # invented "10%" -> dropped
    assert dropped


def test_render_text(facts):
    # an amount carries its currency (the interface draws the official riyal symbol in its place)
    assert render_text("بلغت {F1}", facts, "ar") == f"بلغت ⁨1,234.50 ر.س{PDI}"


def test_formatting():
    assert fmt_number(694827.4900000229, "currency") == "694,827.49 ر.س"
    assert fmt_number(694827.4900000229, "currency", "en") == "694,827.49 SAR"
    assert fmt_number(0.0474, "percent") == "0.05%"
    assert fmt_number(32.0001, "percent") == "32%"
    assert fmt_number(11963, "integer") == "11,963"
    assert fmt_number(2.39, "days", "ar") == "2.39 يوم"
    assert fmt_number(None) == "—"
    assert fmt_change(-4) == "−4.0%" and fmt_change(12.34) == "+12.3%"


# ------------------------------------------------------------------- PDF report


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        from app.reports.builder import _launch
        with sync_playwright() as p:
            _launch(p).close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _browser_available(), reason="no Chromium-based browser")
@pytest.mark.parametrize("lang", ["ar", "en"])
def test_pdf_report(project, lang, facts):
    from pypdf import PdfReader

    from app.engine.db import write_conn
    from app.reports.builder import generate_report

    with write_conn(project) as con:
        con.execute("CREATE TABLE sales (__row_id BIGINT, day DATE, amount DOUBLE)")
        con.execute("INSERT INTO sales VALUES (1, '2025-01-01', 1234.5)")
        con.execute("CREATE VIEW clean__sales AS SELECT * FROM sales")
    bi = lambda s: {"ar": s, "en": s}  # noqa: E731
    project.save("semantic_model", {"domain": "retail", "domain_confidence": 0.9, "summary": bi("Sales data"), "tables": [
        {"name": "sales", "description": bi("Sales"), "grain": bi("one sale"), "columns": [
            {"name": "day", "type": "date", "role": "date", "display_name": bi("Day")},
            {"name": "amount", "type": "float", "role": "amount", "display_name": bi("Amount")}]}]})
    project.save("profile", {"sources": [{"file": "sales.csv", "rows": 1, "columns": ["day", "amount"]}]})
    project.save("kpi_plan", {"bindings": {"tables": {}, "columns": {}, "values": {}}})
    project.save("metrics", {"kpis": [
        {"id": "total_revenue", "name": {"ar": "إجمالي المبيعات", "en": "Total revenue"}, "format": "currency",
         "shape": "scalar", "value": 1234.5, "table": "sales", "rows_used": 1, "verification": {"status": "verified"},
         "spec": {"shape": "scalar", "table": "sales", "measure": {"agg": "sum", "expr": "{amount}"}}},
        {"id": "by_product", "name": {"ar": "حسب المنتج", "en": "By product"}, "format": "currency", "shape": "breakdown",
         "table": "sales", "rows_used": 1, "verification": {"status": "verified"}, "items": [{"key": "شاي", "value": 30}],
         "spec": {"shape": "breakdown", "table": "sales", "group_by": "{day}", "measure": {"agg": "sum", "expr": "{amount}"}}}]})
    project.save("quality_report", {"summary": {"tables": [{"table": "sales", "rows": 1, "excluded_rows": 0, "clean_rows": 1,
                                    "quality_score": 100.0, "critical_issues": 0, "warnings": 0}]}, "issues": [],
                                    "policy": bi("policy")})
    project.save("insights", {"executive_summary": [{"ar": f"بلغت المبيعات {LRI}+1,234.50{PDI}", "en": f"Sales {LRI}1,234.50{PDI}"}],
                              "findings": [], "recommendations": [], "chart_notes": {}, "data_quality_note": None})
    project.save("dashboard_spec", {"cards": [{"kpi_id": "total_revenue"}], "charts": [{"kpi_id": "by_product", "type": "bar"}]})

    pdf = generate_report(project, lang, "full")
    text = "".join(page.extract_text() or "" for page in PdfReader(pdf).pages)
    assert pdf.stat().st_size > 10_000
    assert "1,234.50" in text
    index = json.loads((project.root / "reports" / "index.json").read_text(encoding="utf-8"))
    assert index[-1]["lang"] == lang
    assert math.isfinite(len(text))


def test_sparse_edges_are_trimmed():
    from app.agents.forecaster import trim_sparse
    keys = months(16)
    vals = [2] + [100 + i for i in range(14)] + [3]
    k, v, dropped = trim_sparse(keys, vals)
    assert dropped == [keys[0], keys[-1]] and v[0] == 100 and len(k) == 14
