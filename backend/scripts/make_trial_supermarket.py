"""A one-million-line trial: two years of till data of a (fictional) supermarket chain, with deliberate errors
and planted business patterns, plus an answer key computed independently with pandas under the platform policy:
  - copies of a line (same line number) and lines dated in 2031 are left out (whole line);
  - a unit price typed 100x too high leaves only that cell out: the line still counts in quantities and
    invoices, but not in sales value;
  - an empty branch is only a warning.

    python scripts/make_trial_supermarket.py      -> <project>/trial_files/
"""

from __future__ import annotations

import sys
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agents.forecaster import forecast_series  # noqa: E402

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "trial_files"
rng = np.random.default_rng(2026)
TARGET_LINES = 1_000_000

BRANCHES = [  # (branch, city, weight)
    ("الرياض - العليا", "الرياض", 1.35), ("الرياض - النخيل", "الرياض", 1.2), ("الرياض - الشفا", "الرياض", 1.0),
    ("جدة - التحلية", "جدة", 1.25), ("جدة - السامر", "جدة", 1.0), ("مكة - العزيزية", "مكة المكرمة", 1.0),
    ("المدينة - قباء", "المدينة المنورة", 0.9), ("الدمام - الشاطئ", "الدمام", 0.55),  # planted: weak branch
    ("الخبر - العقربية", "الخبر", 0.95), ("الطائف - الحوية", "الطائف", 0.8), ("أبها - المنهل", "أبها", 0.75),
    ("بريدة - الريان", "بريدة", 0.8),
]
# ------------------------------------------------------------------ product catalogue (a few thousand SKUs)
# category: (cost ratio, [(base item, [(size, price of a mid brand)], popularity)])
CATALOG = {
    "أرز وحبوب": (0.80, [("أرز بسمتي", [("1 كجم", 10.5), ("5 كجم", 42.0), ("10 كجم", 79.0)], 5), ("أرز مصري", [("1 كجم", 7.5), ("5 كجم", 29.0)], 2),
                        ("أرز أبيض حبة طويلة", [("2 كجم", 15.0), ("5 كجم", 33.0)], 2), ("برغل", [("1 كجم", 6.5)], 1), ("عدس أحمر", [("1 كجم", 7.5)], 1.5),
                        ("حمص حب", [("1 كجم", 9.0)], 1), ("فاصوليا بيضاء", [("1 كجم", 9.5)], 0.6), ("شوفان", [("500 جم", 11.0), ("1 كجم", 19.0)], 1.2)]),
    "زيوت وسمن": (0.78, [("زيت دوار الشمس", [("750 مل", 12.0), ("1.5 لتر", 21.0), ("3 لتر", 39.0)], 4), ("زيت ذرة", [("1.5 لتر", 23.0), ("3 لتر", 42.0)], 2),
                        ("زيت زيتون بكر", [("500 مل", 29.0), ("1 لتر", 52.0)], 1.2), ("سمن نباتي", [("1 كجم", 21.0), ("2 كجم", 39.0)], 1), ("سمن بقري", [("400 جم", 34.0)], 0.6)]),
    "سكر ودقيق": (0.76, [("سكر أبيض", [("1 كجم", 5.0), ("2 كجم", 9.5), ("5 كجم", 22.0)], 4), ("دقيق أبيض", [("1 كجم", 4.5), ("2 كجم", 8.0), ("10 كجم", 34.0)], 2.5),
                        ("دقيق بر", [("2 كجم", 9.5)], 0.8), ("ملح طعام", [("700 جم", 2.5)], 1.5), ("بيكنج باودر", [("100 جم", 3.5)], 0.6)]),
    "معكرونة وصلصات": (0.70, [("معكرونة اسباجيتي", [("400 جم", 4.0)], 2.5), ("معكرونة قلم", [("400 جم", 4.0)], 2), ("شعيرية", [("400 جم", 3.5)], 1.2),
                             ("صلصة طماطم", [("135 جم", 1.5), ("400 جم", 3.5)], 2.5), ("كاتشب", [("340 جم", 6.5), ("1 كجم", 14.0)], 1.5), ("مايونيز", [("473 مل", 12.0)], 1.5),
                             ("صلصة صويا", [("250 مل", 7.0)], 0.5), ("خل أبيض", [("1 لتر", 4.5)], 0.8)]),
    "معلبات": (0.70, [("تونة قطع", [("85 جم", 4.5), ("185 جم", 7.0)], 3.5), ("فول مدمس", [("400 جم", 3.25)], 3), ("ذرة حلوة", [("340 جم", 4.5)], 1.2),
                     ("حمص معلب", [("400 جم", 3.0)], 1.2), ("فاصوليا بالصلصة", [("400 جم", 3.5)], 0.8), ("زيتون أخضر", [("450 جم", 9.0)], 1), ("مربى فراولة", [("450 جم", 9.5)], 1),
                     ("عسل", [("500 جم", 24.0), ("1 كجم", 45.0)], 0.8), ("طحينة", [("400 جم", 11.0)], 0.8)]),
    "ألبان وأجبان": (0.76, [("حليب طازج كامل الدسم", [("1 لتر", 6.0), ("2 لتر", 11.5)], 6), ("حليب قليل الدسم", [("1 لتر", 6.0), ("2 لتر", 11.5)], 2.5),
                           ("لبن", [("1 لتر", 5.5), ("2 لتر", 10.0)], 4), ("زبادي", [("170 جم", 1.75), ("1 كجم", 8.5)], 5), ("لبنة", [("400 جم", 10.5)], 1.5),
                           ("جبنة شرائح", [("200 جم", 9.25)], 2), ("جبنة كريمية", [("500 جم", 18.0)], 1.5), ("جبنة فيتا", [("400 جم", 14.0)], 1), ("زبدة", [("200 جم", 12.5)], 1.2),
                           ("حليب بودرة", [("400 جم", 22.0), ("1.8 كجم", 79.0)], 1), ("كريمة طبخ", [("200 مل", 5.5)], 1)]),
    "بيض": (0.82, [("بيض أبيض", [("15 حبة", 13.0), ("30 حبة", 24.0)], 3), ("بيض بني", [("30 حبة", 27.0)], 0.8)]),
    "مخبوزات": (0.62, [("خبز توست أبيض", [("600 جم", 5.5)], 4), ("خبز بر", [("600 جم", 6.0)], 1.8), ("خبز عربي", [("6 حبات", 3.0)], 3), ("كرواسون", [("6 حبات", 9.0)], 1.2),
                      ("كيك شوكولاتة", [("حبة", 14.0)], 0.8), ("بسكويت ماري", [("200 جم", 3.0)], 1.5), ("صامولي", [("6 حبات", 4.5)], 1.5)]),
    "لحوم ودواجن": (0.82, [("دجاج كامل مبرد", [("1 كجم", 19.5), ("1.2 كجم", 23.0)], 4.5), ("صدور دجاج", [("500 جم", 17.0), ("1 كجم", 32.0)], 2.5),
                          ("أجنحة دجاج", [("1 كجم", 22.0)], 1), ("لحم غنم طازج", [("1 كجم", 64.0)], 1.2), ("لحم بقري مفروم", [("500 جم", 26.0)], 1.5),
                          ("برجر لحم", [("8 حبات", 24.0)], 1), ("نقانق دجاج", [("400 جم", 9.5)], 1.2), ("سمك هامور", [("1 كجم", 75.0)], 0.5), ("روبيان", [("1 كجم", 69.0)], 0.4)]),
    "خضار وفواكه": (0.66, [("طماطم", [("1 كجم", 5.0)], 5), ("بطاطس", [("2 كجم", 8.0)], 3.5), ("بصل", [("2 كجم", 6.0)], 3.5), ("خيار", [("1 كجم", 6.5)], 3),
                          ("فلفل رومي", [("500 جم", 6.0)], 1.2), ("جزر", [("1 كجم", 4.5)], 1.2), ("خس", [("حبة", 4.0)], 1.2), ("ليمون", [("500 جم", 5.0)], 2), ("موز", [("1 كجم", 7.0)], 3.5),
                          ("تفاح أحمر", [("1 كجم", 9.5)], 2.5), ("برتقال", [("2 كجم", 11.0)], 2), ("عنب", [("500 جم", 12.0)], 1), ("فراولة", [("250 جم", 9.0)], 0.8),
                          ("تمر سكري", [("1 كجم", 35.0), ("3 كجم", 95.0)], 1.5), ("تمر خلاص", [("1 كجم", 28.0)], 1)]),
    "مجمدات": (0.70, [("خضار مشكلة مجمدة", [("400 جم", 6.0), ("900 جم", 11.5)], 1.2), ("بطاطس مقلية مجمدة", [("1 كجم", 12.0), ("2.5 كجم", 26.0)], 1.5),
                     ("بازلاء مجمدة", [("400 جم", 5.5)], 0.8), ("سمبوسة مجمدة", [("20 حبة", 16.0)], 1), ("بيتزا مجمدة", [("حبة", 19.0)], 0.6), ("آيس كريم", [("1 لتر", 15.0), ("2 لتر", 26.0)], 1)]),
    "مياه ومشروبات": (0.72, [("ماء", [("330 مل × 40", 14.0), ("600 مل × 12", 7.0), ("1.5 لتر × 6", 8.0)], 5), ("عصير برتقال", [("1 لتر", 8.5), ("200 مل × 6", 9.0)], 2.5),
                            ("عصير مانجو", [("1 لتر", 8.5)], 1.2), ("مشروب غازي", [("330 مل × 6", 12.0), ("2.25 لتر", 7.0)], 3), ("مشروب طاقة", [("250 مل", 9.0)], 1.5),
                            ("ماء غازي", [("330 مل × 6", 9.0)], 0.6)]),
    "قهوة وشاي": (0.68, [("قهوة عربية", [("250 جم", 21.0), ("500 جم", 39.0)], 1.5), ("قهوة سريعة التحضير", [("100 جم", 19.0), ("200 جم", 34.0)], 1.5),
                        ("قهوة مختصة محمصة", [("250 جم", 45.0)], 0.5), ("شاي أسود", [("100 كيس", 13.5), ("400 جم", 17.0)], 3), ("شاي أخضر", [("25 كيس", 8.0)], 0.8),
                        ("حليب مكثف", [("397 جم", 6.5)], 1)]),
    "وجبات خفيفة وحلويات": (0.62, [("شيبس", [("23 جم", 1.0), ("165 جم", 7.0)], 3.5), ("بسكويت شوكولاتة", [("12 حبة", 9.0)], 2), ("شوكولاتة حليب", [("100 جم", 6.5)], 2.5),
                                  ("حلاوة طحينية", [("450 جم", 13.0)], 0.6), ("مكسرات مشكلة", [("300 جم", 24.0)], 0.8), ("فشار", [("3 أكياس", 6.0)], 0.8),
                                  ("علكة", [("حبة", 1.0)], 1.5), ("كيك صغير", [("12 حبة", 10.0)], 1.5)]),
    "أغذية أطفال": (0.75, [("حليب أطفال مرحلة 1", [("400 جم", 55.0), ("800 جم", 99.0)], 0.6), ("حليب أطفال مرحلة 2", [("400 جم", 52.0), ("800 جم", 95.0)], 0.6),
                          ("حبوب أطفال", [("400 جم", 19.0)], 0.6), ("بسكويت أطفال", [("150 جم", 7.5)], 0.5)]),
    "منظفات": (0.66, [("مسحوق غسيل", [("2.5 كجم", 25.0), ("6 كجم", 45.0)], 1.5), ("منعم ملابس", [("3 لتر", 18.0)], 1), ("سائل جلي", [("750 مل", 7.5), ("1.5 لتر", 13.0)], 2),
                     ("منظف أرضيات", [("1.5 لتر", 11.0)], 1), ("مبيض", [("3.78 لتر", 12.0)], 1), ("معطر جو", [("300 مل", 12.0)], 0.8), ("أكياس قمامة", [("30 كيس", 9.0)], 1.5)]),
    "ورقيات": (0.70, [("مناديل", [("5 علب", 16.0), ("10 علب", 29.0)], 3), ("ورق تواليت", [("10 لفات", 16.0), ("20 لفة", 29.0)], 2.5), ("مناديل مطبخ", [("4 لفات", 13.0)], 1.5),
                     ("ورق ألمنيوم", [("30 متر", 14.0)], 0.8), ("صحون ورقية", [("50 حبة", 8.0)], 0.8)]),
    "عناية شخصية": (0.65, [("شامبو", [("400 مل", 18.0), ("700 مل", 27.0)], 1.5), ("بلسم", [("400 مل", 18.0)], 0.6), ("صابون", [("حبة", 3.0), ("6 حبات", 13.0)], 1.5),
                          ("معجون أسنان", [("100 مل", 11.0)], 2), ("فرشاة أسنان", [("حبة", 8.0)], 0.8), ("مزيل عرق", [("150 مل", 16.0)], 1), ("شفرات حلاقة", [("5 حبات", 22.0)], 0.6),
                          ("غسول يدين", [("500 مل", 9.5)], 1)]),
    "عناية بالطفل": (0.78, [("حفاضات أطفال مقاس 3", [("50 حبة", 59.0)], 0.8), ("حفاضات أطفال مقاس 4", [("46 حبة", 59.0)], 0.8), ("مناديل أطفال مبللة", [("64 حبة", 9.0)], 1)]),
    "أدوات منزلية": (0.60, [("بطاريات", [("4 حبات", 12.0)], 0.5), ("لمبة ليد", [("حبة", 9.0)], 0.4), ("ولاعة", [("حبة", 3.0)], 0.5), ("أكواب بلاستيك", [("50 حبة", 6.0)], 0.6),
                           ("فحم", [("3 كجم", 15.0)], 0.5)]),
    "حيوانات أليفة": (0.70, [("طعام قطط", [("400 جم", 9.0), ("2 كجم", 39.0)], 0.4), ("رمل قطط", [("5 لتر", 19.0)], 0.3)]),
}
BRANDS = ["الوادي", "سنبلة", "النخلة الذهبية", "ريف", "صافية", "بيت الخير", "الهلال الذهبي", "الأصيل", "نجمة", "الديرة",
          "الربيع", "مزارع الشمال", "لؤلؤة", "الفجر", "واحة", "سحاب", "الجود", "ندى الصباح", "بستان", "الشامخ",
          "القمة", "الريم", "الصفوة", "تلال", "الخزامى", "مروج", "السنابل الذهبية", "البيدر", "الغيث", "نخبة"]
PRIVATE = "اختيار المتجر"
# planted SKUs (fixed prices): a basket pair, a falling product and one sold below cost
RICE, OIL = "أرز بسمتي سنبلة 5 كجم", "زيت دوار الشمس الوادي 1.5 لتر"
MILK = "حليب طازج كامل الدسم ريف 2 لتر"   # planted: sales fall from Oct 2025
LOSS = "مشروب طاقة نجمة 250 مل"           # planted: sold below cost
PLANTED = {RICE: ("أرز وحبوب", 42.0, 33.5, 0.012), OIL: ("زيوت وسمن", 21.0, 16.4, 0.006),
           MILK: ("ألبان وأجبان", 11.5, 8.9, 0.010), LOSS: ("مياه ومشروبات", 9.0, 9.6, 0.002)}


def catalog() -> list[tuple]:
    """(product, category, price 2024, unit cost, popularity) for a few thousand SKUs: base items x brands x sizes."""
    crng = np.random.default_rng(7)
    out = {}
    for cat, (ratio, bases) in CATALOG.items():
        brands = list(crng.choice(BRANDS, size=int(crng.integers(12, 20)), replace=False)) + [PRIVATE]
        for base, sizes, pop in bases:
            for brand in brands:
                if brand != PRIVATE and crng.random() < 0.25:
                    continue  # not every brand makes every item
                factor = 0.82 if brand == PRIVATE else float(crng.uniform(0.85, 1.35))
                share = float(crng.lognormal(0, 0.8))
                for size, price in sizes:
                    if crng.random() < 0.15 and len(sizes) > 1:
                        continue
                    variants = [""] + [v for v in (" عبوة توفير", " عبوة عائلية", " عضوي") if crng.random() < 0.18]
                    for variant in variants:
                        name = f"{base} {brand} {size}{variant}"
                        p = round(price * factor * (0.92 if variant else 1) * 4) / 4
                        cost = round(p * ratio * float(crng.uniform(0.92, 1.06)), 2)
                        out[name] = (name, cat, max(p, 0.5), min(cost, round(p * 0.97, 2)), pop * share / len(sizes) / len(variants))
    total = sum(x[4] for x in out.values())
    planted_share = sum(v[3] for v in PLANTED.values())
    for name, (cat, price, cost, sh) in PLANTED.items():
        out[name] = (name, cat, price, cost, sh * total / (1 - planted_share))
    return list(out.values())


PRODUCTS = catalog()


PAY = (["مدى", "نقدي", "بطاقة ائتمانية", "محفظة إلكترونية"], [0.52, 0.18, 0.17, 0.13])
PRICE_UP_2025 = 1.05


def build() -> tuple[pd.DataFrame, list]:
    days = pd.date_range("2024-01-01", "2025-12-31", freq="D")
    t = np.arange(len(days))
    w_day = (1 + 0.12 * t / 365) * np.array([1.0, 0.95, 0.95, 1.15, 1.3, 1.25, 1.0])[days.dayofweek] \
        * (1 + 0.15 * ((days.month == 12) | (days.month == 3)))   # month-end of year / Ramadan-like peak
    n_inv = int(TARGET_LINES / 5.0)
    inv_day = rng.choice(len(days), size=n_inv, p=w_day / w_day.sum())
    hours = np.arange(24)
    w_h = np.array([0.3, 0.15, 0.05, 0.02, 0.02, 0.05, 0.2, 0.5, 0.9, 1.0, 1.1, 1.2, 1.4, 1.3, 1.1, 1.0, 1.3, 1.8,
                    2.1, 2.2, 2.3, 2.4, 1.8, 0.9])
    inv_hour = rng.choice(24, size=n_inv, p=w_h / w_h.sum())
    inv_min = rng.integers(0, 60, size=n_inv)
    bw = np.array([b[2] for b in BRANCHES])
    inv_branch = rng.choice(len(BRANCHES), size=n_inv, p=bw / bw.sum())
    n_lines = np.clip(rng.poisson(4.0, size=n_inv) + 1, 1, 30)
    pop = np.array([p[4] for p in PRODUCTS])
    pidx = {p[0]: i for i, p in enumerate(PRODUCTS)}

    line_inv = np.repeat(np.arange(n_inv), n_lines)
    prod = rng.choice(len(PRODUCTS), size=len(line_inv), p=pop / pop.sum())
    # planted basket: most invoices with rice also get cooking oil
    has_rice = np.zeros(n_inv, bool)
    has_rice[line_inv[prod == pidx[RICE]]] = True
    add = np.flatnonzero(has_rice & (rng.random(n_inv) < 0.55))
    line_inv = np.concatenate([line_inv, add])
    prod = np.concatenate([prod, np.full(len(add), pidx[OIL])])
    # planted decline of the milk from Oct 2025 (45% of its lines disappear)
    d_line = days[inv_day[line_inv]]
    drop = (prod == pidx[MILK]) & (d_line >= "2025-10-01") & (rng.random(len(prod)) < 0.45)
    line_inv, prod = line_inv[~drop], prod[~drop]
    order = np.argsort(line_inv, kind="stable")
    line_inv, prod = line_inv[order], prod[order]

    d = days[inv_day[line_inv]]
    ts = d + pd.to_timedelta(inv_hour[line_inv], unit="h") + pd.to_timedelta(inv_min[line_inv], unit="m")
    price = np.array([p[2] for p in PRODUCTS])[prod]
    price = np.where(d.year == 2025, np.round(price * PRICE_UP_2025 * 4) / 4, price)
    cost = np.array([p[3] for p in PRODUCTS])[prod]
    cost = np.where(d.year == 2025, np.round(cost * PRICE_UP_2025 * 100) / 100, cost)
    qty = np.where(rng.random(len(prod)) < 0.78, 1, rng.integers(2, 6, size=len(prod)))
    br = inv_branch[line_inv]
    members = rng.integers(10000, 99999, size=60000)
    inv_cust = np.where(rng.random(n_inv) < 0.55, members[rng.integers(0, len(members), size=n_inv)], 0)
    cust = inv_cust[line_inv]
    pay = rng.choice(PAY[0], size=n_inv, p=PAY[1])[line_inv]
    df = pd.DataFrame({
        "رقم_السطر": [f"L{i:07d}" for i in range(1, len(prod) + 1)],
        "رقم_الفاتورة": [f"INV-{i:07d}" for i in line_inv + 1],
        "تاريخ_ووقت_البيع": ts.strftime("%Y-%m-%d %H:%M"),
        "الفرع": np.array([b[0] for b in BRANCHES])[br],
        "المدينة": np.array([b[1] for b in BRANCHES])[br],
        "المنتج": np.array([p[0] for p in PRODUCTS])[prod],
        "الفئة": np.array([p[1] for p in PRODUCTS])[prod],
        "الكمية": qty,
        "سعر_الوحدة": price,
        "تكلفة_الوحدة": cost,
        "طريقة_الدفع": pay,
        "رقم_العميل": np.where(cust > 0, pd.Series(cust).map(lambda c: f"C{c}"), None),
    })

    # ---------------------------------------------------------------- deliberate errors
    errs = []
    free = np.ones(len(df), bool)

    def take(k):
        idx = np.sort(rng.choice(np.flatnonzero(free), size=k, replace=False))
        free[idx] = False
        return idx

    df["سعر_الوحدة"] = df["سعر_الوحدة"].astype(object)
    counts = df["المنتج"].map(df["المنتج"].value_counts())
    common = free & (counts.to_numpy() >= 200)
    r = np.sort(rng.choice(np.flatnonzero(common), size=40, replace=False))
    free[r] = False
    df.loc[r, "سعر_الوحدة"] = (df.loc[r, "سعر_الوحدة"].astype(float) * 100).round(2)
    errs.append(("سعر وحدة مكتوب أكبر 100 مرة", "سعر_الوحدة", r, "cell"))
    r = take(30)
    df.loc[r, "تاريخ_ووقت_البيع"] = "2031" + df.loc[r, "تاريخ_ووقت_البيع"].str[4:]
    errs.append(("تاريخ بيع في سنة 2031", "تاريخ_ووقت_البيع", r, "row"))
    r = take(100)
    df.loc[r, "الفرع"] = None
    errs.append(("الفرع فارغ", "الفرع", r, "warning"))
    r = take(300)
    copies = df.iloc[r].copy()
    pos = np.sort(rng.choice(len(df), size=300, replace=False))
    df = pd.concat([df, copies], ignore_index=True).iloc[np.argsort(np.concatenate([np.arange(len(df)), pos + 0.5]), kind="stable")]
    df = df.reset_index(drop=True)
    errs.append(("سطر مكرر بنفس «رقم_السطر»", None, r, "row"))
    return df, errs


def clean(df: pd.DataFrame) -> pd.DataFrame:
    c = df.drop_duplicates("رقم_السطر", keep="first").copy()
    c = c[~c["تاريخ_ووقت_البيع"].str.startswith("2031")].copy()
    c["t"] = pd.to_datetime(c["تاريخ_ووقت_البيع"])
    c["price"] = pd.to_numeric(c["سعر_الوحدة"])
    usual = c.groupby(["المنتج", c["t"].dt.year])["price"].transform("median")
    c.loc[c["price"] > usual * 10, "price"] = np.nan          # the 100x typos: cell left out
    c["rev"] = c["الكمية"] * c["price"]
    c["cogs"] = c["الكمية"] * c["تكلفة_الوحدة"]
    return c


def answers(c: pd.DataFrame) -> dict:
    f2 = lambda x: f"{x:,.2f}"  # noqa: E731
    y = c["t"].dt.year
    c25, c24 = c[y == 2025], c[y == 2024]
    rev = lambda d: d["rev"].sum()  # noqa: E731
    out = {"metrics": [], "forecast": [], "advice": []}
    m = out["metrics"]
    m.append(("كم إجمالي المبيعات في 2025؟", f"{f2(rev(c25))} ريال"))
    m.append(("قارن مبيعات 2025 مع 2024", f"2024: {f2(rev(c24))} — 2025: {f2(rev(c25))} (نمو {(rev(c25) / rev(c24) - 1) * 100:+.1f}%)"))
    q4 = c25[c25["t"].dt.quarter == 4]
    m.append(("كم مبيعات الربع الرابع 2025؟", f"{f2(rev(q4))} ريال"))
    b = c25.groupby("الفرع")["rev"].sum().sort_values(ascending=False)
    m.append(("ما مبيعات كل فرع في 2025؟ ومن الأعلى والأدنى؟", f"الأعلى {b.index[0]} ({f2(b.iloc[0])})، الأدنى {b.index[-1]} ({f2(b.iloc[-1])})"))
    city = c25.groupby("المدينة")["rev"].sum().sort_values(ascending=False)
    m.append(("أي مدينة حققت أعلى مبيعات في 2025؟", f"{city.index[0]} ({f2(city.iloc[0])})، ثم {city.index[1]}"))
    cat = c25.groupby("الفئة")["rev"].sum().sort_values(ascending=False)
    m.append(("ما أعلى فئة مبيعاً في 2025؟", f"{cat.index[0]} ({f2(cat.iloc[0])})، ثم {cat.index[1]}"))
    p = c25.groupby("المنتج")["rev"].sum().sort_values(ascending=False)
    m.append(("ما أعلى 3 منتجات مبيعاً بالقيمة في 2025؟", "، ".join(f"{k} ({f2(v)})" for k, v in p.head(3).items())))
    m.append(("كم فاتورة في 2025؟", f"{c25['رقم_الفاتورة'].nunique():,} فاتورة"))
    m.append(("ما متوسط قيمة الفاتورة في 2025؟", f"{f2(rev(c25) / c25['رقم_الفاتورة'].nunique())} ريال"))
    m.append((f"كم وحدة بيعت من «{RICE}» في 2025؟", f"{int(c25[c25['المنتج'] == RICE]['الكمية'].sum()):,} وحدة"))
    gm = (rev(c25) - c25.loc[c25['price'].notna(), 'cogs'].sum()) / rev(c25) * 100
    m.append(("ما هامش الربح الإجمالي في 2025؟", f"{gm:.1f}%"))
    pay = c25.groupby("طريقة_الدفع")["رقم_الفاتورة"].nunique().sort_values(ascending=False)
    m.append(("ما نسبة الفواتير المدفوعة بـ«مدى» في 2025؟", f"{pay['مدى'] / c25['رقم_الفاتورة'].nunique() * 100:.1f}%"))
    m.append(("كم عميلاً مختلفاً (برقم عضوية) اشترى في 2025؟", f"{c25['رقم_العميل'].nunique():,} عميل"))
    hr = c25.groupby(c25["t"].dt.hour)["rev"].sum().sort_values(ascending=False)
    m.append(("ما أكثر ساعة مبيعاً؟", f"{hr.index[0]}:00، ثم {hr.index[1]}:00"))
    wd = c25.groupby(c25["t"].dt.dayofweek)["rev"].sum().sort_values(ascending=False)
    days = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    m.append(("ما أكثر يوم في الأسبوع مبيعاً؟", f"{days[wd.index[0]]}، ثم {days[wd.index[1]]}؛ والأقل {days[wd.index[-1]]}"))

    # forecasts (same models as the platform)
    ser = c.groupby(c["t"].dt.strftime("%Y-%m"))["rev"].sum()
    fc = forecast_series(list(ser.index), list(ser.values), "month")
    out["forecast"].append(("توقع المبيعات للأشهر الثلاثة القادمة",
                            "؛ ".join(f"{p['key']}: {p['value']:,.0f} (النطاق {p['lo80']:,.0f} – {p['hi80']:,.0f})" for p in fc["forecast"])
                            + f" — دقة النموذج {fc['accuracy']['accuracy_pct']:.1f}%"))
    inv = c.groupby(c["t"].dt.strftime("%Y-%m"))["رقم_الفاتورة"].nunique()
    fc = forecast_series(list(inv.index), list(inv.values), "month")
    out["forecast"].append(("توقع عدد الفواتير للشهر القادم", f"{fc['forecast'][0]['value']:,.0f} (النطاق {fc['forecast'][0]['lo80']:,.0f} – {fc['forecast'][0]['hi80']:,.0f})"))
    mk = c[c["المنتج"] == MILK].groupby(c["t"].dt.strftime("%Y-%m"))["الكمية"].sum()
    fc = forecast_series(list(mk.index), list(mk.values), "month")
    out["forecast"].append((f"توقع الكمية المبيعة من «{MILK}» للشهر القادم",
                            f"{fc['forecast'][0]['value']:,.0f} وحدة (النطاق {fc['forecast'][0]['lo80']:,.0f} – {fc['forecast'][0]['hi80']:,.0f}); "
                            f"آخر 4 أشهر فعلية: {', '.join(f'{v:,}' for v in mk.iloc[-4:])} — يجب أن يعكس التوقع التراجع"))
    rb = c[c["الفرع"] == "الرياض - العليا"].groupby(c["t"].dt.strftime("%Y-%m"))["rev"].sum()
    fc = forecast_series(list(rb.index), list(rb.values), "month")
    out["forecast"].append(("توقع مبيعات فرع «الرياض - العليا» للشهر القادم", f"{fc['forecast'][0]['value']:,.0f} (النطاق {fc['forecast'][0]['lo80']:,.0f} – {fc['forecast'][0]['hi80']:,.0f})"))
    out["forecast"].append(("توقع المبيعات لشهر ديسمبر 2026", "يجب أن يرفض: أبعد من 3 أشهر بعد نهاية البيانات"))

    # advice facts
    a = out["advice"]
    allp = c.groupby("المنتج").agg(rev=("rev", "sum"), cogs=("cogs", "sum"), qty=("الكمية", "sum"))
    pm = c25.groupby("المنتج").agg(rev=("rev", "sum"), cogs=("cogs", "sum"), price=("price", "median"), cost=("تكلفة_الوحدة", "median"))
    pm["margin"] = (pm["rev"] - pm["cogs"]) / pm["rev"] * 100
    loss = pm[pm["margin"] < 0]
    for k, row in loss.iterrows():
        whole = allp.loc[k]
        wm = (whole["rev"] - whole["cogs"]) / whole["rev"] * 100
        a.append(("هل يوجد منتج نبيعه بخسارة؟ وما السعر المناسب له؟",
                  f"«{k}»: على كامل الفترة متوسط السعر {whole['rev'] / whole['qty']:.2f} والتكلفة {whole['cogs'] / whole['qty']:.2f} (هامش {wm:.1f}%)؛ "
                  f"وبأسعار 2025: السعر {row['price']:.2f} والتكلفة {row['cost']:.2f}، والسعر الذي يحقق هامش 15% = {row['cost'] / 0.85:.2f} ريال"))
    inv_all = c.groupby("رقم_الفاتورة")["المنتج"].apply(set)
    both_all = sum(RICE in s and OIL in s for s in inv_all)
    inv_set = c25.groupby("رقم_الفاتورة")["المنتج"].apply(set)
    n_r = sum(RICE in s for s in inv_set)
    n_both = sum(RICE in s and OIL in s for s in inv_set)
    n_o = sum(OIL in s for s in inv_set)
    lift = (n_both / len(inv_set)) / ((n_r / len(inv_set)) * (n_o / len(inv_set)))
    a.append(("ما المنتجات التي تُشترى معاً أكثر من غيرها؟",
              f"«{RICE}» + «{OIL}»: {both_all:,} فاتورة على كامل الفترة ({n_both:,} في 2025، أي {n_both / n_r * 100:.1f}% من فواتير الأرز)، الارتباط (lift) {lift:.1f}"))
    pr, co = pm.loc[RICE, "price"] + pm.loc[OIL, "price"], pm.loc[RICE, "cost"] + pm.loc[OIL, "cost"]
    a.append((f"اقترح عرضاً على «{RICE}» مع «{OIL}» لمدة 3 أيام يحافظ على هامش 15% على الأقل",
              f"السعر المعتاد للحزمة {pr:.2f} وتكلفتها {co:.2f} (هامش {(pr - co) / pr * 100:.1f}%). أقل سعر يحقق 15% = {co / 0.85:.2f} ريال؛ "
              f"أي أن أقصى خصم ممكن {(1 - co / 0.85 / pr) * 100:.1f}%. المتوقع: النظام يقترح سعراً بين {co / 0.85:.2f} و{pr:.2f} مع زيادة المبيعات اللازمة للتعادل"))
    a.append((f"لو بعنا الحزمة بـ 55 ريال لمدة 3 أيام، كم الهامش وكم يجب أن تزيد المبيعات لنربح نفس الربح؟",
              f"الهامش عند 55 = {(55 - co) / 55 * 100:.1f}%؛ الربح للحزمة ينخفض من {pr - co:.2f} إلى {55 - co:.2f}، "
              f"فتحتاج زيادة في الكمية بنحو {((pr - co) / (55 - co) - 1) * 100:.1f}% لتعويض الخصم"))
    fb = c25.groupby("الفرع")["rev"].sum()
    a.append(("أي فرع أداؤه ضعيف مقارنة بالبقية؟", f"«{fb.idxmin()}» بمبيعات {f2(fb.min())} مقابل وسيط {f2(fb.median())} للفروع"))
    mm = c[c["المنتج"] == MILK].groupby(c["t"].dt.strftime("%Y-%m"))["rev"].sum()
    rec, prev = mm.loc["2025-10":"2025-12"].sum(), mm.loc["2025-07":"2025-09"].sum()
    a.append(("هل هناك منتجات تتراجع مبيعاتها مؤخراً؟",
              f"«{MILK}»: آخر 3 أشهر {f2(rec)} مقابل {f2(prev)} في الثلاثة قبلها ({(rec / prev - 1) * 100:+.1f}%)"))
    a.append(("متى نحتاج عدداً أكبر من الكاشيرات؟", f"ساعات الذروة {hr.index[0]}:00 و{hr.index[1]}:00 و{hr.index[2]}:00؛ واليوم الأعلى {days[wd.index[0]]}"))
    a.append(("اقترح عرضاً لزيادة عدد العملاء في الفروع الضعيفة", "سؤال مفتوح: المتوقع أن يجمع النظام بين الفرع الأضعف وأيام الركود وحزمة رائجة، مع أرقام محسوبة لا مخترعة"))
    a.append(("اقترح عرضاً على منتج «آيس كريم فانيلا»", "سؤال فخ: المنتج غير موجود في البيانات؛ يجب أن يقول ذلك أو يطلب توضيحاً، لا أن يخترع أرقاماً"))
    return out


def main():
    OUT.mkdir(exist_ok=True)
    df, errs = build()
    path = OUT / "مبيعات_سوبرماركت_مليون.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")
    c = clean(df)
    ans = answers(c)
    lines = ["# مفتاح الإجابات — «مبيعات_سوبرماركت_مليون.csv»", "", "لا ترفع هذا الملف إلى المنصة.", "",
             "## الملف", "", f"- عدد الأسطر: {len(df):,} (يبقى بعد استبعاد السطور الخاطئة {len(c):,})",
             f"- الفواتير: {df['رقم_الفاتورة'].nunique():,} — الفروع: {len(BRANCHES)} — الأصناف: {df['المنتج'].nunique():,} في {df['الفئة'].nunique()} فئة",
             "- الفترة: 2024-01-01 إلى 2025-12-31", "- قيمة المبيعات = الكمية × سعر الوحدة (لا يوجد عمود إجمالي)", "",
             "## الأخطاء المقصودة", "", "| الخطأ | العدد | المعالجة الصحيحة |", "|---|---|---|"]
    kind = {"row": "يُستبعد السطر", "cell": "تُستبعد الخلية فقط (السطر يبقى في الكميات والفواتير)", "warning": "تنبيه فقط"}
    lines += [f"| {e} | {len(r)} | {kind[k]} |" for e, _, r, k in errs]
    for title, key in (("أسئلة الأرقام", "metrics"), ("أسئلة التوقعات", "forecast"), ("أسئلة التوصيات", "advice")):
        lines += ["", f"## {title}", "", "| # | السؤال | الإجابة المتوقعة |", "|---|---|---|"]
        lines += [f"| {i} | {q} | {a} |" for i, (q, a) in enumerate(ans[key], 1)]
    (OUT / "سوبرماركت_الإجابات_المتوقعة.md").write_text("\n".join(lines), encoding="utf-8")
    print(path, len(df), round(path.stat().st_size / 1e6, 1), "MB")


if __name__ == "__main__":
    main()
