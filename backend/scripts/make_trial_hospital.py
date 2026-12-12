"""A larger, business-like trial: a group of 3 hospitals (appointments & visits, doctors, insurance claims),
with deliberate data errors and planted business problems, plus an answer key computed independently
with pandas following the platform's policy:
  - duplicate copies and rows with impossible (future) dates are left out;
  - a single impossible value (negative cost, age 150) blanks that cell only, the visit still counts;
  - claims that contradict themselves (paid more than claimed, paid before submitted) are left out.

    python scripts/make_trial_hospital.py      -> <project>/trial_files/
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "trial_files"
rng = np.random.default_rng(77)

HOSPITALS = [("مستشفى الرياض", 1.3), ("مستشفى جدة", 1.0), ("مستشفى الدمام", 0.7)]
DEPTS = {  # department: (share of appointments, fee, doctors per hospital (R, J, D), visit types)
    "الطوارئ": (0.22, 450, (7, 4, 4), "طوارئ"),
    "الباطنية": (0.16, 300, (7, 6, 4), "عيادة"),
    "الأطفال": (0.14, 280, (6, 5, 3), "عيادة"),
    "النساء والولادة": (0.10, 380, (5, 4, 3), "عيادة"),
    "العظام": (0.10, 420, (5, 4, 3), "عيادة"),
    "القلب": (0.08, 650, (4, 3, 2), "عيادة"),
    "الجلدية": (0.10, 250, (4, 3, 2), "عيادة"),
    "الجراحة العامة": (0.10, 900, (6, 5, 3), "تنويم"),
}
INSURERS = [("نقدي", 0.25), ("التعاونية للتأمين الصحي", 0.30), ("ميدغلف الصحية", 0.25), ("الراجحي تكافل الصحي", 0.20)]
# (fictional insurer names chosen to look realistic; all data is synthetic)
REJECT_REASONS = ["خدمة غير مغطاة", "نقص في المستندات", "تجاوز الحد المسموح", "خطأ في رمز التشخيص", "انتهاء صلاحية الوثيقة"]


def build():
    # -------------------------------------------------------------- doctors
    docs, n = [], 0
    for hname, _ in HOSPITALS:
        for dep, (_, _, counts, _) in DEPTS.items():
            for _ in range(counts[[h for h, _ in HOSPITALS].index(hname)]):
                n += 1
                years = int(rng.integers(2, 25))
                docs.append({"رقم_الطبيب": f"DR{n:03d}", "اسم_الطبيب": f"د. {['أحمد','سارة','خالد','نورة','فهد','ريم','عمر','هند','ماجد','لمى'][n % 10]} {['العتيبي','القحطاني','الغامدي','الزهراني','الشهري','الحربي','المطيري','الدوسري'][n % 8]}",
                             "القسم": dep, "المستشفى": hname, "سنوات_الخبرة": years,
                             "الراتب_الشهري": int(round((22000 + years * 1200 + rng.normal(0, 2500)) / 500) * 500),
                             "تاريخ_التعيين": (datetime(2025, 12, 1) - timedelta(days=int(years * 365 * rng.uniform(0.3, 1.0)))).date()})
    doctors = pd.DataFrame(docs)

    # -------------------------------------------------------------- appointments / visits
    days = [datetime(2024, 1, 1) + timedelta(days=i) for i in range(731)]
    growth = np.array([1 + 0.18 * (d.year - 2024) + 0.08 * np.sin((d.month - 1) / 12 * 6.28) for d in days])
    dep_names = list(DEPTS)
    dep_p = np.array([DEPTS[d][0] for d in dep_names])
    hosp_p = np.array([w for _, w in HOSPITALS])
    rows = []
    patients = 46000
    slow_doctor = None
    for i in range(1, 125001):
        d = days[int(rng.choice(len(days), p=growth / growth.sum()))]
        hosp = HOSPITALS[int(rng.choice(3, p=hosp_p / hosp_p.sum()))][0]
        dep = dep_names[int(rng.choice(len(dep_names), p=dep_p / dep_p.sum()))]
        if hosp == "مستشفى جدة" and dep != "الطوارئ" and rng.random() < 0.12:
            dep = "الطوارئ"   # planted: Jeddah emergency is overloaded
        _, fee, _, kind = DEPTS[dep]
        cands = doctors[(doctors["المستشفى"] == hosp) & (doctors["القسم"] == dep)]["رقم_الطبيب"].tolist()
        doc = cands[int(rng.integers(len(cands)))]
        if kind == "طوارئ":
            hour = int(rng.choice(range(24), p=_hours_er()))
            status = "حضر"
        else:
            hour = int(rng.choice(range(8, 21)))
            p_no = 0.22 if dep == "الجلدية" else 0.09   # planted: dermatology no-shows
            if d.weekday() == 6:
                p_no += 0.05                              # Sundays are worse
            status = str(rng.choice(["حضر", "لم يحضر", "ألغي"], p=[1 - p_no - 0.05, p_no, 0.05]))
        attended = status == "حضر"
        wait = None
        if attended and kind == "عيادة":
            base = 28 if doc != "DR021" else 61               # planted: one doctor with very long waits
            wait = int(max(3, rng.normal(base, 9)))
        stay = int(rng.integers(1, 9)) if (attended and kind == "تنويم") else (0 if attended else None)
        cost = None
        if attended:
            cost = round(fee * float(rng.uniform(0.85, 1.25)) + (stay or 0) * 1200, 2)
        payer = INSURERS[int(rng.choice(4, p=[w for _, w in INSURERS]))][0]
        rows.append({"رقم_الزيارة": f"V{i:06d}", "رقم_المريض": f"P{int(rng.integers(1, patients)):05d}",
                     "المستشفى": hosp, "القسم": dep, "رقم_الطبيب": doc, "نوع_الزيارة": kind,
                     "تاريخ_الموعد": d.replace(hour=hour, minute=int(rng.choice([0, 15, 30, 45]))),
                     "الحالة": status, "مدة_الانتظار_دقيقة": wait, "أيام_التنويم": stay, "التكلفة": cost,
                     "جهة_الدفع": payer, "العمر": int(np.clip(rng.normal(38, 20), 0, 95)),
                     "الجنس": str(rng.choice(["ذكر", "أنثى"]))})
    visits = pd.DataFrame(rows)

    # -------------------------------------------------------------- insurance claims
    claims, c = [], 0
    insured = visits[(visits["الحالة"] == "حضر") & (visits["جهة_الدفع"] != "نقدي")]
    for _, v in insured.iterrows():
        c += 1
        sub = v["تاريخ_الموعد"] + timedelta(days=int(rng.integers(1, 6)))
        late25 = v["جهة_الدفع"] == "ميدغلف الصحية" and sub >= datetime(2025, 7, 1)
        p_rej = 0.27 if late25 else 0.08                    # planted: one insurer rejects far more since mid-2025
        if sub >= datetime(2025, 11, 15):
            status = str(rng.choice(["قيد المراجعة", "مقبولة", "مرفوضة"], p=[0.7, 0.25, 0.05]))
        else:
            status = "مرفوضة" if rng.random() < p_rej else "مقبولة"
        amount = v["التكلفة"]
        paid = round(amount * float(rng.uniform(0.9, 1.0)), 2) if status == "مقبولة" else 0.0
        pay_date = (sub + timedelta(days=int(rng.integers(20, 75)))).date() if status == "مقبولة" else None
        claims.append({"رقم_المطالبة": f"C{c:06d}", "رقم_الزيارة": v["رقم_الزيارة"], "شركة_التأمين": v["جهة_الدفع"],
                       "تاريخ_الرفع": sub.date(), "المبلغ_المطالب": amount, "الحالة": status, "المبلغ_المدفوع": paid,
                       "تاريخ_السداد": pay_date,
                       "سبب_الرفض": str(rng.choice(REJECT_REASONS, p=[.3, .3, .15, .15, .1])) if status == "مرفوضة" else None})
    claims = pd.DataFrame(claims)

    # -------------------------------------------------------------- deliberate errors
    errs = []
    vfree = set(range(len(visits)))

    def take(df_free, k, cond=None):
        pool = sorted(df_free if cond is None else df_free & set(np.flatnonzero(cond)))
        p = sorted(int(x) for x in rng.choice(pool, size=k, replace=False))
        df_free.difference_update(p)
        return p

    for col in ("التكلفة", "العمر", "القسم", "تاريخ_الموعد"):
        visits[col] = visits[col].astype(object)
    r = take(vfree, 15, visits["التكلفة"].notna().to_numpy())
    visits.loc[r, "التكلفة"] = -visits.loc[r, "التكلفة"].astype(float)
    errs.append(("الزيارات", "تكلفة سالبة", "التكلفة", r, "cell"))
    r = take(vfree, 10)
    visits.loc[r, "العمر"] = 150
    errs.append(("الزيارات", "عمر 150 سنة", "العمر", r, "cell"))
    r = take(vfree, 12)
    for i in r:
        visits.at[i, "تاريخ_الموعد"] = visits.at[i, "تاريخ_الموعد"].replace(year=2032)
    errs.append(("الزيارات", "موعد في سنة 2032", "تاريخ_الموعد", r, "row"))
    r = take(vfree, 30)
    visits.loc[r, "القسم"] = None
    errs.append(("الزيارات", "القسم فارغ", "القسم", r, "warning"))
    r = take(vfree, 40)
    visits = pd.concat([visits, visits.iloc[r]], ignore_index=True)
    errs.append(("الزيارات", "زيارة مكررة بنفس الرقم", None, list(range(len(visits) - 40, len(visits))), "row"))

    cfree = set(range(len(claims)))
    for col in ("المبلغ_المدفوع", "تاريخ_السداد"):
        claims[col] = claims[col].astype(object)
    paid_rows = (claims["الحالة"] == "مقبولة").to_numpy()
    r = take(cfree, 20, paid_rows)
    claims.loc[r, "المبلغ_المدفوع"] = (claims.loc[r, "المبلغ_المطالب"].astype(float) * 1.5).round(2)
    errs.append(("المطالبات", "المدفوع أكبر من المطالب به", "المبلغ_المدفوع", r, "row"))
    r = take(cfree, 12, paid_rows)
    for i in r:
        claims.at[i, "تاريخ_السداد"] = claims.at[i, "تاريخ_الرفع"] - timedelta(days=10)
    errs.append(("المطالبات", "السداد قبل رفع المطالبة", "تاريخ_السداد", r, "row"))
    r = take(cfree, 25)
    claims = pd.concat([claims, claims.iloc[r]], ignore_index=True)
    errs.append(("المطالبات", "مطالبة مكررة بنفس الرقم", None, list(range(len(claims) - 25, len(claims))), "row"))
    return doctors, visits, claims, errs


def _hours_er():
    w = np.array([3, 2, 2, 1.5, 1.5, 1.5, 2, 3, 4, 4, 4, 4, 4, 4, 4, 4, 5, 6, 7, 8, 9, 8, 6, 4], float)
    return w / w.sum()


def clean(df: pd.DataFrame, errs, table: str) -> pd.DataFrame:
    out = df.copy()
    drop = set()
    for t, _, col, rows, kind in errs:
        if t != table:
            continue
        if kind == "row":
            drop |= set(rows)
        elif kind == "cell":
            out.loc[rows, col] = None
    return out.drop(index=sorted(drop))


def answers(doctors, v, c) -> list[tuple[str, str, str]]:
    f = lambda x, d=2: f"{x:,.{d}f}"  # noqa: E731
    v = v.copy()
    v["t"] = pd.to_datetime(v["تاريخ_الموعد"])
    v["cost"] = pd.to_numeric(v["التكلفة"])
    y = v["t"].dt.year
    att = v["الحالة"] == "حضر"
    clinic = v["نوع_الزيارة"] == "عيادة"
    c = c.copy()
    c["sub"], c["pay"] = pd.to_datetime(c["تاريخ_الرفع"]), pd.to_datetime(c["تاريخ_السداد"])
    c["amt"], c["paid"] = pd.to_numeric(c["المبلغ_المطالب"]), pd.to_numeric(c["المبلغ_المدفوع"])
    cy = c["sub"].dt.year
    decided = c["الحالة"].isin(["مقبولة", "مرفوضة"])
    rej = c["الحالة"] == "مرفوضة"
    rev = lambda m: v[m & att]["cost"].sum()  # noqa: E731
    h25 = v[(y == 2025) & att].groupby("المستشفى")["cost"].sum().sort_values(ascending=False)
    d25 = v[(y == 2025) & att].groupby("القسم")["cost"].sum().sort_values(ascending=False)
    appts = v[clinic]
    noshow = (appts["الحالة"] == "لم يحضر").groupby(appts["القسم"]).mean().sort_values(ascending=False) * 100
    waits = v[clinic & att].groupby("رقم_الطبيب")["مدة_الانتظار_دقيقة"].mean().sort_values(ascending=False)
    er = v[v["القسم"] == "الطوارئ"]
    er_hours = er.groupby(er["t"].dt.hour).size().sort_values(ascending=False)
    ins25 = c[(cy == 2025) & decided]
    rej_ins = (ins25["الحالة"] == "مرفوضة").groupby(ins25["شركة_التأمين"]).mean().sort_values(ascending=False) * 100
    reasons = c[rej]["سبب_الرفض"].value_counts()
    paid_ok = c[c["الحالة"] == "مقبولة"]
    by_dep_visits = v.groupby("القسم").size()
    by_dep_docs = doctors.groupby("القسم").size()
    load = (by_dep_visits / by_dep_docs).sort_values(ascending=False)
    er_j = v[(v["القسم"] == "الطوارئ")]
    load_h = (er_j.groupby("المستشفى").size() / doctors[doctors["القسم"] == "الطوارئ"].groupby("المستشفى").size()).sort_values(ascending=False)
    monthly = v[att].groupby(v["t"].dt.strftime("%Y-%m")).size()
    return [
        ("المدير التنفيذي", "كم عدد المواعيد في 2025؟", f"{int((y == 2025).sum()):,} موعد"),
        ("المدير التنفيذي", "كم زيارة تمت فعلاً (حضر المريض) في 2025؟", f"{int(((y == 2025) & att).sum()):,} زيارة"),
        ("المدير التنفيذي", "كم إجمالي الإيرادات في 2025؟", f"{f(rev(y == 2025))} ريال"),
        ("المدير التنفيذي", "قارن إيرادات 2025 مع 2024", f"2024: {f(rev(y == 2024))} — 2025: {f(rev(y == 2025))} (نمو {(rev(y == 2025) / rev(y == 2024) - 1) * 100:+.1f}%)"),
        ("المدير التنفيذي", "أي مستشفى حقق أعلى إيرادات في 2025؟", f"{h25.index[0]} ({f(h25.iloc[0])} ريال)، ثم {h25.index[1]}"),
        ("المدير التنفيذي", "ما الإيرادات حسب القسم في 2025؟ وما الأعلى؟", f"الأعلى: {d25.index[0]} ({f(d25.iloc[0])})، ثم {d25.index[1]} ({f(d25.iloc[1])})"),
        ("المدير التنفيذي", "كم عدد المرضى المختلفين؟", f"{v['رقم_المريض'].nunique():,} مريض"),
        ("المدير الطبي", "ما نسبة عدم الحضور في مواعيد العيادات؟", f"{(appts['الحالة'] == 'لم يحضر').mean() * 100:.1f}%"),
        ("المدير الطبي", "أي قسم لديه أعلى نسبة عدم حضور؟", f"{noshow.index[0]} ({noshow.iloc[0]:.1f}%) — التالي {noshow.index[1]} ({noshow.iloc[1]:.1f}%)"),
        ("المدير الطبي", "ما متوسط مدة الانتظار في العيادات؟", f"{v[clinic & att]['مدة_الانتظار_دقيقة'].mean():.1f} دقيقة"),
        ("المدير الطبي", "أي طبيب لديه أطول متوسط انتظار؟", f"{waits.index[0]} ({waits.iloc[0]:.1f} دقيقة) مقابل متوسط عام {v[clinic & att]['مدة_الانتظار_دقيقة'].mean():.1f}"),
        ("المدير الطبي", "ما متوسط أيام التنويم في الجراحة العامة؟", f"{v[(v['القسم'] == 'الجراحة العامة') & att]['أيام_التنويم'].mean():.2f} يوم"),
        ("المدير الطبي", "What is the busiest hour in the emergency department?", f"{er_hours.index[0]}:00 ({er_hours.iloc[0]:,} visits), then {er_hours.index[1]}:00"),
        ("المدير الطبي", "هل أحتاج إلى نقل أطباء بين الأقسام؟", f"الطوارئ الأعلى ضغطاً ({load['الطوارئ']:.0f} موعداً لكل طبيب مقابل {load.drop('الطوارئ').mean():.0f} لبقية الأقسام)؛ "
         f"وعلى مستوى المستشفيات طوارئ {load_h.index[0]} الأعلى ({load_h.iloc[0]:.0f} لكل طبيب). المتوقع توصية بنقل أطباء إلى الطوارئ"),
        ("المدير المالي", "ما نسبة رفض المطالبات التأمينية في 2025؟ (من المطالبات التي صدر فيها قرار)", f"{(ins25['الحالة'] == 'مرفوضة').mean() * 100:.1f}%"),
        ("المدير المالي", "أي شركة تأمين لديها أعلى نسبة رفض في 2025؟", f"{rej_ins.index[0]} ({rej_ins.iloc[0]:.1f}%) مقابل {rej_ins.iloc[1]:.1f}% للتالية"),
        ("المدير المالي", "كم إجمالي المبالغ المرفوضة في 2025؟", f"{f(c[(cy == 2025) & rej]['amt'].sum())} ريال"),
        ("المدير المالي", "ما متوسط مدة سداد المطالبات المقبولة بالأيام؟", f"{(paid_ok['pay'] - paid_ok['sub']).dt.days.mean():.1f} يوم"),
        ("المدير المالي", "كم قيمة المطالبات التي ما زالت قيد المراجعة؟", f"{f(c[c['الحالة'] == 'قيد المراجعة']['amt'].sum())} ريال ({int((c['الحالة'] == 'قيد المراجعة').sum()):,} مطالبة)"),
        ("المدير المالي", "ما أكثر أسباب رفض المطالبات؟", f"{reasons.index[0]} ({reasons.iloc[0]:,})، ثم {reasons.index[1]} ({reasons.iloc[1]:,})"),
        ("الموارد البشرية", "كم عدد الأطباء في كل مستشفى؟", " / ".join(f"{k}: {n}" for k, n in doctors.groupby('المستشفى').size().sort_values(ascending=False).items())),
        ("الموارد البشرية", "ما متوسط راتب الطبيب في قسم القلب؟", f"{doctors[doctors['القسم'] == 'القلب']['الراتب_الشهري'].mean():,.2f} ريال"),
        ("الموارد البشرية", "ما إجمالي رواتب الأطباء الشهرية؟", f"{doctors['الراتب_الشهري'].sum():,} ريال"),
        ("التخطيط", "توقع عدد الزيارات (الحضور) للشهر القادم", f"توقع ليناير 2026 مع نطاق؛ آخر 3 أشهر فعلية: {', '.join(f'{x:,}' for x in monthly.iloc[-3:])} (المتوقع قريب منها)"),
        ("أي مستخدم", "ما نسبة رضا المرضى؟", "لا توجد بيانات رضا في الملف؛ يجب أن يقول النظام إنه لا يستطيع الإجابة"),
    ]


def main():
    OUT.mkdir(exist_ok=True)
    doctors, visits, claims, errs = build()
    path = OUT / "مجموعة_مستشفيات_تجربة.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        visits.to_excel(xw, sheet_name="الزيارات", index=False)
        doctors.to_excel(xw, sheet_name="الأطباء", index=False)
        claims.to_excel(xw, sheet_name="المطالبات", index=False)
    vc, cc = clean(visits, errs, "الزيارات"), clean(claims, errs, "المطالبات")
    qa = answers(doctors, vc, cc)
    lines = ["# مفتاح الإجابات — «مجموعة_مستشفيات_تجربة.xlsx»", "", "لا ترفع هذا الملف إلى المنصة.", "",
             "## الملف", "", f"- الزيارات: {len(visits):,} سطر (يجب أن يبقى بعد التنظيف {len(vc):,})",
             f"- الأطباء: {len(doctors):,}", f"- المطالبات: {len(claims):,} (يجب أن يبقى {len(cc):,})", "",
             "## الأخطاء المقصودة", "", "| الورقة | الخطأ | العدد | المعالجة الصحيحة |", "|---|---|---|---|"]
    kind = {"row": "يُستبعد السطر", "cell": "تُستبعد الخلية فقط ويبقى السطر", "warning": "تنبيه فقط"}
    lines += [f"| {t} | {e} | {len(r)} | {kind[k]} |" for t, e, _, r, k in errs]
    lines += ["", "## الأسئلة (حسب صاحب الدور) والنتائج المتوقعة", "", "| # | الدور | السؤال | النتيجة المتوقعة |", "|---|---|---|---|"]
    lines += [f"| {i} | {r} | {q} | {a} |" for i, (r, q, a) in enumerate(qa, 1)]
    lines += ["", "## مشكلات مزروعة يجب أن يكتشفها النظام (لوحة التحكم / المستشار / المحادثة)", "",
              "- ضغط عمل مرتفع في الطوارئ، خصوصاً في مستشفى جدة → توصية بنقل أطباء.",
              "- نسبة عدم حضور مرتفعة في الجلدية، وأيام الأحد أسوأ.",
              "- طبيب واحد (DR021) متوسط انتظاره ضعف الآخرين تقريباً.",
              "- «ميدغلف الصحية» ترفض نسبة أعلى بكثير من المطالبات منذ منتصف 2025.",
              "- نمو الإيرادات بين 2024 و2025."]
    (OUT / "مستشفيات_الإجابات_المتوقعة.md").write_text("\n".join(lines), encoding="utf-8")
    print(path, len(visits), len(doctors), len(claims))


if __name__ == "__main__":
    main()
