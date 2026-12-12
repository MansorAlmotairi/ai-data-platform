"""Verification layer: every KPI number must pass these checks before it is shown.

1. engines_agree      - DuckDB SQL and the independent pandas computation give the same answer
2. total_consistency  - for sums/counts, the groups add up to the overall total
3. non_negative       - counts are never negative
4. percent_bounds     - a share of a count lies in 0..100
5. has_data           - the KPI produced a value
"""

from __future__ import annotations

import math

from app.engine.metric_spec import KPISpec

REL_TOL, ABS_TOL = 1e-9, 1e-6


def same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return str(a) == str(b)


def verify(spec: KPISpec, sql_res: dict, pd_res: dict) -> dict:
    checks = []

    def add(name, ok, detail=""):
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    if spec.shape == "scalar":
        add("engines_agree", same(sql_res["value"], pd_res["value"]),
            f"sql={sql_res['value']} pandas={pd_res['value']}")
        values = [sql_res["value"]]
        add("has_data", sql_res["value"] is not None)
    elif spec.shape == "rank":
        a, b = sql_res["rows"], pd_res["rows"]
        ok = len(a) == len(b) and all(len(x) == len(y) and all(same(p, q) for p, q in zip(x, y)) for x, y in zip(a, b))
        add("engines_agree", ok, f"rows sql={len(a)} pandas={len(b)}")
        values = [row[-1] for row in a]
        add("has_data", bool(a))
    else:
        g1, g2 = sql_res["groups"], pd_res["groups"]
        diff = [k for k in set(g1) | set(g2) if k not in g1 or k not in g2 or not same(g1[k], g2[k])]
        add("engines_agree", not diff, f"{len(g1)} groups" + (f", differences in {diff[:5]}" if diff else ""))
        values = list(g1.values())
        add("has_data", any(v is not None for v in values))
        if spec.measure and spec.measure.agg in ("sum", "count") and "total" in sql_res:
            s = sum(v for v in values if v is not None)
            add("total_consistency", same(s, sql_res["total"]) and same(sql_res["total"], pd_res.get("total")),
                f"sum of groups={s} total={sql_res['total']}")

    counts = (spec.measure and spec.measure.agg in ("count", "count_distinct")) or (
        spec.ratio and spec.ratio.numerator.agg in ("count", "count_distinct")
        and spec.ratio.denominator.agg in ("count", "count_distinct"))
    if counts:
        add("non_negative", all(v is None or v >= 0 for v in values))
    if (spec.ratio and spec.ratio.scale == 100 and counts
            and (spec.ratio.numerator.table or spec.table) == (spec.ratio.denominator.table or spec.table)
            and not spec.ratio.denominator.group_by):
        add("percent_bounds", all(v is None or 0 <= v <= 100 for v in values))

    failed = [c for c in checks if not c["passed"]]
    if not failed:
        status = "verified"
    elif all(c["check"] == "has_data" for c in failed):
        status = "no_data"
    else:
        status = "failed"
    return {"status": status, "checks": checks}
