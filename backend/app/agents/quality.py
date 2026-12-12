"""Agent 2 - Data Quality & Alerts.

Runs deterministic checks driven by the semantic layer, plus the validation rules the
understanding agent proposed (executed in the safe, read-only connection).

Severity policy (stated in every report):
- critical: the row is wrong in a way that would distort numbers -> excluded from all KPIs
- warning:  worth fixing, but the row is still usable -> kept
Identical rows are excluded only when the data shows they are copies: they repeat a unique row id,
they form blocks of consecutive rows pasted twice, the row meaning says a row is unique, or the user
chose so. Otherwise (e.g. the same product bought twice on one invoice) they are kept, with a warning.
Missing values that follow exactly from other columns of the same row (total = quantity x price,
length of stay = days between two dates) are filled and listed; nothing is ever guessed.

Output: quality_report.json, plus DuckDB tables __issue_rows / __excluded and the
clean__<table> views every later agent queries.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from app.engine.db import (UnsafeSQLError, assert_safe_expression, clean_view, qi, raw_table,
                           safe_conn, write_conn)
from app.engine.infer import clean_value_expr
from app.engine.storage import Project
from app.i18n.messages import TYPE_NAMES, issue_text

SUSPICIOUS_RULE_SHARE = 0.20
FUTURE_MINORITY = 0.05  # future dates in an allowed column are flagged if they are rare
OUTLIER_FACTOR = 10
EXTREME_Z = 8.0
KEY_SAMPLE = 50
NON_NEGATIVE_ROLES = {"price", "cost", "salary", "age", "count", "duration", "rating", "percentage"}
UNIT_VALUE_ROLES = {"price", "cost"}
MEASURE_ROLES = {"amount", "salary", "quantity", "duration", "count", "price", "cost"}
BLOCK_MIN = 3          # consecutive copied rows that reveal a block pasted twice
# A critical error in ONE column (impossible / invalid / outlier value) makes only that cell unusable: the
# cell is blanked in the clean view and the rest of the row still counts. Errors that break the whole row
# (duplicates, rules between columns) exclude the row.
# Exceptions: a column tied to other columns by a validation rule (total = qty x price) makes its row suspect,
# and a record dated in an impossible future cannot be trusted at all - both still exclude the row.
CELL_LEVEL = {"invalid_type", "negative_value", "non_positive_value", "out_of_range", "outlier", "gross_outlier"}
RATING_SCALES = (5, 10, 100)
FAR_FUTURE_YEARS = 3      # allowed-future dates beyond today + 3 years AND the bulk of the data + 5 years
FAR_FUTURE_DATA_YEARS = 5
OUTLIER_MAX_SHARE = 0.01  # entry errors are rare; a sizeable group of large values is a real segment
OUTLIER_MIN_ALLOWED = 3   # small tables: a few isolated values can still be typos
EXPLAIN_SHARE = 0.98      # a category value 'explains' blanks when (almost) all its rows are blank
EXPLAIN_MAX_VALUES = 30
BOUND_SHARE = 0.98        # 'paid <= claimed' is enforced only when the data itself follows it
RELATION_SHARE = 0.95  # a derivation is used only if it holds on this share of complete rows
RELATION_MIN_ROWS = 20


@dataclass
class Issue:
    type: str
    severity: str
    table: str
    columns: list[str]
    row_ids: list[int]
    message: dict
    suggestion: dict
    count: int | None = None  # defaults to number of rows
    details: dict = field(default_factory=dict)
    id: str = ""


def run_quality(project: Project, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    semantic = project.load("semantic_model")
    issues: list[Issue] = []
    skipped_rules: list[dict] = []

    say("quality", "checking duplicates, types, missing values and ranges")
    with write_conn(project) as con:
        for t in semantic["tables"]:
            issues += _fill_derivable(con, t)
            issues += _basic_checks(con, t)
        issues += _relation_checks(con, semantic)

    say("quality", "checking validation rules")
    with safe_conn(project) as con:
        for t in semantic["tables"]:
            found, skipped = _rule_checks(con, t)
            issues += found
            issues += _bound_checks(con, t)
            skipped_rules += skipped

    say("quality", "looking for outliers")
    with write_conn(project) as con:
        for t in semantic["tables"]:
            critical = {r for i in issues if i.table == t["name"] and i.severity == "critical" for r in i.row_ids}
            issues += _outlier_checks(con, t, critical)
        _assign_ids(issues)
        report = _persist(con, semantic, issues, skipped_rules)

    project.save("quality_report", report)
    return report


# ------------------------------------------------------------------- basic checks


def _basic_checks(con, t: dict) -> list[Issue]:
    name, rows = t["name"], t["rows"]
    typed, raw = qi(name), qi(raw_table(name))
    cols = t["columns"]
    out: list[Issue] = []

    dup_issues, dup_set = _duplicate_checks(con, t)
    out += dup_issues

    # duplicated primary key among non-duplicate rows
    pk = t.get("primary_key")
    if pk:
        rows_k = con.execute(f"""
            WITH d AS (SELECT * FROM {typed} WHERE __row_id NOT IN (SELECT unnest(?::BIGINT[])))
            SELECT __row_id, {qi(pk)} FROM d WHERE {qi(pk)} IN
              (SELECT {qi(pk)} FROM d WHERE {qi(pk)} IS NOT NULL GROUP BY 1 HAVING count(*) > 1)
            ORDER BY __row_id""", [list(dup_set)]).fetchall()
        if rows_k:
            values = sorted({str(k) for _, k in rows_k})
            out.append(_issue("duplicate_key", "warning", name, [pk], [r for r, _ in rows_k],
                              count=len(values), column=pk, details={"values": values[:KEY_SAMPLE]}))

    for c in cols:
        col, qc, ctype, role = c["name"], qi(c["name"]), c["type"], c["role"]
        typed_join = f"FROM {typed} t JOIN {raw} r USING (__row_id)"

        if ctype != "text":
            bad = _ids(con, f"SELECT __row_id {typed_join} WHERE t.{qc} IS NULL AND {clean_value_expr(col, 'r')} IS NOT NULL")
            if bad:
                examples = [v for (v,) in con.execute(
                    f"SELECT DISTINCT r.{qc} {typed_join} WHERE t.{qc} IS NULL AND r.{qc} IS NOT NULL "
                    f"AND {clean_value_expr(col, 'r')} IS NOT NULL LIMIT 10").fetchall()]
                out.append(_issue("invalid_type", "critical", name, [col], bad, column=col,
                                  expected=TYPE_NAMES.get(ctype, (ctype, ctype)), details={"examples": examples}))

        missing = _ids(con, f"SELECT __row_id {typed_join} WHERE t.{qc} IS NULL AND {clean_value_expr(col, 'r')} IS NULL")
        explained: list[int] = []
        if missing:
            explained, why = _explain_missing(con, t, col, missing)
            if explained:
                out.append(_issue("explained_missing", "info", name, [col], explained, column=col,
                                  condition=why, details={"explained_by": why}))
                gone = set(explained)
                missing = [r for r in missing if r not in gone]
        if missing:
            # blanks where they should not be: a case that (nearly) always carries a value - a delivered order
            # always has a driver - while blanks are normal elsewhere (cancelled orders have none)
            odd, why = _unexpected_missing(con, t, col, missing, rows)
            if odd:
                out.append(_issue("unexpected_missing", "warning", name, [col], odd, column=col, group=why[0], value=why[1],
                                  share=why[2], details={"group": why[0], "value": why[1]}))
                gone = set(odd)
                missing = [r for r in missing if r not in gone]
        if missing:
            null_like = con.execute(f"SELECT count(*) {typed_join} WHERE r.{qc} IS NOT NULL AND "
                                    f"{clean_value_expr(col, 'r')} IS NULL").fetchone()[0]
            out.append(_issue("missing_value", "warning", name, [col], missing, column=col,
                              pct=round(100 * len(missing) / rows, 2),
                              details={"written_as_text": null_like} if null_like else {}))

        if ctype in ("integer", "float"):
            if c["must_be_positive"]:
                bad = _ids(con, f"SELECT __row_id FROM {typed} WHERE {qc} <= 0")
                if bad:
                    out.append(_issue("non_positive_value", "critical", name, [col], bad, column=col))
            elif c["non_negative"] or role in NON_NEGATIVE_ROLES:
                bad = _ids(con, f"SELECT __row_id FROM {typed} WHERE {qc} < 0")
                if bad:
                    out.append(_issue("negative_value", "critical", name, [col], bad, column=col))

            lo, hi = c["valid_min"], c["valid_max"]
            if lo is None and hi is None and role == "age":
                lo, hi = 0, 120
            if role in ("rating", "percentage"):
                # the data's own scale wins when it is clearly narrower (a 1-5 rating declared as 1-10)
                inferred = _scale(con, typed, qc, role)
                if inferred is not None and (hi is None or inferred < hi):
                    hi = inferred
            if lo is not None or hi is not None:
                cond = " OR ".join(x for x in (f"{qc} < {lo}" if lo is not None else "",
                                               f"{qc} > {hi}" if hi is not None else "") if x)
                bad = _ids(con, f"SELECT __row_id FROM {typed} WHERE {cond}")
                if bad:
                    rng = f"{_fmt(lo) if lo is not None else '…'} – {_fmt(hi) if hi is not None else '…'}"
                    out.append(_issue("out_of_range", "critical", name, [col], bad, column=col, range=rng,
                                      details={"valid_min": lo, "valid_max": hi}))

        if ctype in ("date", "timestamp"):
            bad = _ids(con, f"SELECT __row_id FROM {typed} WHERE {qc} > current_date")
            non_null = con.execute(f"SELECT count({qc}) FROM {typed}").fetchone()[0]
            far = _ids(con, f"""SELECT __row_id FROM {typed} WHERE {qc} > greatest(
                current_date + INTERVAL {FAR_FUTURE_YEARS} YEAR,
                (SELECT quantile_disc({qc}, 0.99) FROM {typed}) + INTERVAL {FAR_FUTURE_DATA_YEARS} YEAR)""") if bad else []
            if bad and not c["can_be_future"]:
                out.append(_issue("future_date", "critical", name, [col], bad, column=col))
            elif far:  # allowed to be in the future, but not decades beyond the rest of the data
                out.append(_issue("future_date", "critical", name, [col], far, column=col,
                                  details={"far_future": True}))
            elif bad and len(bad) <= FUTURE_MINORITY * non_null:
                # Allowed by the semantic model, but a tiny minority of future dates is suspicious.
                out.append(_issue("possible_future_date", "warning", name, [col], bad, column=col))
    return out


def _relation_checks(con, semantic: dict) -> list[Issue]:
    out = []
    for rel in semantic.get("relations", []):
        if not rel.get("unmatched_rows"):
            continue
        f, fc, tt, tc = qi(rel["from_table"]), qi(rel["from_column"]), qi(rel["to_table"]), qi(rel["to_column"])
        bad = _ids(con, f"SELECT __row_id FROM {f} WHERE {fc} IS NOT NULL AND {fc} NOT IN "
                        f"(SELECT {tc} FROM {tt} WHERE {tc} IS NOT NULL)")
        if bad:
            out.append(_issue("referential_integrity", "warning", rel["from_table"], [rel["from_column"]], bad,
                              column=rel["from_column"], target=f"{rel['to_table']}.{rel['to_column']}"))
    return out


# --------------------------------------------------------------------- rule checks


def _rule_checks(con, t: dict) -> tuple[list[Issue], list[dict]]:
    out, skipped = [], []
    for rule in t.get("rules", []):
        cond = rule["condition_sql"]
        try:
            assert_safe_expression(cond)
            bad = _ids(con, f"SELECT __row_id FROM {qi(t['name'])} WHERE NOT ({cond})")
        except (UnsafeSQLError, Exception) as exc:  # invalid SQL from the LLM -> report, don't crash
            skipped.append({"table": t["name"], "rule": rule["id"], "condition_sql": cond,
                            "reason": str(exc).splitlines()[0][:300]})
            continue
        if not bad:
            continue
        share = len(bad) / max(t["rows"], 1)
        fmt = dict(rule=(rule["description"]["ar"], rule["description"]["en"]))
        if share > SUSPICIOUS_RULE_SHARE:
            out.append(_issue("suspicious_rule", "warning", t["name"], rule["columns"], bad,
                              pct=round(100 * share, 1), details={"rule": rule}, **fmt))
        else:
            out.append(_issue("rule_violation", "critical", t["name"], rule["columns"], bad,
                              details={"rule": rule, "category": rule["type"]}, **fmt))
    return out, skipped


# ------------------------------------------------------------------ outlier checks


def _outlier_checks(con, t: dict, critical: set[int]) -> list[Issue]:
    name, typed = t["name"], qi(t["name"])
    out = []
    con.execute("CREATE OR REPLACE TEMP TABLE __crit AS SELECT unnest(?::BIGINT[]) AS __row_id", [sorted(critical)])
    base = f"(SELECT * FROM {typed} WHERE __row_id NOT IN (SELECT __row_id FROM __crit))"
    groups = [c for c in t["columns"] if c["type"] == "text" and c["role"] in ("category", "entity_name")]

    for c in t["columns"]:
        if c["type"] not in ("integer", "float") or c["role"] not in MEASURE_ROLES:
            continue
        x = qi(c["name"])
        # values that are naturally similar inside a group (unit prices per product, a doctor's fee, rents per
        # unit type, salaries per job) can be checked strictly; line totals that scale with a quantity cannot
        has_qty = any(o["role"] in ("quantity", "count") for o in t["columns"])
        strict = c["role"] in UNIT_VALUE_ROLES or c["role"] == "salary" or (c["role"] == "amount" and not has_qty)
        group = (_best_group(con, base, x, groups) or _homogeneous(con, base, x)) if strict else None
        if group:
            g = qi(group)
            g = "1" if group == ALL_ROWS else g
            bad = _ids(con, f"""
                WITH m AS (SELECT {g} AS grp, median({x}) AS med FROM {base} WHERE {x} > 0
                           GROUP BY 1 HAVING count(*) >= 5)
                SELECT b.__row_id FROM {base} b JOIN m ON {"1" if group == ALL_ROWS else "b." + g} = m.grp
                WHERE b.{x} > 0 AND m.med > 0 AND (b.{x} > m.med * {OUTLIER_FACTOR} OR b.{x} < m.med / {OUTLIER_FACTOR})""")
            if bad and not _rare(con, base, x, bad):
                bad = []  # many rows far from the median form a real segment (e.g. inpatient bills), not typos
            if bad:
                within = group if group != ALL_ROWS else ("كل السجلات", "all records")
                out.append(_issue("outlier", "critical", name, [c["name"]], bad, column=c["name"],
                                  factor=OUTLIER_FACTOR, group=within, details={"compared_within": group}))
            continue
        # far beyond everything else (a 99,999 order among orders of 60): rare values over OUTLIER_FACTOR times the
        # 99th percentile cannot be a real segment - only those cells are left out
        p99 = con.execute(f"SELECT quantile_cont({x}, 0.99) FROM {base} WHERE {x} > 0").fetchall()[0][0]
        gross = _ids(con, f"SELECT __row_id FROM {base} WHERE {x} > {float(p99) * OUTLIER_FACTOR}") if p99 and p99 > 0 else []
        if gross and _rare(con, base, x, gross):
            out.append(_issue("gross_outlier", "critical", name, [c["name"]], gross, column=c["name"], factor=OUTLIER_FACTOR,
                              p99=f"{float(p99):,.2f}", details={"p99": float(p99)}))
        else:
            gross = []
        bad = _ids(con, f"""
            WITH l AS (SELECT __row_id, ln({x}) AS y FROM {base} WHERE {x} > 0),
                 s AS (SELECT median(y) AS med FROM l),
                 d AS (SELECT median(abs(y - s.med)) AS mad FROM l, s)
            SELECT l.__row_id FROM l, s, d WHERE d.mad > 0 AND abs(l.y - s.med) > {EXTREME_Z} * 1.4826 * d.mad""")
        bad = [b for b in bad if b not in set(gross)]
        if bad and _rare(con, base, x, bad):
            out.append(_issue("possible_outlier", "warning", name, [c["name"]], bad, column=c["name"]))
    return out


def _rare(con, base: str, x: str, bad: list[int]) -> bool:
    """Entry errors are rare. When more than OUTLIER_MAX_SHARE of a column sits far from its usual values,
    those values are a real part of the data (another kind of record), not mistakes."""
    n = con.execute(f"SELECT count(*) FROM {base} WHERE {x} > 0").fetchall()[0][0]
    return bool(n) and len(bad) <= max(OUTLIER_MIN_ALLOWED, OUTLIER_MAX_SHARE * n)


def _unexpected_missing(con, t: dict, col: str, missing: list[int], rows: int) -> tuple[list[int], tuple | None]:
    """Blanks in a case that almost always has a value (<= 1% blank among at least 50 records) while the column is
    commonly blank elsewhere (>= 2% overall) - e.g. a delivered order without a driver among cancelled ones. The
    case must be a broad state of the record (a status with few values covering at least a fifth of the rows),
    not one restaurant or one product, whose few blanks are ordinary."""
    if not rows or len(missing) / rows < 0.02:
        return [], None
    typed = qi(t["name"])
    con.execute("CREATE OR REPLACE TEMP TABLE __miss AS SELECT unnest(?::BIGINT[]) AS __row_id", [missing])
    best = None
    try:
        for c in t["columns"]:
            if c["name"] == col or c["type"] not in ("text", "boolean") or c["role"] in ("id", "foreign_key"):
                continue
            gq = qi(c["name"])
            if not 2 <= con.execute(f"SELECT count(DISTINCT {gq}) FROM {typed}").fetchall()[0][0] <= 8:
                continue
            vals = con.execute(f"""
                SELECT CAST({gq} AS VARCHAR), count(*) FILTER (WHERE m.__row_id IS NOT NULL), count(*)
                FROM {typed} t LEFT JOIN __miss m USING (__row_id) WHERE {gq} IS NOT NULL GROUP BY 1""").fetchall()
            for v, miss, n in vals:
                if n >= max(50, 0.2 * rows) and 0 < miss <= max(3, 0.01 * n) and (best is None or n > best[3]):
                    best = (c["name"], v, miss, n)
        if best is None:
            return [], None
        g, v, miss, n = best
        ids = [r for (r,) in con.execute(f"SELECT t.__row_id FROM {typed} t JOIN __miss m USING (__row_id) "
                                         f"WHERE CAST({qi(g)} AS VARCHAR) = ?", [v]).fetchall()]
        return ids, (g, v, round((1 - miss / n) * 100, 1))
    finally:
        con.execute("DROP TABLE IF EXISTS __miss")


def _explain_missing(con, t: dict, col: str, missing: list[int]) -> tuple[list[int], tuple | None]:
    """Blanks that the row itself explains: they happen only (and always) with certain values of another
    column, e.g. no waiting time when the patient did not show up, no payment date while a claim is pending.
    Up to two columns may share the explanation. Returns the explained row ids and a readable condition."""
    typed = qi(t["name"])
    cands = []
    for c in t["columns"]:
        if c["name"] == col or c["type"] not in ("text", "boolean") or c["role"] in ("id", "foreign_key"):
            continue
        k = con.execute(f"SELECT count(DISTINCT {qi(c['name'])}) FROM {typed}").fetchall()[0][0]
        if 2 <= k <= EXPLAIN_MAX_VALUES:
            cands.append(c["name"])
    if not cands:
        return [], None
    con.execute("CREATE OR REPLACE TEMP TABLE __miss AS SELECT unnest(?::BIGINT[]) AS __row_id", [missing])
    scope, parts, explained = "TRUE", [], set()
    for _ in range(2):
        best = None
        for g in cands:
            gq = qi(g)
            vals = con.execute(f"""
                SELECT {gq}, count(*) FILTER (WHERE m.__row_id IS NOT NULL) AS miss, count(*) AS n
                FROM {typed} t LEFT JOIN __miss m USING (__row_id)
                WHERE {gq} IS NOT NULL AND {scope} GROUP BY 1""").fetchall()
            hit = [(v, miss) for v, miss, n in vals if n >= 5 and miss / n >= EXPLAIN_SHARE]
            got = sum(m for _, m in hit)
            if hit and len(hit) < len(vals) and (best is None or got > best[2]):
                best = (g, [v for v, _ in hit], got)
        if best is None:
            break
        g, values, _ = best
        cond = f"{qi(g)} IN (SELECT unnest(?::VARCHAR[]))"
        ids = con.execute(f"SELECT t.__row_id FROM {typed} t JOIN __miss m USING (__row_id) WHERE {scope} AND "
                          f"CAST({qi(g)} AS VARCHAR) IN (SELECT unnest(?::VARCHAR[]))",
                          [[str(v) for v in values]]).fetchall()
        explained |= {r for (r,) in ids}
        parts.append((g, [str(v) for v in values]))
        lits = ", ".join(_lit(str(v)) for v in values)
        scope = f"({scope}) AND ({qi(g)} IS NULL OR CAST({qi(g)} AS VARCHAR) NOT IN ({lits}))"
        if len(explained) >= len(missing):
            break
    con.execute("DROP TABLE IF EXISTS __miss")
    # explain only when it accounts for (nearly) all blanks of the column, or for a large, clear block of them
    if not explained or (len(explained) < 0.5 * len(missing)) or len(explained) < 20:
        return [], None
    ar = " أو ".join(f"«{g}» = {'، '.join(v)}" for g, v in parts)
    en = " or ".join(f"«{g}» = {', '.join(v)}" for g, v in parts)
    return sorted(explained), (ar, en)


PART_WORDS = ("paid", "approved", "settled", "refund", "reimburs", "covered", "discount", "deposit", "collected",
              "received", "allowed", "مدفوع", "مسدد", "معتمد", "مسترد", "خصم", "عربون", "محصل", "مستلم", "مغطى",
              "مقبول")
WHOLE_WORDS = ("claim", "billed", "bill", "invoice", "total", "gross", "due", "requested", "charged", "مطالب",
               "فاتورة", "إجمالي", "اجمالي", "مستحق", "مطلوب")
MONEY_ROLES = {"amount", "price", "cost", "salary"}


def _bound_checks(con, t: dict) -> list[Issue]:
    """A part of an amount (paid, approved, refunded, discount) cannot exceed the whole it belongs to (claimed,
    billed, total, due). Checked only between columns whose names say so AND when the data itself follows the
    rule almost everywhere, so a real business pattern is never turned into an 'error'."""
    name, typed = t["name"], qi(t["name"])
    money = [c["name"] for c in t["columns"] if c["type"] in ("integer", "float") and c["role"] in MONEY_ROLES]
    low = lambda n: n.lower()  # noqa: E731
    part = [c for c in money if any(w in low(c) for w in PART_WORDS) and not any(w in low(c) for w in WHOLE_WORDS)]
    whole = [c for c in money if any(w in low(c) for w in WHOLE_WORDS) and not any(w in low(c) for w in PART_WORDS)]
    covered = [set(r.get("columns", [])) for r in t.get("rules", [])]
    out = []
    for p in part:
        for w in whole:
            if any({p, w} <= cols for cols in covered):
                continue  # the understanding step already set a rule for this pair
            P, W = qi(p), qi(w)
            n, ok = con.execute(f"SELECT count(*), count(*) FILTER (WHERE {P} <= {W} + 0.01) FROM {typed} "
                                f"WHERE {P} IS NOT NULL AND {W} IS NOT NULL AND {W} >= 0").fetchall()[0]
            if n < RELATION_MIN_ROWS or ok / n < BOUND_SHARE or ok == n:
                continue
            bad = _ids(con, f"SELECT __row_id FROM {typed} WHERE {P} > {W} + 0.01 AND {W} >= 0")
            rule = (f"لا يمكن أن يتجاوز «{p}» قيمة «{w}»", f"«{p}» cannot exceed «{w}»")
            out.append(_issue("rule_violation", "critical", name, [p, w], bad, rule=rule,
                              details={"rule": {"type": "amount_bound", "columns": [p, w]}, "category": "amount_bound"}))
    return out


ALL_ROWS = "__all__"


def _homogeneous(con, base: str, x: str) -> str | None:
    """The whole column as one group, when its values are naturally close to each other."""
    spread = con.execute(f"""WITH s AS (SELECT median({x}) AS med FROM {base} WHERE {x} > 0)
        SELECT median(abs(b.{x} - s.med) / s.med), count(*) FROM {base} b, s WHERE b.{x} > 0 AND s.med > 0""").fetchone()
    return ALL_ROWS if spread[0] is not None and spread[1] >= 20 and spread[0] < 0.10 else None


def _scale(con, typed: str, qc: str, role: str):
    """Upper bound of a rating / percentage scale, recognised from the bulk of the data (p99)."""
    # p95: robust to the very errors we are looking for (a few percent of out-of-scale values)
    p99 = con.execute(f"SELECT quantile_cont({qc}, 0.95) FROM {typed}").fetchone()[0]
    if p99 is None:
        return None
    if role == "percentage":
        return 1 if p99 <= 1 else 100 if p99 <= 100 else None
    return next((s for s in RATING_SCALES if p99 <= s), None)


def _best_group(con, base: str, x: str, groups: list[dict]) -> str | None:
    """The category column that best explains the value (lowest relative spread inside groups)."""
    best, best_spread = None, 0.25
    for g in groups:
        gq = qi(g["name"])
        spread = con.execute(f"""
            WITH m AS (SELECT {gq} AS grp, median({x}) AS med FROM {base} WHERE {x} > 0
                       GROUP BY 1 HAVING count(*) >= 5)
            SELECT median(abs(b.{x} - m.med) / m.med), count(DISTINCT m.grp)
            FROM {base} b JOIN m ON b.{gq} = m.grp WHERE b.{x} > 0 AND m.med > 0""").fetchone()
        if spread[0] is not None and spread[1] >= 2 and spread[0] < best_spread:
            best, best_spread = g["name"], spread[0]
    return best


# ------------------------------------------------------------------------ persist


def _persist(con, semantic: dict, issues: list[Issue], skipped_rules: list[dict]) -> dict:
    links = pd.DataFrame(
        [(i.id, i.table, r) for i in issues for r in i.row_ids],
        columns=["issue_id", "table_name", "__row_id"],
    ).astype({"issue_id": object, "table_name": object, "__row_id": "int64"})
    sev = {i.id: i.severity for i in issues}
    links["severity"] = links["issue_id"].map(sev).astype(object)
    con.register("__links", links)
    con.execute("CREATE OR REPLACE TABLE __issue_rows AS SELECT * FROM __links")
    skipped = {(r.get("table"), r.get("rule")) for r in skipped_rules}
    # only exact identities (total = qty x price) and date orders tie columns together strongly enough to
    # make a single bad value spoil its row; looser consistency rules do not
    rule_cols = {t["name"]: {c for r in t.get("rules", []) if (t["name"], r["id"]) not in skipped
                             and r.get("type") in ("calculation_mismatch", "date_order") for c in r["columns"]}
                 for t in semantic["tables"]}
    cell = {i.id: [i.columns[0]] for i in issues if i.severity == "critical" and is_cell_level(i, rule_cols)}
    # Timing errors spoil the timing, not the record: an order whose delivery time contradicts its pickup time
    # still happened and was still paid. A rule between date/time/duration columns only blanks those columns
    # (the record's own date is kept so the record stays in its period); a record date in the impossible future
    # is blanked and the record is placed by the next time the same row records (picked up, delivered) when the
    # rules say that one follows it. With no such evidence the record cannot be placed and is excluded.
    timing = {t["name"]: {c["name"] for c in t["columns"] if c["type"] in ("date", "timestamp", "time")
                          or c.get("role") in ("duration", "time")} for t in semantic["tables"]}
    rec_date = {t["name"]: next((c["name"] for c in t["columns"] if c["type"] in ("date", "timestamp")
                                 and c.get("role") in ("date", "datetime")), None) for t in semantic["tables"]}
    follows = {t["name"]: [r["columns"][1] for r in t.get("rules", []) if r.get("type") == "date_order"
                           and len(r["columns"]) == 2 and r["columns"][0] == rec_date[t["name"]]
                           and (t["name"], r["id"]) not in skipped] for t in semantic["tables"]}
    future_rec = {}
    for i in issues:
        if i.severity != "critical" or i.id in cell:
            continue
        if i.type == "rule_violation" and i.columns and set(i.columns) <= timing.get(i.table, set()):
            cell[i.id] = [c for c in i.columns if c != rec_date.get(i.table)] or list(i.columns)
        elif i.type == "future_date" and i.columns == [rec_date.get(i.table)] and follows.get(i.table):
            cell[i.id] = list(i.columns)
            future_rec[i.table] = future_rec.get(i.table, set()) | set(i.row_ids)
    # a bad record date explains the contradictions it takes part in: keep the other times of those rows
    spared = {(i.id, r) for i in issues if i.id in cell and i.type == "rule_violation"
              and rec_date.get(i.table) in i.columns for r in i.row_ids if r in future_rec.get(i.table, set())}
    con.unregister("__links")
    row_ids = [i.id for i in issues if i.severity == "critical" and i.id not in cell]
    con.execute("CREATE OR REPLACE TABLE __excluded AS SELECT DISTINCT table_name, __row_id FROM __issue_rows "
                "WHERE issue_id IN (SELECT unnest(?::VARCHAR[]))", [row_ids or [""]])
    if spared:
        sp = pd.DataFrame(list(spared), columns=["issue_id", "__row_id"]).astype({"issue_id": object, "__row_id": "int64"})
        con.register("__spared", sp)
        con.execute("CREATE OR REPLACE TABLE __issue_cells AS SELECT * FROM __issue_rows r WHERE NOT EXISTS "
                    "(SELECT 1 FROM __spared s WHERE s.issue_id = r.issue_id AND s.__row_id = r.__row_id)")
        con.unregister("__spared")
    else:
        con.execute("CREATE OR REPLACE TABLE __issue_cells AS SELECT * FROM __issue_rows")
    cells = pd.DataFrame([(cid, col) for cid, cols in cell.items() for col in cols],
                         columns=["issue_id", "column_name"]).astype(object)
    con.register("__cells", cells)
    con.execute("CREATE OR REPLACE TABLE __nulled AS SELECT DISTINCT r.table_name, r.__row_id, c.column_name "
                "FROM __issue_cells r JOIN __cells c USING (issue_id) WHERE NOT EXISTS (SELECT 1 FROM __excluded e "
                "WHERE e.table_name = r.table_name AND e.__row_id = r.__row_id)")
    con.unregister("__cells")
    con.execute("DROP TABLE IF EXISTS __issue_cells")

    tables = []
    for t in semantic["tables"]:
        name = t["name"]
        blanked = [c for (c,) in con.execute("SELECT DISTINCT column_name FROM __nulled WHERE table_name = ?",
                                             [name]).fetchall()]
        def nulled_in(col: str) -> str:
            return (f"x.__row_id IN (SELECT __row_id FROM __nulled WHERE table_name = {_lit(name)} AND "
                    f"column_name = {_lit(col)})")

        def cell_expr(col: str) -> str:
            if col not in blanked:
                return f"x.{qi(col)}"
            repl = "NULL"
            if col == rec_date.get(name) and follows.get(name):  # placed by the next time the row records
                nxt = [f"CASE WHEN NOT ({nulled_in(f)}) THEN x.{qi(f)} END" for f in follows[name]]
                repl = f"CAST(coalesce({', '.join(nxt)}) AS {t_type[col]})"
            return f"CASE WHEN {nulled_in(col)} THEN {repl} ELSE x.{qi(col)} END AS {qi(col)}"

        t_type = {c["name"]: ("DATE" if c["type"] == "date" else "TIMESTAMP") for c in t["columns"]}
        cols = ", ".join(cell_expr(c["name"]) for c in t["columns"])
        con.execute(f"CREATE OR REPLACE VIEW {qi(clean_view(name))} AS SELECT x.__row_id, {cols} FROM {qi(name)} x "
                    f"WHERE NOT EXISTS (SELECT 1 FROM __excluded e WHERE e.table_name = {_lit(name)} "
                    f"AND e.__row_id = x.__row_id)")
        excluded = con.execute("SELECT count(*) FROM __excluded WHERE table_name = ?", [name]).fetchone()[0]
        nulled = con.execute("SELECT count(*) FROM __nulled WHERE table_name = ?", [name]).fetchone()[0]
        affected = con.execute("SELECT count(DISTINCT __row_id) FROM __issue_rows WHERE table_name = ? "
                               "AND severity <> 'info'", [name]).fetchone()[0]
        t_issues = [i for i in issues if i.table == name]
        tables.append({
            "table": name,
            "rows": t["rows"],
            "excluded_rows": excluded,
            "clean_rows": t["rows"] - excluded,
            "blanked_cells": nulled,
            "rows_with_issues": affected,
            "critical_issues": sum(i.severity == "critical" for i in t_issues),
            "warnings": sum(i.severity == "warning" for i in t_issues),
            "notes": sum(i.severity == "info" for i in t_issues),
            "quality_score": round(100 * (1 - affected / t["rows"]), 1) if t["rows"] else 100.0,
        })

    pk = {t["name"]: t.get("primary_key") for t in semantic["tables"]}
    order = {"critical": 0, "warning": 1, "info": 2}
    out = []
    for i in sorted(issues, key=lambda i: (order[i.severity], -len(i.row_ids))):
        rows = next(t["rows"] for t in semantic["tables"] if t["name"] == i.table)
        out.append({
            "id": i.id,
            "type": i.type,
            "severity": i.severity,
            "scope": ("cell" if i.id in cell else "row") if i.severity == "critical" else None,
            "table": i.table,
            "columns": i.columns,
            "count": i.count if i.count is not None else len(i.row_ids),
            "rows_affected": len(i.row_ids),
            "pct": round(100 * len(i.row_ids) / rows, 2),
            "message": i.message,
            "suggestion": i.suggestion,
            "keys_sample": _keys(con, i.table, pk[i.table], i.row_ids[:KEY_SAMPLE]),
            "key_column": pk[i.table],
            "details": i.details,
        })
    return {
        "summary": {
            "tables": tables,
            "total_issues": len(issues),
            "critical_issues": sum(i.severity == "critical" for i in issues),
            "warnings": sum(i.severity == "warning" for i in issues),
            "notes": sum(i.severity == "info" for i in issues),
        },
        "policy": {
            "ar": "الخطأ الحرج في عمود واحد (قيمة مستحيلة أو غير صالحة أو شاذة أو تاريخ مستحيل) يجعل تلك الخلية وحدها خارج "
                  "الحسابات، ويبقى باقي السطر مستخدماً. الأخطاء التي تفسد السطر كله (التكرار، وعدم تطابق الأعمدة) تستبعد "
                  "السطر. الصفوف المتطابقة لا تُستبعد إلا إذا ثبت أنها نسخ خاطئة، وتبقى منها نسخة واحدة. التحذيرات لا تستبعد "
                  "شيئاً، والقيم المكمّلة محسوبة بيقين من أعمدة السطر نفسه.",
            "en": "A critical error in one column (an impossible, invalid or outlier value, or an impossible date) leaves only "
                  "that cell out of the calculations; the rest of the row still counts. Errors that break the whole row "
                  "(duplicates, columns that contradict each other) exclude the row. Identical rows are excluded only when "
                  "they are proven copies, keeping one. Warnings exclude nothing; filled values are computed exactly from "
                  "the same row.",
        },
        "issues": out,
        "skipped_rules": skipped_rules,
    }


# ------------------------------------------------------------- identical rows


def _duplicate_checks(con, t: dict) -> tuple[list[Issue], set[int]]:
    """Identical rows (all source values equal). Returns the issues and the copies treated as errors."""
    name, cols = t["name"], t["columns"]
    raw = qi(raw_table(name))
    part = ", ".join(qi(c["name"]) for c in cols)
    copies = con.execute(
        f"SELECT __row_id, first_id FROM (SELECT __row_id, row_number() OVER w AS rn, "
        f"first_value(__row_id) OVER w AS first_id FROM {raw} WINDOW w AS (PARTITION BY {part} ORDER BY __row_id)) "
        f"WHERE rn > 1 ORDER BY __row_id").fetchall()
    if not copies:
        return [], set()
    all_ids = [r for r, _ in copies]
    dup = t.get("duplicates") or {}
    policy, judgment = dup.get("policy", "auto"), dup.get("judgment", "uncertain")
    reason = dup.get("reason") or {"ar": "", "en": ""}

    if policy == "exclude":
        return [_issue("duplicate_row", "critical", name, [], all_ids, table=name, why=WHY["user_exclude"],
                       details={"basis": "user"})], set(all_ids)
    if policy == "keep":
        return [_issue("identical_rows", "warning", name, [], all_ids, table=name, why=WHY["user_keep"],
                       details={"basis": "user", "blocks": len(_blocks(copies))})], set()

    row_id = _unique_row_id(con, t, set(all_ids))
    if row_id:  # the copies repeat an id that is unique everywhere else -> certainly copies
        return [_issue("duplicate_row", "critical", name, [], all_ids, table=name,
                       why=(f"يتكرر فيها المعرّف «{row_id}» نفسه", f"they repeat the same «{row_id}» id"),
                       details={"basis": "row_id", "column": row_id})], set(all_ids)
    out: list[Issue] = []
    blocks = _blocks(copies)
    in_blocks = sorted(r for b in blocks for r in b)
    if in_blocks:
        out.append(_issue("duplicate_block", "critical", name, [], in_blocks, table=name, blocks=len(blocks),
                          details={"basis": "block", "blocks": [[b[0], b[-1]] for b in blocks[:20]]}))
    rest = sorted(set(all_ids) - set(in_blocks))
    if rest and judgment == "duplicate":
        out.append(_issue("duplicate_row", "critical", name, [], rest, table=name,
                          why=("لأن كل سطر يمثل عنصراً فريداً", "because each row describes a unique item"),
                          details={"basis": "understanding", "reason": reason}))
        return out, set(all_ids)
    if rest:
        out.append(_issue("identical_rows", "warning", name, [], rest, table=name, why=WHY["kept"],
                          details={"basis": "kept", "judgment": judgment, "reason": reason}))
    return out, set(in_blocks)


WHY = {
    "user_exclude": ("حسب اختيارك استبعاد النسخ الزائدة", "as you chose to exclude extra copies"),
    "user_keep": ("وأُبقيت حسب اختيارك", "and were kept as you chose"),
    "kept": ("وأُبقيت لأنها قد تكون عمليات حقيقية متكررة", "and were kept because they may be genuine repeated records"),
}


def _unique_row_id(con, t: dict, copies: set[int]) -> str | None:
    """An id column whose values are unique once the identical copies are set aside: the declared primary
    key or any identifier column (copies lower its uniqueness, so it may not have been declared)."""
    cands = [t.get("primary_key")] + [c["name"] for c in t["columns"] if c["role"] == "id"]
    for col in dict.fromkeys(c for c in cands if c):
        n, distinct = con.execute(
            f"SELECT count({qi(col)}), count(DISTINCT {qi(col)}) FROM {qi(t['name'])} "
            f"WHERE __row_id NOT IN (SELECT unnest(?::BIGINT[]))", [sorted(copies)]).fetchone()
        if n >= 20 and distinct / n >= 0.999:
            return col
    return None


def _blocks(copies: list[tuple[int, int]]) -> list[list[int]]:
    """Runs of >= BLOCK_MIN consecutive copies whose originals are also consecutive (a block pasted twice)."""
    runs, cur = [], []
    for r, f in copies:
        if cur and r == cur[-1][0] + 1 and r - f == cur[-1][0] - cur[-1][1]:
            cur.append((r, f))
        else:
            if len(cur) >= BLOCK_MIN:
                runs.append([x for x, _ in cur])
            cur = [(r, f)]
    if len(cur) >= BLOCK_MIN:
        runs.append([x for x, _ in cur])
    return runs


# --------------------------------------------------------- exact derivations


def _fill_derivable(con, t: dict) -> list[Issue]:
    """Fill missing cells that follow with certainty from other columns of the same row, when the
    relation holds on (almost) every complete row of the data. Every filled cell is recorded."""
    name = t["name"]
    typed, raw = qi(name), qi(raw_table(name))
    con.execute("CREATE TABLE IF NOT EXISTS __filled (table_name VARCHAR, __row_id BIGINT, column_name VARCHAR, "
                "formula VARCHAR)")
    for (col,) in con.execute("SELECT DISTINCT column_name FROM __filled WHERE table_name = ?", [name]).fetchall():
        con.execute(f"UPDATE {typed} SET {qi(col)} = NULL WHERE __row_id IN "
                    f"(SELECT __row_id FROM __filled WHERE table_name = ? AND column_name = ?)", [name, col])
    con.execute("DELETE FROM __filled WHERE table_name = ?", [name])
    if not t.get("fill_derivable", True):
        return []

    cols = {c["name"]: c for c in t["columns"]}

    def by_role(*roles):
        return [c for c in cols.values() if c["role"] in roles and c["type"] in ("integer", "float")]

    issues: list[Issue] = []

    def holds(cond: str, needed: list[str]) -> bool:
        nn = " AND ".join(f"{qi(c)} IS NOT NULL" for c in needed)
        n, ok = con.execute(f"SELECT count(*), count(*) FILTER (WHERE {cond}) FROM {typed} WHERE {nn}").fetchone()
        return n >= RELATION_MIN_ROWS and ok / n >= RELATION_SHARE

    def fill(target: str, expr: str, needed: list[str], formula: str, extra: str = "TRUE") -> None:
        miss = f"t.{qi(target)} IS NULL AND {clean_value_expr(target, 'r')} IS NULL"  # truly empty, not invalid text
        have = " AND ".join(f"t.{qi(c)} IS NOT NULL" for c in needed)
        ids = [r for (r,) in con.execute(
            f"SELECT t.__row_id FROM {typed} t JOIN {raw} r USING (__row_id) WHERE {miss} AND {have} AND {extra}"
        ).fetchall()]
        if not ids:
            return
        cast = "BIGINT" if cols[target]["type"] == "integer" else "DOUBLE"
        con.execute(f"UPDATE {typed} AS t SET {qi(target)} = CAST({expr} AS {cast}) "
                    f"WHERE t.__row_id IN (SELECT unnest(?::BIGINT[]))", [ids])
        con.execute("INSERT INTO __filled SELECT ?, unnest(?::BIGINT[]), ?, ?", [name, ids, target, formula])
        issues.append(_issue("filled_value", "warning", name, [target], ids, column=target, formula=formula,
                             details={"formula": formula}))

    # amount = quantity x price (and the two inverse forms)
    for a in by_role("amount"):
        for q in by_role("quantity", "count"):
            for p in by_role("price"):
                A, Q, P = qi(a["name"]), qi(q["name"]), qi(p["name"])
                if not holds(f"abs({A} - {Q} * {P}) <= 0.01 + 1e-9 * abs({A})", [a["name"], q["name"], p["name"]]):
                    continue
                fill(a["name"], f"round(t.{Q} * t.{P}, 6)", [q["name"], p["name"]],
                     f"{a['name']} = {q['name']} × {p['name']}")
                fill(q["name"], f"round(t.{A} / t.{P})", [a["name"], p["name"]],
                     f"{q['name']} = {a['name']} ÷ {p['name']}",
                     extra=f"t.{P} <> 0 AND abs(t.{A} / t.{P} - round(t.{A} / t.{P})) < 1e-6")
                fill(p["name"], f"round(t.{A} / t.{Q}, 2)", [a["name"], q["name"]],
                     f"{p['name']} = {a['name']} ÷ {q['name']}",
                     extra=f"t.{Q} <> 0 AND abs(round(t.{A} / t.{Q}, 2) * t.{Q} - t.{A}) <= 0.01")
    # duration = days between two dates
    dates = [c for c in cols.values() if c["type"] in ("date", "timestamp")]
    for d in by_role("duration"):
        for s_ in dates:
            for e in dates:
                if s_ is e:
                    continue
                D, S, E = qi(d["name"]), qi(s_["name"]), qi(e["name"])
                diff = "date_diff('day', CAST({s} AS DATE), CAST({e} AS DATE))"
                if holds(f"{D} = " + diff.format(s=S, e=E), [d["name"], s_["name"], e["name"]]):
                    fill(d["name"], diff.format(s="t." + S, e="t." + E), [s_["name"], e["name"]],
                         f"{d['name']} = {e['name']} − {s_['name']}",
                         extra=diff.format(s="t." + S, e="t." + E) + " >= 0")
    return issues


# ------------------------------------------------------------------------ helpers


def is_cell_level(i, rule_cols: dict[str, set]) -> bool:
    return i.type in CELL_LEVEL and len(i.columns) == 1 and i.columns[0] not in rule_cols.get(i.table, set())


def _issue(kind, severity, tbl, columns, row_ids, count=None, details=None, **fmt) -> Issue:
    fmt.setdefault("count", count if count is not None else len(row_ids))
    msg, fix = issue_text(kind, **fmt)
    return Issue(kind, severity, tbl, columns, sorted(row_ids), msg, fix, count, details or {})


def _assign_ids(issues: list[Issue]) -> None:
    seen: dict[str, int] = {}
    for i in issues:
        base = f"{i.table}:{i.type}:{'+'.join(i.columns) or 'row'}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        i.id = base if n == 0 else f"{base}:{n + 1}"


def _ids(con, sql: str) -> list[int]:
    return [r[0] for r in con.execute(sql).fetchall()]


def _keys(con, table: str, pk: str | None, row_ids: list[int]) -> list[str]:
    if not row_ids:
        return []
    if not pk:
        return [f"#{r}" for r in row_ids]
    rows = con.execute(f"SELECT __row_id, {qi(pk)} FROM {qi(raw_table(table))} WHERE __row_id IN "
                       f"(SELECT unnest(?::BIGINT[]))", [row_ids]).fetchall()
    found = dict(rows)
    return [str(found.get(r)) if found.get(r) is not None else f"#{r}" for r in row_ids]


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _fmt(x) -> str:
    return str(int(x)) if float(x).is_integer() else str(x)
