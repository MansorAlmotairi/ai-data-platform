"""Advisor (agent 7): decision support for any domain.

Principle (same as the rest of the platform): the code computes, the LLM only chooses and words.
Every recommendation ("card") carries
  - verified numbers from the data (each base aggregate computed by DuckDB SQL and by pandas, compared),
  - explicit, editable assumptions (target margin, offer length, lead time, uplift scenarios...),
  - scenarios / break-even instead of promised outcomes, and a confidence level.
"""

from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from app.agents.insights import FSI, LRI, PDI, _ARABIC
from app.engine.db import clean_view, qi, safe_conn
from app.engine.formatting import fmt_change, fmt_number
from app.engine.metric_spec import Bindings, KPISpec, PandasEngine, Resolver, run_sql
from app.engine.storage import Project
from app.verification.checks import verify

DEFAULTS = {
    "currency": "SAR",
    "target_margin_pct": 15.0,     # minimum gross margin an offer / price must keep
    "offer_days": 3,               # length of a proposed offer
    "lead_time_days": 7,           # supplier lead time (inventory)
    "safety_stock_pct": 20.0,      # safety stock on top of lead-time demand
    "order_cover_days": 30,        # a purchase order should last this long after it arrives
    "uplift_scenarios": [10, 25, 50],  # % extra volume scenarios for offers / what-if
    "trend_months": 3,             # recent window compared with the window before it
    "min_group_rows": 20,          # smallest group that may be ranked / compared
}
CURRENCY = {"SAR": ("ر.س", "SAR"), "USD": ("$", "USD"), "AED": ("د.إ", "AED"), "EUR": ("€", "EUR")}


class AdvisorError(ValueError):
    pass


def load_settings(project: Project) -> dict:
    s = dict(DEFAULTS)
    if project.has("advisor_settings"):
        s.update({k: v for k, v in project.load("advisor_settings").items() if k in DEFAULTS})
    return s


def save_settings(project: Project, changes: dict) -> dict:
    s = load_settings(project)
    for k, v in changes.items():
        if k not in DEFAULTS:
            raise AdvisorError(f"unknown setting {k}")
        if k == "currency":
            if v not in CURRENCY:
                raise AdvisorError(f"currency must be one of {list(CURRENCY)}")
        elif k == "uplift_scenarios":
            if not isinstance(v, list) or not v or not all(isinstance(x, (int, float)) and 0 < x <= 500 for x in v):
                raise AdvisorError("uplift_scenarios must be a list of percentages (0..500)")
        else:
            v = float(v)
            if not math.isfinite(v) or v < 0 or (k == "target_margin_pct" and v >= 95):
                raise AdvisorError(f"invalid value for {k}")
        s[k] = v
    project.save("advisor_settings", {k: s[k] for k in DEFAULTS})
    return s


# ============================================================= the data model


@dataclass
class Roles:
    """What the columns of one table mean for decisions (bound KPI slots first, then column roles)."""
    table: str
    date: str | None = None
    timestamp: bool = False
    item: str | None = None          # product / menu item / sku
    category: str | None = None
    location: str | None = None      # branch / store / region / warehouse
    order: str | None = None         # invoice / order id (several lines per order)
    customer: str | None = None
    quantity: str | None = None
    price: str | None = None
    cost: str | None = None
    revenue: str | None = None       # line total; None -> quantity x price
    entities: list[str] = field(default_factory=list)   # all useful grouping columns
    measures: list[str] = field(default_factory=list)   # all numeric measures (amount/salary/...)
    types: dict[str, str] = field(default_factory=dict)
    roles: dict[str, str] = field(default_factory=dict)

    def revenue_expr(self) -> str | None:
        if self.revenue:
            return "{" + self.revenue + "}"
        if self.quantity and self.price:
            return "{" + self.quantity + "} * {" + self.price + "}"
        return None


SLOT_MAP = {  # bound KPI slots -> advisor roles (selling price / cost only from explicit slots)
   "item": ("product", "item", "stock_item", "subject", "unit"), "category": ("category", "unit_type", "plan"),
            "location": ("store", "warehouse", "region", "city", "department", "carrier", "section"),
            "order": ("invoice",), "customer": ("customer", "patient", "student", "customer_id"),
            "quantity": ("quantity",), "price": ("unit_price",), "cost": ("unit_cost",),
            "revenue": ("revenue", "amount", "visit_cost", "rent", "fee")}


NOT_GOODS_COST = ("ship", "freight", "deliver", "postage", "شحن", "توصيل", "نقل")


class Advisor:
    """Holds the project, a read-only connection and the verified-computation helpers for the tools."""

    def __init__(self, project: Project, con):
        self.project, self.con = project, con
        self.semantic = project.load("semantic_model")
        self.plan = project.load("kpi_plan")
        self.metrics = {m["id"]: m for m in project.load("metrics")["kpis"] if m["verification"]["status"] == "verified"}
        self.settings = load_settings(project)
        self.domain = self.semantic["domain"]
        cols = {t["name"]: [c["name"] for c in t["columns"]] for t in self.semantic["tables"]}
        types = {t["name"]: {c["name"]: c["type"] for c in t["columns"]} for t in self.semantic["tables"]}
        self.resolver = Resolver(Bindings({}, {}, {}), cols, types)
        self.engine = PandasEngine(con, self.resolver)
        self.rows = {t["name"]: t["rows"] for t in self.semantic["tables"]}
        self.tables = {t["name"]: self._roles(t) for t in self.semantic["tables"]}

    # -------------------------------------------------------------- roles
    def _roles(self, t: dict) -> Roles:
        name = t["name"]
        bound = {slot: col for slot, (tb, col) in self.plan["bindings"]["columns"].items() if tb == name}
        r = Roles(name, types={c["name"]: c["type"] for c in t["columns"]}, roles={c["name"]: c["role"] for c in t["columns"]})
        for attr, slots in SLOT_MAP.items():
            for s in slots:
                if s in bound and getattr(r, attr) is None:
                    setattr(r, attr, bound[s])
        by_role = lambda *roles: [c["name"] for c in t["columns"] if c["role"] in roles]  # noqa: E731
        dates = [c["name"] for c in t["columns"] if c["type"] in ("date", "timestamp") and c["role"] in ("date", "datetime")]
        r.date = bound.get("date") or bound.get("visit_date") or bound.get("ship_date") or (dates[0] if dates else None)
        r.timestamp = bool(r.date) and r.types.get(r.date) == "timestamp"
        r.item = r.item or next(iter(by_role("entity_name")), None)
        r.quantity = r.quantity or next((c for c in by_role("quantity") if r.types[c] in ("integer", "float")), None)
        r.price = r.price or next((c for c in by_role("price") if r.types[c] in ("integer", "float")), None)
        r.cost = r.cost or next((c for c in by_role("cost") if r.types[c] in ("integer", "float")), None)
        # a shipping / delivery charge is not the cost of the goods sold
        disp = {c["name"]: (c["name"] + " " + c["display_name"]["ar"] + " " + c["display_name"]["en"]).lower() for c in t["columns"]}
        if r.cost and any(w in disp.get(r.cost, "") for w in NOT_GOODS_COST):
            r.cost = None
        if r.revenue is None and not (r.quantity and r.price):
            r.revenue = next((c for c in by_role("amount") if r.types[c] in ("integer", "float")), None)
        n = max(1, t["rows"])
        prof = {c["name"]: c for p in self.project.load("profile")["tables"] if p["table"] == name for c in p["columns"]}
        for c in t["columns"]:
            d = prof.get(c["name"], {}).get("distinct") or 0
            if c["type"] == "text" and c["role"] in ("category", "entity_name", "geo", "foreign_key", "boolean") \
                    and 2 <= d <= max(500, n // 20) and not c.get("is_pii"):
                r.entities.append(c["name"])
            if c["type"] in ("integer", "float") and c["role"] in ("amount", "salary", "quantity", "price", "cost",
                                                                  "duration", "count", "rating", "percentage"):
                r.measures.append(c["name"])
        if r.order is None:  # an invoice / order number shared by several lines of the same order
            r.order = self._order_column(name, t, n)
        if r.order and r.order in r.entities:
            r.entities.remove(r.order)
        return r

    def sales_table(self) -> Roles | None:
        """The table with sold items, quantities, a selling price (or line total) and a unit cost."""
        cands = [r for r in self.tables.values() if r.item and r.quantity and r.cost and r.price
                 and r.cost != r.price and r.cost != r.revenue]
        cands.sort(key=lambda r: (bool(r.date), self.rows[r.table]), reverse=True)
        return cands[0] if cands else None

    def groupable(self, r: Roles, col: str | None) -> bool:
        """A column worth ranking/grouping by: a business entity, not an identifier with thousands of values."""
        if not col or r.roles.get(col) in ("id",):
            return False
        n = len(self.groups(r.table, col, "count"))
        return 2 <= n <= 300

    def _order_column(self, table: str, t: dict, rows: int) -> str | None:
        """A text id column whose values repeat on a few lines each (1.2 to 50 lines per value)."""
        for c in t["columns"]:
            if c["type"] != "text" or c["role"] not in ("id", "foreign_key"):
                continue
            n = self.con.execute(f"SELECT count(DISTINCT {qi(c['name'])}), count({qi(c['name'])}) "
                                 f"FROM {qi(clean_view(table))}").fetchone()
            if n[0] and 1.2 <= n[1] / n[0] <= 50:
                return c["name"]
        return None

    def main_table(self) -> Roles:
        """The table the business revolves around: the one with a date and a money/quantity measure, largest first."""
        scored = sorted(self.tables.values(), key=lambda r: (bool(r.date) and bool(r.measures or r.revenue_expr()),
                                                              self.rows[r.table]), reverse=True)
        return scored[0]

    # -------------------------------------------------- verified computation
    def compute(self, raw: dict) -> dict:
        """Run a KPI spec through both engines; raise unless they agree."""
        spec = KPISpec.model_validate(raw)
        sql_res = run_sql(self.con, spec, self.resolver)
        pd_res = self.engine.run(spec)
        check = verify(spec, sql_res, pd_res)
        if check["status"] == "failed":
            raise AdvisorError(f"verification failed: {check['checks']}")
        sql_res["verification"] = check
        return sql_res

    def scalar(self, table: str, agg: str, expr: str | None = None, filters: list | None = None) -> float | None:
        m = {"agg": agg, **({"expr": expr} if expr else {})}
        return self.compute({"shape": "scalar", "table": table, "measure": m, "filters": filters or []})["value"]

    def groups(self, table: str, by: str, agg: str, expr: str | None = None, filters: list | None = None) -> dict:
        m = {"agg": agg, **({"expr": expr} if expr else {})}
        res = self.compute({"shape": "breakdown", "table": table, "group_by": "{" + by + "}", "measure": m,
                            "filters": (filters or []) + [{"column": "{" + by + "}", "op": "not_null"}]})
        return {k: v for k, v in res["groups"].items() if k is not None}

    def series(self, table: str, date: str, grain: str, agg: str, expr: str | None = None, filters: list | None = None) -> dict:
        m = {"agg": agg, **({"expr": expr} if expr else {})}
        res = self.compute({"shape": "timeseries", "table": table, "time": {"column": "{" + date + "}", "grain": grain},
                            "measure": m, "filters": filters or []})
        return {k: v for k, v in res["groups"].items() if k is not None}

    def frame(self, table: str, cols: list[str]) -> pd.DataFrame:
        """Clean rows of the given columns. The clean table is loaded once (large tables are slow to convert);
        callers get a shallow copy, so adding or replacing a column never changes the cached frame."""
        # the verification engine already holds the whole clean table: slice it instead of loading again
        full = self.engine.df(table)
        return full[["__row_id", *dict.fromkeys(cols)]].copy(deep=False)

    def date_range(self, table: str, col: str):
        return self.con.execute(f"SELECT min(CAST({qi(col)} AS DATE)), max(CAST({qi(col)} AS DATE)) "
                                f"FROM {qi(clean_view(table))}").fetchone()

    def money(self) -> tuple[str, str]:
        return CURRENCY.get(self.settings["currency"], CURRENCY["SAR"])


@contextmanager
def open_advisor(project: Project):
    with safe_conn(project) as con:
        yield Advisor(project, con)


# ================================================================= cards


@dataclass
class Card:
    """One recommendation."""
    id: str
    tool: str
    priority: float                      # sort key: estimated impact in money when available, else relevance
    title: dict
    finding: dict                        # what the data shows (numbers inside)
    action: dict                         # what to do
    why: dict | None = None
    impact: dict | None = None           # {"value", "format", "kind": "exact" | "scenario" | "estimate", "text": {ar,en}}
    confidence: str = "medium"           # high | medium | low
    assumptions: list[dict] = field(default_factory=list)   # editable: {"key","label","value","unit","min","max","step"}
    scenarios: list[dict] = field(default_factory=list)     # [{"label": {ar,en}, "values": {...}}]
    table: dict | None = None            # {"columns": [{ar,en}...], "rows": [[...]]}
    extra_tables: list[dict] = field(default_factory=list)  # [{"title": {ar,en}, "columns", "formats", "rows"}]
    params: dict = field(default_factory=dict)              # what is needed to recompute the card
    checks: list[str] = field(default_factory=list)         # how its numbers were verified
    tags: list[str] = field(default_factory=list)
    details: list[dict] = field(default_factory=list)       # short supporting facts [{ar,en}] (context, causes)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


class T:
    """Bilingual text with formatted, direction-safe numbers: T("بلغ {a}", "reached {a}", a=(1234.5, "currency"))."""

    def __init__(self, adv: Advisor):
        self.adv = adv

    def num(self, value, fmt: str, lang: str) -> str:
        if fmt == "change":
            text = fmt_change(value, lang)
        elif fmt == "money":
            # fmt_number already writes «ر.س» / «SAR»: swap it for the project's own currency, never add a second one
            base = fmt_number(value, "currency", lang).removesuffix(" ر.س").removesuffix(" SAR")
            text = base + " " + self.adv.money()[0 if lang == "ar" else 1]
        else:
            text = fmt_number(value, fmt, lang)
        return (FSI if _ARABIC.search(text) else LRI) + text + PDI

    def __call__(self, ar: str, en: str, **vals) -> dict:
        out = {}
        for lang, tpl in (("ar", ar), ("en", en)):
            f = {k: (self.num(v[0], v[1], lang) if isinstance(v, tuple) else (v[lang] if isinstance(v, dict) else v))
                 for k, v in vals.items()}
            out[lang] = tpl.format(**f)
        return out


def bi(ar: str, en: str) -> dict:
    return {"ar": ar, "en": en}


def share(part, whole) -> float | None:
    return None if not whole else part / whole * 100


def pct_change(new, old) -> float | None:
    return None if old in (None, 0) or new is None else (new - old) / abs(old) * 100


def nice_price(target: float, floor: float, regular: float) -> float:
    """A round price near `target`, never below `floor` (the margin limit) and always below `regular`."""
    step = 0.25 if target < 10 else 0.5 if target < 20 else 1 if target < 300 else 5
    p = round(target / step) * step
    if p < floor:
        p = math.ceil(floor / step) * step
    if p >= regular:
        p = round(target, 2)
    return float(max(p, round(floor, 2)))
