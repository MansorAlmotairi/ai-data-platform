from app.engine.explore import _combine_ok, _pareto, _shift_year
from datetime import date


def test_sum_must_equal_its_parts():
    main = {"additive": True}
    assert _combine_ok(main, [(10, 1), (5.5, 3)], 15.5)
    assert not _combine_ok(main, [(10, 1), (5, 3)], 15.5)


def test_average_is_checked_with_weights():
    main = {"avg": True}
    assert _combine_ok(main, [(80, 10), (60, 30)], 65)       # (80*10 + 60*30) / 40
    assert not _combine_ok(main, [(80, 10), (60, 30)], 70)   # the plain mean of the averages would be wrong


def test_pareto_top_share():
    items = [{"value": v} for v in [50, 20, 10, 5, 5, 4, 3, 1, 1, 1]]
    p = _pareto(items, 100)
    assert round(p["top20_share"], 6) == 70 and p["curve"][-1] == [100.0, 100.0]


def test_leap_day_shifts_to_28th():
    assert _shift_year(date(2024, 2, 29), -1) == date(2023, 2, 28)


def test_report_number_text():
    from app.reports.analytic import compact, money_text, plain
    assert plain(311780.68, "money") == "311,780.68" and plain(9975.0, "integer") == "9,975"
    assert compact(645490.8, "money", "ar") == "645.5 ألف" and compact(1.4e9, "money", "en") == "1.4B"
    assert compact(36.11, "number", "ar") == "36.11"
    out = str(money_text("بقيمة ⁨56,585.52 ر.س⁩ مقابل 10 طلبات"))
    assert out.count('class="riyal"') == 1 and "ر.س" not in out and "10 طلبات" in out
