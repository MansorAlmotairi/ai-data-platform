"""Quality agent on a small hand-made dataset (no LLM: the semantic model is written by hand),
plus the SQL safety guard."""

import pytest

from app.agents.quality import run_quality
from app.engine.db import UnsafeSQLError, assert_safe_expression, assert_safe_select, safe_conn, write_conn
from app.engine.infer import build_typed_table, types_to_dict
from app.engine.ingest import ingest_files
from app.engine.profile import profile_table

CSV = """inv,day,product,qty,price,total
1,2025-01-01,tea,2,10,20
2,2025-01-02,tea,1,10,10
3,2025-01-03,tea,3,10,30
4,2025-01-04,tea,1,10,10
5,2025-01-05,tea,2,1000,2000
6,2025-01-06,milk,1,5,5
7,2025-01-07,milk,2,5,10
8,2025-01-08,milk,1,5,5
9,2025-01-09,milk,3,5,15
10,2025-01-10,milk,-2,5,-10
11,2099-01-01,milk,1,5,5
12,2025-01-12,milk,2,5,99
13,2025-01-13,,1,5,5
13,2025-01-13,,1,5,5
14,2025-01-14,tea,x,10,10
""" + "".join(f"{i},2025-02-{i - 14:02d},{'tea' if i % 2 else 'milk'},1,{10 if i % 2 else 5},{10 if i % 2 else 5}\n"
              for i in range(15, 43))  # 28 clean rows (1..28 Feb)


def col(name, ctype, role, **kw):
    base = dict(name=name, type=ctype, role=role, display_name={"ar": name, "en": name}, description={"ar": "", "en": ""},
                unit=None, non_negative=False, must_be_positive=False, valid_min=None, valid_max=None,
                can_be_future=False, is_pii=False)
    base.update(kw)
    return base


@pytest.fixture
def report(project, tmp_path):
    path = tmp_path / "sales.csv"
    path.write_text(CSV, encoding="utf-8")
    with write_conn(project) as con:
        (src,) = ingest_files(con, project, [path])
        types = types_to_dict(build_typed_table(con, src.table, src.columns))
        prof = profile_table(con, src.table, types)
    project.save("profile", {"tables": [prof], "relations": []})
    project.save("semantic_model", {"domain": "retail", "relations": [], "tables": [{
        "name": "sales", "rows": prof["rows"], "primary_key": "inv",
        "columns": [col("inv", "integer", "id"), col("day", "date", "date"), col("product", "text", "category"),
                    col("qty", "integer", "quantity", must_be_positive=True), col("price", "float", "price", must_be_positive=True),
                    col("total", "float", "amount")],
        "rules": [{"id": "total", "type": "calculation_mismatch", "description": {"ar": "الإجمالي", "en": "total"},
                   "condition_sql": 'abs("total" - "qty" * "price") <= 0.01', "columns": ["total", "qty", "price"]},
                  {"id": "evil", "type": "consistency", "description": {"ar": "x", "en": "x"},
                   "condition_sql": "(SELECT 1) = 1", "columns": ["qty", "price"]}],
    }]})
    return run_quality(project), project


def by_type(rep):
    out = {}
    for i in rep["issues"]:
        out.setdefault(i["type"], []).append(i)
    return out


def test_issues_found(report):
    rep, _ = report
    t = by_type(rep)
    keys = lambda kind: sorted(k for i in t[kind] for k in i["keys_sample"])  # noqa: E731
    assert keys("duplicate_row") == ["13"]
    assert keys("invalid_type") == ["14"]
    assert keys("non_positive_value") == ["10"]
    assert keys("future_date") == ["11"]
    assert keys("rule_violation") == ["12"]
    assert keys("outlier") == ["5"]  # 1000 vs usual 10 for tea
    assert keys("missing_value") == ["13", "13"] or keys("missing_value") == ["13"]
    assert "duplicate_key" not in t  # exact copies are reported once, as duplicate_row
    assert rep["skipped_rules"] and rep["skipped_rules"][0]["rule"] == "evil"


def test_clean_view_excludes_critical_rows(report):
    rep, project = report
    with safe_conn(project) as con:
        kept = sorted(r[0] for r in con.execute('SELECT inv FROM clean__sales').fetchall())
    assert kept == [1, 2, 3, 4, 6, 7, 8, 9, 13, *range(15, 43)]  # 5,10,11,12,14 removed; one copy of 13 kept
    s = rep["summary"]["tables"][0]
    assert s["excluded_rows"] == 6 and s["clean_rows"] == 37


@pytest.mark.parametrize("sql", [
    "SELECT 1; DROP TABLE x",
    "SELECT * FROM read_csv('C:/secret.csv')",
    "ATTACH 'x.db'",
    "COPY t TO 'out.csv'",
    "INSTALL httpfs",
    "SELECT getenv('HOME')",
])
def test_unsafe_sql_rejected(sql):
    with pytest.raises(UnsafeSQLError):
        assert_safe_select(sql)


def test_safe_sql_allowed():
    assert_safe_select('SELECT "الكمية" * 2 FROM t WHERE x > 1')
    assert_safe_expression('abs("a" - "b" * "c") <= 0.01')
    assert_safe_expression("date_diff('day', \"a\", \"b\") = \"c\"")
    with pytest.raises(UnsafeSQLError):
        assert_safe_expression("(SELECT max(x) FROM t) > 1")


def test_rare_future_dates_warned_even_if_allowed(project, tmp_path):
    """If the semantic model wrongly allows future dates, rare future values still raise a warning."""
    rows = "".join(f"{i},2025-03-{i % 28 + 1:02d}\n" for i in range(1, 60)) + "60,2099-01-01\n"
    path = tmp_path / "hires.csv"
    path.write_text("emp,hired\n" + rows, encoding="utf-8")
    with write_conn(project) as con:
        (src,) = ingest_files(con, project, [path])
        types = types_to_dict(build_typed_table(con, src.table, src.columns))
        prof = profile_table(con, src.table, types)
    project.save("semantic_model", {"domain": "hr", "relations": [], "tables": [{
        "name": "hires", "rows": prof["rows"], "primary_key": "emp", "rules": [],
        "columns": [col("emp", "integer", "id"), col("hired", "date", "date", can_be_future=True)]}]})
    rep = run_quality(project)
    (issue,) = [i for i in rep["issues"] if i["type"] == "possible_future_date"]
    assert issue["severity"] == "warning" and issue["keys_sample"] == ["60"]
    assert rep["summary"]["tables"][0]["excluded_rows"] == 0


def test_timing_errors_blank_times_not_the_record(project, tmp_path):
    """An order whose times contradict each other still happened and was paid: only the times are left out. An
    impossible order date is replaced by the next time the row records (its pickup), so the order keeps its
    period. Proven copies are still excluded."""
    rows = "".join(f"{i},2025-03-{i % 28 + 1:02d} 10:00,2025-03-{i % 28 + 1:02d} 10:15,2025-03-{i % 28 + 1:02d} 10:40,50\n"
                   for i in range(1, 40))
    rows += "40,2025-03-05 12:00,2025-03-05 12:20,2025-03-05 11:50,70\n"   # delivered before it was picked up
    rows += "41,2099-03-06 18:00,2025-03-06 18:10,2025-03-06 18:30,80\n"   # order year typed wrong
    rows += "1,2025-03-02 10:00,2025-03-02 10:15,2025-03-02 10:40,50\n"    # a copy of order 1
    path = tmp_path / "orders.csv"
    path.write_text("order_id,ordered,picked,delivered,amount\n" + rows, encoding="utf-8")
    with write_conn(project) as con:
        (src,) = ingest_files(con, project, [path])
        types = types_to_dict(build_typed_table(con, src.table, src.columns))
        prof = profile_table(con, src.table, types)
    project.save("semantic_model", {"domain": "delivery", "relations": [], "tables": [{
        "name": "orders", "rows": prof["rows"], "primary_key": "order_id",
        "columns": [col("order_id", "integer", "id"), col("ordered", "timestamp", "datetime"),
                    col("picked", "timestamp", "datetime"), col("delivered", "timestamp", "datetime"),
                    col("amount", "float", "amount")],
        "rules": [{"id": "pick", "type": "date_order", "description": {"ar": "x", "en": "x"},
                   "condition_sql": '"picked" >= "ordered"', "columns": ["ordered", "picked"]},
                  {"id": "deliver", "type": "date_order", "description": {"ar": "x", "en": "x"},
                   "condition_sql": '"delivered" >= "picked"', "columns": ["picked", "delivered"]}]}]})
    rep = run_quality(project)
    s = rep["summary"]["tables"][0]
    assert s["excluded_rows"] == 1  # only the copy
    with safe_conn(project) as con:
        total, n = con.execute("SELECT sum(amount), count(*) FROM clean__orders").fetchone()
        r40 = con.execute("SELECT ordered, picked, delivered FROM clean__orders WHERE order_id = 40").fetchone()
        r41 = con.execute("SELECT CAST(ordered AS VARCHAR), picked FROM clean__orders WHERE order_id = 41").fetchone()
    assert n == 41 and total == 39 * 50 + 70 + 80
    assert r40[0] is not None and r40[1] is None and r40[2] is None  # the record keeps its date, not its timings
    assert r41[0].startswith("2025-03-06 18:10") and r41[1] is not None  # placed by its pickup time
