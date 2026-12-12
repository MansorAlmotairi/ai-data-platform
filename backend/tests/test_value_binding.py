import duckdb

from app.agents.analyst import _closest_value, _norm_value


def test_value_spelling_variants_are_matched():
    assert _norm_value("الإيرادات") == _norm_value("إيرادات")
    assert _norm_value("Revenue ") == _norm_value("revenue")
    con = duckdb.connect()
    con.execute("CREATE TABLE t (k VARCHAR)")
    con.execute("INSERT INTO t VALUES ('إيرادات'), ('مصروفات'), ('إيرادات')")
    assert _closest_value(con, "t", "k", "الإيرادات") == "إيرادات"
    assert _closest_value(con, "t", "k", "رواتب") is None
