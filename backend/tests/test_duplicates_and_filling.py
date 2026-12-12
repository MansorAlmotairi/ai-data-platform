"""Identical rows are excluded only when the data proves they are copies; missing values are filled
only when they follow exactly from the same row."""

import pytest

from app.agents.quality import run_quality
from app.engine.db import safe_conn, write_conn
from app.engine.infer import build_typed_table, types_to_dict
from app.engine.ingest import ingest_files
from app.engine.profile import profile_table


def col(name, ctype, role, **kw):
    base = dict(name=name, type=ctype, role=role, display_name={"ar": name, "en": name}, description={"ar": "", "en": ""},
                unit=None, non_negative=False, must_be_positive=False, valid_min=None, valid_max=None,
                can_be_future=False, is_pii=False)
    base.update(kw)
    return base


def base_lines(n=30):
    """Invoice lines: several lines share an invoice number; there is no unique line id."""
    prods = [("tea", 10.0), ("milk", 5.0), ("bread", 2.5)]
    out = []
    for i in range(n):
        p, price = prods[i % 3]
        q = 1 + i % 4
        out.append(f"INV-{i // 3:03d},2025-01-{1 + i % 28:02d},{p},{q},{price},{q * price}")
    return out


def analyse(project, tmp_path, lines, *, primary_key=None, duplicates=None, fill=True, extra_cols=None):
    header = "invoice,day,product,qty,price,total"
    path = tmp_path / "lines.csv"
    path.write_text(header + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    with write_conn(project) as con:
        (src,) = ingest_files(con, project, [path])
        types = types_to_dict(build_typed_table(con, src.table, src.columns))
        prof = profile_table(con, src.table, types)
    project.save("profile", {"tables": [prof], "relations": []})
    table = {
        "name": src.table, "rows": prof["rows"], "primary_key": primary_key, "rules": [], "fill_derivable": fill,
        "columns": [col("invoice", "text", "foreign_key"), col("day", "date", "date"), col("product", "text", "category"),
                    col("qty", "integer", "quantity"), col("price", "float", "price"), col("total", "float", "amount")],
    }
    if duplicates:
        table["duplicates"] = duplicates
    project.save("semantic_model", {"domain": "retail", "relations": [], "tables": [table]})
    rep = run_quality(project)
    with safe_conn(project) as con:
        clean = con.execute(f'SELECT count(*) FROM "clean__{src.table}"').fetchone()[0]
    return rep, clean, src.table


def kinds(rep):
    return {i["type"]: i for i in rep["issues"]}


def test_identical_invoice_lines_are_kept(project, tmp_path):
    lines = base_lines()
    lines.insert(10, lines[4])  # the same purchase twice, in different places
    lines.insert(20, lines[7])
    rep, clean, _ = analyse(project, tmp_path, lines, primary_key="invoice")  # invoice no. is shared: not a row id
    k = kinds(rep)
    assert "duplicate_row" not in k and k["identical_rows"]["severity"] == "warning"
    assert k["identical_rows"]["rows_affected"] == 2
    assert clean == 32  # nothing excluded


def test_block_pasted_twice_is_excluded(project, tmp_path):
    lines = base_lines()
    lines += lines[5:9]  # 4 consecutive lines pasted again at the end
    lines.insert(12, lines[2])  # plus one scattered identical line: kept
    rep, clean, _ = analyse(project, tmp_path, lines)
    k = kinds(rep)
    assert k["duplicate_block"]["severity"] == "critical" and k["duplicate_block"]["rows_affected"] == 4
    assert k["identical_rows"]["rows_affected"] == 1
    assert clean == 31


def test_repeated_unique_id_is_a_duplicate(project, tmp_path):
    lines = [f"L{i:03d}," + ln.split(",", 1)[1] for i, ln in enumerate(base_lines())]  # unique line ids
    lines.insert(15, lines[3])
    rep, clean, _ = analyse(project, tmp_path, lines, primary_key="invoice")
    k = kinds(rep)
    assert k["duplicate_row"]["severity"] == "critical" and k["duplicate_row"]["details"]["basis"] == "row_id"
    assert clean == 30


@pytest.mark.parametrize("dup, excluded, kind", [
    ({"policy": "exclude", "judgment": "legitimate"}, 1, "duplicate_row"),
    ({"policy": "auto", "judgment": "duplicate"}, 1, "duplicate_row"),
    ({"policy": "keep", "judgment": "duplicate"}, 0, "identical_rows"),
])
def test_judgment_and_user_choice(project, tmp_path, dup, excluded, kind):
    lines = base_lines()
    lines.insert(10, lines[4])
    rep, clean, _ = analyse(project, tmp_path, lines, duplicates=dup)
    assert kind in kinds(rep)
    assert clean == 31 - excluded


def test_exact_values_are_filled(project, tmp_path):
    lines = base_lines()
    lines[0] = "INV-000,2025-01-01,tea,1,10.0,"       # total missing -> 1 x 10
    lines[1] = "INV-000,2025-01-02,milk,,5.0,10.0"    # qty missing -> 10 / 5 = 2
    lines[2] = "INV-000,2025-01-03,bread,3,,7.5"      # price missing -> 7.5 / 3 = 2.5
    lines[3] = "INV-001,2025-01-04,tea,abc,10.0,40"   # invalid text is an error, never overwritten
    rep, _, table = analyse(project, tmp_path, lines)
    filled = {i["columns"][0]: i for i in rep["issues"] if i["type"] == "filled_value"}
    assert set(filled) == {"total", "qty", "price"}
    assert "missing_value" not in kinds(rep) and "invalid_type" in kinds(rep)
    with safe_conn(project) as con:
        got = con.execute(f'SELECT qty, price, total FROM "{table}" ORDER BY __row_id LIMIT 4').fetchall()
    assert got[:3] == [(1, 10.0, 10.0), (2, 5.0, 10.0), (3, 2.5, 7.5)]
    assert got[3][0] is None

    # running the checks again gives the same result (fills are undone and redone, not stacked)
    rep2 = run_quality(project)
    assert [i["id"] for i in rep2["issues"]] == [i["id"] for i in rep["issues"]]


def test_filling_can_be_switched_off(project, tmp_path):
    lines = base_lines()
    lines[0] = "INV-000,2025-01-01,tea,1,10.0,"
    rep, _, _ = analyse(project, tmp_path, lines, fill=False)
    k = kinds(rep)
    assert "filled_value" not in k and k["missing_value"]["columns"] == ["total"]


def test_no_filling_when_the_relation_does_not_hold(project, tmp_path):
    lines = [ln.rsplit(",", 1)[0] + f",{7 + i}" for i, ln in enumerate(base_lines())]  # totals unrelated to qty x price
    lines[0] = "INV-000,2025-01-01,tea,1,10.0,"
    rep, _, _ = analyse(project, tmp_path, lines)
    assert "filled_value" not in kinds(rep)


def test_single_column_error_blanks_only_the_cell(project, tmp_path):
    """A negative price in a table without rules: only the cell is left out, the row still counts.
    With the rule total = qty x price in the model, the same error excludes the whole row."""
    lines = base_lines()
    lines[0] = "INV-000,2025-01-01,tea,1,-10.0,10.0"
    rep, clean, table = analyse(project, tmp_path, lines)
    assert clean == 30 and rep["summary"]["tables"][0]["blanked_cells"] == 1
    assert next(i for i in rep["issues"] if i["type"] == "negative_value")["scope"] == "cell"
    with safe_conn(project) as con:
        price, total = con.execute(f'SELECT min(price), sum(total) FROM "clean__{table}"').fetchone()
    assert price > 0 and total == pytest.approx(sum(float(x.rsplit(",", 1)[1]) for x in lines))

    from app.agents.quality import run_quality
    sem = project.load("semantic_model")
    sem["tables"][0]["rules"] = [{"id": "total", "type": "calculation_mismatch", "description": {"ar": "", "en": ""},
                                  "condition_sql": 'abs("total" - "qty" * "price") <= 0.01', "columns": ["total", "qty", "price"]}]
    project.save("semantic_model", sem)
    rep = run_quality(project)
    with safe_conn(project) as con:
        assert con.execute(f'SELECT count(*) FROM "clean__{table}"').fetchone()[0] == 29
    assert next(i for i in rep["issues"] if i["type"] == "negative_value")["scope"] == "row"
