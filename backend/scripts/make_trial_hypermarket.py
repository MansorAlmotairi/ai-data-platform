"""Three years (2023-2025) of orders of a FICTIONAL Saudi hypermarket chain, «أسواق الريحان»: ~70 branches in
21 cities, ~1.5 million orders, with the patterns a real chain shows and a few deliberate data errors.

    python scripts/make_trial_hypermarket.py
        -> <project>/trial_files/أسواق_الريحان_الطلبات.csv     (upload)
        -> <project>/trial_files/أسواق_الريحان_الفروع.csv      (upload)
        -> <project>/trial_files/الإجابات_لا_ترفع/...           (answer key - NEVER upload it to the platform)

Planted patterns (the answer key measures each one from the file, it does not restate these settings):
  Ramadan moves with the Hijri calendar; stock-up before Ramadan and before both Eids, quiet Eid days; salary day
  (27th) lifts the following days; Thursday/Friday peaks; evening peak hours, after-iftar peak in Ramadan;
  summer: Riyadh/Qassim quieter, Taif/Abha/Baha busier; back-to-school, National Day, Founding Day, White Friday;
  new branches opening with a ramp-up; one branch closed two months for renovation; one Riyadh branch losing
  orders after a competitor opened nearby; one weak branch; delivery growing faster than in-store; cash falling and
  Apple Pay / Tamara rising; prices up ~2.5% a year.
Deliberate errors: exact duplicate orders, order dates typed in 2033, totals typed x100, blank payment methods.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "trial_files"
KEY = OUT / "الإجابات_لا_ترفع"
rng = np.random.default_rng(1446)
TARGET_ORDERS = 1_500_000
START, END = date(2023, 1, 1), date(2025, 12, 31)
DAYS = pd.date_range(START, END, freq="D")
ND = len(DAYS)

# ------------------------------------------------------------------ branches
CITIES = [  # city, region, number of branches, size factor
    ("الرياض", "منطقة الرياض", 17, 1.15), ("جدة", "منطقة مكة المكرمة", 11, 1.1), ("مكة المكرمة", "منطقة مكة المكرمة", 5, 1.0),
    ("المدينة المنورة", "منطقة المدينة المنورة", 4, 0.95), ("الدمام", "المنطقة الشرقية", 5, 1.0), ("الخبر", "المنطقة الشرقية", 3, 1.05),
    ("الأحساء", "المنطقة الشرقية", 3, 0.9), ("الطائف", "منطقة مكة المكرمة", 3, 0.9), ("بريدة", "منطقة القصيم", 2, 0.9),
    ("عنيزة", "منطقة القصيم", 1, 0.8), ("حائل", "منطقة حائل", 2, 0.85), ("تبوك", "منطقة تبوك", 2, 0.85),
    ("أبها", "منطقة عسير", 2, 0.85), ("خميس مشيط", "منطقة عسير", 2, 0.85), ("جازان", "منطقة جازان", 2, 0.8),
    ("نجران", "منطقة نجران", 1, 0.8), ("الجبيل", "المنطقة الشرقية", 1, 0.85), ("ينبع", "منطقة المدينة المنورة", 1, 0.8),
    ("الباحة", "منطقة الباحة", 1, 0.75), ("عرعر", "منطقة الحدود الشمالية", 1, 0.75), ("سكاكا", "منطقة الجوف", 1, 0.75),
]
DISTRICTS = {
    "الرياض": ["العليا", "النخيل", "الملقا", "الياسمين", "السليمانية", "الروضة", "الشفا", "العزيزية", "النسيم", "الحمراء",
               "قرطبة", "حطين", "النرجس", "السويدي", "الربوة", "المروج", "الصحافة"],
    "جدة": ["التحلية", "السامر", "الروضة", "الصفا", "أبحر الشمالية", "الحمدانية", "النعيم", "الفيصلية", "المروة", "الشاطئ", "الأجاويد"],
    "مكة المكرمة": ["العزيزية", "الشوقية", "النوارية", "العوالي", "الزاهر"], "المدينة المنورة": ["قباء", "العزيزية", "الدفاع", "شوران"],
    "الدمام": ["الشاطئ", "الفيصلية", "النور", "الريان", "الفيحاء"], "الخبر": ["العقربية", "الراكة", "الحزام الذهبي"],
    "الأحساء": ["المبرز", "الهفوف", "العيون"], "الطائف": ["الحوية", "شهار", "الشفا"], "بريدة": ["الريان", "الصفراء"],
    "عنيزة": ["الريان"], "حائل": ["النقرة", "المنتزه"], "تبوك": ["المروج", "السليمانية"], "أبها": ["المنهل", "السد"],
    "خميس مشيط": ["الموسى", "الراقي"], "جازان": ["الروضة", "الشاطئ"], "نجران": ["الفيصلية"], "الجبيل": ["الفناتير"],
    "ينبع": ["الصريف"], "الباحة": ["الحاوية"], "عرعر": ["المساعدية"], "سكاكا": ["الشلهوب"],
}
TYPES = {"هايبر": (1.9, (6500, 12000), (90, 160)), "سوبر": (1.0, (1800, 3500), (30, 60)), "إكسبريس": (0.45, (300, 700), (8, 16))}

rows = []
code = 100
for city, region, n, size in CITIES:
    for k in range(n):
        code += 1
        district = DISTRICTS[city][k % len(DISTRICTS[city])]
        u = rng.random()
        btype = "هايبر" if (k == 0 and n >= 2) or u < 0.2 else ("إكسبريس" if u > 0.72 else "سوبر")
        f, area, staff = TYPES[btype]
        rows.append({"رمز_الفرع": f"BR-{code}", "اسم_الفرع": f"الريحان {city} - {district}", "المدينة": city, "المنطقة": region,
                     "الحي": district, "نوع_الفرع": btype, "المساحة_م2": int(rng.integers(*area) // 50 * 50),
                     "عدد_الموظفين": int(rng.integers(*staff)), "تاريخ_الافتتاح": date(int(rng.integers(2008, 2022)), int(rng.integers(1, 13)), 1),
                     "base": f * size * rng.uniform(0.85, 1.15)})
br = pd.DataFrame(rows)
NB = len(br)
# new branches during the period (ramp up over ~3 months)
new_codes = rng.choice(br.index[br["المدينة"].isin(["الرياض", "جدة", "الدمام", "المدينة المنورة", "مكة المكرمة", "الخبر", "تبوك", "أبها"])], 9, replace=False)
open_dates = sorted(date(2023, 3, 1) + timedelta(days=int(d)) for d in rng.integers(0, 900, len(new_codes)))
for i, d in zip(new_codes, open_dates):
    br.loc[i, "تاريخ_الافتتاح"] = date(d.year, d.month, 1 if d.day < 15 else 15)
# planted branch events
riy = br.index[br["المدينة"] == "الرياض"]
competitor = [i for i in riy if i not in new_codes and br.loc[i, "نوع_الفرع"] != "إكسبريس"][3]   # loses ~28% from Sep 2024
weak = br.index[(br["المدينة"] == "الدمام") & (br["نوع_الفرع"] != "هايبر")][0]                        # weak all along
renov = [i for i in br.index[br["المدينة"] == "جدة"] if i not in new_codes][2]                          # closed Jul-Aug 2024
star = [i for i in br.index[br["المدينة"] == "الخبر"] if i not in new_codes][0]                         # grows fast
br.loc[weak, "base"] *= 0.45
br["يوفر_التوصيل"] = np.where(br["نوع_الفرع"] == "إكسبريس", "لا", "نعم")
br["delivery_from"] = [date(2023, 1, 1) if c in ("الرياض", "جدة", "الدمام", "الخبر", "مكة المكرمة", "المدينة المنورة")
                       else date(2024, 3, 1) for c in br["المدينة"]]

# ------------------------------------------------------------------ calendar
RAMADAN = [(date(2023, 3, 23), date(2023, 4, 20)), (date(2024, 3, 11), date(2024, 4, 9)), (date(2025, 3, 1), date(2025, 3, 29))]
FITR = [date(2023, 4, 21), date(2024, 4, 10), date(2025, 3, 30)]
ADHA = [date(2023, 6, 28), date(2024, 6, 16), date(2025, 6, 6)]
SCHOOL = [date(2023, 8, 20), date(2024, 8, 18), date(2025, 8, 24)]
WHITE_FRIDAY = [date(2023, 11, 24), date(2024, 11, 29), date(2025, 11, 28)]

d = pd.Series(DAYS.date)
ramadan = np.zeros(ND, bool)
season = np.ones(ND)
for s, e in RAMADAN:
    m = (d >= s) & (d <= e)
    ramadan |= m.values
    season[m.values] *= 1.12
    season[((d >= s - timedelta(days=7)) & (d < s)).values] *= 1.38            # stock-up before Ramadan
    season[((d > e - timedelta(days=6)) & (d <= e)).values] *= 1.30            # last days before Eid
for x in FITR:
    season[((d >= x) & (d <= x + timedelta(days=2))).values] *= 0.55          # Eid days
for x in ADHA:
    season[((d >= x - timedelta(days=5)) & (d < x)).values] *= 1.28
    season[((d >= x) & (d <= x + timedelta(days=2))).values] *= 0.6
for x in SCHOOL:
    season[((d >= x - timedelta(days=8)) & (d < x)).values] *= 1.16
for y in (2023, 2024, 2025):
    season[((d >= date(y, 9, 20)) & (d <= date(y, 9, 24))).values] *= 1.22     # National Day
    season[(d == date(y, 2, 22)).values] *= 1.12                                # Founding Day
for x in WHITE_FRIDAY:
    season[((d >= x - timedelta(days=6)) & (d <= x + timedelta(days=3))).values] *= 1.30
dom = DAYS.day.values
salary = np.where(dom >= 27, 1.20, np.where(dom <= 3, 1.10, np.where((dom >= 20) & (dom <= 26), 0.92, 1.0)))
dow = DAYS.day_of_week.values  # Monday = 0
DOW_F = np.array([0.90, 0.92, 0.97, 1.18, 1.16, 1.02, 0.93])[dow]
t_years = (DAYS - pd.Timestamp(START)).days.values / 365.25
growth = 1.06 ** t_years
month = DAYS.month.values
summer = (month == 7) | (month == 8)
noise_day = rng.normal(1, 0.04, ND)

# branch x day expected orders
lam = np.outer(br["base"].values, season * salary * DOW_F * growth * noise_day)
city = br["المدينة"].values
for i in range(NB):
    if city[i] in ("الرياض", "بريدة", "عنيزة", "حائل", "الأحساء"):
        lam[i, summer] *= 0.86
    elif city[i] in ("الطائف", "أبها", "الباحة", "خميس مشيط"):
        lam[i, summer] *= 1.28
    elif city[i] == "جدة":
        lam[i, summer] *= 0.95
    op = br.loc[i, "تاريخ_الافتتاح"]
    if op > START:
        age = (DAYS - pd.Timestamp(op)).days.values
        lam[i] *= np.where(age < 0, 0, np.clip(0.45 + age / 180, 0, 1))
lam[competitor, d.values >= date(2024, 9, 1)] *= 0.72
lam[renov, (d.values >= date(2024, 7, 1)) & (d.values <= date(2024, 8, 31))] = 0
lam[star] *= np.clip(1.30 ** t_years, 1, None) / growth  # its own, faster growth
lam *= TARGET_ORDERS / lam.sum()
counts = rng.poisson(lam)
bi, di = np.nonzero(counts)
reps = counts[bi, di]
b_idx = np.repeat(bi, reps)
d_idx = np.repeat(di, reps)
N = len(b_idx)
print("orders", N)

# ------------------------------------------------------------------ order attributes
btype = br["نوع_الفرع"].values[b_idx]
is_ram = ramadan[d_idx]
yr = DAYS.year.values[d_idx]
tt = t_years[d_idx]
day_dow = dow[d_idx]

# channel
deliv_ok = (br["يوفر_التوصيل"].values[b_idx] == "نعم") & (DAYS.values[d_idx] >= pd.to_datetime(br["delivery_from"].values[b_idx]))
p_del = np.where(deliv_ok, 0.055 + 0.04 * tt + np.where(btype == "هايبر", 0.02, 0), 0)
p_pick = np.where(deliv_ok, 0.03 + 0.012 * tt, 0)
u = rng.random(N)
channel = np.where(u < p_del, "توصيل", np.where(u < p_del + p_pick, "استلام من الفرع", "داخل الفرع"))
online = channel != "داخل الفرع"

# time of day
H_NORMAL = np.array([.4, .1, 0, 0, 0, 0, 0, .2, 1.2, 2.2, 3.4, 4.6, 5.0, 4.4, 3.6, 3.8, 4.6, 5.6, 6.6, 7.8, 8.6, 8.2, 6.4, 3.2])
H_FRIDAY = H_NORMAL.copy(); H_FRIDAY[[11, 12]] = [1.0, 0.6]; H_FRIDAY[[16, 17, 18, 19, 20, 21]] *= 1.25
H_RAMADAN = np.array([5.0, 3.0, 1.2, .3, 0, 0, 0, 0, .3, .8, 1.4, 2.0, 2.4, 2.6, 3.0, 3.6, 4.0, 3.6, 1.0, .6, 3.8, 7.6, 9.0, 7.6])
hour = np.empty(N, int)
for mask, w in ((~is_ram & (day_dow != 4), H_NORMAL), (~is_ram & (day_dow == 4), H_FRIDAY), (is_ram, H_RAMADAN)):
    k = mask.sum()
    hour[mask] = rng.choice(24, k, p=w / w.sum())
minute = rng.integers(0, 60, N)
second = rng.integers(0, 60, N)
ts = DAYS.values[d_idx] + (hour * 3600 + minute * 60 + second).astype("timedelta64[s]")
# orders after midnight belong to the next calendar day only for hours 0-2 of the same shopping night: keep as is

# basket value
mean_val = np.select([btype == "هايبر", btype == "سوبر"], [138.0, 82.0], 33.0)
mean_val = mean_val * np.where(channel == "توصيل", 1.35, np.where(channel == "استلام من الفرع", 1.2, 1.0))
mean_val *= 1.025 ** tt                                     # prices
mean_val *= np.where(is_ram, 1.18, 1.0)
pre = np.zeros(ND)
for s, _ in RAMADAN:
    pre[((d >= s - timedelta(days=7)) & (d < s)).values] = 1
for x in FITR + ADHA:
    pre[((d >= x - timedelta(days=5)) & (d < x)).values] = 1
mean_val *= np.where(pre[d_idx] == 1, 1.25, 1.0)
mean_val *= np.where(DAYS.day.values[d_idx] >= 27, 1.12, 1.0)
sigma = 0.62
subtotal = np.round(rng.lognormal(np.log(mean_val) - sigma ** 2 / 2, sigma), 2)
subtotal = np.clip(subtotal, 3.5, None)

# departments: the largest part of the basket
DEPTS = ["المواد الغذائية", "الخضار والفواكه", "اللحوم والدواجن", "الألبان والأجبان", "المخبوزات", "المشروبات",
         "المجمدات", "المنظفات", "العناية الشخصية", "الأدوات المنزلية", "الإلكترونيات", "القرطاسية", "الحلويات والتمور"]
base_p = np.array([24, 14, 12, 10, 5, 7, 5, 7, 6, 3, 2, 1, 4], float)
dept = np.empty(N, object)
school = np.zeros(ND, bool)
for x in SCHOOL:
    school |= ((d >= x - timedelta(days=12)) & (d < x + timedelta(days=5))).values
wf = np.zeros(ND, bool)
for x in WHITE_FRIDAY:
    wf |= ((d >= x - timedelta(days=6)) & (d <= x + timedelta(days=3))).values
groups = {
    "normal": (~is_ram & ~school[d_idx] & ~wf[d_idx], base_p),
    "ramadan": (is_ram, base_p * np.array([1.6, 1, 1.2, 1.1, 1, 1.5, 1, .8, .7, .7, .5, .5, 2.6])),
    "school": (school[d_idx] & ~is_ram, base_p * np.array([1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1.5, 12, 1])),
    "white": (wf[d_idx] & ~is_ram, base_p * np.array([1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 9, 1, 1])),
}
for _, (mask, p) in groups.items():
    for t_ in ("هايبر", "سوبر", "إكسبريس"):
        m = mask & (btype == t_)
        q = p.copy()
        if t_ != "هايبر":
            q[[9, 10]] *= 0.15
        if t_ == "إكسبريس":
            q[[4, 5, 12]] *= 2.2; q[[2, 6]] *= 0.4
        dept[m] = rng.choice(DEPTS, m.sum(), p=q / q.sum())
big_ticket = np.isin(dept, ["الإلكترونيات", "الأدوات المنزلية"])
subtotal = np.where(big_ticket, np.round(subtotal * rng.uniform(1.5, 2.6, N), 2), subtotal)
items = np.maximum(1, np.round(subtotal / rng.lognormal(np.log(np.where(big_ticket, 45, 14.5)), 0.35))).astype(int)
pieces = items + rng.poisson(items * 0.45)

# loyalty customers
member_p = 0.42 + 0.06 * tt + np.where(online, 0.35, 0)
member = rng.random(N) < np.clip(member_p, 0, 0.97)
customer = np.full(N, None, object)
pool_size = (br["base"].values / br["base"].sum() * 320_000).astype(int) + 200
next_id = 100000
for i in range(NB):
    m = member & (b_idx == i)
    k = m.sum()
    if not k:
        continue
    ids = np.arange(next_id, next_id + pool_size[i])
    next_id += pool_size[i]
    w = 1 / np.arange(1, pool_size[i] + 1) ** 0.75
    customer[m] = [f"C{x}" for x in rng.choice(ids, k, p=w / w.sum())]

# promotions
promo = np.full(N, None, object)
p_promo = np.full(N, 0.07)
p_promo[is_ram] = 0.26
nd = np.zeros(ND, bool)
fd = np.zeros(ND, bool)
for y in (2023, 2024, 2025):
    nd |= ((d >= date(y, 9, 20)) & (d <= date(y, 9, 24))).values
    fd |= (d == date(y, 2, 22)).values
p_promo[nd[d_idx]] = 0.34
p_promo[wf[d_idx]] = 0.42
p_promo[fd[d_idx]] = 0.25
use = rng.random(N) < p_promo
code_ = np.select([is_ram, nd[d_idx], wf[d_idx], fd[d_idx]], ["RAMADAN", "NATIONALDAY", "WHITEFRIDAY", "FOUNDING"], "")
generic = rng.choice(["WEEKEND10", "RAYHAN5", "FRESH15", "WELCOME20"], N, p=[.4, .3, .2, .1])
code_ = np.where(code_ == "", generic, code_)
code_ = np.where((code_ == "WEEKEND10") & ~np.isin(day_dow, [3, 4]), "RAYHAN5", code_)
code_ = np.where((code_ == "WELCOME20") & ~online, "RAYHAN5", code_)
promo[use] = code_[use]
RATE = {"RAMADAN": 0.12, "NATIONALDAY": 0.15, "WHITEFRIDAY": 0.20, "FOUNDING": 0.10, "WEEKEND10": 0.10, "RAYHAN5": 0.05,
        "FRESH15": 0.15, "WELCOME20": 0.20}
CAP = {"WELCOME20": 50, "FRESH15": 30}
disc = np.zeros(N)
for c, r in RATE.items():
    m = promo == c
    disc[m] = np.minimum(subtotal[m] * r * rng.uniform(0.6, 1.0, m.sum()), CAP.get(c, 1e9))
disc = np.round(disc, 2)
taxable = np.round(subtotal - disc, 2)
vat = np.round(taxable * 0.15, 2)
fee = np.where(channel == "توصيل", np.where(taxable >= 200, 0.0, np.where(yr >= 2025, 16.95, 14.95)), 0.0)
total = np.round(taxable + vat + fee, 2)

# payment
p_cash = np.clip(0.18 - 0.035 * tt, 0.05, None)
p_apple = 0.08 + 0.04 * tt
p_tamara = np.where(online, 0.04 + 0.02 * tt, 0.01 + 0.01 * tt)
p_stc = np.full(N, 0.04)
p_visa = np.full(N, 0.12)
p_cash = np.where(online, 0.02, p_cash)
p_mada = 1 - p_cash - p_apple - p_tamara - p_stc - p_visa
P = np.stack([p_mada, p_visa, p_cash, p_apple, p_stc, p_tamara], 1)
cum = P.cumsum(1)
r = rng.random(N)[:, None]
pay_i = (r > cum).sum(1)
PAY = np.array(["مدى", "بطاقة ائتمانية", "نقداً", "Apple Pay", "STC Pay", "تمارا"])
pay = PAY[np.minimum(pay_i, 5)]

# status
u = rng.random(N)
status = np.where(channel == "داخل الفرع", np.where(u < 0.012, "مرتجع", "مكتمل"),
                  np.where(channel == "توصيل", np.where(u < 0.045, "ملغي", np.where(u < 0.065, "مرتجع", "مكتمل")),
                           np.where(u < 0.03, "ملغي", np.where(u < 0.04, "مرتجع", "مكتمل"))))
# delivery duration (minutes, delivered orders only)
dur = np.where(channel == "توصيل", np.round(rng.gamma(6, 9, N) + np.where(is_ram & (hour >= 20), 18, 0)
                                            + np.where(np.isin(city[b_idx], ["الرياض", "جدة"]), 8, 0)), np.nan)
dur = np.where((channel == "توصيل") & (status != "ملغي"), dur, np.nan)

df = pd.DataFrame({
    "تاريخ_ووقت_الطلب": pd.to_datetime(ts), "رمز_الفرع": br["رمز_الفرع"].values[b_idx], "اسم_الفرع": br["اسم_الفرع"].values[b_idx],
    "المدينة": city[b_idx], "القناة": channel, "رقم_العميل": customer, "عدد_الأصناف": items, "عدد_القطع": pieces,
    "القسم_الأكبر": dept, "المبلغ_قبل_الخصم": subtotal, "كود_الخصم": promo, "قيمة_الخصم": disc, "ضريبة_القيمة_المضافة": vat,
    "رسوم_التوصيل": fee, "الإجمالي": total, "طريقة_الدفع": pay, "حالة_الطلب": status, "مدة_التوصيل_دقيقة": dur,
})
df = df.sort_values("تاريخ_ووقت_الطلب", kind="stable").reset_index(drop=True)
df.insert(0, "رقم_الطلب", [f"RH-{i:08d}" for i in range(1, len(df) + 1)])


# ------------------------------------------------------------------ deliberate errors
err = {}
dup = rng.choice(len(df), 320, replace=False)
err["duplicates"] = sorted(df.loc[dup, "رقم_الطلب"].tolist())
bad_year = rng.choice(np.setdiff1d(np.arange(len(df)), dup), 45, replace=False)
err["year_2033"] = sorted(df.loc[bad_year, "رقم_الطلب"].tolist())
x100 = rng.choice(np.setdiff1d(np.arange(len(df)), np.r_[dup, bad_year]), 28, replace=False)
err["total_x100"] = sorted(df.loc[x100, "رقم_الطلب"].tolist())
blank_pay = rng.choice(np.setdiff1d(np.arange(len(df)), np.r_[dup, bad_year, x100]), 2600, replace=False)
err["blank_payment"] = len(blank_pay)
out = df.copy()
out["تاريخ_ووقت_الطلب"] = out["تاريخ_ووقت_الطلب"].dt.strftime("%Y-%m-%d %H:%M:%S")
out.loc[bad_year, "تاريخ_ووقت_الطلب"] = out.loc[bad_year, "تاريخ_ووقت_الطلب"].str.replace(r"^20\d\d", "2033", regex=True)
out.loc[x100, "الإجمالي"] = np.round(out.loc[x100, "الإجمالي"] * 100, 2)
out.loc[blank_pay, "طريقة_الدفع"] = None
out = pd.concat([out, out.loc[dup]]).sort_values("رقم_الطلب", kind="stable").reset_index(drop=True)

OUT.mkdir(exist_ok=True)
KEY.mkdir(exist_ok=True)
out.to_csv(OUT / "أسواق_الريحان_الطلبات.csv", index=False, encoding="utf-8-sig")
branches = br[["رمز_الفرع", "اسم_الفرع", "المدينة", "المنطقة", "الحي", "نوع_الفرع", "المساحة_م2", "عدد_الموظفين",
               "تاريخ_الافتتاح", "يوفر_التوصيل"]]
branches.to_csv(OUT / "أسواق_الريحان_الفروع.csv", index=False, encoding="utf-8-sig")
meta = {"errors": err, "competitor_branch": br.loc[competitor, "رمز_الفرع"], "weak_branch": br.loc[weak, "رمز_الفرع"],
        "renovated_branch": br.loc[renov, "رمز_الفرع"], "star_branch": br.loc[star, "رمز_الفرع"],
        "new_branches": br.loc[new_codes, "رمز_الفرع"].tolist()}
(KEY / "_planted.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
print("rows written", len(out), "branches", len(branches))
