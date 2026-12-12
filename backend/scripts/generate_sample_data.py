"""Generate three synthetic sample datasets with deliberately injected data errors.

Each dataset uses a different format so the ingestion layer is exercised:
  1. retail_sales_ar.csv   - Arabic headers, UTF-8 with BOM, comma separated
  2. hospital_en.xlsx      - English, Excel workbook with two related sheets
  3. hr_employees_ar.csv   - Arabic, Windows-1256 encoding, semicolon separated

Every injected error is recorded in sample_data/ground_truth.json (type, column,
affected record ids, count) so later phases can measure detection accuracy.
All data is fully fictional. Deterministic: same seed -> same files.

Usage:  python scripts/generate_sample_data.py
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "sample_data"
SEED = 42


class Injector:
    """Hands out disjoint random row positions so injected errors never overlap."""

    def __init__(self, n_rows: int, rng: np.random.Generator) -> None:
        self.available = set(range(n_rows))
        self.rng = rng

    def take(self, k: int) -> list[int]:
        picks = self.rng.choice(sorted(self.available), size=k, replace=False)
        self.available -= set(int(p) for p in picks)
        return sorted(int(p) for p in picks)


def as_object(df: pd.DataFrame, col: str) -> None:
    """Allow mixed values (e.g. text in a numeric column) in one column."""
    df[col] = df[col].astype(object)


# =========================================================================== retail


def make_retail(rng: np.random.Generator) -> tuple[pd.DataFrame, dict]:
    products = [
        # name, category, price, cost
        ("طماطم", "خضروات", 6.5, 4.2), ("خيار", "خضروات", 5.0, 3.1), ("بطاطس", "خضروات", 4.5, 2.6),
        ("بصل", "خضروات", 3.75, 2.0), ("تفاح", "فواكه", 12.0, 8.1), ("موز", "فواكه", 7.5, 4.9),
        ("برتقال", "فواكه", 8.0, 5.2), ("عنب", "فواكه", 15.0, 10.4), ("حليب طازج", "ألبان", 6.0, 4.4),
        ("لبن زبادي", "ألبان", 3.5, 2.3), ("جبنة بيضاء", "ألبان", 18.0, 12.6), ("زبدة", "ألبان", 14.0, 10.1),
        ("خبز عربي", "مخبوزات", 2.0, 1.1), ("خبز توست", "مخبوزات", 5.5, 3.4), ("كرواسون", "مخبوزات", 4.0, 2.2),
        ("دجاج كامل", "لحوم", 22.0, 17.5), ("لحم بقري", "لحوم", 55.0, 44.0), ("سمك فيليه", "لحوم", 38.0, 29.5),
        ("مياه معدنية", "مشروبات", 1.5, 0.7), ("عصير برتقال", "مشروبات", 7.0, 4.1), ("مشروب غازي", "مشروبات", 3.0, 1.6),
        ("قهوة", "مشروبات", 32.0, 21.0), ("شاي", "مشروبات", 16.0, 9.8), ("أرز بسمتي", "معلبات وجافة", 45.0, 33.0),
        ("سكر", "معلبات وجافة", 12.0, 9.0), ("زيت دوار الشمس", "معلبات وجافة", 24.0, 18.5),
        ("تونة معلبة", "معلبات وجافة", 9.5, 6.1), ("معكرونة", "معلبات وجافة", 5.0, 3.0),
        ("مسحوق غسيل", "منظفات", 29.0, 20.0), ("سائل جلي", "منظفات", 11.0, 7.2),
    ]
    # A loss-making promotion: sold below cost all of 2025 (a business finding, NOT a data error).
    loss_product = "عصير برتقال"
    popularity = rng.dirichlet(np.ones(len(products)) * 0.8)
    branches = ["فرع الرياض", "فرع جدة", "فرع الدمام", "فرع مكة"]
    branch_w = [0.36, 0.28, 0.2, 0.16]
    payments = ["نقدي", "بطاقة", "محفظة إلكترونية"]

    start, end = date(2024, 1, 1), date(2025, 12, 31)
    days = pd.date_range(start, end, freq="D")
    rows = []
    for d in days:
        t = (d - pd.Timestamp(start)).days / 730  # 0..1 growth trend
        base = 18 + 10 * t
        if d.day_of_week in (3, 4):  # Thu/Fri busier
            base *= 1.35
        if d.month in (3,) or (d.month == 4 and d.day < 10):  # festive season bump
            base *= 1.4
        n_lines = rng.poisson(base)
        for _ in range(n_lines):
            p = rng.choice(len(products), p=popularity)
            name, cat, price, cost = products[p]
            price = round(price * (1 + 0.04 * (d.year - 2024)), 2)
            if name == loss_product and d.year == 2025:
                price = round(cost * 0.9, 2)
            qty = int(rng.integers(1, 6)) if cat != "لحوم" else int(rng.integers(1, 3))
            rows.append({
                "التاريخ": d.date().isoformat(),
                "الفرع": rng.choice(branches, p=branch_w),
                "المنتج": name,
                "الفئة": cat,
                "الكمية": qty,
                "سعر_الوحدة": price,
                "تكلفة_الوحدة": cost,
                "طريقة_الدفع": rng.choice(payments, p=[0.3, 0.55, 0.15]),
            })
    df = pd.DataFrame(rows)
    df.insert(0, "رقم_الفاتورة", [f"INV-{i:06d}" for i in range(1, len(df) + 1)])
    df["الإجمالي"] = (df["الكمية"] * df["سعر_الوحدة"]).round(2)

    inj = Injector(len(df), rng)
    ids = lambda pos: df.loc[pos, "رقم_الفاتورة"].tolist()  # noqa: E731
    errors = []

    pos = inj.take(25)
    df.loc[pos, "الفرع"] = None
    errors.append(dict(type="missing_value", column="الفرع", ids=ids(pos)))

    pos = inj.take(20)
    df.loc[pos, "سعر_الوحدة"] = np.nan
    errors.append(dict(type="missing_value", column="سعر_الوحدة", ids=ids(pos)))

    pos = inj.take(15)
    df.loc[pos, "الكمية"] = -df.loc[pos, "الكمية"]
    df.loc[pos, "الإجمالي"] = (df.loc[pos, "الكمية"] * df.loc[pos, "سعر_الوحدة"]).round(2)
    errors.append(dict(type="negative_value", column="الكمية", ids=ids(pos)))

    pos = inj.take(10)
    df.loc[pos, "التاريخ"] = [f"2027-0{rng.integers(1, 9)}-1{rng.integers(0, 9)}" for _ in pos]
    errors.append(dict(type="future_date", column="التاريخ", ids=ids(pos)))

    pos = inj.take(25)
    df.loc[pos, "الإجمالي"] = (df.loc[pos, "الإجمالي"] * rng.uniform(1.3, 3.0, len(pos))).round(2)
    errors.append(dict(type="calculation_mismatch", column="الإجمالي",
                       rule="الإجمالي = الكمية × سعر_الوحدة", ids=ids(pos)))

    pos = inj.take(8)
    df.loc[pos, "سعر_الوحدة"] = (df.loc[pos, "سعر_الوحدة"] * 100).round(2)
    df.loc[pos, "الإجمالي"] = (df.loc[pos, "الكمية"] * df.loc[pos, "سعر_الوحدة"]).round(2)
    errors.append(dict(type="outlier", column="سعر_الوحدة", ids=ids(pos)))

    pos = inj.take(6)
    as_object(df, "الكمية")
    df.loc[pos, "الكمية"] = ["خمسة", "ثلاثة", "two", "?", "اثنان", "غير معروف"]
    errors.append(dict(type="invalid_type", column="الكمية", expected="number", ids=ids(pos)))

    pos = inj.take(30)
    dupes = df.loc[pos].copy()
    errors.append(dict(type="duplicate_row", column=None, ids=ids(pos)))
    df = pd.concat([df, dupes], ignore_index=True)
    df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)

    meta = dict(
        file="retail_sales_ar.csv", domain="retail", language="ar",
        format=dict(type="csv", encoding="utf-8-sig", delimiter=","),
        rows=len(df), period=[start.isoformat(), end.isoformat()],
        business_findings=[f"المنتج '{loss_product}' يُباع بأقل من التكلفة طوال 2025 (خسارة)"],
        errors=errors,
    )
    return df, meta


# ========================================================================= hospital

FIRST_EN = ["Ahmed", "Omar", "Sara", "Lina", "Youssef", "Mona", "Khaled", "Nour", "Hassan", "Rania",
            "Tarek", "Dina", "Ali", "Huda", "Karim", "Salma", "Fadi", "Laila", "Sami", "Yara"]
LAST_EN = ["Haddad", "Nasser", "Khalil", "Saleh", "Mansour", "Farouk", "Aziz", "Rahman", "Hamdan",
           "Qasim", "Barakat", "Sabbagh", "Darwish", "Jaber", "Najjar"]


def make_hospital(rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    depts = {  # department: (share of visits, avg LOS days, avg cost, doctors, nurses)
        "Emergency": (0.30, 0.4, 900, 10, 26),
        "Internal Medicine": (0.17, 3.5, 4200, 7, 14),
        "Pediatrics": (0.14, 2.0, 2600, 6, 12),
        "Cardiology": (0.10, 4.5, 9800, 5, 10),
        "Orthopedics": (0.10, 3.0, 7200, 4, 8),
        "Obstetrics": (0.09, 2.5, 5100, 4, 10),
        "Surgery": (0.10, 5.0, 12500, 6, 12),
    }
    staff_rows, sid = [], 1
    for dept, (_, _, _, n_doc, n_nur) in depts.items():
        for role, n in (("Doctor", n_doc), ("Nurse", n_nur), ("Technician", 3)):
            for _ in range(n):
                staff_rows.append({
                    "staff_id": f"S{sid:03d}",
                    "full_name": f"{rng.choice(FIRST_EN)} {rng.choice(LAST_EN)}",
                    "role": role, "department": dept,
                    "hire_date": (date(2008, 1, 1) + timedelta(days=int(rng.integers(0, 6200)))).isoformat(),
                    "monthly_salary": int({"Doctor": 28000, "Nurse": 11000, "Technician": 9000}[role]
                                          * rng.uniform(0.8, 1.35)),
                })
                sid += 1
    staff = pd.DataFrame(staff_rows)
    doctors = staff[staff.role == "Doctor"].groupby("department")["staff_id"].apply(list).to_dict()

    diagnoses = {
        "Emergency": ["Minor trauma", "Fever", "Chest pain", "Asthma attack", "Food poisoning"],
        "Internal Medicine": ["Diabetes", "Hypertension", "Pneumonia", "Anemia"],
        "Pediatrics": ["Bronchiolitis", "Gastroenteritis", "Otitis media", "Fever"],
        "Cardiology": ["Heart failure", "Arrhythmia", "Myocardial infarction"],
        "Orthopedics": ["Fracture", "Knee replacement", "Back pain"],
        "Obstetrics": ["Normal delivery", "C-section", "Prenatal check"],
        "Surgery": ["Appendectomy", "Hernia repair", "Cholecystectomy"],
    }
    names, shares = list(depts), np.array([v[0] for v in depts.values()])
    n = 12000
    rows = []
    for i in range(n):
        dept = names[rng.choice(len(names), p=shares / shares.sum())]
        _, los_mean, cost_mean, _, _ = depts[dept]
        adm = date(2025, 1, 1) + timedelta(days=int(rng.integers(0, 365)))
        los = 0 if dept == "Emergency" and rng.random() < 0.7 else int(max(0, rng.poisson(los_mean)))
        age = int(rng.integers(0, 15)) if dept == "Pediatrics" else (
            int(rng.integers(18, 45)) if dept == "Obstetrics" else int(np.clip(rng.normal(48, 18), 15, 95)))
        gender = "Female" if dept == "Obstetrics" else rng.choice(["Male", "Female"])
        rows.append({
            "visit_id": f"V{i + 1:06d}",
            "patient_id": f"P{int(rng.integers(1, 7000)):05d}",
            "admission_date": adm.isoformat(),
            "discharge_date": (adm + timedelta(days=los)).isoformat(),
            "department": dept,
            "attending_doctor_id": rng.choice(doctors[dept]),
            "diagnosis": rng.choice(diagnoses[dept]),
            "age": age, "gender": gender,
            "visit_type": "Emergency" if dept == "Emergency" else ("Inpatient" if los > 0 else "Outpatient"),
            "length_of_stay_days": los,
            "total_cost": round(cost_mean * rng.uniform(0.6, 1.5) * max(1, los) ** 0.5, 2),
            "insured": rng.choice(["Yes", "No"], p=[0.68, 0.32]),
        })
    visits = pd.DataFrame(rows)

    inj = Injector(len(visits), rng)
    ids = lambda pos: visits.loc[pos, "visit_id"].tolist()  # noqa: E731
    errors = []

    pos = inj.take(12)
    adm = pd.to_datetime(visits.loc[pos, "admission_date"])
    visits.loc[pos, "discharge_date"] = (adm - pd.to_timedelta(rng.integers(1, 6, len(pos)), unit="D")).dt.strftime("%Y-%m-%d").values
    errors.append(dict(type="date_order", column="discharge_date",
                       rule="discharge_date >= admission_date", ids=ids(pos)))

    pos = inj.take(8)
    visits.loc[pos, "age"] = [150, -3, 212, 180, -1, 999, 140, -7]
    errors.append(dict(type="out_of_range", column="age", rule="0 <= age <= 120", ids=ids(pos)))

    pos = inj.take(15)
    visits.loc[pos, "department"] = None
    errors.append(dict(type="missing_value", column="department", ids=ids(pos)))

    pos = inj.take(9)
    visits.loc[pos, "attending_doctor_id"] = ["S900", "S901", "S999", "S950", "S990", "S977", "S912", "S933", "S966"]
    errors.append(dict(type="referential_integrity", column="attending_doctor_id",
                       rule="attending_doctor_id must exist in staff.staff_id", ids=ids(pos)))

    pos = inj.take(7)
    visits.loc[pos, "total_cost"] = -visits.loc[pos, "total_cost"]
    errors.append(dict(type="negative_value", column="total_cost", ids=ids(pos)))

    pos = inj.take(10)
    visits.loc[pos, "length_of_stay_days"] = visits.loc[pos, "length_of_stay_days"] + rng.integers(3, 9, len(pos))
    errors.append(dict(type="calculation_mismatch", column="length_of_stay_days",
                       rule="length_of_stay_days = discharge_date - admission_date", ids=ids(pos),
                       note="The 12 date_order rows also break this rule; they are listed under date_order only."))

    pos = inj.take(10)
    dupes = visits.loc[pos].copy()
    errors.append(dict(type="duplicate_row", column=None, ids=ids(pos)))
    visits = pd.concat([visits, dupes], ignore_index=True).sample(frac=1, random_state=SEED).reset_index(drop=True)

    s_inj = Injector(len(staff), rng)
    pos = s_inj.take(2)
    staff_errors = [dict(type="missing_value", column="monthly_salary",
                         ids=staff.loc[pos, "staff_id"].tolist())]
    staff.loc[pos, "monthly_salary"] = np.nan

    meta = dict(
        file="hospital_en.xlsx", domain="healthcare", language="en",
        format=dict(type="xlsx", sheets=["visits", "staff"]),
        relations=[dict(from_="visits.attending_doctor_id", to="staff.staff_id")],
        rows={"visits": len(visits), "staff": len(staff)},
        period=["2025-01-01", "2025-12-31"],
        business_findings=["Emergency is the busiest department by visit volume",
                           "Surgery and Cardiology have the highest cost per visit"],
        errors={"visits": errors, "staff": staff_errors},
    )
    return visits, staff, meta


# =============================================================================== hr

FIRST_AR_M = ["محمد", "أحمد", "عبدالله", "خالد", "عمر", "يوسف", "فيصل", "سعد", "ماجد", "طارق", "حسن", "علي"]
FIRST_AR_F = ["فاطمة", "نورة", "سارة", "مريم", "ريم", "هند", "لمى", "دانة", "أمل", "منى", "رنا", "هدى"]
LAST_AR = ["العتيبي", "الحربي", "الزهراني", "القحطاني", "الشمري", "المطيري", "الدوسري", "الغامدي",
           "السبيعي", "العنزي", "المالكي", "الشهري", "البلوي", "الجهني"]


def make_hr(rng: np.random.Generator) -> tuple[pd.DataFrame, dict]:
    depts = {  # dept: (headcount, base salary, titles)
        "المبيعات": (120, 9000, ["مندوب مبيعات", "مشرف مبيعات", "مدير مبيعات"]),
        "خدمة العملاء": (95, 7000, ["موظف خدمة عملاء", "مشرف خدمة عملاء"]),
        "العمليات": (110, 8000, ["أخصائي عمليات", "مشرف عمليات", "مدير عمليات"]),
        "تقنية المعلومات": (70, 14000, ["مطور برمجيات", "مهندس شبكات", "مدير تقنية"]),
        "المالية": (45, 12000, ["محاسب", "محلل مالي", "مدير مالي"]),
        "التسويق": (40, 10500, ["أخصائي تسويق", "مصمم", "مدير تسويق"]),
        "الموارد البشرية": (30, 10000, ["أخصائي موارد بشرية", "مدير موارد بشرية"]),
    }
    rows, eid = [], 1001
    for dept, (count, base, titles) in depts.items():
        dept_skill = rng.normal(0, 0.25)
        for _ in range(count):
            gender = rng.choice(["ذكر", "أنثى"], p=[0.62, 0.38])
            first = rng.choice(FIRST_AR_M if gender == "ذكر" else FIRST_AR_F)
            t_idx = int(min(len(titles) - 1, rng.exponential(0.6)))
            age = int(np.clip(rng.normal(34, 8), 21, 60))
            hire = date(2026, 6, 30) - timedelta(days=int(rng.integers(30, max(31, (age - 21) * 365))))
            rows.append({
                "الرقم_الوظيفي": f"E{eid}",
                "الاسم": f"{first} {rng.choice(LAST_AR)}",
                "القسم": dept,
                "المسمى_الوظيفي": titles[t_idx],
                "الجنس": gender,
                "العمر": age,
                "تاريخ_التعيين": hire.isoformat(),
                "الراتب_الشهري": int(round(base * (1 + 0.6 * t_idx) * rng.uniform(0.85, 1.25), -1)),
                "تقييم_الأداء": round(float(np.clip(rng.normal(3.4 + dept_skill, 0.7), 1, 5)), 1),
                "الحالة": rng.choice(["على رأس العمل", "مستقيل"], p=[0.9, 0.1]),
            })
            eid += 1
    df = pd.DataFrame(rows)

    inj = Injector(len(df), rng)
    ids = lambda pos: df.loc[pos, "الرقم_الوظيفي"].tolist()  # noqa: E731
    errors = []

    # Same employee id reused by a *different* person (not an exact duplicate row).
    src, dst = inj.take(5), inj.take(5)
    df.loc[dst, "الرقم_الوظيفي"] = df.loc[src, "الرقم_الوظيفي"].values
    errors.append(dict(type="duplicate_key", column="الرقم_الوظيفي", ids=df.loc[src, "الرقم_الوظيفي"].tolist()))

    pos = inj.take(4)
    df.loc[pos, "الراتب_الشهري"] = [0, -8500, -12000, 0]
    errors.append(dict(type="negative_or_zero_value", column="الراتب_الشهري", ids=ids(pos)))

    pos = inj.take(6)
    df.loc[pos, "تقييم_الأداء"] = [7.0, 0.0, -1.0, 9.5, 6.0, 10.0]
    errors.append(dict(type="out_of_range", column="تقييم_الأداء", rule="1 <= التقييم <= 5", ids=ids(pos)))

    pos = inj.take(3)
    df.loc[pos, "تاريخ_التعيين"] = ["2027-03-01", "2028-01-15", "2027-11-20"]
    errors.append(dict(type="future_date", column="تاريخ_التعيين", ids=ids(pos)))

    pos = inj.take(8)
    df.loc[pos, "القسم"] = None
    errors.append(dict(type="missing_value", column="القسم", ids=ids(pos)))

    pos = inj.take(3)
    df.loc[pos, "العمر"] = [15, 16, 12]
    errors.append(dict(type="out_of_range", column="العمر", rule="العمر >= 18", ids=ids(pos)))

    df = df.sample(frac=1, random_state=SEED).reset_index(drop=True)
    meta = dict(
        file="hr_employees_ar.csv", domain="hr", language="ar",
        format=dict(type="csv", encoding="cp1256", delimiter=";"),
        rows=len(df),
        business_findings=["تقنية المعلومات لديها أعلى متوسط رواتب"],
        errors=errors,
    )
    return df, meta


# ============================================================================= main


def main() -> int:
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(SEED)

    retail, retail_meta = make_retail(rng)
    retail.to_csv(OUT / retail_meta["file"], index=False, encoding="utf-8-sig")

    visits, staff, hosp_meta = make_hospital(rng)
    with pd.ExcelWriter(OUT / hosp_meta["file"], engine="openpyxl") as xw:
        visits.to_excel(xw, sheet_name="visits", index=False)
        staff.to_excel(xw, sheet_name="staff", index=False)

    hr, hr_meta = make_hr(rng)
    hr.to_csv(OUT / hr_meta["file"], index=False, encoding="cp1256", sep=";")

    def count(errs):
        return {f"{e['type']}:{e['column']}": len(e["ids"]) for e in errs}

    truth = {"seed": SEED, "datasets": [retail_meta, hosp_meta, hr_meta]}
    (OUT / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")

    sys.stdout.reconfigure(encoding="utf-8")
    print(f"retail : {retail_meta['rows']:>6} rows  errors={count(retail_meta['errors'])}")
    print(f"visits : {hosp_meta['rows']['visits']:>6} rows  errors={count(hosp_meta['errors']['visits'])}")
    print(f"staff  : {hosp_meta['rows']['staff']:>6} rows  errors={count(hosp_meta['errors']['staff'])}")
    print(f"hr     : {hr_meta['rows']:>6} rows  errors={count(hr_meta['errors'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
