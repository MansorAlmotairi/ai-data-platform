import pandas as pd

from app.advisor import lenses as L


def test_applicable_leaves_out_segments_where_outcome_never_happens():
    df = pd.DataFrame({"kind": ["er"] * 400 + ["clinic"] * 400,
                       "status": ["came"] * 400 + (["no-show"] * 80 + ["came"] * 320)})
    y = (df["status"] == "no-show").astype(float)
    base, excluded = L._applicable(df, y, ["kind"])
    assert excluded == {"kind": ["er"]}
    assert base.sum() == 400


def test_z_test_separates_real_gap_from_noise():
    assert L._z(220, 1000, 100, 1000) > L.Z_MIN       # 22% vs 10% on 1000 rows each
    assert L._z(11, 100, 10, 100) < L.Z_MIN           # 11% vs 10%: chance


def test_parent_is_the_most_specific_group_of_a_unit():
    df = pd.DataFrame({"doctor": [f"D{i % 12}" for i in range(600)],
                       "dept": [f"dep{(i % 12) // 4}" for i in range(600)],
                       "hospital": ["H"] * 600})
    assert L._parent(df, "doctor", ["dept", "hospital"]) == "dept"


def test_peer_outlier_found_only_against_peers():
    rows = []
    for d in range(8):
        for _ in range(50):
            rows.append({"doctor": f"D{d}", "dept": "A", "wait": 60.0 if d == 3 else 25.0 + d})
    f = L._peer_outlier(pd.DataFrame(rows), "doctor", "dept", "wait")
    assert f["unit"] == "D3" and f["rel"] > 1


def test_measures_that_move_together_make_one_peer_alert():
    import numpy as np
    from app.advisor.core import Roles
    rng = np.random.default_rng(1)
    rows = []
    for b in range(10):
        for _ in range(60):
            sub = (300.0 if b == 4 else 100.0 + b) * rng.uniform(0.9, 1.1)
            rows.append({"branch": f"B{b}", "subtotal": sub, "vat": sub * 0.15, "total": sub * 1.15,
                         "wait": 20.0 + (40 if b == 4 else 0) + rng.uniform(-1, 1) if b != 7 else 90.0})
    df = pd.DataFrame(rows)
    found = [(m, f) for m in ("subtotal", "vat", "total", "wait") if (f := L._peer_outlier(df, "branch", None, m))]
    groups = L._same_difference(df, Roles("t", revenue="total"), "branch", found)
    b4 = [g for g in groups if g[0][1]["unit"] == "B4"]
    assert len(b4) == 1 and b4[0][0][0] == "total" and {m for m, _ in b4[0]} == {"subtotal", "vat", "total"}


def test_alert_wording_helpers():
    from datetime import date
    from app.engine.naming import month_label, one_of, plural_noun, unit_noun
    assert unit_noun({"ar": "رمز الفرع", "en": "Branch Code"}) == {"ar": "الفرع", "en": "Branch"}
    assert plural_noun({"ar": "المدينة", "en": "City"}) == {"ar": "المدن", "en": "cities"}
    assert one_of({"ar": "عدد الطلبات", "en": "Number of Orders"}) == {"ar": "لكل طلب", "en": "per order"}
    assert month_label(date(2025, 12, 1))["ar"] == "ديسمبر 2025"


def test_verb_agrees_with_the_measure():
    from app.engine.naming import verb
    assert verb("التكلفة الإجمالية", "ارتفع") == "ارتفعت"
    assert verb("المبيعات", "تراجع") == "تراجعت"
    assert verb("إجمالي المبيعات", "ارتفع") == "ارتفع"
    assert verb("عدد الطلبات", "انخفض") == "انخفض"


def test_stock_period_and_cover():
    from app.advisor.domain import _cover_row, _period_days
    assert _period_days(" متوسط المبيعات الأسبوعية آخر 4 أسابيع ") == 7       # a weekly rate
    assert _period_days(" الكمية المباعة آخر 12 شهر ") == 360                 # a total over a window
    assert _period_days(" units sold last 90 days ") == 90
    assert _period_days(" الكمية المباعة ") is None                           # no period: not read as a rate
    r = _cover_row("P1", "حليب", on_hand=50, daily=10, base_daily=5, lead=7, unit_cost=2, safety=20)
    assert r["cover"] == 5 and r["status"] == "late"                     # runs out before any order can arrive
    assert r["order"] == 300 and r["order_cost"] == 600                  # empty on arrival: 30 days x 10
    assert _cover_row("P2", None, 80, 10, None, 7, None, 20)["status"] == "order_now"    # 8 days <= 7 + 4
    assert _cover_row("P3", None, 200, 10, None, 7, None, 20)["status"] == "ok"
    # lead time 10 days: the alert comes with 14 days left, and the order tops up what is left on arrival
    r = _cover_row("P5", None, on_hand=14 * 100, daily=100, base_daily=None, lead=10, unit_cost=None, safety=20)
    assert r["status"] == "order_now" and r["order_at_days"] == 14
    assert r["left_on_arrival"] == 400 and r["order"] == 100 * 30 - 400
    assert _cover_row("P6", None, 15 * 100, 100, None, 10, None, 20)["status"] == "ok"
