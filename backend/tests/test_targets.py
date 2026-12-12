"""Targets: the most specific target wins (member > group > default), every member's value is computed on the
data, pricing uses each product's own margin, misses become alerts with a ready fix, the dashboard shows them,
and the Excel sheet round-trips (no LLM)."""

import numpy as np
import pandas as pd
import pytest

from app.advisor import tools as AT
from app.advisor.core import open_advisor
from app.engine.db import write_conn
from app.targets import (TargetError, alerts, evaluate, for_breakdown, from_excel, margin_lookup, save_targets,
                         to_excel, validate)
from tests.test_advisor import bi, col, shop  # noqa: F401  (fixture)


def _save(project, t):
    with open_advisor(project) as adv:
        t = validate(adv, dict(t))
    save_targets(project, [t])
    return t


def test_margin_per_product_and_pricing(shop):  # noqa: F811
    project, _ = shop
    t = _save(project, {"id": "m", "name": "margin", "table": "sales", "agg": "margin", "group_by": "item",
                        "default": 15, "levels": {"item": {"tea": 35}}})
    assert t["direction"] == "at_least"
    ev = evaluate(project, t)
    by = {x["key"]: x for x in ev["rows"]}
    assert by["tea"]["target"] == 35 and by["tea"]["source"] == "own" and by["tea"]["met"] is False  # 30% < 35%
    assert by["rice"]["target"] == 15 and by["rice"]["met"] is True and by["rice"]["actual"] == pytest.approx(25)
    assert by["juice"]["met"] is False
    assert by["tea"]["advice"]["suggested_price"] == pytest.approx(7 / 0.65)
    with open_advisor(project) as adv:
        r = adv.tables["sales"]
        assert margin_lookup(adv, r)("tea") == 35 and margin_lookup(adv, r)("rice") == 15
        low = next(c for c in AT.margins(adv, r) if c.id.startswith("margin_low"))
        row = next(x for x in low.table["rows"] if x[0] == "tea")
        assert row[4] == pytest.approx(7 / 0.65)       # the target price uses tea's own margin
        card = AT.offer(adv, r, items=["tea"], days=3)[0]
        assert card.params["margin"] == 35          # the offer must keep tea's own margin


@pytest.fixture
def clinic(project):
    rng = np.random.default_rng(5)
    rows = []
    docs = {"D1": ("ER", 15), "D2": ("ER", 25), "D3": ("OPD", 35), "D4": ("OPD", 28)}
    for i in range(1200):
        d = list(docs)[i % 4]
        dep, wait = docs[d]
        rows.append({"__row_id": i + 1, "visit": f"V{i}", "day": pd.Timestamp("2025-01-01") + pd.Timedelta(days=i % 300),
                     "doctor": d, "department": dep, "wait": float(wait + rng.integers(-2, 3)),
                     "status": "no-show" if (d == "D3" and i % 8 == 2) or i % 40 == 1 else "done"})
    df = pd.DataFrame(rows)
    with write_conn(project) as con:
        con.register("f", df)
        con.execute("CREATE TABLE visits AS SELECT * FROM f")
        con.execute("CREATE VIEW clean__visits AS SELECT * FROM visits")
        con.unregister("f")
    cols = [col("visit", "text", "id"), col("day", "date", "date"), col("doctor", "text", "entity_name"),
            col("department", "text", "category"), col("wait", "float", "duration"), col("status", "text", "status")]
    project.save("semantic_model", {"domain": "healthcare", "summary": bi("clinic"), "tables": [
        {"name": "visits", "rows": len(df), "columns": cols, "description": bi("visits"), "grain": bi("visit")}]})
    project.save("kpi_plan", {"bindings": {"tables": {}, "values": {}, "columns": {}}})
    project.save("metrics", {"kpis": []})
    project.save("profile", {"tables": [{"table": "visits", "columns": [{"name": c["name"], "distinct": df[c["name"]].nunique()} for c in cols]}]})
    return project, df


def test_levels_resolve_and_alert_with_fix(clinic):
    project, df = clinic
    t = _save(project, {"id": "w", "name": "wait", "table": "visits", "agg": "avg", "column": "wait", "group_by": "doctor",
                        "level_columns": ["department"], "default": 30,
                        "levels": {"department": {"ER": 20}, "doctor": {"D4": 27}}})
    assert t["direction"] == "at_most"
    ev = evaluate(project, t)
    by = {x["key"]: x for x in ev["rows"]}
    exp = df.groupby("doctor")["wait"].mean()
    for k in exp.index:
        assert by[k]["actual"] == pytest.approx(exp[k])
    assert (by["D1"]["target"], by["D1"]["source"], by["D1"]["met"]) == (20, "department", True)
    assert (by["D2"]["target"], by["D2"]["met"]) == (20, False)        # ER target, not the default
    assert (by["D3"]["target"], by["D3"]["source"], by["D3"]["met"]) == (30, "default", False)
    assert (by["D4"]["target"], by["D4"]["source"], by["D4"]["met"]) == (27, "own", False)
    assert "D1" in by["D2"]["advice"]["ar"]                            # the best peer is named
    al = alerts(project)
    assert len(al) == 1 and al[0]["type"] == "target" and al[0]["numbers"]["missed"] == 3
    assert {r[0] for r in al[0]["plan"]["rows"]} == {"D2", "D3", "D4"}


def test_share_target_and_dashboard(clinic):
    project, df = clinic
    t = _save(project, {"id": "s", "name": "no-show", "table": "visits", "agg": "share", "column": "status",
                        "value": "no-show", "group_by": "doctor", "default": 5})
    ev = evaluate(project, t)
    d3 = next(x for x in ev["rows"] if x["key"] == "D3")
    sub = df[df.doctor == "D3"]
    assert d3["actual"] == pytest.approx((sub.status == "no-show").mean() * 100) and d3["met"] is False
    assert d3["advice"]["cases"] == round((d3["actual"] - 5) / 100 * len(sub))
    with open_advisor(project) as adv:
        r = adv.tables["visits"]
        out = for_breakdown(adv, r, "doctor", ["D1", "D3"], "TRUE")
        assert out and out[0]["values"]["D3"]["met"] is False and out[0]["values"]["D1"]["met"] is True
        # a ratio target also reads on another grouping (the department), against the default
        dep = for_breakdown(adv, r, "department", ["ER", "OPD"], "TRUE")
        assert dep and dep[0]["values"]["ER"]["target"] == 5


def test_excel_round_trip(clinic):
    project, _ = clinic
    t = _save(project, {"id": "w", "name": "wait", "table": "visits", "agg": "avg", "column": "wait", "group_by": "doctor",
                        "level_columns": ["department"], "default": 30})
    data = to_excel(project, t, "en")
    from openpyxl import load_workbook
    import io
    wb = load_workbook(io.BytesIO(data))
    ws = wb[wb.sheetnames[0]]
    for row in ws.iter_rows(min_row=2):
        if row[0].value == "D2":
            row[-1].value = 26
    wb["department"]["B2"] = 18          # first department alphabetically: ER
    wb["Default"]["B1"] = 32
    buf = io.BytesIO()
    wb.save(buf)
    t2, counts = from_excel(t, buf.getvalue())
    assert t2["levels"]["doctor"] == {"D2": 26} and t2["levels"]["department"] == {"ER": 18} and t2["default"] == 32
    assert counts == {"members": 1, "groups": 1, "default": 1}
    with pytest.raises(TargetError):
        from_excel(t, b"not excel")


def test_invalid_targets_are_refused(clinic):
    project, _ = clinic
    with open_advisor(project) as adv:
        with pytest.raises(TargetError):
            validate(adv, {"table": "visits", "agg": "avg", "column": "nope", "group_by": "doctor"})
        with pytest.raises(TargetError):
            validate(adv, {"table": "visits", "agg": "margin", "group_by": "doctor"})   # no price / cost here
