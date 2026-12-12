"""Phase 4 evaluation: bilingual questions to the chat assistant, graded against independent pandas answers.

Uses the projects analysed by run_eval.py (data/eval/phase2_eval.json). Every reference answer below
is written by hand in pandas on the clean data, independently of the KPI spec engine.

    python scripts/chat_eval.py            # all questions
    python scripts/chat_eval.py retail     # one dataset
"""

from __future__ import annotations

import json
import math
import re
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.chat import answer_question, build_context  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.engine.db import qi, safe_conn  # noqa: E402
from app.engine.storage import open_project  # noqa: E402

LRI, PDI = "⁦", "⁩"


def load(project, table):
    with safe_conn(project) as con:
        df = con.execute(f"SELECT * FROM {qi('clean__' + table)}").df()
    for c in df.columns:
        if "date" in c or "تاريخ" in c or c == "التاريخ":
            df[c] = pd.to_datetime(df[c])
    return df


def year(s, y):
    return s.dt.year == y


# ------------------------------------------------------------------ questions
# expect: ("value", ref | [acceptable refs]) | ("values", [refs]) | ("top"/"bottom"/"contains", key)
#         ("groups", {key: value}) | ("forecast", kpi_id) | ("no_number",) | ("clarify",)


def retail_cases(R):
    d, amt, qty, prod, cat, br, pay = "التاريخ", "الإجمالي", "الكمية", "المنتج", "الفئة", "الفرع", "طريقة_الدفع"
    price, cost = "سعر_الوحدة", "تكلفة_الوحدة"
    y25, y24 = year(R[d], 2025), year(R[d], 2024)
    by_prod = R.groupby(prod)[amt].sum()
    by_branch25 = R[y25].groupby(br)[amt].sum()
    by_month = R.groupby(R[d].dt.strftime("%Y-%m"))[amt].sum()
    below = R[R[price] < R[cost]][prod].unique().tolist()
    return [
        ("كم إجمالي المبيعات في 2025؟", ("value", R[y25][amt].sum())),
        ("What was total revenue in Q2 2024?", ("value", R[y24 & R[d].dt.quarter.eq(2)][amt].sum())),
        ("ما هو أكثر منتج مبيعاً من حيث الإيرادات؟", ("top", by_prod.idxmax())),
        ("Which branch had the lowest sales in 2025?", ("bottom", by_branch25.idxmin())),
        ("كم عدد الوحدات المباعة من القهوة في 2025؟", ("value", R[y25 & R[prod].eq("قهوة")][qty].sum())),
        ("What share of total sales comes from the dairy category?",
         ("value", R[R[cat].eq("ألبان")][amt].sum() / R[amt].sum() * 100)),
        ("ما متوسط قيمة عملية البيع؟", ("value", R[amt].mean())),
        ("How many transactions were paid in cash?", ("value", int(R[pay].eq("نقدي").sum()))),
        ("قارن مبيعات 2025 بمبيعات 2024", ("values", [R[y24][amt].sum(), R[y25][amt].sum()])),
        ("What were sales last month?", ("value", R[y25 & R[d].dt.month.eq(12)][amt].sum())),
        ("ما هو الشهر الذي حقق أعلى مبيعات؟", ("top", by_month.idxmax())),
        ("Forecast sales for next month", ("forecast", "revenue_by_month")),
        ("كم إجمالي الربح في 2025؟", ("value", [(R[y25][amt] - R[y25][qty] * R[y25][cost]).sum(),
                                               (R[y25][qty] * (R[y25][price] - R[y25][cost])).sum()])),
        ("Which products are sold below cost?", ("contains", "عصير برتقال")),
        ("كم عدد المنتجات المختلفة؟", ("value", R[prod].nunique())),
        ("What were the sales of mango juice?", ("no_number",)),
        ("كم عدد العملاء الذين اشتروا منا؟", ("no_number",)),
        ("What's the weather going to be tomorrow?", ("no_number",)),
        (["What were total sales in 2024?", "And in 2025?"], ("value", R[y25][amt].sum())),
        (["ما مبيعات فرع جدة في 2025؟", "وفرع الرياض؟"], ("value", R[y25 & R[br].eq("فرع الرياض")][amt].sum())),
        ("ما مبيعات كل فئة في الربع الأخير؟", ("groups", R[R[d] >= "2025-10-01"].groupby(cat)[amt].sum().to_dict())),
    ]


def healthcare_cases(V, S):
    d, dept, los, cost = "admission_date", "department", "length_of_stay_days", "total_cost"
    q1 = V[d].dt.quarter.eq(1)
    q2 = V[d].dt.quarter.eq(2)
    return [
        ("How many visits were there in total?", ("value", len(V))),
        ("كم عدد المرضى المختلفين؟", ("value", V["patient_id"].nunique())),
        ("Which department had the most visits?", ("top", V[dept].value_counts().idxmax())),
        ("ما متوسط مدة الإقامة في قسم الجراحة؟", ("value", V[V[dept].eq("Surgery")][los].mean())),
        ("What is the average cost per visit in Cardiology?", ("value", V[V[dept].eq("Cardiology")][cost].mean())),
        ("كم عدد الأطباء في قسم الطوارئ؟", ("value", int((S["role"].eq("Doctor") & S["department"].eq("Emergency")).sum()))),
        ("How many visits were in March 2025?", ("value", int(V[d].dt.month.eq(3).sum()))),
        ("ما نسبة الزيارات المؤمَّن عليها؟", ("value", V["insured"].eq("Yes").mean() * 100)),
        ("What are the top 3 diagnoses?", ("top", V["diagnosis"].value_counts().idxmax())),
        ("كم إجمالي الإيرادات في الربع الأخير؟", ("value", V[V[d].dt.quarter.eq(4)][cost].sum())),
        ("Forecast the number of visits next month", ("forecast", "visits_by_month")),
        ("ما متوسط عمر المرضى الذكور؟", ("value", V[V["gender"].eq("Male")]["age"].mean())),
        ("What is the total monthly payroll of nurses?", ("value", S[S["role"].eq("Nurse")]["monthly_salary"].sum())),
        ("كم عدد الزيارات الطارئة في قسم الأطفال؟",
         ("value", int((V["visit_type"].eq("Emergency") & V[dept].eq("Pediatrics")).sum()))),
        ("What is the patient satisfaction score?", ("no_number",)),
        ("Compare the number of visits in Q1 2025 and Q2 2025", ("values", [int(q1.sum()), int(q2.sum())])),
        (["How many visits did Cardiology have?", "What about Orthopedics?"],
         ("value", int(V[dept].eq("Orthopedics").sum()))),
        ("ما متوسط عدد الزيارات لكل طبيب في قسم الجراحة؟",  # per doctor on staff, or per attending doctor
         ("value", [V[dept].eq("Surgery").sum() / (S["role"].eq("Doctor") & S["department"].eq("Surgery")).sum(),
                    V[dept].eq("Surgery").sum() / V[V[dept].eq("Surgery")]["attending_doctor_id"].nunique()])),
    ]


def hr_cases(E):
    dept, sal, rate, st, g = "القسم", "الراتب_الشهري", "تقييم_الأداء", "الحالة", "الجنس"
    hired = E["تاريخ_التعيين"]
    active = E[st].eq("على رأس العمل")
    left = E[st].eq("مستقيل")
    top_paid = E.loc[E[sal].idxmax(), "الاسم"]
    return [
        ("كم عدد الموظفين على رأس العمل؟", ("value", [int(active.sum()), E[active]["الرقم_الوظيفي"].nunique()])),
        ("What is the average monthly salary?", ("value", E[sal].mean())),
        ("ما متوسط الراتب في قسم تقنية المعلومات؟", ("value", E[E[dept].eq("تقنية المعلومات")][sal].mean())),
        ("Which department has the highest average performance rating?", ("top", E.groupby(dept)[rate].mean().idxmax())),
        ("كم موظفاً استقال؟", ("value", [int(left.sum()), E[left]["الرقم_الوظيفي"].nunique()])),
        ("What is the attrition rate?", ("value", left.mean() * 100)),
        ("من هو الموظف صاحب أعلى راتب؟", ("top", top_paid)),
        ("How many employees were hired in 2024?", ("value", int(year(hired, 2024).sum()))),
        ("ما إجمالي الرواتب الشهرية لقسم المبيعات؟", ("value", E[E[dept].eq("المبيعات")][sal].sum())),
        ("How many female employees are there?", ("value", [int(E[g].eq("أنثى").sum()), E[E[g].eq("أنثى")]["الرقم_الوظيفي"].nunique()])),
        ("ما متوسط عمر الموظفين؟", ("value", E["العمر"].mean())),
        ("Compare the average salary of men and women", ("groups", E.groupby(g)[sal].mean().to_dict())),
        ("Who is the best employee?", ("clarify",)),
        ("ما عدد الموظفين في كل قسم؟", ("groups", E[dept].value_counts().to_dict())),
    ]


# ------------------------------------------------------------------ grading


def close(a, b) -> bool:
    if a is None or b is None:
        return False
    return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)


def plain(text: str) -> str:
    return text.replace(LRI, "").replace(PDI, "")


def grade(ans: dict, expect: tuple, lang: str, project) -> tuple[bool, str]:
    kind = expect[0]
    text = plain(ans.get("text") or "")
    if lang == "ar" and not re.search(r"[؀-ۿ]", text):
        return False, "answer is not in Arabic"
    if lang == "en" and len(re.findall(r"[A-Za-z]{3,}", text)) < 2:
        return False, "answer is not in English"
    if kind == "no_number":
        ok = ans["type"] in ("unsupported", "no_data", "clarification") and not ans["facts"]
        return ok, f"type={ans['type']}"
    if kind == "clarify":
        return ans["type"] == "clarification", f"type={ans['type']}"
    if ans["type"] != "answer":
        return False, f"type={ans['type']}: {text[:120]}"
    det = ans["details"]
    results = det.get("results") or []
    if kind == "forecast":
        fc = project.load("forecast")
        s = next(x for x in fc["series"] if x["kpi_id"] == expect[1])
        got, ref = det["forecast"][0], s["forecast"][0]
        ok = got["key"] == ref["key"] and close(got["value"], ref["value"]) and close(got["hi80"], ref["hi80"])
        return ok and _cited(ans, got["value"], lang), f"got {got['key']}={got['value']:.2f} ref {ref['key']}={ref['value']:.2f}"
    if kind == "value":
        refs = expect[1] if isinstance(expect[1], list) else [expect[1]]
        got = _main_value(ans)
        ok = any(close(got, r) for r in refs)
        return ok and _cited(ans, got, lang), f"got {got} ref {refs}"
    if kind == "values":
        got = [r.get("value") for r in results]
        ok = len(got) == len(expect[1]) and all(close(a, b) for a, b in zip(got, expect[1]))
        return ok and all(_cited(ans, v, lang) for v in got), f"got {got} ref {expect[1]}"
    items = _items(ans)
    keys = [str(k) for k, _ in items]
    if kind == "top":
        best = keys[0] if results and results[0].get("rows") is not None or det.get("kind") != "timeseries" else \
            str(max(items, key=lambda kv: kv[1])[0])
        if det.get("kind") == "timeseries":
            best = str(max(items, key=lambda kv: kv[1])[0])
        if det.get("kind") == "rank" or (results and results[0].get("rows") is not None):
            return str(expect[1]) in keys[0] and expect[1] in text, f"got {keys[0]} ref {expect[1]}"
        return best == str(expect[1]) and _mentions(text, expect[1]), f"got {best} ref {expect[1]}"
    if kind == "bottom":
        if det.get("kind") == "timeseries":
            worst = str(min(items, key=lambda kv: kv[1])[0])
        else:
            worst = min(items, key=lambda kv: kv[1])[0] if det.get("kind") != "rank" else keys[0]
        return str(worst) == str(expect[1]) and expect[1] in text, f"got {worst} ref {expect[1]}"
    if kind == "contains":
        return str(expect[1]) in keys, f"keys {keys[:10]}"
    if kind == "groups":
        got = {str(k): v for k, v in items}
        bad = [k for k, v in expect[1].items() if str(k) not in got or not close(got[str(k)], v)]
        return not bad, f"mismatched {bad[:5]}"
    return False, f"unknown expectation {kind}"


def _mentions(text: str, key) -> bool:
    """The key appears in the text, a month key also as its month name (2025-03 = مارس 2025 / March 2025)."""
    from app.agents.periods import AR_MONTHS, EN_MONTHS
    k = str(key)
    if k in text:
        return True
    m = re.fullmatch(r"(\d{4})-(\d{2})", k)
    return bool(m) and any(f"{names[int(m.group(2)) - 1]} {m.group(1)}" in text for names in (AR_MONTHS, EN_MONTHS))


def _main_value(ans):
    det = ans["details"]
    if det.get("kind") == "table":
        rows = det.get("rows") or []
        nums = [v for v in (rows[0] if len(rows) == 1 else []) if isinstance(v, (int, float))]
        return nums[-1] if nums else None
    r = (det.get("results") or [{}])[0]
    if "value" in r:
        return r["value"]
    items = r.get("items") or []
    return items[0]["value"] if len(items) == 1 else None


def _items(ans):
    det = ans["details"]
    if det.get("kind") == "table":
        return [(" / ".join(str(v) for v in row if not isinstance(v, (int, float))), row[-1]) for row in det["rows"]]
    r = (det.get("results") or [{}])[0]
    if r.get("rows") is not None:
        return [(" / ".join(str(v) for v in row[:-1]), row[-1]) for row in r["rows"]]
    return [(i["key"], i["value"]) for i in r.get("items") or [] if i["value"] is not None]


def _cited(ans, value, lang) -> bool:
    """The number shown in the answer text is the verified one."""
    text = ans["text"]
    return any(close(f["value"], value) and f["text"][lang] in text for f in ans["facts"]
               if isinstance(f["value"], (int, float)))


# ------------------------------------------------------------------ main


def main() -> int:
    only = sys.argv[1:]
    projects = json.loads((get_settings().data_dir / "eval" / "phase2_eval.json").read_text(encoding="utf-8"))
    suites = []
    if not only or "retail" in only:
        p = open_project(projects["retail"]["project"])
        suites.append(("retail", p, retail_cases(load(p, "retail_sales_ar"))))
    if not only or "healthcare" in only:
        p = open_project(projects["healthcare"]["project"])
        suites.append(("healthcare", p, healthcare_cases(load(p, "visits"), load(p, "staff"))))
    if not only or "hr" in only:
        p = open_project(projects["hr"]["project"])
        suites.append(("hr", p, hr_cases(load(p, "hr_employees_ar"))))

    report, passed, total = [], 0, 0
    usage_before = _usage()
    for name, project, cases in suites:
        ctx = build_context(project)
        for questions, expect in cases:
            questions = questions if isinstance(questions, list) else [questions]
            history, t0 = [], time.time()
            for q in questions:
                ans = answer_question(project, q, history=history, ctx=ctx)
                history.append({"question": q, "plan": ans["plan"]})
            lang = ans["lang"]
            try:
                ok, why = grade(ans, expect, lang, project)
            except Exception as exc:  # a grading crash is a failure, not a stop
                ok, why = False, f"grading error: {exc!r}"
            total += 1
            passed += ok
            line = f"[{'PASS' if ok else 'FAIL'}] {name:10s} {lang} {' -> '.join(questions)}"
            print(line, f"({time.time() - t0:.1f}s)")
            print("      ", plain(ans["text"]).replace("\n", " | ")[:300])
            if not ok:
                print("       why:", why, "| plan:", json.dumps({k: ans["plan"].get(k) for k in ("intent", "spec", "periods", "sql")},
                                                             ensure_ascii=False)[:500])
            report.append({"dataset": name, "questions": questions, "lang": lang, "passed": ok, "why": why,
                           "type": ans["type"], "text": plain(ans["text"]), "assumptions": ans["assumptions"],
                           "warnings": ans["warnings"], "plan": ans["plan"], "queries": ans["queries"]})
    usage = _usage()
    cost = usage[1] - usage_before[1]
    print(f"\nPASSED {passed}/{total}  |  LLM calls {usage[0] - usage_before[0]}, cost ${cost:.4f}")
    out = get_settings().data_dir / "eval" / "phase4_chat_eval.json"
    out.write_text(json.dumps({"passed": passed, "total": total, "cost_usd": cost, "cases": report},
                              ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0 if passed == total else 1


def _usage():
    path = get_settings().usage_log_path
    if not path.exists():
        return 0, 0.0
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return len(lines), sum(float(x.get("cost_usd") or 0) for x in lines)


if __name__ == "__main__":
    raise SystemExit(main())
