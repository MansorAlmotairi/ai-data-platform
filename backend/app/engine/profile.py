"""Statistical profile of typed tables + detection of relations between tables."""

from __future__ import annotations

from app.engine.db import qi

TOP_VALUES = 10
LOW_CARDINALITY = 50


def profile_table(con, table: str, types: list[dict]) -> dict:
    t = qi(table)
    rows = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    cols = []
    for ct in types:
        c, ctype = qi(ct["name"]), ct["type"]
        nn, distinct = con.execute(f"SELECT count({c}), count(DISTINCT {c}) FROM {t}").fetchone()
        info = {
            "name": ct["name"],
            "type": ctype,
            "null_count": rows - nn,
            "null_pct": round(100 * (rows - nn) / rows, 2) if rows else 0,
            "null_like_text": ct["null_like_text"],
            "invalid_count": ct["invalid"],
            "distinct": distinct,
            "uniqueness": round(distinct / nn, 4) if nn else 0,
        }
        if ctype in ("integer", "float") and nn:
            mn, mx, mean, med, std, p01, p99 = con.execute(
                f"SELECT min({c}), max({c}), avg({c}), median({c}), stddev_samp({c}), "
                f"quantile_cont({c}, 0.01), quantile_cont({c}, 0.99) FROM {t}").fetchone()
            info.update(min=mn, max=mx, mean=_r(mean), median=_r(med), std=_r(std), p01=_r(p01), p99=_r(p99),
                        negatives=con.execute(f"SELECT count(*) FROM {t} WHERE {c} < 0").fetchone()[0],
                        zeros=con.execute(f"SELECT count(*) FROM {t} WHERE {c} = 0").fetchone()[0])
        elif ctype in ("date", "timestamp") and nn:
            mn, mx, p01, p99 = con.execute(
                f"SELECT min({c}), max({c}), quantile_disc({c}, 0.01), quantile_disc({c}, 0.99) FROM {t}").fetchone()
            info.update(min=str(mn), max=str(mx), p01=str(p01), p99=str(p99))
        if nn and (ctype == "text" or distinct <= LOW_CARDINALITY):
            top = con.execute(
                f"SELECT {c}, count(*) n FROM {t} WHERE {c} IS NOT NULL GROUP BY 1 "
                f"ORDER BY n DESC, 1 LIMIT {TOP_VALUES}").fetchall()
            info["top_values"] = [[_v(v), n] for v, n in top]
        if ctype == "text" and nn:
            info["avg_length"] = _r(con.execute(f"SELECT avg(length({c})) FROM {t}").fetchone()[0])
        cols.append(info)
    return {"table": table, "rows": rows, "columns": cols}


def detect_relations(con, profiles: list[dict]) -> list[dict]:
    """Find columns whose values mostly exist in a unique column of another table (foreign keys)."""
    keys = [(p["table"], c) for p in profiles for c in p["columns"]
            if c["type"] in ("text", "integer") and c["uniqueness"] >= 0.99
            and c["null_pct"] <= 1 and c["distinct"] >= 5]
    rels = []
    for p in profiles:
        for c in p["columns"]:
            if c["type"] not in ("text", "integer") or c["distinct"] < 2:
                continue
            for kt, kc in keys:
                if kt == p["table"] or kc["type"] != c["type"]:
                    continue
                found, total = con.execute(f"""
                    SELECT count(k.v), count(*) FROM (SELECT {qi(c['name'])} AS v FROM {qi(p['table'])}
                                                     WHERE {qi(c['name'])} IS NOT NULL) a
                    LEFT JOIN (SELECT DISTINCT {qi(kc['name'])} AS v FROM {qi(kt)}) k ON a.v = k.v
                """).fetchone()
                if total and found / total >= 0.9:
                    rels.append({
                        "from_table": p["table"], "from_column": c["name"],
                        "to_table": kt, "to_column": kc["name"],
                        "match_pct": round(100 * found / total, 2), "unmatched_rows": total - found,
                    })
    return rels


def _r(x):
    return None if x is None else round(float(x), 4)


def _v(x):
    return x if isinstance(x, (int, float, str)) or x is None else str(x)
