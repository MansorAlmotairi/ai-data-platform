"""A realistic food-delivery export (a fictional app, Saudi cities) - 10,000 order rows - to test the platform.

Planted patterns (the answer key is computed from the clean rows with pandas, not by the platform):
  - driver DRV-1047 (Riyadh) is late far more often than everyone else
  - restaurant «مندي الديرة» (Riyadh) prepares slowly -> its orders are late
  - promo code FREEDEL loses money for the platform on long trips
  - dinner peak 19:00-23:00, Thursday / Friday busier, evening traffic slows trips
  - late orders get lower ratings
Planted errors (about 1%): exact duplicate rows, delivery before order time, ratings out of 1-5, impossible
distances, far-future dates, delivered orders without a driver, absurd order values.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261206
N_CLEAN = 9_914
OUT = Path(__file__).resolve().parents[2] / "trial_files"

CITIES = {
    "الرياض": (0.46, ["العليا", "الملقا", "النرجس", "الياسمين", "السليمانية", "الروضة", "الشفا", "العزيزية", "حطين", "قرطبة"]),
    "جدة": (0.30, ["الروضة", "الصفا", "الحمراء", "السلامة", "أبحر الشمالية", "النعيم", "المروة"]),
    "الدمام": (0.14, ["الفيصلية", "الشاطئ", "المزروعية", "الريان", "النور"]),
    "الخبر": (0.10, ["العقربية", "الراكة", "الثقبة", "الحزام الذهبي"]),
}
CUISINES = {  # (average order value, sd, prep minutes)
    "برجر": (58, 18, 14), "شاورما": (32, 10, 9), "بيتزا": (72, 22, 17), "مندي وكبسة": (95, 30, 22),
    "قهوة ومشروبات": (34, 12, 7), "سوشي": (110, 35, 19), "حلويات": (45, 15, 10), "أكل صحي": (52, 14, 12),
}
NAMES = {
    "برجر": ["برجر الحارة", "سماش هاوس", "برجر النخبة", "دبل تشيز", "برجر الفحم"],
    "شاورما": ["شاورما الريف", "شاورما بيت الشام", "صاج الطيبين", "شاورما المدينة"],
    "بيتزا": ["بيتزا الفرن الحجري", "نابولي إكسبرس", "بيتزا العائلة"],
    "مندي وكبسة": ["مندي الديرة", "مطابخ الوليمة", "حنيذ الجنوب", "كبسة أم سعد"],
    "قهوة ومشروبات": ["محمصة الصباح", "قهوة المساء", "ركن الشاي"],
    "سوشي": ["سوشي تايم", "ماكي بار"],
    "حلويات": ["حلويات الكنافة الذهبية", "كيك وبس", "دونات المدينة"],
    "أكل صحي": ["الصحن الأخضر", "فت كيتشن"],
}
PAY = (["مدى", "Apple Pay", "بطاقة ائتمانية", "محفظة التطبيق", "الدفع عند الاستلام"], [0.36, 0.27, 0.14, 0.11, 0.12])
PROMOS = (["", "NEW30", "FRIDAY20", "FREEDEL", "WEEKEND15"], [0.74, 0.06, 0.07, 0.07, 0.06])
CANCEL_CUSTOMER = ["تأخر الطلب", "غيّر العميل رأيه", "طلب بالخطأ", "عنوان خاطئ"]
CANCEL_RESTAURANT = ["الصنف غير متوفر", "المطعم مغلق", "ضغط طلبات"]
START, END = datetime(2025, 6, 1), datetime(2025, 11, 30, 23, 59)
PROMISE = 45            # minutes the app promises
SLOW_RESTAURANT, LATE_DRIVER = "مندي الديرة", "DRV-1047"


def main():
    rng = np.random.default_rng(SEED)
    random.seed(SEED)
    # restaurants: each in one city, with its own preparation speed
    restaurants = []
    rid = 100
    for city in CITIES:
        for cuisine, names in NAMES.items():
            for nm in names:
                if nm == SLOW_RESTAURANT and city != "الرياض":
                    continue
                if rng.random() < 0.55 or (nm == SLOW_RESTAURANT and city == "الرياض"):
                    rid += 1
                    prep = CUISINES[cuisine][2] * rng.uniform(0.8, 1.25)
                    if nm == SLOW_RESTAURANT and city == "الرياض":
                        prep = 38.0
                    restaurants.append({"id": f"R{rid}", "name": nm, "cuisine": cuisine, "city": city, "prep": prep,
                                        "district": rng.choice(CITIES[city][1]), "commission": rng.choice([0.18, 0.20, 0.22, 0.25])})
    by_city = {c: [r for r in restaurants if r["city"] == c] for c in CITIES}
    # drivers
    drivers = []
    did = 1000
    for city, (share, _) in CITIES.items():
        for _ in range(int(150 * share) + 3):
            did += 1
            drivers.append({"id": f"DRV-{did}", "city": city, "vehicle": "سيارة" if rng.random() < 0.3 else "دراجة نارية",
                            "skill": rng.normal(1.0, 0.08)})
    for d in drivers:
        if d["id"] == LATE_DRIVER:
            d["city"], d["vehicle"], d["skill"] = "الرياض", "دراجة نارية", 1.55
    drv_city = {c: [d for d in drivers if d["city"] == c] for c in CITIES}
    customers = [f"C{100000 + i}" for i in range(3200)]
    cust_w = rng.pareto(1.6, len(customers)) + 1
    cust_w /= cust_w.sum()

    hours_w = np.array([2, 1, .5, .2, .1, .1, .2, .6, 1.2, 1.4, 1.6, 2.4, 4.2, 4.6, 3.8, 2.6, 2.4, 3.0, 4.0, 5.6, 6.4, 6.6, 5.8, 3.8])
    hours_w /= hours_w.sum()
    days = (END.date() - START.date()).days + 1
    day_w = []
    for i in range(days):
        d = START + timedelta(days=i)
        w = {3: 1.25, 4: 1.35}.get(d.weekday(), 1.0)          # Thursday, Friday
        w *= 1 + 0.12 * (i / days)                            # the app grows over the half-year
        day_w.append(w)
    day_w = np.array(day_w) / sum(day_w)

    rows = []
    for n in range(N_CLEAN):
        city = rng.choice(list(CITIES), p=[v[0] for v in CITIES.values()])
        rest = by_city[city][rng.integers(len(by_city[city]))]
        if city == "الرياض" and rng.random() < 0.035:
            rest = next(r for r in by_city[city] if r["name"] == SLOW_RESTAURANT)
        day = START + timedelta(days=int(rng.choice(days, p=day_w)))
        hour = int(rng.choice(24, p=hours_w))
        t_order = day.replace(hour=hour, minute=int(rng.integers(60)), second=int(rng.integers(60)))
        cuisine = rest["cuisine"]
        mu, sd, _ = CUISINES[cuisine]
        value = round(max(12.0, rng.normal(mu, sd)), 2)
        district = rng.choice(CITIES[city][1])
        dist = round(float(np.clip(rng.gamma(2.2, 2.0) + (2.5 if district != rest["district"] else 0.3), 0.4, 24)), 1)
        drv = drv_city[city][rng.integers(len(drv_city[city]))]
        if city == "الرياض" and rng.random() < 0.012:
            drv = next(d for d in drivers if d["id"] == LATE_DRIVER)
        promo = rng.choice(PROMOS[0], p=PROMOS[1])
        if promo == "FRIDAY20" and t_order.weekday() != 4:
            promo = ""
        if promo == "FREEDEL" and rng.random() < 0.5:
            dist = round(min(24, dist + rng.uniform(4, 9)), 1)    # free delivery attracts long trips
        fee = 0.0 if promo == "FREEDEL" or value >= 120 else round(min(19, 6 + 0.9 * dist), 2)
        service = 2.99
        discount = {"NEW30": min(30.0, value * 0.30), "FRIDAY20": value * 0.20, "WEEKEND15": value * 0.15 if t_order.weekday() in (3, 4) else 0.0}.get(promo, 0.0)
        discount = round(discount, 2)
        if promo == "WEEKEND15" and discount == 0:
            promo = ""
        pay = rng.choice(PAY[0], p=PAY[1])
        # cancellations
        status, reason = "تم التوصيل", ""
        u = rng.random()
        if u < 0.045:
            status, reason = "ملغي من العميل", rng.choice(CANCEL_CUSTOMER, p=[.45, .3, .15, .1])
        elif u < 0.07:
            status, reason = "ملغي من المطعم", rng.choice(CANCEL_RESTAURANT, p=[.5, .2, .3])
        elif u < 0.078:
            status, reason = "فشل التوصيل", rng.choice(["العميل لا يرد", "عنوان غير واضح"])
        prep = max(3.0, rng.normal(rest["prep"], rest["prep"] * 0.25))
        traffic = 1.3 if 17 <= hour <= 21 else 1.0
        speed = 36 if drv["vehicle"] == "سيارة" else 32
        wait = max(0.0, rng.normal(3, 1.5))
        travel = dist / speed * 60 * traffic * drv["skill"] + rng.normal(3, 2)
        total = round(prep + wait + travel, 1)
        eta = int(round(min(60, max(20, 12 + prep * 0.6 + dist * 2.2)), 0))
        t_pick = t_order + timedelta(minutes=prep + wait)
        t_drop = t_order + timedelta(minutes=total)
        late = total > PROMISE
        rating = None
        if status == "تم التوصيل" and rng.random() < 0.58:
            base = 4.6 - (1.4 if late else 0) - (0.4 if total > 60 else 0)
            rating = int(np.clip(round(rng.normal(base, 0.7)), 1, 5))
        if status != "تم التوصيل":
            if status == "ملغي من المطعم" or (status == "ملغي من العميل" and rng.random() < 0.6):
                t_pick = t_drop = None
            else:
                t_drop = None
            total = None
            late = None
        driver_pay = round(8 + 1.2 * dist, 2) if status == "تم التوصيل" else (round(4 + 0.5 * dist, 2) if status == "فشل التوصيل" else 0.0)
        commission = round(value * rest["commission"], 2) if status == "تم التوصيل" else 0.0
        rows.append({
            "رقم_الطلب": f"ORD-{2500000 + n}", "وقت_الطلب": t_order.strftime("%Y-%m-%d %H:%M:%S"),
            "وقت_الاستلام_من_المطعم": t_pick.strftime("%Y-%m-%d %H:%M:%S") if t_pick else "",
            "وقت_التسليم": t_drop.strftime("%Y-%m-%d %H:%M:%S") if t_drop else "",
            "المدينة": city, "الحي": district, "رقم_المطعم": rest["id"], "اسم_المطعم": rest["name"], "نوع_المطبخ": cuisine,
            "رقم_المندوب": drv["id"] if status in ("تم التوصيل", "فشل التوصيل") or (status == "ملغي من العميل" and t_pick) else "",
            "نوع_المركبة": drv["vehicle"] if status in ("تم التوصيل", "فشل التوصيل") else "",
            "رقم_العميل": rng.choice(customers, p=cust_w), "قيمة_الطلب": value, "رسوم_التوصيل": fee if status == "تم التوصيل" else 0.0,
            "رسوم_الخدمة": service if status == "تم التوصيل" else 0.0, "كود_الخصم": promo, "قيمة_الخصم": discount if status == "تم التوصيل" else 0.0,
            "طريقة_الدفع": pay, "المسافة_كم": dist, "الوقت_المتوقع_دقيقة": eta,
            "مدة_التوصيل_دقيقة": total if total is not None else "", "متأخر": ("نعم" if late else "لا") if late is not None else "",
            "حالة_الطلب": status, "سبب_الإلغاء": reason, "تقييم_العميل": rating if rating is not None else "",
            "عمولة_المنصة": commission, "أجر_المندوب": driver_pay,
        })
    clean = pd.DataFrame(rows)

    # ---- planted errors (about 1%) - kept apart so the answer key uses only correct rows
    bad = []
    pick = lambda k, cond=None: clean[cond].sample(k, random_state=int(rng.integers(1e9))) if cond is not None else clean.sample(k, random_state=int(rng.integers(1e9)))  # noqa: E731
    delivered = clean["حالة_الطلب"] == "تم التوصيل"
    dup = pick(25)
    bad.append(("duplicate", dup.copy()))
    x = pick(15, delivered).copy()
    x["وقت_التسليم"] = (pd.to_datetime(x["وقت_الطلب"]) - pd.Timedelta(minutes=30)).dt.strftime("%Y-%m-%d %H:%M:%S")
    x["رقم_الطلب"] = [f"ORD-{2600000 + i}" for i in range(len(x))]
    bad.append(("delivery_before_order", x))
    x = pick(12, delivered & (clean["تقييم_العميل"] != "")).copy()
    x["تقييم_العميل"] = [6, 0, 9, 6, 0, 7, 6, 0, 10, 6, 0, 8]
    x["رقم_الطلب"] = [f"ORD-{2610000 + i}" for i in range(len(x))]
    bad.append(("rating_out_of_range", x))
    x = pick(10, delivered).copy()
    x["المسافة_كم"] = [-3.2, -1.0, 250, 410, -6.5, 999, 320, -2.4, 275, -0.8]
    x["رقم_الطلب"] = [f"ORD-{2620000 + i}" for i in range(len(x))]
    bad.append(("impossible_distance", x))
    x = pick(8, delivered).copy()
    x["وقت_الطلب"] = x["وقت_الطلب"].str.replace("2025-", "2031-", n=1)
    x["رقم_الطلب"] = [f"ORD-{2630000 + i}" for i in range(len(x))]
    bad.append(("far_future_date", x))
    x = pick(10, delivered).copy()
    x["رقم_المندوب"] = ""
    x["رقم_الطلب"] = [f"ORD-{2640000 + i}" for i in range(len(x))]
    bad.append(("delivered_without_driver", x))
    x = pick(6, delivered).copy()
    x["قيمة_الطلب"] = [99999.0, 85000.0, 99999.0, 120000.0, 77777.0, 99999.0]
    x["رقم_الطلب"] = [f"ORD-{2650000 + i}" for i in range(len(x))]
    bad.append(("absurd_order_value", x))
    errors = pd.concat([b for _, b in bad], ignore_index=True)
    full = pd.concat([clean, errors], ignore_index=True).sample(frac=1, random_state=SEED).reset_index(drop=True)
    OUT.mkdir(exist_ok=True)
    path = OUT / "طلبات_توصيل_تجربة.csv"
    full.to_csv(path, index=False, encoding="utf-8-sig")
    clean.to_csv(Path(__file__).resolve().parent / "_delivery_clean_truth.csv", index=False, encoding="utf-8-sig")
    print(path, len(full), "rows;", len(clean), "clean;", {k: len(v) for k, v in bad})


if __name__ == "__main__":
    main()
