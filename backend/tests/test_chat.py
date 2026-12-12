"""Chat assistant: periods, value checks, verification, safety and the number guard (no live LLM)."""

from datetime import date

import pandas as pd
import pytest

from app.agents.chat import _canon, _check_sql, _same_rows, answer_question, build_context, detect_lang
from app.agents.periods import resolve_period
from app.engine.db import write_conn

# ------------------------------------------------------------------- periods

D0, D1 = date(2024, 1, 1), date(2025, 12, 31)


@pytest.mark.parametrize("p, start, end", [
    ({"kind": "year", "year": 2024}, "2024-01-01", "2024-12-31"),
    ({"kind": "quarter", "year": 2025, "quarter": 2}, "2025-04-01", "2025-06-30"),
    ({"kind": "month", "year": 2024, "month": 2}, "2024-02-01", "2024-02-29"),
    ({"kind": "latest", "unit": "month"}, "2025-12-01", "2025-12-31"),
    ({"kind": "latest", "unit": "month", "count": 3}, "2025-10-01", "2025-12-31"),
    ({"kind": "latest", "unit": "month", "skip": 1}, "2025-11-01", "2025-11-30"),
    ({"kind": "latest", "unit": "year"}, "2025-01-01", "2025-12-31"),
    ({"kind": "latest", "unit": "quarter"}, "2025-10-01", "2025-12-31"),
    ({"kind": "range", "from": "2025-03-05", "to": "2025-03-01"}, "2025-03-01", "2025-03-05"),
])
def test_resolve_period(p, start, end):
    r = resolve_period(p, D0, D1)
    assert (r["start"], r["end"]) == (start, end)


def test_latest_skips_incomplete_period():
    r = resolve_period({"kind": "latest", "unit": "month"}, D0, date(2025, 12, 15))
    assert (r["start"], r["end"]) == ("2025-11-01", "2025-11-30")
    assert "2025-12-15" in r["assumption"]["en"]
    cur = resolve_period({"kind": "current", "unit": "month"}, D0, date(2025, 12, 15))
    assert cur["start"] == "2025-12-01" and cur["covered"] == "partial"
    assert resolve_period({"kind": "year", "year": 2030}, D0, D1)["covered"] == "none"


def test_period_labels():
    assert resolve_period({"kind": "month", "year": 2025, "month": 3}, D0, D1)["label"] == {"ar": "مارس 2025", "en": "March 2025"}
    assert resolve_period({"kind": "quarter", "year": 2025, "quarter": 1}, D0, D1)["label"]["en"] == "Q1 2025"


def test_detect_lang_and_canon():
    assert detect_lang("كم مبيعات Coffee في 2025؟") == "ar"
    assert detect_lang("What were sales of زبدة in 2025?") == "en"
    assert _canon("الإدارة") == _canon("ادارة") and _canon("قهوة ") == _canon("قهوه")


# ---------------------------------------------------------------- SQL safety


@pytest.fixture
def sql_ctx():
    return {"table_columns": {"sales": ["day", "amount"]}}


@pytest.mark.parametrize("sql", [
    "SELECT * FROM sales",
    'SELECT * FROM "raw__sales"',
    "SELECT 1; DROP TABLE sales",
    "SELECT * FROM read_csv('C:/secret.csv')",
    "COPY (SELECT 1) TO 'x.csv'",
])
def test_unsafe_sql_rejected(sql, sql_ctx):
    from app.agents.chat import PlanError
    with pytest.raises(PlanError):
        _check_sql(sql, sql_ctx)


def test_safe_sql_and_row_comparison(sql_ctx):
    assert _check_sql('SELECT sum(amount) FROM "clean__sales";', sql_ctx).endswith('"clean__sales"')
    assert _same_rows([["a", 1.0], ["b", 2]], [["b", 2.0000000001], ["a", 1]])
    assert not _same_rows([["a", 1.0]], [["a", 1.5]])


# ------------------------------------------------------------- end-to-end


class FakeLLM:
    """Returns queued plans for planning calls and a fixed text for the answer writer."""

    def __init__(self, plans, answer="{F1}"):
        self.plans, self.answer, self.calls = list(plans), answer, []

    def chat_json(self, messages, **kw):
        self.calls.append(kw.get("purpose"))
        if kw.get("purpose") == "chat_answer":
            return {"answer": self.answer}
        return self.plans.pop(0)


def bi(s):
    return {"ar": s, "en": s}


@pytest.fixture
def chat_project(project):
    months = pd.date_range("2023-01-01", "2025-12-01", freq="MS")
    rows = []
    for i, m in enumerate(months):
        for j, product in enumerate(["تفاح", "موز", "قهوة"]):
            day = m + pd.offsets.MonthEnd(0) if j == 2 else m + pd.Timedelta(days=14 * j)
            rows.append({"day": day, "product": product, "amount": float(100 + 10 * i + j)})
    df = pd.DataFrame(rows)
    df.insert(0, "__row_id", range(1, len(df) + 1))
    with write_conn(project) as con:
        con.register("df", df)
        con.execute("CREATE TABLE sales AS SELECT __row_id, CAST(day AS DATE) AS day, product, amount FROM df")
        con.execute("CREATE VIEW clean__sales AS SELECT * FROM sales")
    cols = [("day", "date", "date"), ("product", "text", "entity_name"), ("amount", "float", "amount")]
    project.save("semantic_model", {"domain": "retail", "summary": bi("sales"), "tables": [{
        "name": "sales", "description": bi("sales lines"), "grain": bi("one sale"),
        "columns": [{"name": n, "type": t, "role": r, "display_name": bi(n), "description": bi(n), "is_pii": False}
                    for n, t, r in cols]}]})
    project.save("kpi_plan", {"bindings": {"tables": {"sales": "sales"}, "columns": {"revenue": ["sales", "amount"],
                                           "date": ["sales", "day"]}, "values": {}}})
    project.save("metrics", {"kpis": [{"id": "total_revenue", "name": bi("Total revenue"), "format": "currency",
                                       "table": "sales", "verification": {"status": "verified"},
                                       "spec": {"shape": "scalar", "table": "sales", "measure": {"agg": "sum", "expr": "{revenue}"}}}]})
    project.save("quality_report", {"summary": {"tables": [{"table": "sales", "rows": len(df), "excluded_rows": 0}]},
                                    "issues": [{"severity": "warning", "table": "sales", "columns": ["amount"],
                                                "message": bi("some amounts are missing")}]})
    return project, df


SUM_SPEC = {"shape": "scalar", "table": "sales", "measure": {"agg": "sum", "expr": "{amount}"}}


def test_context_concretizes_library_specs(chat_project):
    project, _ = chat_project
    ctx = build_context(project)
    assert ctx["kpis"][0]["spec"]["measure"]["expr"] == "{amount}"
    product = [c for c in ctx["tables"][0]["columns"] if c["name"] == "product"][0]
    assert set(product["values"]) == {"تفاح", "موز", "قهوة"}
    assert ctx["tables"][0]["default_date"] == "day"


def test_metric_with_relative_period(chat_project):
    project, df = chat_project
    llm = FakeLLM([{"intent": "metric", "metric_name": bi("Sales"), "format": "currency", "spec": SUM_SPEC,
                    "periods": [{"kind": "latest", "unit": "year"}]}], answer="بلغت المبيعات في 2025 {F1}")
    a = answer_question(project, "كم المبيعات في السنة الماضية؟", llm=llm)
    expected = df[df.day.dt.year == 2025].amount.sum()
    assert a["type"] == "answer" and a["lang"] == "ar"
    assert a["details"]["results"][0]["value"] == pytest.approx(expected)
    assert a["details"]["results"][0]["rows_used"] == 36
    assert f"{expected:,.2f}" in a["text"]
    assert a["verification"]["status"] == "verified"
    assert any("2025-12-31" in s for s in a["assumptions"])  # the anchoring assumption is stated
    assert a["warnings"] and "missing" in a["warnings"][0]  # quality warning on the used column


def test_comparison_and_change(chat_project):
    project, df = chat_project
    llm = FakeLLM([{"intent": "metric", "spec": SUM_SPEC, "format": "currency",
                    "periods": [{"kind": "year", "year": 2025}, {"kind": "year", "year": 2024}]}])
    a = answer_question(project, "compare 2025 with 2024", llm=llm)
    v = [r["value"] for r in a["details"]["results"]]
    y24, y25 = df[df.day.dt.year == 2024].amount.sum(), df[df.day.dt.year == 2025].amount.sum()
    assert v == [pytest.approx(y24), pytest.approx(y25)]  # sorted chronologically
    change = [f for f in a["facts"] if f["format"] == "change"][0]
    assert change["value"] == pytest.approx((y25 - y24) / y24 * 100)


def test_value_spelling_is_corrected_or_asked(chat_project):
    project, df = chat_project
    spec = dict(SUM_SPEC, filters=[{"column": "{product}", "op": "=", "value": "قهوه"}])
    a = answer_question(project, "مبيعات القهوة", llm=FakeLLM([{"intent": "metric", "spec": spec}]))
    assert a["type"] == "answer"
    assert a["details"]["results"][0]["value"] == pytest.approx(df[df["product"] == "قهوة"].amount.sum())
    assert any("قهوة" in s for s in a["assumptions"])

    spec = dict(SUM_SPEC, filters=[{"column": "{product}", "op": "=", "value": "برتقال"}])
    a = answer_question(project, "مبيعات البرتقال", llm=FakeLLM([{"intent": "metric", "spec": spec}]))
    assert a["type"] == "no_data" and a["facts"] == []  # never a number for a value that does not exist


def test_period_outside_data(chat_project):
    project, _ = chat_project
    a = answer_question(project, "sales in 2030", llm=FakeLLM([{"intent": "metric", "spec": SUM_SPEC,
                                                                 "periods": [{"kind": "year", "year": 2030}]}]))
    assert a["type"] == "no_data" and "2023-01-01" in a["text"]


def test_typed_number_falls_back_to_template(chat_project):
    project, df = chat_project
    llm = FakeLLM([{"intent": "metric", "spec": SUM_SPEC}], answer="Sales were 999 in total")
    a = answer_question(project, "total sales", llm=llm)
    assert "999" not in a["text"] and f"{df.amount.sum():,.0f}" in a["text"]


def test_invalid_plan_is_repaired_once(chat_project):
    project, df = chat_project
    bad = {"intent": "metric", "spec": {"shape": "scalar", "table": "sales", "measure": {"agg": "sum", "expr": "{price}"}}}
    llm = FakeLLM([bad, {"intent": "metric", "spec": SUM_SPEC}])
    a = answer_question(project, "total sales", llm=llm)
    assert a["type"] == "answer" and llm.calls.count("chat_plan_repair") == 1
    llm = FakeLLM([bad, bad])
    assert answer_question(project, "total sales", llm=llm)["type"] == "error"


def test_forecast(chat_project):
    project, df = chat_project
    ts = {"shape": "timeseries", "table": "sales", "time": {"column": "{day}", "grain": "month"},
          "measure": {"agg": "sum", "expr": "{amount}"}}
    a = answer_question(project, "توقع مبيعات الشهر القادم", llm=FakeLLM([{"intent": "forecast", "spec": ts, "horizon": 1}]))
    assert a["type"] == "answer"
    fc = a["details"]["forecast"]
    assert len(fc) == 1 and fc[0]["key"] == "2026-01"
    assert fc[0]["value"] == pytest.approx(3 * 100 + 3 + 30 * 36, rel=0.01)  # the linear trend continues
    assert isinstance(fc[0]["value"], float) and a["warnings"] == []
    a = answer_question(project, "forecast 2026-06", llm=FakeLLM([{"intent": "forecast", "spec": ts, "target": "2026-06"}]))
    assert a["type"] == "unsupported" and a["facts"] == []


def test_clarify_message_with_typed_number_uses_default(chat_project):
    project, _ = chat_project
    llm = FakeLLM([{"intent": "clarify", "message": {"ar": "هل تقصد أعلى 5 منتجات؟", "en": "Top 5 products?"}}])
    a = answer_question(project, "best", llm=llm)
    assert a["type"] == "clarification" and "5" not in a["text"]


def test_zero_count_is_an_answer(chat_project):
    project, _ = chat_project
    spec = {"shape": "scalar", "table": "sales", "measure": {"agg": "count"},
            "filters": [{"column": "{product}", "op": "=", "value": "تفاح"}, {"column": "{amount}", "op": ">", "value": 100000}]}
    a = answer_question(project, "how many", llm=FakeLLM([{"intent": "metric", "spec": spec}]))
    assert a["type"] == "answer" and a["details"]["results"][0]["value"] == 0


def test_rankings_skip_empty_groups(chat_project):
    project, _ = chat_project
    from app.engine.db import write_conn
    with write_conn(project) as con:
        con.execute("INSERT INTO sales VALUES (999, DATE '2025-01-05', NULL, 1.0)")
    spec = {"shape": "breakdown", "table": "sales", "group_by": "{product}", "measure": {"agg": "sum", "expr": "{amount}"},
            "sort": "asc", "limit": 1}
    a = answer_question(project, "lowest product", llm=FakeLLM([{"intent": "metric", "spec": spec}]))
    assert a["details"]["results"][0]["items"][0]["key"] == "تفاح"
    assert any("1 records" in s for s in a["assumptions"])


def test_clarification_may_name_years_and_quarters():
    from app.agents.chat import _context_names, _safe_text
    ctx = {"tables": [{"columns": [{"name": "d", "min": "2023-01-01", "max": "2025-12-31"}]}]}
    names = _context_names(ctx)
    ok = {"ar": "أي سنة تقصد: 2024 أم 2025؟", "en": "Which year: 2024 or 2025, for Q1 vs Q2?"}
    assert _safe_text(ok, names) == ok
    assert _safe_text({"ar": "بلغت الطلبات 1500", "en": "Orders were 1500"}, names) is None   # figures still blocked
