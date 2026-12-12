import sqlite3

from app.engine.db import raw_table, write_conn
from app.engine.ingest import ingest_files


def test_sqlite_database_becomes_tables(project, tmp_path):
    path = tmp_path / "shop.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sales (invoice TEXT, day TEXT, product TEXT, qty INTEGER, price REAL)")
    db.executemany("INSERT INTO sales VALUES (?,?,?,?,?)",
                   [(f"I{i}", f"2025-01-{1 + i % 28:02d}", "tea" if i % 2 else "rice", 1 + i % 3, 4.5) for i in range(60)])
    db.execute("CREATE TABLE products (product TEXT, category TEXT)")
    db.executemany("INSERT INTO products VALUES (?,?)", [("tea", "drinks"), ("rice", "food")])
    db.execute("CREATE TABLE empty_one (x TEXT)")
    db.commit()
    db.close()
    with write_conn(project) as con:
        src = {s.sheet: s for s in ingest_files(con, project, [path])}
        assert set(src) == {"sales", "products"}  # the empty table is skipped
        assert src["sales"].rows == 60 and src["sales"].file == "shop.db"
        assert con.execute(f'SELECT count(*) FROM "{raw_table(src["products"].table)}"').fetchone()[0] == 2


def test_not_a_database_is_refused(project, tmp_path):
    import pytest
    from app.engine.ingest import IngestError
    bad = tmp_path / "x.db"
    bad.write_bytes(b"this is not sqlite")
    with write_conn(project) as con, pytest.raises(IngestError):
        ingest_files(con, project, [bad])
