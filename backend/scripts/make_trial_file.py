"""A fresh trial workbook for a hands-on test, plus its answer key (expected results).

Coffee & bakery chain, 2 years, 2 sheets (sales lines + stock), with deliberate errors and planted
opportunities. The answer key is computed independently with pandas, following the platform's policy
(rows with critical errors and duplicate copies are left out; warnings are kept).

    python scripts/make_trial_file.py
Writes to <project>/trial_files/.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "trial_files"
rng = np.random.default_rng(2026)

PRODUCTS = [  # name, category, price, cost, popularity
    ("لاتيه", "مشروبات ساخنة", 18.0, 6.5, 10), ("كابتشينو", "مشروبات ساخنة", 17.0, 6.0, 7),
    ("قهوة عربية", "مشروبات ساخنة", 12.0, 3.5, 6), ("شاي كرك", "مشروبات ساخنة", 8.0, 2.0, 8),
    ("آيس لاتيه", "مشروبات باردة", 20.0, 7.0, 7), ("موهيتو", "مشروبات باردة", 19.0, 6.0, 4),
    ("عصير برتقال طازج", "مشروبات باردة", 16.0, 7.5, 4), ("كرواسون زبدة", "مخبوزات", 9.0, 3.5, 7),
    ("كرواسون جبن", "مخبوزات", 11.0, 4.5, 5), ("دونات", "مخبوزات", 7.0, 2.5, 5),
    ("كيكة الشوكولاتة", "حلويات", 14.0, 15.0, 4),   # planted: sold below cost
    ("تشيز كيك", "حلويات", 22.0, 9.0, 3), ("سندويش حلوم", "مأكولات", 21.0, 8.0, 4),
    ("سندويش دجاج", "مأكولات", 24.0, 10.0, 4), ("قهوة مختصة 250 جم", "منتجات للبيع", 55.0, 30.0, 3),
    ("كوب حراري", "منتجات للبيع", 45.0, 18.0, 1),
]
BRANCHES = [("الرياض - العليا", 1.35), ("جدة - التحلية", 1.1), ("الدمام - الشاطئ", 0.8), ("الخبر - الكورنيش", 0.75)]
PAY = ["مدى", "Apple Pay", "بطاقة ائتمانية", "نقدي"]
HOURS = list(range(7, 24))
HOUR_W = np.array([6, 9, 7, 4, 3, 3, 4, 3, 3, 3, 4, 5, 6, 8, 8, 6, 3], float)   # peaks 08:00 and 20:00-21:00
DAY_W = {0: 1.0, 1: 0.95, 2: 0.95, 3: 1.05, 4: 1.35, 5: 1.3, 6: 1.0}            # Fri/Sat busiest (Mon=0)


def build():
    names = [p[0] for p in PRODUCTS]
    w = np.array([p[4] for p in PRODUCTS], float)
    info = {p[0]: p for p in PRODUCTS}
    days = [datetime(2024, 1, 1) + timedelta(days=i) for i in range(731)]
    day_p = np.array([DAY_W[d.weekday()] * (1 + 0.25 * (d.year - 2024) + 0.1 * np.sin(d.month / 12 * 6.28)) for d in days])
    rows, line, inv = [], 0, 0
    for _ in range(16000):
        inv += 1
        d = days[int(rng.choice(len(days), p=day_p / day_p.sum()))]
        when = d.replace(hour=int(rng.choice(HOURS, p=HOUR_W / HOUR_W.sum())), minute=int(rng.integers(60)))
        br = BRANCHES[int(rng.choice(4, p=np.array([b[1] for b in BRANCHES]) / sum(b[1] for b in BRANCHES)))][0]
        basket = list(rng.choice(names, size=int(rng.choice([1, 1, 2, 2, 3])), replace=False, p=w / w.sum()))
        if "لاتيه" in basket and "كرواسون زبدة" not in basket and rng.random() < 0.55:
            basket.append("كرواسون زبدة")   # planted: latte + butter croissant go together
        pay = PAY[int(rng.choice(4, p=[.5, .25, .15, .1]))]
        for p in basket:
            line += 1
            _, cat, price, cost, _ = info[p]
            q = int(rng.choice([1, 1, 1, 2, 2, 3]))
            rows.append({"رقم_السطر": f"S{line:06d}", "رقم_الفاتورة": f"INV-{inv:05d}", "التاريخ_والوقت": when,
                         "الفرع": br, "المنتج": p, "الفئة": cat, "الكمية": q, "سعر_الوحدة": price,
                         "تكلفة_الوحدة": cost, "الإجمالي": round(q * price, 2), "طريقة_الدفع": pay})
    df = pd.DataFrame(rows)

    # ---------------------------------------------------------------- deliberate errors
    errors = []
    free = set(range(len(df)))

    def take(k):
        picks = sorted(int(x) for x in rng.choice(sorted(free), size=k, replace=False))
        free.difference_update(picks)
        return picks

    for c in ("الكمية", "الإجمالي", "الفرع", "التاريخ_والوقت"):
        df[c] = df[c].astype(object)
    r = take(12)
    df.loc[r, "الكمية"] = -df.loc[r, "الكمية"]
    df.loc[r, "الإجمالي"] = -df.loc[r, "الإجمالي"]
    errors.append(("كمية سالبة (والإجمالي سالب)", "الكمية", r, "حرج - يُستبعد السطر"))
    r = take(15)
    df.loc[r, "الإجمالي"] = df.loc[r, "الإجمالي"] + 50
    errors.append(("الإجمالي لا يساوي الكمية × السعر (+50)", "الإجمالي", r, "حرج - يُستبعد السطر"))
    r = take(8)
    for i in r:
        df.at[i, "التاريخ_والوقت"] = df.at[i, "التاريخ_والوقت"].replace(year=2031)
    errors.append(("تاريخ في المستقبل (2031)", "التاريخ_والوقت", r, "حرج - يُستبعد السطر"))
    r = take(6)
    df.loc[r, "الكمية"] = "غير معروف"
    errors.append(("نص بدل رقم في الكمية", "الكمية", r, "حرج - يُستبعد السطر"))
    r = take(20)
    df.loc[r, "الفرع"] = None
    errors.append(("الفرع فارغ", "الفرع", r, "تنبيه - يبقى السطر"))
    r = take(25)
    dups = df.iloc[r].copy()
    df = pd.concat([df, dups], ignore_index=True)    # exact copies with the same line number
    errors.append(("سطر مكرر بنفس رقم السطر", None, list(range(len(df) - 25, len(df))), "حرج - تُستبعد النسخة الزائدة"))

    # ---------------------------------------------------------------- stock sheet
    stock = pd.DataFrame({"المنتج": names, "الكمية_المتوفرة": [
        8 if n == "قهوة مختصة 250 جم" else int(rng.integers(400, 1500)) for n in names]})  # planted: almost out

    critical = set()
    for _, _, r, sev in errors:
        if sev.startswith("حرج"):
            critical |= set(r)
    clean = df.drop(index=sorted(critical)).copy()
    clean["الكمية"] = pd.to_numeric(clean["الكمية"])
    clean["الإجمالي"] = pd.to_numeric(clean["الإجمالي"])
    clean["t"] = pd.to_datetime(clean["التاريخ_والوقت"])
    return df, stock, clean, errors


def answers(clean: pd.DataFrame, stock: pd.DataFrame) -> list[dict]:
    c = clean
    y = c["t"].dt.year
    profit = c["الإجمالي"] - c["الكمية"] * c["تكلفة_الوحدة"]
    by_prod = c.groupby("المنتج")["الإجمالي"].sum().sort_values(ascending=False)
    br25 = c[y == 2025].groupby("الفرع")["الإجمالي"].sum().sort_values()
    hours = c.drop_duplicates("رقم_الفاتورة").groupby(c["t"].dt.hour).size().sort_values(ascending=False)
    wd_names = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    wd = c.groupby(c["t"].dt.weekday)["الإجمالي"].sum().sort_values(ascending=False)
    m = (c.groupby(["المنتج"]).apply(lambda g: (g["الإجمالي"] - g["الكمية"] * g["تكلفة_الوحدة"]).sum() / g["الإجمالي"].sum() * 100))
    orders = c.groupby("رقم_الفاتورة")["المنتج"].apply(set)
    both = sum(1 for s in orders if {"لاتيه", "كرواسون زبدة"} <= s)
    with_latte = sum(1 for s in orders if "لاتيه" in s)
    monthly = c.groupby(c["t"].dt.strftime("%Y-%m"))["الإجمالي"].sum()
    last90 = c[c["t"] > c["t"].max() - pd.Timedelta(days=90)]
    beans_daily = last90[last90["المنتج"] == "قهوة مختصة 250 جم"]["الكمية"].sum() / 90
    f = lambda v, d=2: f"{v:,.{d}f}"  # noqa: E731
    q1 = c[(y == 2025) & (c["t"].dt.quarter == 1)]["الإجمالي"].sum()
    return [
        {"q": "كم إجمالي المبيعات في 2025؟", "a": f(c[y == 2025]["الإجمالي"].sum()) + " ريال"},
        {"q": "كم مبيعات الربع الأول من 2025؟", "a": f(q1) + " ريال"},
        {"q": "قارن مبيعات 2025 بمبيعات 2024", "a": f"2024: {f(c[y == 2024]['الإجمالي'].sum())} — 2025: {f(c[y == 2025]['الإجمالي'].sum())} "
         f"(نمو {((c[y == 2025]['الإجمالي'].sum() / c[y == 2024]['الإجمالي'].sum()) - 1) * 100:+.1f}%)"},
        {"q": "ما أكثر منتج مبيعاً من حيث الإيراد؟", "a": f"{by_prod.index[0]} ({f(by_prod.iloc[0])} ريال)"},
        {"q": "ما أقل فرع مبيعاً في 2025؟", "a": f"{br25.index[0]} ({f(br25.iloc[0])} ريال)"},
        {"q": "كم عدد الفواتير في مارس 2025؟", "a": f"{c[(y == 2025) & (c['t'].dt.month == 3)]['رقم_الفاتورة'].nunique():,} فاتورة"},
        {"q": "ما متوسط قيمة الفاتورة؟", "a": f(c["الإجمالي"].sum() / c["رقم_الفاتورة"].nunique()) + " ريال"},
        {"q": "كم عدد أكواب اللاتيه المباعة في 2025؟", "a": f"{int(c[(y == 2025) & (c['المنتج'] == 'لاتيه')]['الكمية'].sum()):,} كوب"},
        {"q": "ما هامش الربح الإجمالي؟", "a": f"{profit.sum() / c['الإجمالي'].sum() * 100:.1f}% (الربح {f(profit.sum())} ريال)"},
        {"q": "What is the busiest hour of the day by number of invoices?", "a": f"{hours.index[0]}:00 ({hours.iloc[0]:,} invoices); then {hours.index[1]}:00"},
        {"q": "أي يوم في الأسبوع الأعلى مبيعاً؟", "a": f"{wd_names[wd.index[0]]} ثم {wd_names[wd.index[1]]}"},
        {"q": "هل هناك منتج يُباع بخسارة؟", "a": f"نعم: كيكة الشوكولاتة (هامش {m['كيكة الشوكولاتة']:.1f}%؛ السعر 14 والتكلفة 15). "
         f"السعر اللازم لهامش 15% = {15 / 0.85:.2f} ريال"},
        {"q": "ما المنتجات التي تُشترى معاً؟", "a": f"لاتيه + كرواسون زبدة: اجتمعا في {both:,} فاتورة، أي {both / with_latte * 100:.0f}% من فواتير اللاتيه"},
        {"q": "ما المنتجات التي يجب أن أطلبها الآن؟", "a": f"قهوة مختصة 250 جم: المتوفر 8 فقط، والبيع اليومي نحو {beans_daily:.1f} → تكفي نحو "
         f"{8 / beans_daily:.1f} يوم (مدة التوريد الافتراضية 7 أيام)"},
        {"q": "اقترح عرضاً لمدة 3 أيام مع الحفاظ على هامش 15%", "a": "عرض بسعر وخصم محددين، فوق الحد الأدنى للهامش، مع الأيام الأهدأ ونقطة التعادل "
         "والسيناريوهات (لا يوجد رقم واحد صحيح؛ تحقق أن الهامش ≥ 15% وأن الحسابات متسقة)"},
        {"q": "اقترح عرضاً على لاتيه مع كرواسون زبدة بسعر 22 ريال لمدة 3 أيام بهامش 15%",
         "a": f"السعر العادي 27، التكلفة 10؛ عند 22 ريالاً الهامش {(22 - 10) / 22 * 100:.1f}% (فوق 15%)، "
              f"والزيادة اللازمة في الكمية ليربح العرض = {((27 - 10) / (22 - 10) - 1) * 100:.1f}%"},
        {"q": "توقع المبيعات للشهر القادم", "a": f"توقع لشهر 2026-01 مع نطاق ودقة النموذج (آخر 3 أشهر فعلية: "
         f"{', '.join(f(v, 0) for v in monthly.iloc[-3:])} ريال؛ المتوقع قريب منها)"},
        {"q": "كم عدد العملاء؟", "a": "لا يوجد عمود للعملاء في الملف؛ يجب أن يقول النظام إنه لا يستطيع الإجابة (لا يخترع رقماً)"},
        {"q": "ما المبيعات حسب الفرع في 2025؟", "a": " / ".join(f"{k}: {f(v)}" for k, v in br25.sort_values(ascending=False).items())
         + " (والفرع الفارغ مستبعد من الترتيب)"},
    ]


def main():
    OUT.mkdir(exist_ok=True)
    df, stock, clean, errors = build()
    path = OUT / "مقهى_ومخبز_تجربة.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        df.to_excel(xw, sheet_name="المبيعات", index=False)
        stock.to_excel(xw, sheet_name="المخزون", index=False)
    qa = answers(clean, stock)
    key = OUT / "الإجابات_المتوقعة.md"
    lines = ["# الإجابات المتوقعة لملف «مقهى_ومخبز_تجربة.xlsx»", "",
             "لا ترفع هذا الملف إلى المنصة؛ هو مفتاح التصحيح فقط.", "",
             f"- عدد الأسطر في ورقة المبيعات: {len(df):,}", f"- الأسطر التي يجب أن تبقى بعد التنظيف: {len(clean):,}", "",
             "## الأخطاء المقصودة التي يجب أن يكتشفها النظام", "", "| الخطأ | العمود | العدد | المعالجة الصحيحة |", "|---|---|---|---|"]
    lines += [f"| {e[0]} | {e[1] or '—'} | {len(e[2])} | {e[3]} |" for e in errors]
    lines += ["", "## الأسئلة والنتائج المتوقعة", "", "| # | السؤال | النتيجة المتوقعة |", "|---|---|---|"]
    lines += [f"| {i} | {x['q']} | {x['a']} |" for i, x in enumerate(qa, 1)]
    lines += ["", "## ما يجب أن يظهر في صفحة «المستشار»", "",
              "- كيكة الشوكولاتة تُباع بخسارة، مع السعر اللازم للهامش المستهدف.",
              "- لاتيه + كرواسون زبدة يُشتريان معاً.",
              "- قهوة مختصة 250 جم تحتاج طلب شراء الآن.",
              "- أوقات الذروة: الصباح الباكر والمساء، والجمعة والسبت الأعلى.",
              "- عرض مقترح بسعر يحافظ على الهامش، مع نقطة التعادل والسيناريوهات."]
    key.write_text("\n".join(lines), encoding="utf-8")
    (OUT / "answers.json").write_text(json.dumps(qa, ensure_ascii=False, indent=1), encoding="utf-8")
    print(path, len(df), "rows;", len(clean), "clean")
    print(key)


if __name__ == "__main__":
    main()
