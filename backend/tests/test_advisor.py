"""Advisor: offer pricing respects the margin, break-even and scenarios are exact, basket pairs are verified,
loss-making products and reorder needs are found (no LLM)."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.advisor import domain as D
from app.advisor import tools as T
from app.advisor.core import nice_price, open_advisor, save_settings
from app.engine.db import write_conn


def bi(s):
    return {"ar": s, "en": s}


def col(name, ctype, role):
    return {"name": name, "type": ctype, "role": role, "display_name": bi(name), "description": bi(name), "is_pii": False}


PRODUCTS = {"tea": (10.0, 7.0), "sugar": (8.0, 6.0), "rice": (40.0, 30.0), "pot": (45.0, 28.0), "juice": (7.0, 7.5)}


@pytest.fixture
def shop(project):
    rng = np.random.default_rng(3)
    rows, line = [], 0
    start = date(2025, 1, 1)
    for inv in range(1, 3001):
        d = start + timedelta(days=int(rng.integers(0, 365)))
        basket = list(rng.choice(["tea", "rice", "juice", "pot"], size=int(rng.integers(1, 3)), replace=False,
                                 p=[.4, .35, .2, .05]))
        if "tea" in basket and rng.random() < .7:
            basket.append("sugar")  # tea and sugar go together
        for p in basket:
            line += 1
            q = int(rng.integers(1, 3))
            price, cost = PRODUCTS[p]
            rows.append({"__row_id": line, "line": f"L{line}", "invoice": f"F{inv}", "day": pd.Timestamp(d), "item": p,
                         "qty": q, "price": price, "cost": cost, "total": q * price})
    df = pd.DataFrame(rows)
    stock = pd.DataFrame({"__row_id": range(1, 6), "item": list(PRODUCTS), "on_hand": [5, 2000, 2000, 2000, 2000]})
    with write_conn(project) as con:
        for name, frame in (("sales", df), ("stock", stock)):
            con.register("f", frame)
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM f")
            con.execute(f"CREATE VIEW clean__{name} AS SELECT * FROM {name}")
            con.unregister("f")
    sales_cols = [col("line", "text", "id"), col("invoice", "text", "foreign_key"), col("day", "date", "date"),
                  col("item", "text", "entity_name"), col("qty", "integer", "quantity"), col("price", "float", "price"),
                  col("cost", "float", "cost"), col("total", "float", "amount")]
    stock_cols = [col("item", "text", "entity_name"), col("on_hand", "integer", "quantity")]
    project.save("semantic_model", {"domain": "retail", "summary": bi("shop"), "tables": [
        {"name": "sales", "rows": len(df), "columns": sales_cols, "description": bi("sales"), "grain": bi("line")},
        {"name": "stock", "rows": 5, "columns": stock_cols, "description": bi("stock"), "grain": bi("item")}]})
    project.save("kpi_plan", {"bindings": {"tables": {"sales": "sales"}, "values": {}, "columns": {
        "date": ["sales", "day"], "revenue": ["sales", "total"], "quantity": ["sales", "qty"], "unit_price": ["sales", "price"],
        "unit_cost": ["sales", "cost"], "product": ["sales", "item"], "invoice": ["sales", "invoice"]}}})
    project.save("metrics", {"kpis": []})
    project.save("profile", {"tables": [
        {"table": "sales", "columns": [{"name": c["name"], "distinct": df[c["name"]].nunique()} for c in sales_cols]},
        {"table": "stock", "columns": [{"name": "item", "distinct": 5}, {"name": "on_hand", "distinct": 2}]}]})
    return project, df


def test_nice_price_never_breaks_the_floor():
    assert nice_price(68.2, 66.0, 80.0) == 68.0
    assert nice_price(66.4, 66.3, 80.0) == 67.0     # rounding down would break the margin floor
    assert nice_price(3.1, 2.5, 3.25) == 3.0
    assert nice_price(3.2, 2.5, 3.25) < 3.25         # never the regular price


def test_basket_pairs_are_verified_and_found(shop):
    project, df = shop
    with open_advisor(project) as adv:
        pairs, info = T.baskets(adv, adv.tables["sales"])
    top = pairs[0]
    assert {top["a"], top["b"]} == {"sugar", "tea"} and top["lift"] > 1.5
    orders = df.groupby("invoice")["item"].apply(set)
    assert top["both"] == sum(1 for s in orders if {"tea", "sugar"} <= s)


def test_offer_math(shop):
    project, _ = shop
    with open_advisor(project) as adv:
        r = adv.tables["sales"]
        card = T.offer(adv, r, items=["rice", "pot"], days=3, margin=15)[0]
        p = card.params
        assert p["regular_price"] == pytest.approx(85) and p["unit_cost"] == pytest.approx(58)
        assert p["price"] >= 58 / 0.85 - 1e-9            # the minimum margin is kept
        assert p["break_even"] == pytest.approx(((85 - 58) / (p["price"] - 58) - 1) * 100)
        base = p["baseline"]
        for s in card.scenarios:
            u = float(__import__("re").search(r"[0-9.]+", s["label"]["en"]).group())
            assert s["values"]["profit"] == pytest.approx(base * (1 + u / 100) * (p["price"] - 58))
        # the user's own price below the margin floor is computed but flagged
        low = T.offer(adv, r, items=["rice", "pot"], days=3, margin=15, price=60)[0]
        assert "تحت" in low.finding["ar"] and "below" in low.finding["en"] and low.confidence == "low"


def test_loss_making_product_and_reorder(shop):
    project, _ = shop
    with open_advisor(project) as adv:
        r = adv.tables["sales"]
        loss = [c for c in T.margins(adv, r) if c.id.startswith("margin_loss")]
        assert loss and "juice" in loss[0].finding["en"]
        reorder = [c for c in D.stock_plan(adv, r) if c.id == "stock:reorder"]
        assert reorder and any(row[0] == "tea" for row in reorder[0].table["rows"])  # 5 units left of a fast seller


def test_settings_validation(shop):
    project, _ = shop
    from app.advisor.core import AdvisorError
    with pytest.raises(AdvisorError):
        save_settings(project, {"target_margin_pct": 120})
    assert save_settings(project, {"lead_time_days": 14})["lead_time_days"] == 14


def test_offer_keeps_the_required_margin_exactly(shop):
    import math
    project, _ = shop
    with open_advisor(project) as adv:
        card = T.offer(adv, adv.tables["sales"], items=["rice", "pot"], days=3, margin=15)[0]
    p = card.params
    assert p["price"] == pytest.approx(math.ceil(58 / 0.85 * 100) / 100)   # cost / (1 - 15%), up to the coin
    assert p["chosen_margin"] == pytest.approx(15, abs=0.05)
    assert "بالضبط" in card.finding["ar"] and "تكلفة كل منتج" in card.finding["ar"]
    assert card.confidence != "low" and card.why is None
