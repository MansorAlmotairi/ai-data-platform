"""The two KPI engines (DuckDB SQL and pandas) must agree, and the verifier must catch disagreement."""

import pandas as pd
import pytest

from app.engine.db import safe_conn, write_conn
from app.engine.metric_spec import (Bindings, KPISpec, PandasEngine, Resolver, SpecError, run_sql,
                                    sort_groups)
from app.verification.checks import verify


@pytest.fixture
def env(project):
    sales = pd.DataFrame({
        "__row_id": range(1, 9),
        "day": pd.to_datetime(["2025-01-03", "2025-01-20", "2025-02-02", "2025-02-15",
                               "2025-03-01", "2025-03-09", None, "2025-03-30"]),
        "product": ["تفاح", "موز", "تفاح", None, "موز", "تفاح", "موز", "عنب"],
        "qty": [2, 1, 3, 5, None, 4, 1, 2],
        "price": [10.0, 4.5, 10.0, 7.0, 4.5, 11.0, 4.5, 20.0],
        "cost": [6.0, 3.0, 6.0, 5.0, 3.0, 6.0, 3.0, 25.0],
        "status": ["paid", "paid", "void", "paid", "paid", "paid", "paid", "paid"],
    })
    staff = pd.DataFrame({"__row_id": [1, 2, 3], "product": ["تفاح", "تفاح", "موز"],
                          "role": ["seller", "seller", "seller"]})
    with write_conn(project) as con:
        for name, df in (("sales", sales), ("staff", staff)):
            con.register("df", df)
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM df")
            con.execute(f"CREATE VIEW clean__{name} AS SELECT * FROM {name}")
            con.unregister("df")
    b = Bindings({"s": "sales"}, {"qty": ("sales", "qty"), "price": ("sales", "price"),
                                  "product": ("sales", "product"), "day": ("sales", "day")}, {"void": "void"})
    r = Resolver(b, {"sales": list(sales.columns[1:]), "staff": list(staff.columns[1:])})
    return project, r


def run_both(env, raw):
    project, r = env
    spec = KPISpec.model_validate(raw)
    with safe_conn(project) as con:
        a = run_sql(con, spec, r)
        b = PandasEngine(con, r).run(spec)
    return spec, a, b, verify(spec, a, b)


SPECS = [
    {"shape": "scalar", "table": "s", "measure": {"agg": "sum", "expr": "{qty} * {price}"}},
    {"shape": "scalar", "table": "s", "measure": {"agg": "avg", "expr": "{price}"}},
    {"shape": "scalar", "table": "s", "measure": {"agg": "count"}, "filters": [{"column": "{status}", "op": "!=", "value": "$void"}]},
    {"shape": "scalar", "table": "s", "measure": {"agg": "count_distinct", "expr": "{product}"}},
    {"shape": "scalar", "table": "s", "measure": {"agg": "median", "expr": "{qty}"}},
    {"shape": "scalar", "table": "s", "ratio": {"numerator": {"agg": "sum", "expr": "{qty} * ({price} - {cost})"},
                                                "denominator": {"agg": "sum", "expr": "{qty} * {price}"}, "scale": 100}},
    {"shape": "breakdown", "table": "s", "group_by": "{product}", "measure": {"agg": "sum", "expr": "{qty}"}, "sort": "desc"},
    {"shape": "breakdown", "table": "s", "group_by": "{product}", "measure": {"agg": "count",
     "filters": [{"column": "{status}", "op": "=", "value": "paid"}]}},
    {"shape": "timeseries", "table": "s", "time": {"column": "{day}", "grain": "month"}, "measure": {"agg": "sum", "expr": "{qty} * {price}"}},
    {"shape": "timeseries", "table": "s", "time": {"column": "{day}", "grain": "quarter"}, "measure": {"agg": "count"}},
    {"shape": "breakdown", "table": "s", "group_by": "{product}", "ratio": {
        "numerator": {"agg": "count"}, "denominator": {"agg": "count", "table": "staff", "group_by": "{product}"}}},
    {"shape": "rank", "table": "s", "rank": {"columns": ["{product}", "{day}"], "order_by": "{qty} * {price}", "direction": "desc", "limit": 3}},
]


@pytest.mark.parametrize("raw", SPECS, ids=lambda s: s["shape"] + "-" + str(abs(hash(str(s))) % 1000))
def test_engines_agree(env, raw):
    _, a, b, check = run_both(env, raw)
    assert check["status"] == "verified", (a, b, check)


def test_known_values(env):
    _, a, _, _ = run_both(env, SPECS[0])
    assert a["value"] == pytest.approx(20 + 4.5 + 30 + 35 + 44 + 4.5 + 40)
    spec, a, _, check = run_both(env, SPECS[6])
    assert a["groups"] == {"تفاح": 9, "موز": 2, None: 5, "عنب": 2}
    assert [i["key"] for i in sort_groups(a["groups"], spec)] == ["تفاح", None, "عنب", "موز"]
    assert any(c["check"] == "total_consistency" and c["passed"] for c in check["checks"])
    _, a, _, _ = run_both(env, SPECS[10])  # visits per staff member
    assert a["groups"]["تفاح"] == 1.5 and a["groups"]["موز"] == 3 and a["groups"]["عنب"] is None


def test_verifier_detects_disagreement(env):
    spec, a, b, _ = run_both(env, SPECS[0])
    b["value"] += 0.01
    assert verify(spec, a, b)["status"] == "failed"


@pytest.mark.parametrize("raw, msg", [
    ({"shape": "scalar", "table": "s", "measure": {"agg": "sum", "expr": "{nope}"}}, "unknown column"),
    ({"shape": "scalar", "table": "s", "measure": {"agg": "sum", "expr": "{qty}; DROP TABLE sales"}}, "expression"),
    ({"shape": "scalar", "table": "s", "measure": {"agg": "sum", "expr": "read_csv('x')"}}, "expression"),
    ({"shape": "scalar", "table": "s", "measure": {"agg": "count"}, "filters": [{"column": "{status}", "value": "$missing"}]}, "unbound"),
    ({"shape": "breakdown", "table": "s", "measure": {"agg": "count"}}, "group_by"),
])
def test_bad_specs_rejected(env, raw, msg):
    project, r = env
    with pytest.raises(SpecError, match=msg):
        r.required(KPISpec.model_validate(raw))


def test_column_to_column_filter(env):
    """Rows where price < cost: only the 'عنب' line (20 < 25)."""
    raw = {"shape": "breakdown", "table": "s", "group_by": "{product}",
           "filters": [{"column": "{price}", "op": "<", "value": "{cost}"}],
           "measure": {"agg": "sum", "expr": "{qty} * ({price} - {cost})"}}
    _, a, _, check = run_both(env, raw)
    assert check["status"] == "verified"
    assert a["groups"] == {"عنب": -10}


def test_difference_and_new_grains(env):
    """revenue of paid lines minus revenue of void lines; hour of day and day of week groupings."""
    diff = {"shape": "scalar", "table": "s", "difference": {
        "left": {"agg": "sum", "expr": "{qty} * {price}", "filters": [{"column": "{status}", "op": "=", "value": "paid"}]},
        "right": {"agg": "sum", "expr": "{qty} * {price}", "filters": [{"column": "{status}", "op": "=", "value": "void"}]}}}
    _, a, _, check = run_both(env, diff)
    assert check["status"] == "verified" and a["value"] == pytest.approx(20 + 4.5 + 35 + 44 + 4.5 + 40 - 30)
    grouped = dict(diff, shape="breakdown", group_by="{product}")
    _, a, _, check = run_both(env, grouped)
    assert check["status"] == "verified" and a["groups"]["تفاح"] == pytest.approx(20 + 44 - 30)
    for grain in ("hour", "weekday"):
        spec = {"shape": "timeseries", "table": "s", "time": {"column": "{day}", "grain": grain}, "measure": {"agg": "count"}}
        _, a, _, check = run_both(env, spec)
        assert check["status"] == "verified", (grain, check)
    assert "5 Friday" in a["groups"]  # 2025-01-03 was a Friday
