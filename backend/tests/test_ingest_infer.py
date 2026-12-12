"""Ingestion and type inference: encodings, delimiters, Arabic digits, date formats, invalid values."""

import pandas as pd

from app.engine.db import qi, write_conn
from app.engine.infer import build_typed_table
from app.engine.ingest import detect_delimiter, detect_encoding, ingest_files


def _write(path, text, encoding):
    path.write_bytes(text.encode(encoding))
    return path


def test_detect_encoding(tmp_path):
    ar = "الاسم,الراتب\nأحمد,5000\n" * 20
    assert detect_encoding(_write(tmp_path / "a.csv", ar, "utf-8")) == "utf-8"
    assert detect_encoding(_write(tmp_path / "b.csv", ar, "utf-8-sig")) == "utf-8-sig"
    assert detect_encoding(_write(tmp_path / "c.csv", ar, "cp1256")) == "cp1256"


def test_detect_delimiter():
    assert detect_delimiter("a;b;c\n1;2;3\n4;5;6") == ";"
    assert detect_delimiter("a\tb\n1\t2") == "\t"
    assert detect_delimiter("a,b\n1,2") == ","


def test_types_and_invalid_values(project, tmp_path):
    csv = ("id,qty,price,day,dmy,phone,note\n"
           "A1,3,\"1,250.50\",2025-01-05,05/01/2025,0501234567,x\n"
           "A2,٤,10.5,2025-01-06,06/01/2025,0559876543,y\n"
           "A3,N/A,11,2025-01-07,07/01/2025,0561112223,z\n"
           "A4,five,12,2025-01-08,08/01/2025,0571112223,w\n")
    rows = csv.splitlines()
    # 40 more clean rows so that the 1 invalid value stays under the 5% threshold
    rows += [f"B{i},{i},{i}.5,2025-02-{i % 28 + 1:02d},{i % 28 + 1:02d}/02/2025,05{i:08d},n" for i in range(40)]
    path = _write(tmp_path / "t.csv", "\n".join(rows) + "\n", "utf-8")
    with write_conn(project) as con:
        (src,) = ingest_files(con, project, [path])
        types = {t.name: t for t in build_typed_table(con, src.table, src.columns)}
        df = con.execute(f"SELECT * FROM {qi(src.table)} ORDER BY __row_id").df()

    assert src.encoding == "utf-8" and src.rows == 44
    assert types["qty"].type == "integer"
    assert types["qty"].invalid == 1  # "five"
    assert types["qty"].null_like_text == 1  # "N/A"
    assert df["qty"][0] == 3
    assert df["qty"][1] == 4  # Arabic-Indic digit "٤"
    assert pd.isna(df["qty"][2]) and pd.isna(df["qty"][3])
    assert types["price"].type == "float" and df["price"][0] == 1250.5  # thousands separator
    assert types["day"].type == "date"
    assert types["dmy"].type == "date" and types["dmy"].date_format == "%d/%m/%Y"
    assert str(df["dmy"][0])[:10] == "2025-01-05"
    assert types["phone"].type == "text"  # leading zeros must be preserved
    assert types["id"].type == "text"


def test_excel_multiple_sheets(project, tmp_path):
    path = tmp_path / "book.xlsx"
    with pd.ExcelWriter(path) as xw:
        pd.DataFrame({"id": [1, 2], "d": pd.to_datetime(["2025-01-01", "2025-02-01"])}).to_excel(xw, sheet_name="orders", index=False)
        pd.DataFrame({"k": ["a"]}).to_excel(xw, sheet_name="lookup", index=False)
        pd.DataFrame({"x": [None]}).to_excel(xw, sheet_name="empty", index=False)
    with write_conn(project) as con:
        srcs = ingest_files(con, project, [path])
        assert [s.table for s in srcs] == ["orders", "lookup"]
        types = {t.name: t.type for t in build_typed_table(con, "orders", srcs[0].columns)}
    assert types == {"id": "integer", "d": "date"}


def test_working_copy_stays_out_of_the_source_folder(project, tmp_path):
    # the UTF-8 copy made while reading must not land in source/: the next analysis would read it as another table
    project.source_dir.mkdir(parents=True, exist_ok=True)
    path = _write(project.source_dir / "s.csv", "a,b\nx,1\ny,2\n", "cp1256")
    with write_conn(project) as con:
        ingest_files(con, project, [path])
    assert sorted(p.name for p in project.source_dir.iterdir()) == ["s.csv"]
    assert any(p.name.endswith(".utf8.csv") for p in project.work_dir.iterdir())
