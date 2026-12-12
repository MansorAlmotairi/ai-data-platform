"""Products file for the «أسواق الريحان» trial: price, cost, demand, stock on hand and supplier lead time.

One row per product, so the file stays small. Yearly quantities follow each department's 2025 sales in the orders
file. Stock situations are planted (about to run out, overstock, no demand); what was planted goes to the answer
folder («لا ترفع») only, never to the platform.

Run:  ../.venv/Scripts/python scripts/make_trial_products.py
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "trial_files"
KEY = OUT / "الإجابات_لا_ترفع"
ORDERS = OUT / "أسواق_الريحان_الطلبات.csv"
rng = np.random.default_rng(20251231)

# department -> (products, price range SAR, margin range, supplier lead time days, suppliers)
CATALOG = {
    "المواد الغذائية": (["أرز بسمتي 5 كجم", "أرز مزة 10 كجم", "سكر أبيض 2 كجم", "دقيق أبيض 1 كجم", "زيت دوار الشمس 1.5 لتر",
                         "زيت زيتون بكر 1 لتر", "معكرونة سباغيتي 450 جم", "عدس أحمر 1 كجم", "حمص حب 1 كجم", "فول مدمس معلب 400 جم",
                         "تونة قطع 185 جم", "صلصة طماطم 400 جم", "ملح طعام 700 جم", "شاي أسود 100 كيس", "قهوة عربية 500 جم",
                         "هيل حب 250 جم", "حليب بودرة 2.25 كجم", "شوفان 500 جم", "عسل سدر 500 جم", "مكرونة شعيرية 400 جم"],
                        (4, 95), (0.14, 0.26), (7, 14), ["شركة الوطنية للأغذية", "مؤسسة الحبوب الذهبية", "شركة المراعي الجافة"]),
    "الخضار والفواكه": (["طماطم محلية 1 كجم", "بطاطس 2 كجم", "بصل أحمر 1 كجم", "خيار 1 كجم", "موز إكوادور 1 كجم",
                         "تفاح أحمر 1 كجم", "برتقال عصير 2 كجم", "ليمون 500 جم", "جزر 1 كجم", "فلفل رومي ملون 500 جم",
                         "خس روماني حبة", "بقدونس حزمة", "عنب أحمر 1 كجم", "مانجو 1 كجم", "بطيخ حبة", "كوسا 1 كجم"],
                        (2, 18), (0.22, 0.38), (2, 3), ["مزارع القصيم", "سوق الخضار المركزي"]),
    "اللحوم والدواجن": (["دجاج كامل طازج 1 كجم", "صدور دجاج 1 كجم", "أفخاذ دجاج 1 كجم", "لحم غنم نعيمي 1 كجم",
                         "لحم عجل مفروم 500 جم", "ستيك لحم 500 جم", "كبدة دجاج 500 جم", "نقانق دجاج 400 جم",
                         "سمك هامور 1 كجم", "روبيان وسط 1 كجم", "برجر لحم 8 حبات", "لحم حاشي 1 كجم"],
                        (12, 95), (0.12, 0.24), (2, 4), ["شركة الدواجن الوطنية", "مسالخ الرياض", "أسماك الخليج"]),
    "الألبان والأجبان": (["حليب طازج 2 لتر", "حليب طازج 1 لتر", "لبن 2 لتر", "زبادي 1 كجم", "لبنة 400 جم", "جبنة شيدر شرائح 400 جم",
                          "جبنة بيضاء 500 جم", "جبنة كريمي 500 جم", "زبدة 400 جم", "قشطة 170 جم", "بيض 30 حبة",
                          "حليب نكهة فراولة 6 علب", "جبنة موزاريلا 400 جم", "روب 1 كجم"],
                         (3, 32), (0.14, 0.24), (2, 4), ["المراعي", "نادك", "الصافي"]),
    "المشروبات": (["مياه معدنية 40 عبوة", "مياه 1.5 لتر 6 عبوات", "عصير برتقال 1 لتر", "عصير تفاح 1 لتر", "مشروب غازي 6 علب",
                   "مشروب غازي دايت 6 علب", "مشروب طاقة 250 مل", "شاي مثلج 1.5 لتر", "عصير مانجو 1 لتر", "مياه فوارة 6 عبوات",
                   "قهوة باردة جاهزة 4 علب", "شراب توت 710 مل"],
                  (2, 28), (0.18, 0.32), (5, 10), ["شركة المياه الصحية", "مصنع العصائر الحديثة", "موزع المشروبات"]),
    "المجمدات": (["خضار مشكلة مجمدة 900 جم", "بطاطس مقلية مجمدة 2.5 كجم", "بازلاء مجمدة 900 جم", "سمبوسة مجمدة 40 حبة",
                  "دجاج مجمد 1 كجم", "آيس كريم 2 لتر", "بيتزا مجمدة", "عجينة سمبوسة 500 جم", "ملوخية مجمدة 400 جم",
                  "ناجتس دجاج 750 جم"],
                 (6, 45), (0.18, 0.30), (7, 14), ["شركة التبريد المتحدة", "أغذية الشرق المجمدة"]),
    "المنظفات": (["مسحوق غسيل 6 كجم", "سائل غسيل 3 لتر", "منعم أقمشة 3 لتر", "سائل جلي 1.5 لتر", "معطر أرضيات 3 لتر",
                  "مبيض 3.78 لتر", "مناديل مطبخ 6 لفات", "مناديل وجه 5 علب", "ورق حمام 20 لفة", "أكياس قمامة 50 كيس",
                  "منظف زجاج 750 مل", "أقراص غسالة صحون 40 قرص"],
                 (6, 65), (0.20, 0.32), (10, 21), ["شركة المنظفات العربية", "موزع المنتجات الورقية"]),
    "العناية الشخصية": (["شامبو 600 مل", "بلسم 400 مل", "صابون 6 قطع", "معجون أسنان 100 مل", "فرشاة أسنان", "مزيل عرق",
                         "كريم مرطب 400 مل", "شفرات حلاقة 4 حبات", "حفاضات أطفال مقاس 4", "مناديل مبللة 3 علب",
                         "غسول يدين 500 مل", "فوط صحية"],
                        (6, 75), (0.24, 0.40), (10, 21), ["شركة العناية الشخصية", "موزع منتجات الأطفال"]),
    "المخبوزات": (["خبز أبيض شرائح", "خبز بر شرائح", "صامولي 6 حبات", "تميس", "كرواسون 6 حبات", "كعك بالسمسم 6 حبات",
                   "خبز عربي 5 أرغفة", "توست بالحليب"],
                  (2, 14), (0.22, 0.36), (1, 2), ["مخابز الريحان المركزية", "مخبز الأصالة"]),
    "الحلويات والتمور": (["تمر سكري 1 كجم", "تمر خلاص 1 كجم", "تمر مجدول 1 كجم", "معمول تمر 500 جم", "شوكولاتة حليب 100 جم",
                          "بسكويت شاي 12 حبة", "رقائق بطاطس 170 جم", "مكسرات مشكلة 500 جم", "حلاوة طحينية 500 جم",
                          "علكة 10 أصابع", "كيك شوكولاتة"],
                         (2, 60), (0.22, 0.38), (5, 14), ["مصنع تمور القصيم", "شركة الحلويات الحديثة"]),
    "الأدوات المنزلية": (["طقم أواني طبخ", "مقلاة غير لاصقة 28 سم", "حافظة طعام 3 قطع", "طقم كاسات 6 حبات", "سلة غسيل",
                          "مكنسة يدوية", "ممسحة أرضيات", "علاقة ملابس 10 حبات"],
                         (12, 260), (0.28, 0.45), (14, 21), ["موزع الأدوات المنزلية"]),
    "الإلكترونيات": (["سماعات لاسلكية", "شاحن سريع 25 واط", "كابل شحن 1 متر", "بطاريات قلوية 8 حبات", "مكواة بخار",
                      "غلاية كهربائية", "خلاط كهربائي", "لمبة ليد 12 واط"],
                     (8, 320), (0.16, 0.30), (21, 30), ["شركة الإلكترونيات الذكية"]),
    "القرطاسية": (["دفتر 100 ورقة", "أقلام حبر جاف 10 حبات", "أقلام رصاص 12 حبة", "ألوان خشبية 24 لون", "حقيبة مدرسية",
                   "مقلمة", "ممحاة وبراية", "ورق تصوير A4 500 ورقة"],
                  (3, 120), (0.26, 0.42), (14, 21), ["مكتبة الجامعة للتوزيع"]),
}


def dept_sales() -> dict[str, float]:
    """2025 sales (before discount, completed orders) per department, from the orders file."""
    q = f"""SELECT "القسم_الأكبر", sum("المبلغ_قبل_الخصم") FROM read_csv_auto('{ORDERS.as_posix()}', all_varchar=true)
            WHERE "حالة_الطلب" = 'مكتمل' AND "تاريخ_ووقت_الطلب" BETWEEN '2025-01-01' AND '2025-12-31 23:59:59'
            GROUP BY 1"""
    con = duckdb.connect()
    return {k: float(v) for k, v in con.execute(q.replace('sum("المبلغ_قبل_الخصم")',
                                                          'sum(TRY_CAST("المبلغ_قبل_الخصم" AS DOUBLE))')).fetchall()}


def main() -> None:
    sales = dept_sales()
    rows = []
    for dept, (names, (plo, phi), (mlo, mhi), (llo, lhi), suppliers) in CATALOG.items():
        n = len(names)
        price = np.round(np.exp(rng.uniform(np.log(plo), np.log(phi), n)), 2)
        weight = rng.pareto(1.4, n) + 0.3                   # a few products sell most
        revenue = sales.get(dept, 0) * weight / weight.sum()
        yearly = np.maximum(12, np.round(revenue / price)).astype(int)
        margin = rng.uniform(mlo, mhi, n)
        for i, nm in enumerate(names):
            lead = int(rng.integers(llo, lhi + 1))
            rows.append({"القسم": dept, "اسم_المنتج": nm, "المورد": suppliers[i % len(suppliers)], "سعر_البيع": price[i],
                         "تكلفة_الوحدة": round(price[i] * (1 - margin[i]), 2), "yearly": int(yearly[i]), "lead": lead})
    df = pd.DataFrame(rows)
    df.insert(0, "رمز_المنتج", [f"PR-{i:04d}" for i in range(1001, 1001 + len(df))])
    base_week = df["yearly"] / 52
    recent = base_week * rng.normal(1.0, 0.08, len(df)).clip(0.8, 1.2)
    # normal stock: comfortably above the reorder point (lead time + 20% + two weeks to review)
    cover = np.maximum(df["lead"] * 1.2 + 20, rng.uniform(40, 110, len(df)))

    fast = df["yearly"] >= df["yearly"].quantile(0.4)    # plant on products that sell, so the alerts matter
    pick = rng.permutation(df.index[fast].to_numpy())
    # reorder window: stock lasts between the lead time and the lead time + safety margin (max(4 days, 20%)),
    # the moment a good system tells you to order. None is planted past it: that is what early alerts prevent.
    plan = {"order_now": pick[:10], "demand_jump": pick[:3]}
    slow = rng.permutation(df.index[~fast].to_numpy())
    plan["overstock"], plan["no_demand"] = slow[:8], slow[8:11]
    recent[plan["demand_jump"]] = base_week[plan["demand_jump"]] * rng.uniform(1.6, 2.1, 3)   # demand jumped lately
    lead = df["lead"].astype(float)
    buf = np.maximum(4, lead * 0.2)
    cover[plan["order_now"]] = lead[plan["order_now"]] + buf[plan["order_now"]] * rng.uniform(0.25, 0.9, 10)
    cover[plan["overstock"]] = rng.uniform(220, 400, 8)
    daily = recent / 7
    stock = np.round(daily * cover).astype(int)
    recent[plan["no_demand"]] = 0
    stock[plan["no_demand"]] = rng.integers(40, 160, 3)

    df["الكمية_المباعة_آخر_12_شهر"] = df.pop("yearly")
    df["متوسط_المبيعات_الأسبوعية_آخر_4_أسابيع"] = np.round(recent, 1)
    df["المخزون_الحالي"] = stock
    df["مدة_التوريد_بالأيام"] = df.pop("lead")
    df.to_csv(OUT / "أسواق_الريحان_المنتجات.csv", index=False, encoding="utf-8-sig")

    # what was planted, as the platform should compute it (rounded rates), for checking offline only
    key = {}
    for k, idx in plan.items():
        sub = df.loc[idx]
        d = sub["متوسط_المبيعات_الأسبوعية_آخر_4_أسابيع"] / 7
        key[k] = [{"رمز": r["رمز_المنتج"], "المنتج": r["اسم_المنتج"], "المخزون": int(r["المخزون_الحالي"]),
                   "يكفي_يوم": round(float(r["المخزون_الحالي"] / dd), 1) if dd else None,
                   "التوريد_يوم": int(r["مدة_التوريد_بالأيام"])} for (_, r), dd in zip(sub.iterrows(), d)]
    KEY.mkdir(exist_ok=True)
    (KEY / "_planted_products.json").write_text(json.dumps(key, ensure_ascii=False, indent=2), encoding="utf-8")
    print("products", len(df))


if __name__ == "__main__":
    main()
