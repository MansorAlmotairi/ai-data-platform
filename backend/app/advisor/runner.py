"""Runs the advisor tools that fit a project's data, ranks the cards and saves advisor.json.
A card can be recomputed with edited assumptions (offer margin / length / discount, target margin,
lead time, price change...)."""

from __future__ import annotations

import traceback
from datetime import datetime

from app.advisor import domain as D
from app.advisor import lenses as L
from app.advisor import tools as T
from app.advisor.core import Advisor, AdvisorError, load_settings, open_advisor, save_settings
from app.engine.storage import Project

MAX_CARDS = 12


# Which kind of recommendation comes first when cards compete for the 12 places: one card of every tool is
# taken in this order before any tool gets a second card.
ORDER = ["offer", "workload", "outcome_rates", "emerging", "peer_gaps", "trend_drivers", "margins", "cross_sell",
         "menu_engineering", "stock_plan", "expiry_risk", "churn_risk", "pay_equity", "attrition_hotspots",
         "rent_benchmark", "carrier_choice", "weak_subjects", "expense_watch", "performance_gaps", "what_if",
         "staff_workload", "trends", "time_patterns", "concentration"]


def _plan(adv: Advisor) -> list[tuple[str, callable]]:
    r = adv.main_table()
    s = adv.sales_table()          # items with a selling price and a cost (may differ from r)
    steps = []
    if s is not None:
        steps += [
            ("offer", lambda: T.offer(adv, s)),
            ("margins", lambda: T.margins(adv, s)),
            ("cross_sell", lambda: T.cross_sell(adv, s)),
            ("menu_engineering", lambda: D.menu_engineering(adv, s)),
            ("what_if_price", lambda: T.what_if_price(adv, s)),
        ]
    steps += [
        ("stock_plan", lambda: D.stock_plan(adv, r)),
        ("expiry_risk", lambda: D.expiry_risk(adv)),
        ("staff_workload", lambda: D.staff_workload(adv)),
        ("churn_risk", lambda: D.churn_risk(adv)),
        ("pay_equity", lambda: D.pay_equity(adv)),
        ("attrition_hotspots", lambda: D.attrition_hotspots(adv)),
        ("rent_benchmark", lambda: D.rent_benchmark(adv)),
        ("carrier_choice", lambda: D.carrier_choice(adv)),
        ("weak_subjects", lambda: D.weak_subjects(adv)),
        ("expense_watch", lambda: D.expense_watch(adv, r)),
        ("performance_gaps", lambda: T.performance_gaps(adv, r)),
    ]
    steps += [("trends", lambda: T.trends(adv, r)), ("time_patterns", lambda: T.time_patterns(adv, r)),
              ("concentration", lambda: T.concentration(adv, r))]
    # general lenses: they read the shape of the data, whatever the domain
    steps += [("workload", lambda: L.workload(adv)), ("outcome_rates", lambda: L.outcome_rates(adv)),
              ("emerging", lambda: L.emerging(adv)), ("peer_gaps", lambda: L.peer_gaps(adv)),
              ("trend_drivers", lambda: L.trend_drivers(adv))]
    return steps


def advise(project: Project, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    cards, skipped = [], []
    with open_advisor(project) as adv:
        for name, fn in _plan(adv):
            try:
                cards += fn()
            except Exception as exc:  # one tool failing never blocks the others
                skipped.append({"tool": name, "error": str(exc).splitlines()[0][:300], "trace": traceback.format_exc()[-1500:]})
        settings = adv.settings
    # variety first: the best card of every tool (in ORDER), then the second best of every tool
    by_tool: dict[str, list] = {}
    for c in sorted(cards, key=lambda c: -(c.priority or 0)):
        by_tool.setdefault(c.tool, []).append(c)
    rank = {n: i for i, n in enumerate(ORDER)}
    tools = sorted(by_tool, key=lambda n: rank.get(n, len(ORDER)))
    ranked = [by_tool[n][k] for k in range(2) for n in tools if len(by_tool[n]) > k]
    out = {"generated": datetime.now().isoformat(timespec="seconds"), "settings": settings,
           "cards": [c.to_dict() for c in ranked[:MAX_CARDS]], "skipped": skipped}
    project.save("advisor", out)
    say("advisor", f"{len(out['cards'])} recommendations")
    return out


RECOMPUTE = {
    "offer": lambda adv, r, p, a: T.offer(adv, r, items=p["items"], days=int(a.get("days", p["days"])),
                                         margin=float(a.get("margin", p["margin"])), discount=a.get("discount"),
                                         branch=p.get("branch")),
    "margins": lambda adv, r, p, a: T.margins(adv, r),
    "what_if": lambda adv, r, p, a: T.what_if_price(adv, r, p.get("item"), float(a.get("change_pct", p.get("change_pct", 5)))),
    "stock_plan": lambda adv, r, p, a: D.stock_plan(adv, r),
}


def recompute(project: Project, card_id: str, assumptions: dict) -> dict:
    """Recompute one card with edited assumptions (settings-level ones are saved for the project)."""
    data = project.load("advisor") if project.has("advisor") else advise(project)
    card = next((c for c in data["cards"] if c["id"] == card_id), None)
    if card is None:
        raise AdvisorError("unknown recommendation")
    if card["tool"] not in RECOMPUTE:
        raise AdvisorError("this recommendation has no adjustable assumptions")
    shared = {k: v for k, v in assumptions.items() if k in ("target_margin_pct", "lead_time_days", "safety_stock_pct", "order_cover_days")}
    if shared:
        save_settings(project, shared)
    with open_advisor(project) as adv:
        r = adv.tables.get(card["params"].get("table")) or adv.main_table()
        new = RECOMPUTE[card["tool"]](adv, r, card["params"], assumptions)
    match = next((c for c in new if c.id.split(":")[0] == card_id.split(":")[0]), None)
    if match is None:
        raise AdvisorError("with these assumptions the recommendation no longer applies")
    d = match.to_dict()
    d["id"] = card_id
    data["cards"] = [d if c["id"] == card_id else c for c in data["cards"]]
    project.save("advisor", data)
    return d


def settings(project: Project) -> dict:
    return load_settings(project)
