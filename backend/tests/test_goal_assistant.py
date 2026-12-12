"""Goal assistant: the LLM only parses the goal; today's level, the best month, the verdict, the levers and the
target to save are computed on the data and match pandas (stub LLM, no network)."""

import pandas as pd
import pytest

import app.goal_assistant as G
from app.advisor.core import open_advisor
from tests.test_advisor import shop  # noqa: F401  (fixture)
from tests.test_targets import clinic  # noqa: F401  (fixture)


class StubLLM:
    def __init__(self, plan):
        self.plan = plan

    def chat_json(self, messages, **kw):
        return self.plan


@pytest.fixture(autouse=True)
def no_context(monkeypatch):
    monkeypatch.setattr(G, "_context", lambda ctx: "")


def test_wait_goal_per_doctor_in_a_department(clinic):  # noqa: F811
    project, df = clinic
    plan = {"status": "ok", "name": {"ar": "انتظار الطوارئ", "en": "ER wait"}, "table": "visits", "agg": "avg",
            "column": "{wait}", "scope": [{"column": "department", "values": ["er"]}], "per": "doctor",
            "target": {"kind": "value", "number": 18}, "direction": "at_most", "deadline_months": 2}
    out = G.help_goal(project, "كل طبيب في الطوارئ انتظاره 18 دقيقة", {}, StubLLM(plan))
    assert out["status"] == "ok"
    g, a = out["goal"], out["assessment"]
    assert g["scope"] == [{"column": "department", "values": ["ER"]}]       # the value as stored in the data
    d = df[df.department == "ER"].copy()
    d["m"] = d.day.dt.strftime("%Y-%m")
    months = sorted(d.m.unique())
    last2 = d[d.m.isin(months[-3:-1] if months[-1] == d.day.max().strftime("%Y-%m") and d.day.max().day < 28 else months[-2:])]
    assert a["current"] == pytest.approx(last2.wait.mean())
    per_doc = last2.groupby("doctor").wait.mean()
    assert a["members"]["total"] == len(per_doc) and a["members"]["meeting"] == int((per_doc <= 18).sum())
    t = out["target"]
    assert t["group_by"] == "doctor" and t["levels"] == {"department": {"ER": 18}} and t["level_columns"] == ["department"]
    assert out["card"]["verdict"]["key"] in ("realistic", "ambitious", "very_hard", "met")
    assert out["card"]["summary"]["ar"] and "18" in out["card"]["understood"]["ar"]


def test_sales_goal_uses_line_totals_never_unit_prices(shop):  # noqa: F811
    project, df = shop
    plan = {"status": "ok", "name": {"ar": "المبيعات", "en": "Sales"}, "table": "sales", "agg": "sum", "column": "price",
            "scope": [], "per": None, "target": {"kind": "change_pct", "number": 10}, "direction": "at_least",
            "deadline_months": 3}
    out = G.help_goal(project, "ابغى المبيعات تزيد 10%", {}, StubLLM(plan))
    assert out["status"] == "ok" and out["goal"]["agg"] == "sales"
    m = df.assign(m=df.day.dt.strftime("%Y-%m")).groupby("m").total.sum()
    last = m.index[-1] if df.day.max().day == 31 else m.index[-2]
    assert out["assessment"]["current"] == pytest.approx(m[last])
    assert out["assessment"]["target"] == pytest.approx(m[last] * 1.1)
    best = m[m.index <= last].tail(24).max()
    assert out["assessment"]["own_best"]["value"] == pytest.approx(best)
    if best >= m[last] * 1.1:
        assert out["assessment"]["verdict"] in ("realistic", "met")


def test_margin_goal_levers_close_the_gap(shop):  # noqa: F811
    project, _ = shop
    plan = {"status": "ok", "name": {"ar": "هامش", "en": "Margin"}, "table": "sales", "agg": "margin", "column": None,
            "scope": [], "per": None, "target": {"kind": "value", "number": 32}, "direction": "at_least", "deadline_months": 3}
    out = G.help_goal(project, "هامش 32%", {}, StubLLM(plan))
    L = out["levers"]
    assert L and L["kind"] == "margin" and L["rows"]
    juice = next(x for x in L["rows"] if x["key"] == "juice")
    assert juice["new_price"] == pytest.approx(7.5 / 0.68)               # cost / (1 - 32%)
    assert out["target"]["default"] == 32 and out["target"]["group_by"] is None


def test_unclear_and_unknown_values_ask_back(clinic):  # noqa: F811
    project, _ = clinic
    out = G.help_goal(project, "حسن الأداء", {}, StubLLM({"status": "unclear", "message": {"ar": "أي مقياس؟", "en": "Which measure?"}}))
    assert out["status"] == "clarification" and out["message"]["ar"] == "أي مقياس؟"
    plan = {"status": "ok", "table": "visits", "agg": "avg", "column": "wait", "scope": [{"column": "department", "values": ["Radiology"]}],
            "target": {"kind": "value", "number": 10}, "direction": "at_most"}
    out = G.help_goal(project, "الأشعة", {}, StubLLM(plan))
    assert out["status"] in ("clarification", "no_data")
    plan = {"status": "ok", "table": "visits", "agg": "margin", "target": {"kind": "value", "number": 10}}
    assert G.help_goal(project, "هامش", {}, StubLLM(plan))["status"] == "unsupported"   # no price / cost here


def test_goal_to_match_another_groups_current_level(clinic):  # noqa: F811
    project, df = clinic
    plan = {"status": "ok", "name": {"ar": "زيارات العيادات", "en": "OPD visits"}, "table": "visits", "agg": "count",
            "scope": [{"column": "department", "values": ["OPD"]}],
            "target": {"kind": "match", "of": [{"column": "department", "values": ["ER"]}]}, "direction": "at_least",
            "basis": "month"}
    out = G.help_goal(project, "زيارات العيادات تصل لمستوى الطوارئ الشهري الحالي", {}, StubLLM(plan))
    assert out["status"] == "ok"
    a = out["assessment"]
    m = df.assign(m=df.day.dt.strftime("%Y-%m"))
    last = a["period"]["en"]                       # the same last complete month for both groups
    assert a["current"] == len(m[(m.m == last) & (m.department == "OPD")])
    assert a["reference"]["value"] == len(m[(m.m == last) & (m.department == "ER")]) == a["target"]
    assert "ER" in out["card"]["understood"]["ar"]
    bad = dict(plan, target={"kind": "match", "of": []})
    assert G.help_goal(project, "x", {}, StubLLM(bad))["status"] == "clarification"


def test_total_goal_without_basis_asks_month_or_whole_period(clinic):  # noqa: F811
    project, df = clinic
    plan = {"status": "ok", "table": "visits", "agg": "count", "scope": [{"column": "department", "values": ["OPD"]}],
            "target": {"kind": "match", "of": [{"column": "department", "values": ["ER"]}]}, "direction": "at_least"}
    out = G.help_goal(project, "العيادات لمستوى الطوارئ", {}, StubLLM(plan))
    assert out["status"] == "clarification" and len(out["options"]) == 2
    whole = G.help_goal(project, "x", {}, StubLLM(dict(plan, basis="total")))
    a = whole["assessment"]
    assert whole["status"] == "ok" and a["basis"] == "total"
    assert a["totals"]["reference"] - a["totals"]["current"] == pytest.approx(
        (a["target"] - a["current"]) * a["totals"]["months"])   # the same gap, total or per average month
    assert G.help_goal(project, "x", {}, StubLLM(dict(plan, basis="month")))["status"] == "ok"
    pct = dict(plan, target={"kind": "change_pct", "number": 10})
    assert G.help_goal(project, "x", {}, StubLLM(pct))["status"] == "ok"     # a % change reads the same either way


def test_improve_without_a_number_builds_a_plan(clinic):  # noqa: F811
    project, df = clinic
    plan = {"status": "ok", "table": "visits", "agg": "avg", "column": "wait",
            "scope": [{"column": "department", "values": ["OPD"]}], "target": {"kind": "improve"}, "direction": "at_most"}
    out = G.help_goal(project, "كيف أقلل الانتظار في العيادات؟", {}, StubLLM(plan))
    assert out["status"] == "ok"
    c, a = out["card"], out["assessment"]
    assert c["plan"] and c["plan"]["steps"] and c["lead"]["ar"].startswith("يمكن خفض")
    # the doctors drive OPD waiting (D3 ~35 min, D4 ~28): the plan names the slow one and the target is below today
    assert any("D3" in st["detail"]["ar"] for st in c["plan"]["steps"])
    assert a["target"] < a["current"] and a["verdict"] in ("realistic", "ambitious")
    assert len(c["plan"]["milestones"]) == 3 and c["options"]
