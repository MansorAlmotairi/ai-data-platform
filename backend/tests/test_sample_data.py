"""Checks that the generated sample files really contain every error listed in ground_truth.json.

These checks are independent rule checks written by hand; they validate the test data
itself, so later phases can trust ground_truth.json as the answer key.
"""

import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "sample_data"
TODAY = pd.Timestamp("2026-11-30")

pytestmark = pytest.mark.skipif(not (SAMPLES / "ground_truth.json").exists(),
                                reason="run scripts/generate_sample_data.py first")


@pytest.fixture(scope="module")
def truth():
    data = json.loads((SAMPLES / "ground_truth.json").read_text(encoding="utf-8"))
    return {d["domain"]: d for d in data["datasets"]}


def errors_by_type(errs):
    return {(e["type"], e["column"]): set(e["ids"]) for e in errs}


# --------------------------------------------------------------------------- retail

@pytest.fixture(scope="module")
def retail():
    return pd.read_csv(SAMPLES / "retail_sales_ar.csv", encoding="utf-8-sig", dtype=str)


def test_retail_shape(retail, truth):
    assert len(retail) == truth["retail"]["rows"]
    assert "رقم_الفاتورة" in retail.columns


def test_retail_errors_present(retail, truth):
    e = errors_by_type(truth["retail"]["errors"])
    key = "رقم_الفاتورة"
    qty = pd.to_numeric(retail["الكمية"], errors="coerce")
    price = pd.to_numeric(retail["سعر_الوحدة"], errors="coerce")
    total = pd.to_numeric(retail["الإجمالي"], errors="coerce")
    dates = pd.to_datetime(retail["التاريخ"])

    assert set(retail.loc[retail["الفرع"].isna(), key]) == e[("missing_value", "الفرع")]
    assert set(retail.loc[price.isna(), key]) == e[("missing_value", "سعر_الوحدة")]
    assert set(retail.loc[qty < 0, key]) == e[("negative_value", "الكمية")]
    assert set(retail.loc[dates > TODAY, key]) == e[("future_date", "التاريخ")]
    assert set(retail.loc[qty.isna() & retail["الكمية"].notna(), key]) == e[("invalid_type", "الكمية")]

    mismatch = (qty * price - total).abs() > 0.011
    assert set(retail.loc[mismatch, key]) == e[("calculation_mismatch", "الإجمالي")]

    dup_ids = set(retail.loc[retail.duplicated(keep="first"), key])
    assert dup_ids == e[("duplicate_row", None)]

    # outliers: price far above that product's median price
    med = price.groupby(retail["المنتج"]).transform("median")
    assert set(retail.loc[price > med * 20, key]) == e[("outlier", "سعر_الوحدة")]


# ------------------------------------------------------------------------- hospital

@pytest.fixture(scope="module")
def hospital():
    return pd.read_excel(SAMPLES / "hospital_en.xlsx", sheet_name=None)


def test_hospital_sheets(hospital, truth):
    assert set(hospital) == {"visits", "staff"}
    assert len(hospital["visits"]) == truth["healthcare"]["rows"]["visits"]
    assert len(hospital["staff"]) == truth["healthcare"]["rows"]["staff"]


def test_hospital_errors_present(hospital, truth):
    v, s = hospital["visits"], hospital["staff"]
    e = errors_by_type(truth["healthcare"]["errors"]["visits"])
    adm, dis = pd.to_datetime(v["admission_date"]), pd.to_datetime(v["discharge_date"])

    date_order = set(v.loc[dis < adm, "visit_id"])
    assert date_order == e[("date_order", "discharge_date")]
    assert set(v.loc[~v["age"].between(0, 120), "visit_id"]) == e[("out_of_range", "age")]
    assert set(v.loc[v["department"].isna(), "visit_id"]) == e[("missing_value", "department")]
    assert set(v.loc[v["total_cost"] < 0, "visit_id"]) == e[("negative_value", "total_cost")]
    orphan = ~v["attending_doctor_id"].isin(s["staff_id"])
    assert set(v.loc[orphan, "visit_id"]) == e[("referential_integrity", "attending_doctor_id")]
    los_bad = set(v.loc[(dis - adm).dt.days != v["length_of_stay_days"], "visit_id"])
    assert los_bad - date_order == e[("calculation_mismatch", "length_of_stay_days")]
    assert set(v.loc[v.duplicated(keep="first"), "visit_id"]) == e[("duplicate_row", None)]

    se = errors_by_type(truth["healthcare"]["errors"]["staff"])
    assert set(s.loc[s["monthly_salary"].isna(), "staff_id"]) == se[("missing_value", "monthly_salary")]


# ------------------------------------------------------------------------------- hr

def test_hr_is_not_utf8():
    """The HR file must really be Windows-1256, to exercise encoding detection."""
    with pytest.raises(UnicodeDecodeError):
        (SAMPLES / "hr_employees_ar.csv").read_bytes().decode("utf-8")


@pytest.fixture(scope="module")
def hr():
    return pd.read_csv(SAMPLES / "hr_employees_ar.csv", encoding="cp1256", sep=";")


def test_hr_errors_present(hr, truth):
    e = errors_by_type(truth["hr"]["errors"])
    key = "الرقم_الوظيفي"
    assert len(hr) == truth["hr"]["rows"]
    assert set(hr.loc[hr[key].duplicated(keep=False), key]) == e[("duplicate_key", key)]
    assert set(hr.loc[hr["الراتب_الشهري"] <= 0, key]) == e[("negative_or_zero_value", "الراتب_الشهري")]
    assert set(hr.loc[~hr["تقييم_الأداء"].between(1, 5), key]) == e[("out_of_range", "تقييم_الأداء")]
    assert set(hr.loc[pd.to_datetime(hr["تاريخ_التعيين"]) > TODAY, key]) == e[("future_date", "تاريخ_التعيين")]
    assert set(hr.loc[hr["القسم"].isna(), key]) == e[("missing_value", "القسم")]
    assert set(hr.loc[hr["العمر"] < 18, key]) == e[("out_of_range", "العمر")]
