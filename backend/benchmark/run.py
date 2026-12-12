"""Generate the benchmark datasets and/or run the platform on them, grading everything against the truth.

    python -m benchmark.run --generate                 # write files to data/benchmark/files
    python -m benchmark.run                            # run all domains (real LLM), write a report
    python -m benchmark.run supermarket clinic         # only some domains
    python -m benchmark.run --no-chat                  # skip the chat questions

Grades per domain: detected domain, recall of every injected error, critical false positives,
expected facts found among the verified KPIs, chat answers (graded like scripts/chat_eval.py).
Results: data/benchmark/results/<stamp>.json + a summary table.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from app.config import get_settings  # noqa: E402
from app.engine.db import qi, raw_table, safe_conn  # noqa: E402
from app.engine.storage import create_project  # noqa: E402
from app.orchestrator import run_pipeline  # noqa: E402
from benchmark.core import CRITICAL, save_truth  # noqa: E402
from benchmark.domains import DOMAINS  # noqa: E402

BASE = get_settings().data_dir / "benchmark"
FILES = BASE / "files"


def generate() -> list:
    FILES.mkdir(parents=True, exist_ok=True)
    out = []
    for i, fn in enumerate(DOMAINS):
        ds = fn(FILES, np.random.default_rng(1000 + i))
        save_truth(ds, FILES)
        out.append(ds)
        print(f"  {ds.name:12s} {', '.join(f.name for f in ds.files):28s} errors={len(ds.errors)} facts={len(ds.facts)} "
              f"questions={len(ds.questions)}")
    return out


# ------------------------------------------------------------------- grading


def close(a, b, rel=1e-6) -> bool:
    try:
        return a is not None and b is not None and math.isclose(float(a), float(b), rel_tol=rel, abs_tol=1e-6)
    except (TypeError, ValueError):
        return False


def table_map(project, truth) -> dict[str, str]:
    """truth table name -> platform table name"""
    out = {}
    for s in project.load("profile")["sources"]:
        stem = Path(s["file"]).stem
        for t in truth["keys"]:
            if s.get("sheet") == t or (not s.get("sheet") and stem == t) or (s.get("sheet") and stem == t):
                out[t] = s["table"]
    return out


def grade_errors(project, truth, tmap) -> dict:
    report = project.load("quality_report")
    issues = {i["id"]: i for i in report["issues"]}
    flagged: dict[str, set] = {}
    with safe_conn(project) as con:
        for t, key in truth["keys"].items():
            pt = tmap.get(t)
            if not pt:
                continue
            for iid, k in con.execute(f"SELECT i.issue_id, CAST(r.{qi(key)} AS VARCHAR) FROM __issue_rows i JOIN "
                                      f"{qi(raw_table(pt))} r ON r.__row_id = i.__row_id WHERE i.table_name = ?",
                                      [pt]).fetchall():
                flagged.setdefault(iid, set()).add(k)
    results, truth_ids = [], {}
    for e in truth["errors"]:
        pt = tmap.get(e["table"])
        truth_ids.setdefault(pt, set()).update(e["ids"])
        cands = [iid for iid, i in issues.items() if i["table"] == pt and (
            (e["column"] is None and i["type"] in ("duplicate_row", "duplicate_block")) or
            (e["column"] is not None and e["column"] in i["columns"]))]
        crit = [c for c in cands if issues[c]["severity"] == "critical"]
        use = crit if e["severity"] == "critical" else cands
        found = set().union(*(flagged.get(c, set()) for c in use)) & set(e["ids"]) if use else set()
        results.append({"table": e["table"], "type": e["type"], "column": e["column"], "severity": e["severity"],
                        "expected": len(set(e["ids"])), "found": len(found),
                        "matched": sorted({issues[c]["type"] for c in cands})})
    false_pos = []
    for iid, i in issues.items():
        extra = flagged.get(iid, set()) - truth_ids.get(i["table"], set())
        if extra and i["severity"] == "critical":
            false_pos.append({"issue": iid, "count": len(extra), "message": i["message"]["en"], "examples": sorted(extra)[:5]})
    return {"errors": results, "false_positive_critical": false_pos}


def grade_facts(project, facts) -> list[dict]:
    kpis = [m for m in project.load("metrics")["kpis"] if m["verification"]["status"] == "verified"]
    out = []
    for f in facts:
        exp = f["value"]
        hit = None
        if isinstance(exp, dict):
            for m in kpis:
                if m["shape"] not in ("breakdown", "timeseries"):
                    continue
                got = {str(i["key"]): i["value"] for i in m["items"] if i["key"] is not None}
                if exp and all(k in got and close(got[k], v) for k, v in exp.items()):
                    hit = m["id"]
                    break
        else:
            alts = exp if isinstance(exp, list) else [exp]
            hit = next((m["id"] for m in kpis if m["shape"] == "scalar" and any(close(m.get("value"), x) for x in alts)), None)
        out.append({"fact": f["name"], "ok": hit is not None, "kpi": hit,
                    "expected": exp if not isinstance(exp, dict) else f"{len(exp)} groups"})
    return out


def grade_chat(project, questions) -> list[dict]:
    from chat_eval import grade, plain

    from app.agents.chat import answer_question, build_context
    ctx = build_context(project)
    out = []
    for q, expect in questions:
        qs = q if isinstance(q, list) else [q]
        history, t0 = [], time.time()
        try:
            for x in qs:
                ans = answer_question(project, x, history=history, ctx=ctx)
                history.append({"question": x, "plan": ans["plan"]})
            if expect[0] == "advice":
                cards = (ans.get("details") or {}).get("cards") or []
                hit = [c for c in cards if c["tool"] == expect[1] or (expect[1] == "baskets" and c["tool"] == "baskets")]
                text = " ".join(_card_text(c) for c in hit)
                missing = [m for m in expect[2:] if m not in text]
                ok = ans["type"] == "answer" and bool(hit) and not missing
                why = f"type={ans['type']} tools={[c['tool'] for c in cards]} missing={missing}"
            elif expect[0] == "value_or_unsupported" and ans["type"] in ("unsupported", "no_data") and not ans["facts"]:
                ok, why = True, "honestly said it cannot answer (accepted: needs a join across tables)"
            elif expect[0] == "value_or_unsupported":
                ok, why = grade(ans, ("value", expect[1]), ans["lang"], project)
            elif expect[0] == "value_or_clarify" and ans["type"] == "clarification":
                ok, why = True, "asked for clarification (accepted: the question is ambiguous)"
            elif expect[0] == "value_or_clarify":
                ok, why = grade(ans, ("value", expect[1]), ans["lang"], project)
            elif expect[0] == "forecast_ok":
                ok = ans["type"] == "answer" and ans["details"].get("kind") == "forecast"
                why = f"type={ans['type']} kind={ans['details'].get('kind')}"
            else:
                exp = tuple(expect)
                ok, why = grade(ans, exp, ans["lang"], project)
        except Exception as exc:
            ok, why, ans = False, f"crash: {exc!r}", {"text": "", "type": "error", "plan": {}}
        out.append({"q": qs, "ok": bool(ok), "why": why, "type": ans.get("type"), "seconds": round(time.time() - t0, 1),
                    "text": plain(ans.get("text") or "")[:400],
                    "plan": {k: (ans.get("plan") or {}).get(k) for k in ("intent", "spec", "periods", "sql")}})
    return out


def _card_text(c: dict) -> str:
    parts = [c["title"]["ar"], c["title"]["en"], c["finding"]["ar"], c["finding"]["en"], c["action"]["ar"], c["action"]["en"],
             (c.get("why") or {}).get("ar", ""), json.dumps(c.get("table") or {}, ensure_ascii=False)]
    return " ".join(parts)


BAD_TEXT = ("nan", "None", "inf", "{", "}")


def grade_advice(project, expected: list[dict]) -> dict:
    """Planted opportunities found, and soundness of every card (text, arithmetic of offers)."""
    data = project.load("advisor") if project.has("advisor") else {"cards": []}
    cards = data["cards"]
    found = []
    for e in expected:
        hit = [c for c in cards if c["tool"] == e["tool"] and all(m in _card_text(c) for m in e["must"])]
        found.append({"tool": e["tool"], "must": e["must"], "ok": bool(hit)})
    problems = []
    for c in cards:
        for lang in ("ar", "en"):
            for field in ("title", "finding", "action"):
                txt = c[field][lang].replace("\u2066", "").replace("\u2068", "").replace("\u2069", "")
                if not txt.strip() or any(b in txt.split() or b in txt for b in BAD_TEXT if b in ("{", "}")) \
                        or any(w in txt.split() for w in ("nan", "None", "inf")):
                    problems.append(f"{c['id']}: bad {field}.{lang}: {txt[:80]}")
        if c["tool"] == "offer" and c["params"].get("break_even") is not None:
            p = c["params"]
            floor = p["unit_cost"] / (1 - p["margin"] / 100)
            if p["price"] + 1e-9 < floor and "تحت" not in c["finding"]["ar"]:
                problems.append(f"{c['id']}: price {p['price']} below the margin floor {floor:.2f} without a warning")
            be = ((p["regular_price"] - p["unit_cost"]) / (p["price"] - p["unit_cost"]) - 1) * 100
            if abs(be - p["break_even"]) > 1e-6:
                problems.append(f"{c['id']}: break-even {p['break_even']} != {be}")
    return {"advice": found, "advice_problems": problems, "advice_cards": len(cards),
            "advice_skipped": [s["tool"] + ": " + s["error"][:100] for s in data.get("skipped", [])]}


def run_one(name: str, with_chat: bool) -> dict:
    truth = json.loads((FILES / f"{name}.truth.json").read_text(encoding="utf-8"))
    project = create_project()
    t0 = time.time()
    run_pipeline([FILES / f for f in truth["files"]], project)
    secs = time.time() - t0
    sem = project.load("semantic_model")
    tmap = table_map(project, truth)
    res = {"name": name, "project": project.id, "seconds": round(secs, 1), "domain": sem["domain"],
           "domain_ok": sem["domain"] in truth["domain"], "tables": tmap}
    res.update(grade_errors(project, truth, tmap))
    res["facts"] = grade_facts(project, truth["facts"])
    res.update(grade_advice(project, truth.get("advice", [])))
    res["chat"] = grade_chat(project, truth["questions"]) if with_chat else []
    return res


def score(r: dict) -> dict:
    crit = [e for e in r["errors"] if e["severity"] == "critical"]
    return {
        "domain": "✓" if r["domain_ok"] else f"✗ {r['domain']}",
        "errors": f"{sum(e['found'] == e['expected'] for e in r['errors'])}/{len(r['errors'])}",
        "critical_rows": f"{sum(e['found'] for e in crit)}/{sum(e['expected'] for e in crit)}",
        "false_pos": sum(f["count"] for f in r["false_positive_critical"]),
        "facts": f"{sum(f['ok'] for f in r['facts'])}/{len(r['facts'])}",
        "chat": f"{sum(c['ok'] for c in r['chat'])}/{len(r['chat'])}" if r["chat"] else "-",
        "advice": f"{sum(a['ok'] for a in r.get('advice', []))}/{len(r.get('advice', []))}",
        "advice_problems": len(r.get("advice_problems", [])),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("domains", nargs="*")
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--no-chat", action="store_true")
    a = ap.parse_args()
    if a.generate or not FILES.exists():
        print("generating datasets:")
        generate()
        if a.generate and not a.domains:
            return 0
    names = a.domains or [fn.__name__ for fn in DOMAINS]
    from app.llm.client import LLMClient
    usage0 = _usage()
    results = []
    for n in names:
        print(f"\n=== {n}")
        try:
            r = run_one(n, not a.no_chat)
        except Exception as exc:
            r = {"name": n, "crash": repr(exc), "trace": traceback.format_exc()[-3000:]}
            print("  CRASH:", repr(exc))
            results.append(r)
            continue
        results.append(r)
        s = score(r)
        print("  ", s, f"({r['seconds']}s)")
        for e in r["errors"]:
            if e["found"] != e["expected"]:
                print(f"     MISSED {e['type']:20s} {str(e['column']):22s} {e['found']}/{e['expected']} matched={e['matched']}")
        for f in r["false_positive_critical"]:
            print(f"     FALSE+ {f['count']} {f['message'][:90]}")
        for f in r["facts"]:
            if not f["ok"]:
                print(f"     FACT ✗ {f['fact']} expected {f['expected']}")
        for adv_ in r.get("advice", []):
            if not adv_["ok"]:
                print(f"     ADVICE ✗ {adv_['tool']} {adv_['must']}")
        for p in r.get("advice_problems", []):
            print(f"     ADVICE PROBLEM {p}")
        for c in r["chat"]:
            if not c["ok"]:
                print(f"     CHAT ✗ {c['q']} -> {c['why'][:120]}")
    cost = _usage()[1] - usage0[1]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (BASE / "results").mkdir(parents=True, exist_ok=True)
    path = BASE / "results" / f"{stamp}.json"
    path.write_text(json.dumps({"results": results, "cost_usd": cost}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("\nSUMMARY")
    print(f"{'domain':13s} {'detected':10s} {'errors':8s} {'crit rows':11s} {'false+':7s} {'facts':7s} {'chat':7s} {'advice':7s} {'adv-prob':8s}")
    for r in results:
        if "crash" in r:
            print(f"{r['name']:13s} CRASH {r['crash'][:80]}")
            continue
        s = score(r)
        print(f"{r['name']:13s} {s['domain']:10s} {s['errors']:8s} {s['critical_rows']:11s} {s['false_pos']!s:7s} {s['facts']:7s} {s['chat']:7s} {s['advice']:7s} {s['advice_problems']!s:8s}")
    print(f"cost ${cost:.4f}  ->  {path}")
    _ = LLMClient
    return 0


def _usage():
    p = get_settings().usage_log_path
    if not p.exists():
        return 0, 0.0
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return len(rows), sum(float(x.get("cost_usd") or 0) for x in rows)


if __name__ == "__main__":
    raise SystemExit(main())
