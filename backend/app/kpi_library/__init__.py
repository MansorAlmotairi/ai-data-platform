"""Loads the per-domain KPI libraries (YAML) and builds generic KPIs for unknown domains."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

HERE = Path(__file__).parent
MEASURE_SUM_ROLES = {"amount", "quantity", "count"}
MEASURE_AVG_ROLES = {"price", "cost", "salary", "duration", "rating", "age", "percentage"}


@lru_cache
def load_library(domain: str) -> dict | None:
    path = HERE / f"{domain}.yaml"
    if not path.exists():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def generic_kpis(semantic: dict) -> list[dict]:
    """KPIs that make sense for any table, built from column roles (no LLM needed)."""
    out = []
    for t in semantic["tables"]:
        tn = t["name"]
        title = t["description"]
        out.append({"id": f"{tn}__rows", "name": {"ar": f"عدد السجلات - {title['ar']}", "en": f"Records - {title['en']}"},
                    "format": "integer", "spec": {"shape": "scalar", "table": tn, "measure": {"agg": "count"}}})
        dates = [c for c in t["columns"] if c["type"] in ("date", "timestamp")]
        for c in t["columns"]:
            dn = c["display_name"]
            col = "{" + c["name"] + "}"
            if c["type"] in ("integer", "float") and c["role"] in MEASURE_SUM_ROLES | MEASURE_AVG_ROLES:
                agg = "sum" if c["role"] in MEASURE_SUM_ROLES else "avg"
                prefix = ("إجمالي", "Total") if agg == "sum" else ("متوسط", "Average")
                out.append({"id": f"{tn}__{agg}_{c['name']}",
                            "name": {"ar": f"{prefix[0]} {dn['ar']}", "en": f"{prefix[1]} {dn['en']}"},
                            "format": "currency" if c["unit"] == "currency" else "number",
                            "spec": {"shape": "scalar", "table": tn, "measure": {"agg": agg, "expr": col}}})
                if dates:
                    out.append({"id": f"{tn}__{agg}_{c['name']}_by_month",
                                "name": {"ar": f"{prefix[0]} {dn['ar']} شهرياً", "en": f"Monthly {prefix[1].lower()} {dn['en']}"},
                                "format": "currency" if c["unit"] == "currency" else "number",
                                "spec": {"shape": "timeseries", "table": tn,
                                         "time": {"column": "{" + dates[0]["name"] + "}", "grain": "month"},
                                         "measure": {"agg": agg, "expr": col}}})
            elif c["role"] in ("category", "entity_name") and c["type"] == "text":
                out.append({"id": f"{tn}__count_by_{c['name']}",
                            "name": {"ar": f"عدد السجلات حسب {dn['ar']}", "en": f"Records by {dn['en']}"},
                            "format": "integer",
                            "spec": {"shape": "breakdown", "table": tn, "group_by": col,
                                     "measure": {"agg": "count"}, "sort": "desc", "limit": 15}})
        if dates:
            out.append({"id": f"{tn}__rows_by_month",
                        "name": {"ar": f"عدد السجلات شهرياً - {title['ar']}", "en": f"Records per month - {title['en']}"},
                        "format": "integer",
                        "spec": {"shape": "timeseries", "table": tn,
                                 "time": {"column": "{" + dates[0]["name"] + "}", "grain": "month"},
                                 "measure": {"agg": "count"}}})
    return out
