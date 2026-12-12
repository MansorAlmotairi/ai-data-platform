"""DuckDB access helpers.

Two kinds of connection, never open at the same time on one project:
- write_conn: used by the pipeline itself (trusted code) to build tables and views.
- safe_conn:  read-only, no file/network access. Every query that contains text written
              by the LLM runs here, after passing `assert_safe_select`.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator

import duckdb

from app.engine.storage import Project

NULL_TOKENS = ("", "na", "n/a", "null", "none", "nan", "-", "--", "#n/a", "nil", "غير متوفر")

_FORBIDDEN = re.compile(
    r"\b(read_\w+|glob|sniff_csv|parquet_\w+|http\w*|duckdb_\w+|pragma\w*|query|query_table|"
    r"attach|detach|copy|export|import|install|load|create|drop|alter|insert|update|delete|"
    r"call|set|reset|checkpoint|vacuum|getenv|current_setting)\s*[\(\s]",
    re.IGNORECASE,
)


class UnsafeSQLError(ValueError):
    pass


def qi(name: str) -> str:
    """Quote an identifier (table or column name)."""
    return '"' + str(name).replace('"', '""') + '"'


def ql(value) -> str:
    """Quote a literal value for SQL."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def clean_view(table: str) -> str:
    return f"clean__{table}"


def raw_table(table: str) -> str:
    return f"raw__{table}"


@contextmanager
def write_conn(project: Project) -> Iterator[duckdb.DuckDBPyConnection]:
    con = duckdb.connect(str(project.db_path))
    try:
        yield con
    finally:
        con.close()


@contextmanager
def safe_conn(project: Project) -> Iterator[duckdb.DuckDBPyConnection]:
    con = duckdb.connect(
        str(project.db_path),
        read_only=True,
        config={"enable_external_access": False, "lock_configuration": True},
    )
    try:
        yield con
    finally:
        con.close()


def assert_safe_select(sql: str) -> None:
    """Reject anything that is not exactly one plain SELECT without file/system access."""
    if ";" in sql.strip().rstrip(";"):
        raise UnsafeSQLError("multiple statements are not allowed")
    if _FORBIDDEN.search(sql):
        raise UnsafeSQLError("forbidden keyword or function in query")
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise UnsafeSQLError(f"invalid SQL: {exc}") from None
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise UnsafeSQLError("only a single SELECT statement is allowed")


def assert_safe_expression(expr: str) -> None:
    """For boolean/arithmetic expressions embedded into our own SELECT."""
    if re.search(r"\b(select|from|with|union)\b", expr, re.IGNORECASE):
        raise UnsafeSQLError("sub-queries are not allowed in expressions")
    assert_safe_select(f"SELECT ({expr}) AS x")


def list_tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    rows = con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_type = 'BASE TABLE' "
        "AND table_name NOT LIKE 'raw\\_\\_%' ESCAPE '\\' AND table_name NOT LIKE '\\_\\_%' ESCAPE '\\' "
        "ORDER BY table_name"
    ).fetchall()
    return [r[0] for r in rows]


def columns_of(con: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return [r[0] for r in rows if r[0] != "__row_id"]
