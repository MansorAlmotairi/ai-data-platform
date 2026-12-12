"""Twelve benchmark domains. Each function writes its file(s) and returns a Dataset with the truth.

All data is fictional and deterministic (seeded). Expected values are computed with plain pandas on
`ds.clean(table)` (critical-error rows and duplicate copies removed, warnings kept).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from benchmark.core import Dataset, Errors, Table, days, write_csv, write_xlsx


def num(s):
    return pd.to_numeric(s, errors="coerce")


def dt(s):
    return pd.to_datetime(s, errors="coerce")


def nn(d: dict) -> dict:
    """groups without the 'unspecified' (missing) key"""
    return {k: v for k, v in d.items() if k is not None and not (isinstance(k, float) and np.isnan(k))}


# =============================================================== 1 supermarket


def supermarket(out: Path, rng) -> Dataset:
    ds = Dataset("supermarket", ["retail"], "ar", notes="multi-line invoices, product names with digits, co-purchases")
    ds.rule_cols = {"supermarket_ar": {"الكمية", "سعر_الوحدة", "الإجمالي"}}
    P = [  # name, category, price, cost, weight (popularity)
        ("أرز بسمتي 5 كيلو", "مواد غذائية", 42.0, 33.5, 6), ("أرز مزة 10 كيلو", "مواد غذائية", 79.0, 64.0, 2),
        ("زيت دوار الشمس 1.5 لتر", "مواد غذائية", 18.5, 14.2, 5), ("سكر 2 كيلو", "مواد غذائية", 9.75, 7.4, 5),
        ("شاي 100 كيس", "مشروبات", 14.0, 10.1, 5), ("قهوة عربية 500 جم", "مشروبات", 38.0, 27.0, 3),
        ("معكرونة 500 جم", "مواد غذائية", 4.5, 3.0, 6), ("صلصة طماطم 400 جم", "معلبات", 3.25, 2.1, 5),
        ("تونة 185 جم", "معلبات", 7.5, 5.3, 5), ("حليب طويل الأجل 1 لتر", "ألبان", 6.25, 4.6, 8),
        ("لبن 2 لتر", "ألبان", 9.5, 7.1, 6), ("جبنة شرائح", "ألبان", 12.0, 8.2, 4), ("بيض 30 حبة", "ألبان", 19.0, 15.3, 5),
        ("خبز صامولي", "مخبوزات", 2.0, 1.2, 9), ("تمر سكري 1 كيلو", "مواد غذائية", 32.0, 22.0, 3),
        ("دجاج مجمد 1 كيلو", "لحوم", 17.0, 13.4, 5), ("لحم غنم 1 كيلو", "لحوم", 64.0, 52.0, 2),
        ("قدر طبخ 24 سم", "أدوات منزلية", 45.0, 28.0, 0.6), ("مقلاة 28 سم", "أدوات منزلية", 39.0, 24.0, 0.5),
        ("منظف أطباق 1 لتر", "منظفات", 8.75, 5.9, 4), ("مسحوق غسيل 3 كيلو", "منظفات", 29.0, 21.5, 3),
        ("مناديل 5 علب", "منظفات", 15.0, 10.5, 4), ("مياه 12 عبوة", "مشروبات", 11.0, 7.8, 7),
        ("عصير برتقال 1 لتر", "مشروبات", 7.0, 7.4, 4),  # planted: sold below cost
    ]
    with_ = {"أرز بسمتي 5 كيلو": ("زيت دوار الشمس 1.5 لتر", 0.55), "شاي 100 كيس": ("سكر 2 كيلو", 0.6),
             "معكرونة 500 جم": ("صلصة طماطم 400 جم", 0.6), "قدر طبخ 24 سم": ("أرز بسمتي 5 كيلو", 0.4)}
    names = [p[0] for p in P]
    w = np.array([p[4] for p in P], float)
    info = {p[0]: p for p in P}
    branches = ["فرع العليا", "فرع النسيم", "فرع الروضة"]
    pays = ["مدى", "نقدي", "بطاقة ائتمانية", "Apple Pay"]
    rows, line = [], 0
    dates = days(date(2024, 7, 1), date(2025, 12, 31))
    for inv in range(1, 9001):
        d = dates[int(rng.integers(len(dates)))]
        when = datetime(d.year, d.month, d.day, int(rng.integers(8, 23)), int(rng.integers(60)))
        br, pay = branches[int(rng.integers(3))], pays[int(rng.choice(4, p=[.5, .2, .2, .1]))]
        basket = list(rng.choice(names, size=int(rng.integers(1, 6)), replace=False, p=w / w.sum()))
        for b in list(basket):
            if b in with_ and rng.random() < with_[b][1] and with_[b][0] not in basket:
                basket.append(with_[b][0])
        for prod in basket:
            line += 1
            _, cat, price, cost, _ = info[prod]
            q = int(rng.integers(1, 4))
            rows.append({"رقم_السطر": f"L{line:06d}", "رقم_الفاتورة": f"F-{inv:05d}", "التاريخ": when, "الفرع": br,
                         "المنتج": prod, "الفئة": cat, "الكمية": q, "سعر_الوحدة": price, "تكلفة_الوحدة": cost,
                         "الإجمالي": round(q * price, 2), "طريقة_الدفع": pay})
    df = pd.DataFrame(rows)
    t = Table("supermarket_ar", df, "رقم_السطر")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.negative("الكمية", 10, also="الإجمالي")
    e.mismatch("الإجمالي", 15)
    e.outlier("سعر_الوحدة", 6)
    e.future("التاريخ", 8)
    e.text("الكمية", 5)
    e.missing("الفرع", 20)
    e.duplicates(20)
    path = out / "supermarket_ar.csv"
    write_csv(t.df, path, encoding="utf-8-sig", date_cols=["التاريخ"], date_style="dt")
    ds.files.append(path)

    c = ds.clean(t.name)
    c["q"], c["tot"], c["cost"] = num(c["الكمية"]), num(c["الإجمالي"]), num(c["تكلفة_الوحدة"])
    c["d"] = dt(c["التاريخ"])
    ds.expect_advice("margins", "عصير برتقال 1 لتر")
    ds.expect_advice("baskets", "شاي 100 كيس", "سكر 2 كيلو")
    ds.expect_advice("offer")
    ds.ask("اقترح عرضاً لمدة 3 أيام مع الحفاظ على هامش ربح 15%", ("advice", "offer"))
    ds.ask("اقترح عرضاً على أرز بسمتي 5 كيلو مع قدر طبخ 24 سم بسعر 70 ريال لمدة 3 أيام بهامش 15%", ("advice", "offer", "تحت"))
    ds.fact("total revenue", c["tot"].sum(), "currency")
    ds.fact("gross profit", (c["tot"] - c["q"] * c["cost"]).sum(), "currency")
    ds.fact("units sold", c["q"].sum(), "integer")
    ds.fact("revenue by category", c.groupby("الفئة")["tot"].sum().to_dict())
    ds.fact("revenue by branch", nn(c.groupby("الفرع")["tot"].sum().to_dict()))
    y25 = c["d"].dt.year == 2025
    mar = y25 & (c["d"].dt.month == 3)
    last = c["d"] >= "2025-12-01"
    dairy = c["الفئة"] == "ألبان"
    ds.ask("كم إجمالي المبيعات في 2025؟", ("value", c[y25]["tot"].sum()))
    ds.ask("What are the top 5 products by revenue?", ("top", c.groupby("المنتج")["tot"].sum().idxmax()))
    ds.ask("كم عدد الفواتير في شهر مارس 2025؟", ("value", c[mar]["رقم_الفاتورة"].nunique()))
    ds.ask("ما متوسط قيمة الفاتورة؟", ("value", c["tot"].sum() / c["رقم_الفاتورة"].nunique()))
    ds.ask("Which branch had the highest sales last month?", ("top", c[last].groupby("الفرع")["tot"].sum().idxmax()))
    ds.ask("كم عدد الوحدات المباعة من أرز بسمتي 5 كيلو؟", ("value", c[c["المنتج"] == "أرز بسمتي 5 كيلو"]["q"].sum()))
    ds.ask("ما هامش الربح الإجمالي لفئة الألبان؟",
           ("value", ((c[dairy]["tot"] - c[dairy]["q"] * c[dairy]["cost"]).sum() / c[dairy]["tot"].sum()) * 100))
    ds.ask("ما المبيعات حسب الفئة؟", ("groups", c.groupby("الفئة")["tot"].sum().to_dict()))
    ds.ask("كم عدد العملاء الذين اشتروا منا؟", ("no_number",))
    ds.ask("توقع المبيعات للشهر القادم", ("forecast_ok",))
    return ds


# ================================================================ 2 restaurant


def restaurant(out: Path, rng) -> Dataset:
    ds = Dataset("restaurant", ["retail", "other"], "en", notes="two sheets (orders, items), cross-table questions")
    menu = [("Chicken Shawarma", "Mains", 18, 7), ("Beef Burger", "Mains", 32, 14), ("Margherita Pizza", "Mains", 38, 13),
            ("Caesar Salad", "Salads", 24, 9), ("Lentil Soup", "Starters", 12, 3.5), ("Hummus", "Starters", 14, 4),
            ("French Fries", "Sides", 9, 2.5), ("Fresh Juice", "Drinks", 15, 4), ("Soft Drink", "Drinks", 6, 2),
            ("Kunafa", "Desserts", 22, 8), ("Arabic Coffee", "Drinks", 10, 2)]
    w = np.array([9, 6, 5, 4, 4, 5, 7, 6, 8, 3, 4], float)
    orders, items, line = [], [], 0
    dates = days(date(2025, 1, 1), date(2025, 12, 31))
    for oid in range(1, 6001):
        d = dates[int(rng.integers(len(dates)))]
        hour = int(rng.choice([12, 13, 14, 19, 20, 21, 22], p=[.12, .16, .1, .14, .22, .18, .08]))
        ch = str(rng.choice(["Dine-in", "Delivery", "Takeaway"], p=[.5, .35, .15]))
        orders.append({"order_id": f"O{oid:05d}", "order_time": datetime(d.year, d.month, d.day, hour, int(rng.integers(60))),
                       "channel": ch, "waiter": str(rng.choice(["Ahmed", "Sara", "Omar", "Lina"])),
                       "delivery_fee": 10.0 if ch == "Delivery" else 0.0})
        for k in rng.choice(len(menu), size=int(rng.integers(1, 5)), replace=False, p=w / w.sum()):
            line += 1
            name, cat, price, cost = menu[int(k)]
            q = int(rng.integers(1, 3))
            items.append({"line_id": f"IT{line:06d}", "order_id": f"O{oid:05d}", "item": name, "category": cat,
                          "qty": q, "unit_price": float(price), "unit_cost": float(cost)})
    o = Table("orders", pd.DataFrame(orders), "order_id")
    it = Table("order_items", pd.DataFrame(items), "line_id")
    ds.tables = {"orders": o, "order_items": it}
    eo, ei = Errors(ds, o, rng), Errors(ds, it, rng)
    eo.future("order_time", 5)
    eo.missing("waiter", 10)
    ei.negative("qty", 6)
    ei.outlier("unit_price", 5)
    ei.duplicates(10)
    path = out / "restaurant_en.xlsx"
    write_xlsx({"orders": o.df, "order_items": it.df}, path)
    ds.files.append(path)

    oc, ic = ds.clean("orders"), ds.clean("order_items")
    ic["rev"] = num(ic["qty"]) * num(ic["unit_price"])
    oc["t"] = dt(oc["order_time"])
    ds.expect_advice("menu_engineering")
    ds.ask("ما الأصناف التي يجب أن أروج لها في القائمة؟", ("advice", "menu_engineering"))
    ds.fact("items revenue", ic["rev"].sum(), "currency")
    ds.fact("orders", [len(oc), ic["order_id"].nunique()], "integer")
    ds.fact("revenue by category", ic.groupby("category")["rev"].sum().to_dict())
    octo = ic[ic["order_id"].isin(oc[(oc["t"].dt.month == 10)]["order_id"])]
    ds.ask("How many delivery orders were there?", ("value", int((oc["channel"] == "Delivery").sum())))
    ds.ask("Which item sells the most units?", ("top", ic.groupby("item")["qty"].apply(lambda s: num(s).sum()).idxmax()))
    ds.ask("What is the total delivery fee collected?", ("value", num(oc["delivery_fee"]).sum()))
    ds.ask("ما هو أكثر قسم في القائمة تحقيقاً للإيرادات؟", ("top", ic.groupby("category")["rev"].sum().idxmax()))
    ds.ask("What is the busiest hour of the day by number of orders?", ("top", str(oc["t"].dt.hour.value_counts().idxmax())))
    ds.ask("How many orders did each waiter serve?", ("groups", nn(oc.groupby("waiter").size().to_dict())))
    ds.ask("What were the food sales in October 2025?", ("value_or_unsupported", [octo["rev"].sum()]))
    ds.ask("ما متوسط عدد الأصناف في الطلب؟", ("value_or_clarify", [len(ic) / len(oc), len(ic) / ic["order_id"].nunique()]))
    ds.ask("What is our customer satisfaction rating?", ("no_number",))
    return ds


# ================================================================= 3 ecommerce


def ecommerce(out: Path, rng) -> Dataset:
    ds = Dataset("ecommerce", ["retail"], "en", notes="dd/mm/yyyy dates, discounts, returns, ship date order")
    ds.rule_cols = {"ecommerce_orders": {"qty", "unit_price", "discount_pct", "net_amount", "order_date", "ship_date"}}
    cats = {"Electronics": [("Wireless Earbuds", 199), ("Phone Charger", 59), ("Smart Watch", 649)],
            "Home": [("Air Fryer", 349), ("Blender", 229), ("Bedsheet Set", 149)],
            "Fashion": [("Abaya", 260), ("Sneakers", 310), ("Perfume", 420)]}
    cities = ["Riyadh", "Jeddah", "Dammam", "Makkah", "Madinah"]
    rows = []
    dates = days(date(2024, 1, 1), date(2025, 12, 31))
    for i in range(1, 12001):
        d = dates[int(rng.integers(len(dates)))]
        cat = str(rng.choice(list(cats)))
        prod, price = cats[cat][int(rng.integers(3))]
        q = int(rng.choice([1, 1, 1, 2, 3]))
        disc = float(rng.choice([0, 0, 0, 10, 15, 25]))
        rows.append({"order_line": f"E{i:06d}", "order_date": d, "ship_date": d + timedelta(days=int(rng.integers(1, 6))),
                     "customer_id": f"C{int(rng.integers(1, 3500)):05d}", "city": str(rng.choice(cities, p=[.35, .25, .15, .15, .1])),
                     "category": cat, "product": prod, "qty": q, "unit_price": float(price), "discount_pct": disc,
                     "net_amount": round(q * price * (1 - disc / 100), 2), "shipping_cost": float(rng.choice([0, 15, 25])),
                     "returned": "Yes" if rng.random() < 0.07 else "No"})
    t = Table("ecommerce_orders", pd.DataFrame(rows), "order_line")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.date_order("order_date", "ship_date", 8)
    e.missing("city", 15)
    e.negative("qty", 6)
    e.text("unit_price", 4)
    e.duplicates(10)
    path = out / "ecommerce_orders.csv"
    write_csv(t.df, path, date_cols=["order_date", "ship_date"], date_style="dmy")
    ds.files.append(path)

    c = ds.clean(t.name)
    c["net"] = num(c["net_amount"])
    c["od"], c["sd"] = dt(c["order_date"]), dt(c["ship_date"])
    ds.expect_advice("performance_gaps", "Madinah")
    ds.fact("net sales", c["net"].sum(), "currency")
    ds.fact("customers", c["customer_id"].nunique(), "integer")
    ds.fact("net sales by city", nn(c.groupby("city")["net"].sum().to_dict()))
    ds.ask("What is the return rate?", ("value", (c["returned"] == "Yes").mean() * 100))
    ds.ask("Which city has the most customers?", ("top", c.groupby("city")["customer_id"].nunique().idxmax()))
    ds.ask("What is the average delivery time in days?", ("value", (c["sd"] - c["od"]).dt.days.mean()))
    ds.ask("Top 3 categories by net sales", ("top", c.groupby("category")["net"].sum().idxmax()))
    ds.ask("How many order lines were returned in 2025?", ("value", int(((c["returned"] == "Yes") & (c["od"].dt.year == 2025)).sum())))
    ds.ask("كم صافي المبيعات في جدة خلال 2024؟", ("value", c[(c["city"] == "Jeddah") & (c["od"].dt.year == 2024)]["net"].sum()))
    ds.ask("What is the average discount given on Electronics?", ("value", num(c[c["category"] == "Electronics"]["discount_pct"]).mean()))
    ds.ask("Compare net sales in 2025 with 2024", ("values", [c[c["od"].dt.year == 2024]["net"].sum(), c[c["od"].dt.year == 2025]["net"].sum()]))
    ds.ask("How many unique customers ordered Smart Watches?", ("value", c[c["product"] == "Smart Watch"]["customer_id"].nunique()))
    ds.ask("Forecast net sales for the next month", ("forecast_ok",))
    return ds


# ================================================================== 4 pharmacy


def pharmacy(out: Path, rng) -> Dataset:
    ds = Dataset("pharmacy", ["retail", "healthcare", "inventory"], "ar", notes="sales + stock sheets, expiry dates in the future")
    ds.rule_cols = {"المبيعات": {"الكمية", "السعر", "الإجمالي"}}
    meds = [("باراسيتامول 500 ملغ", "مسكنات", "لا", 9.5, 5.0), ("إيبوبروفين 400 ملغ", "مسكنات", "لا", 14.0, 8.0),
            ("أموكسيسيلين 500 ملغ", "مضادات حيوية", "نعم", 28.0, 16.5), ("أزيثرومايسين 250 ملغ", "مضادات حيوية", "نعم", 46.0, 29.0),
            ("فيتامين د 1000", "مكملات", "لا", 35.0, 19.0), ("أوميغا 3", "مكملات", "لا", 58.0, 33.0),
            ("ميتفورمين 850 ملغ", "أمراض مزمنة", "نعم", 22.0, 12.0), ("أملوديبين 5 ملغ", "أمراض مزمنة", "نعم", 31.0, 17.0),
            ("شراب كحة أطفال", "أطفال", "لا", 24.0, 13.0), ("مرهم حروق", "إسعافات", "لا", 19.0, 9.5)]
    rows = []
    dts = days(date(2025, 1, 1), date(2025, 12, 31))
    for i in range(1, 9001):
        name, cat, rx, price, _ = meds[int(rng.choice(10, p=[.18, .12, .1, .05, .12, .06, .1, .09, .1, .08]))]
        q = int(rng.integers(1, 4))
        rows.append({"رقم_العملية": f"S{i:05d}", "التاريخ": dts[int(rng.integers(len(dts)))], "الدواء": name, "الفئة": cat,
                     "يحتاج_وصفة": rx, "الكمية": q, "السعر": price, "الإجمالي": round(q * price, 2)})
    stock = []
    for j in range(1, 121):
        name, cat, rx, price, cost = meds[(j - 1) % 10]
        low = name == "باراسيتامول 500 ملغ"  # planted: the best seller is nearly out of stock
        stock.append({"رقم_التشغيلة": f"B{j:04d}", "الدواء": name, "الكمية_المتوفرة": int(rng.integers(0, 4)) if low else int(rng.integers(0, 400)),
                      "تكلفة_الوحدة": cost, "تاريخ_الانتهاء": date(2026, 1, 1) + timedelta(days=int(rng.integers(0, 900)))})
    s, k = Table("المبيعات", pd.DataFrame(rows), "رقم_العملية"), Table("المخزون", pd.DataFrame(stock), "رقم_التشغيلة")
    ds.tables = {"المبيعات": s, "المخزون": k}
    es, ek = Errors(ds, s, rng), Errors(ds, k, rng)
    es.negative("الكمية", 6, also="الإجمالي")
    es.mismatch("الإجمالي", 8)
    es.duplicates(8)
    ek.missing("تكلفة_الوحدة", 5)
    ek.text("الكمية_المتوفرة", 3)
    path = out / "pharmacy_ar.xlsx"
    write_xlsx({"المبيعات": s.df, "المخزون": k.df}, path)
    ds.files.append(path)

    sc, kc = ds.clean("المبيعات"), ds.clean("المخزون")
    sc["tot"], sc["d"] = num(sc["الإجمالي"]), dt(sc["التاريخ"])
    kc["qty"], kc["cost"], kc["exp"] = num(kc["الكمية_المتوفرة"]), num(kc["تكلفة_الوحدة"]), dt(kc["تاريخ_الانتهاء"])
    ds.expect_advice("stock_plan", "باراسيتامول 500 ملغ")
    ds.expect_advice("expiry_risk")
    ds.ask("ما الأدوية التي يجب أن أطلبها الآن؟", ("advice", "stock_plan", "باراسيتامول 500 ملغ"))
    ds.fact("sales", sc["tot"].sum(), "currency")
    ds.fact("sales by category", sc.groupby("الفئة")["tot"].sum().to_dict())
    ds.ask("ما إجمالي مبيعات الأدوية التي تحتاج وصفة طبية؟", ("value", sc[sc["يحتاج_وصفة"] == "نعم"]["tot"].sum()))
    ds.ask("كم عدد التشغيلات التي تنتهي صلاحيتها في 2026؟", ("value", int((kc["exp"].dt.year == 2026).sum())))
    ds.ask("ما قيمة المخزون الحالي بالتكلفة؟", ("value", (kc["qty"] * kc["cost"]).sum()))
    ds.ask("What is the best-selling medicine by quantity?", ("top", sc.groupby("الدواء")["الكمية"].apply(lambda x: num(x).sum()).idxmax()))
    ds.ask("كم مبيعات فئة المكملات في الربع الثالث 2025؟",
           ("value", sc[(sc["الفئة"] == "مكملات") & (sc["d"].dt.quarter == 3)]["tot"].sum()))
    ds.ask("ما نسبة مبيعات المضادات الحيوية من إجمالي المبيعات؟",
           ("value", sc[sc["الفئة"] == "مضادات حيوية"]["tot"].sum() / sc["tot"].sum() * 100))
    ds.ask("كم وحدة متوفرة من باراسيتامول 500 ملغ؟", ("value", kc[kc["الدواء"] == "باراسيتامول 500 ملغ"]["qty"].sum()))
    ds.ask("ما المبيعات الشهرية؟", ("groups", sc.groupby(sc["d"].dt.strftime("%Y-%m"))["tot"].sum().to_dict()))
    return ds


# ================================================================= 5 inventory


def inventory(out: Path, rng) -> Dataset:
    ds = Dataset("inventory", ["inventory", "logistics"], "en", notes="semicolon CSV, IN/OUT movements")
    ds.rule_cols = {"stock_movements": {"qty", "unit_cost", "value"}}
    skus = [(f"SKU-{i:03d}", n, c) for i, (n, c) in enumerate(
        [("Steel Bolt M8", 0.35), ("Copper Wire 2mm", 4.1), ("PVC Pipe 1in", 6.5), ("Paint White 4L", 38.0),
         ("Cement 50kg", 21.0), ("Ceramic Tile", 2.9), ("Door Hinge", 3.4), ("LED Bulb 12W", 7.8),
         ("Circuit Breaker", 24.5), ("Wood Panel", 55.0)], start=1)]
    whs = ["Riyadh DC", "Jeddah DC", "Dammam DC"]
    rows = []
    dts = days(date(2025, 1, 1), date(2025, 12, 31))
    for i in range(1, 8001):
        sku, name, cost = skus[int(rng.integers(len(skus)))]
        mv = "IN" if rng.random() < 0.45 else "OUT"
        q = int(rng.integers(5, 200)) if mv == "IN" else int(rng.integers(1, 120))
        rows.append({"movement_id": f"M{i:05d}", "date": dts[int(rng.integers(len(dts)))], "sku": sku, "product": name,
                     "warehouse": whs[int(rng.integers(3))], "movement": mv, "qty": q, "unit_cost": cost,
                     "value": round(q * cost, 2)})
    t = Table("stock_movements", pd.DataFrame(rows), "movement_id")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.negative("qty", 8, also="value")
    e.mismatch("value", 6, delta=500)
    e.future("date", 5)
    e.missing("warehouse", 10)
    e.duplicates(10)
    path = out / "stock_movements.csv"
    write_csv(t.df, path, sep=";", date_cols=["date"], date_style="ymd_slash")
    ds.files.append(path)

    c = ds.clean(t.name)
    c["q"], c["v"], c["d"] = num(c["qty"]), num(c["value"]), dt(c["date"])
    inn, outm = c["movement"] == "IN", c["movement"] == "OUT"
    ds.fact("units in", c[inn]["q"].sum(), "integer")
    ds.fact("units out", c[outm]["q"].sum(), "integer")
    ds.fact("value issued", c[outm]["v"].sum(), "currency")
    s7 = c["sku"] == "SKU-007"
    ds.ask("What is the net stock change (units in minus units out) for SKU-007?", ("value", c[s7 & inn]["q"].sum() - c[s7 & outm]["q"].sum()))
    ds.ask("Which warehouse received the most units?", ("top", nn(c[inn].groupby("warehouse")["q"].sum().to_dict()) and
                                                         max(nn(c[inn].groupby("warehouse")["q"].sum().to_dict()).items(), key=lambda kv: kv[1])[0]))
    ds.ask("How many outbound movements were there in Q3 2025?", ("value", int((outm & (c["d"].dt.quarter == 3)).sum())))
    ds.ask("ما قيمة البضاعة الواردة في 2025؟", ("value", c[inn]["v"].sum()))
    ds.ask("Which product has the highest outbound value?", ("top", c[outm].groupby("product")["v"].sum().idxmax()))
    ds.ask("What is the average quantity per inbound movement?", ("value", c[inn]["q"].mean()))
    ds.ask("Show outbound units by month", ("groups", c[outm].groupby(c["d"].dt.strftime("%Y-%m"))["q"].sum().to_dict()))
    ds.ask("كم وحدة خرجت من مستودع جدة؟", ("value", c[outm & (c["warehouse"] == "Jeddah DC")]["q"].sum()))
    return ds


# =================================================================== 6 finance


def finance(out: Path, rng) -> Dataset:
    ds = Dataset("finance", ["finance"], "ar", notes="cp1256 + semicolon, dd/mm/yyyy, revenue vs expense by a type column")
    acc = [("مبيعات المنتجات", "إيرادات", 9000, 60000), ("إيرادات الخدمات", "إيرادات", 3000, 25000),
           ("رواتب", "مصروفات", 40000, 60000), ("إيجار", "مصروفات", 15000, 15000), ("كهرباء ومياه", "مصروفات", 1500, 4500),
           ("تسويق", "مصروفات", 2000, 12000), ("صيانة", "مصروفات", 500, 6000), ("مشتريات بضاعة", "مصروفات", 8000, 40000)]
    centers = ["الإدارة", "المبيعات", "التشغيل"]
    rows, n = [], 0
    for m in range(1, 13):
        for name, kind, lo, hi in acc:
            for _ in range(int(rng.integers(3, 9)) if kind == "إيرادات" else int(rng.integers(1, 4))):
                n += 1
                rows.append({"رقم_القيد": f"J{n:05d}", "التاريخ": date(2025, m, int(rng.integers(1, 29))), "الحساب": name,
                             "النوع": kind, "مركز_التكلفة": centers[int(rng.integers(3))],
                             "المبلغ": round(float(rng.uniform(lo, hi)) / (5 if kind == "إيرادات" else 2), 2)})
    t = Table("journal_ar", pd.DataFrame(rows), "رقم_القيد")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.negative("المبلغ", 6)
    e.future("التاريخ", 4)
    e.text("المبلغ", 4)
    e.missing("مركز_التكلفة", 10)
    e.duplicates(8)
    path = out / "journal_ar.csv"
    write_csv(t.df, path, encoding="cp1256", sep=";", date_cols=["التاريخ"], date_style="dmy")
    ds.files.append(path)

    c = ds.clean(t.name)
    c["a"], c["d"] = num(c["المبلغ"]), dt(c["التاريخ"])
    rev, exp = c["النوع"] == "إيرادات", c["النوع"] == "مصروفات"
    ds.expect_advice("expense_watch", "رواتب")
    ds.ask("أين يمكنني تخفيض المصروفات؟", ("advice", "expense_watch", "رواتب"))
    ds.fact("revenue", c[rev]["a"].sum(), "currency")
    ds.fact("expenses", c[exp]["a"].sum(), "currency")
    ds.fact("expenses by account", c[exp].groupby("الحساب")["a"].sum().to_dict())
    ds.ask("ما صافي الربح في 2025؟", ("value", c[rev]["a"].sum() - c[exp]["a"].sum()))
    ds.ask("What is the largest expense account?", ("top", c[exp].groupby("الحساب")["a"].sum().idxmax()))
    ds.ask("كم المصروفات في الربع الثاني 2025؟", ("value", c[exp & (c["d"].dt.quarter == 2)]["a"].sum()))
    ds.ask("ما الإيرادات الشهرية؟", ("groups", c[rev].groupby(c["d"].dt.strftime("%Y-%m"))["a"].sum().to_dict()))
    ds.ask("ما نسبة مصروف التسويق من إجمالي المصروفات؟", ("value", c[c["الحساب"] == "تسويق"]["a"].sum() / c[exp]["a"].sum() * 100))
    ds.ask("Which cost center spent the most?", ("top", max(nn(c[exp].groupby("مركز_التكلفة")["a"].sum().to_dict()).items(), key=lambda kv: kv[1])[0]))
    ds.ask("كم إيرادات الخدمات في ديسمبر؟", ("value", c[(c["الحساب"] == "إيرادات الخدمات") & (c["d"].dt.month == 12)]["a"].sum()))
    ds.ask("كم عدد القيود المسجلة؟", ("value", len(c)))
    return ds


# ==================================================================== 7 clinic


def clinic(out: Path, rng) -> Dataset:
    ds = Dataset("clinic", ["healthcare"], "ar", notes="appointment statuses, waiting minutes, attended-only revenue")
    docs = [("د. سارة", "أسنان", 250), ("د. خالد", "أسنان", 250), ("د. منى", "جلدية", 300), ("د. فهد", "باطنية", 200),
            ("د. ريم", "أطفال", 180), ("د. ماجد", "عظام", 350)]
    rows = []
    dts = days(date(2025, 1, 1), date(2025, 12, 31))
    for i in range(1, 7001):
        doc, spec, fee = docs[int(rng.integers(len(docs)))]
        st = str(rng.choice(["حضر", "لم يحضر", "ألغي"], p=[.78, .13, .09]))
        rows.append({"رقم_الموعد": f"A{i:05d}", "التاريخ": dts[int(rng.integers(len(dts)))], "الطبيب": doc, "التخصص": spec,
                     "المريض": f"P{int(rng.integers(1, 2500)):05d}", "الحالة": st,
                     "مدة_الانتظار_دقيقة": int(rng.integers(5, 60)) if st == "حضر" else None, "الرسوم": float(fee)})
    t = Table("appointments_ar", pd.DataFrame(rows), "رقم_الموعد")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.negative("مدة_الانتظار_دقيقة", 6)
    e.outlier("الرسوم", 5)
    e.future("التاريخ", 5)
    e.missing("التخصص", 10)
    e.duplicates(8)
    path = out / "appointments_ar.csv"
    write_csv(t.df, path, date_cols=["التاريخ"])
    ds.files.append(path)

    c = ds.clean(t.name)
    c["w"], c["fee"], c["d"] = num(c["مدة_الانتظار_دقيقة"]), num(c["الرسوم"]), dt(c["التاريخ"])
    att = c["الحالة"] == "حضر"
    ds.fact("appointments", len(c), "integer")
    ds.fact("attended revenue", c[att]["fee"].sum(), "currency")
    ds.ask("ما نسبة عدم الحضور؟", ("value", (c["الحالة"] == "لم يحضر").mean() * 100))
    ds.ask("Which doctor has the longest average waiting time?", ("top", c.groupby("الطبيب")["w"].mean().idxmax()))
    ds.ask("كم إيرادات المواعيد التي تم حضورها في نوفمبر 2025؟", ("value", c[att & (c["d"].dt.month == 11)]["fee"].sum()))
    ds.ask("ما متوسط مدة الانتظار؟", ("value", c["w"].mean()))
    ds.ask("كم عدد المرضى المختلفين؟", ("value", c["المريض"].nunique()))
    ds.ask("How many appointments did each specialty have?", ("groups", nn(c.groupby("التخصص").size().to_dict())))
    ds.ask("كم موعداً ألغي في الربع الأول؟", ("value", int(((c["الحالة"] == "ألغي") & (c["d"].dt.quarter == 1)).sum())))
    ds.ask("من أفضل طبيب؟", ("clarify",))
    return ds


# ======================================================================== 8 hr


def hr_leaves(out: Path, rng) -> Dataset:
    ds = Dataset("hr_leaves", ["hr"], "ar", notes="employees + leave requests, days = to - from + 1")
    ds.rule_cols = {"الإجازات": {"من", "إلى", "عدد_الأيام"}}
    deps = ["المبيعات", "التقنية", "المالية", "الموارد البشرية", "العمليات"]
    emps = []
    for i in range(1, 301):
        dep = deps[int(rng.integers(5))]
        emps.append({"الرقم_الوظيفي": f"E{i:04d}", "القسم": dep, "الجنس": str(rng.choice(["ذكر", "أنثى"])),
                     "الراتب": int(rng.integers(6, 30)) * 1000, "التقييم": round(float(rng.uniform(1.5, 5.0)), 1),
                     "تاريخ_التعيين": date(2015, 1, 1) + timedelta(days=int(rng.integers(0, 3800)))})
    for e_ in emps:  # planted: women in finance are paid 25% less
        if e_["القسم"] == "المالية" and e_["الجنس"] == "أنثى":
            e_["الراتب"] = int(e_["الراتب"] * 0.75)
    leaves, n = [], 0
    for _ in range(900):
        n += 1
        start = date(2025, 1, 1) + timedelta(days=int(rng.integers(0, 350)))
        d = int(rng.integers(1, 15))
        leaves.append({"رقم_الطلب": f"L{n:04d}", "الرقم_الوظيفي": f"E{int(rng.integers(1, 301)):04d}",
                       "نوع_الإجازة": str(rng.choice(["سنوية", "مرضية", "اضطرارية"], p=[.6, .3, .1])),
                       "من": start, "إلى": start + timedelta(days=d - 1), "عدد_الأيام": d})
    em, lv = Table("الموظفون", pd.DataFrame(emps), "الرقم_الوظيفي"), Table("الإجازات", pd.DataFrame(leaves), "رقم_الطلب")
    ds.tables = {"الموظفون": em, "الإجازات": lv}
    ee, el = Errors(ds, em, rng), Errors(ds, lv, rng)
    ee.negative("الراتب", 4)
    ee.range_("التقييم", 4, 9.5)
    ee.duplicates(5)
    el.date_order("من", "إلى", 6)
    el.mismatch("عدد_الأيام", 5, delta=10)
    path = out / "hr_leaves_ar.xlsx"
    write_xlsx({"الموظفون": em.df, "الإجازات": lv.df}, path)
    ds.files.append(path)

    ec, lc = ds.clean("الموظفون"), ds.clean("الإجازات")
    ec["s"], lc["days"], lc["f"] = num(ec["الراتب"]), num(lc["عدد_الأيام"]), dt(lc["من"])
    ds.expect_advice("pay_equity", "المالية")
    ds.ask("هل توجد فجوة في الرواتب بين الموظفين والموظفات؟", ("advice", "pay_equity", "المالية"))
    ds.fact("headcount", len(ec), "integer")
    ds.fact("avg salary", ec["s"].mean(), "currency")
    ds.fact("leave days", lc["days"].sum(), "integer")
    ds.ask("ما متوسط الراتب في كل قسم؟", ("groups", ec.groupby("القسم")["s"].mean().to_dict()))
    ds.ask("كم يوم إجازة مرضية أُخذت في 2025؟", ("value", lc[lc["نوع_الإجازة"] == "مرضية"]["days"].sum()))
    ds.ask("Which employee took the most leave days?", ("top", lc.groupby("الرقم_الوظيفي")["days"].sum().idxmax()))
    ds.ask("كم عدد الموظفات؟", ("value", int((ec["الجنس"] == "أنثى").sum())))
    ds.ask("ما إجمالي الرواتب الشهرية لقسم التقنية؟", ("value", ec[ec["القسم"] == "التقنية"]["s"].sum()))
    ds.ask("What is the average performance rating?", ("value", num(ec["التقييم"]).mean()))
    ds.ask("كم طلب إجازة سنوية؟", ("value", int((lc["نوع_الإجازة"] == "سنوية").sum())))
    return ds


# ================================================================= 9 education


def education(out: Path, rng) -> Dataset:
    ds = Dataset("education", ["education"], "ar", notes="Arabic-Indic digits in the score column, PII names")
    first = ["محمد", "أحمد", "سارة", "نورة", "خالد", "ريم", "فهد", "لمى", "عبدالله", "جود"]
    students = []
    for i in range(1, 601):
        g = "ذكر" if first[i % 10] in ("محمد", "أحمد", "خالد", "فهد", "عبدالله") else "أنثى"
        students.append((f"ST{i:04d}", first[i % 10] + " " + str(rng.choice(["العتيبي", "القحطاني", "الشهري", "الدوسري"])),
                         g, str(rng.choice(["الأول", "الثاني", "الثالث"])), str(rng.choice(["أ", "ب", "ج"]))))
    subjects = ["الرياضيات", "العلوم", "اللغة العربية", "اللغة الإنجليزية"]
    rows, n = [], 0
    for sid, name, g, grade, sec in students:
        base = float(rng.normal(72, 10))
        for sub in subjects:
            n += 1
            rows.append({"رقم_السجل": f"R{n:05d}", "رقم_الطالب": sid, "اسم_الطالب": name, "الجنس": g, "الصف": grade,
                         "الشعبة": sec, "المادة": sub, "الدرجة": int(np.clip(round(base + rng.normal(0, 12) - (6 if sub == "الرياضيات" else 0)), 5, 100)),
                         "نسبة_الحضور": int(np.clip(round(rng.normal(92, 6)), 50, 100))})
    t = Table("grades_ar", pd.DataFrame(rows), "رقم_السجل")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.range_("الدرجة", 6, 135)
    e.missing("الجنس", 8)
    e.text("الدرجة", 4, values=("غائب", "مؤجل"))
    e.duplicates(6)
    path = out / "grades_ar.csv"
    write_csv(t.df, path, encoding="utf-8-sig", arabic_digits_cols=["الدرجة"])
    ds.files.append(path)

    c = ds.clean(t.name)
    c["s"] = num(c["الدرجة"])
    ds.expect_advice("weak_subjects", "الرياضيات")
    ds.fact("average score", c["s"].mean(), "number")
    ds.fact("average by subject", c.groupby("المادة")["s"].mean().to_dict())
    math = c["المادة"] == "الرياضيات"
    ds.ask("ما نسبة النجاح في مادة الرياضيات؟ (النجاح 50 فأكثر)", ("value", (c[math]["s"].dropna() >= 50).mean() * 100))
    ds.ask("أي شعبة لديها أعلى متوسط درجات؟", ("top", c.groupby("الشعبة")["s"].mean().idxmax()))
    ds.ask("How many students are there?", ("value", c["رقم_الطالب"].nunique()))
    ds.ask("ما متوسط درجات الطالبات؟", ("value", c[c["الجنس"] == "أنثى"]["s"].mean()))
    ds.ask("ما متوسط الدرجات حسب المادة؟", ("groups", c.groupby("المادة")["s"].mean().to_dict()))
    ds.ask("كم طالباً حصل على أقل من 50 في العلوم؟", ("value", [int((c[c["المادة"] == "العلوم"]["s"] < 50).sum()),
                                                            c[(c["المادة"] == "العلوم") & (c["s"] < 50)]["رقم_الطالب"].nunique()]))
    ds.ask("What is the average attendance rate in grade الثالث?", ("value", num(c[c["الصف"] == "الثالث"]["نسبة_الحضور"]).mean()))
    return ds


# ================================================================= 10 logistics


def logistics(out: Path, rng) -> Dataset:
    ds = Dataset("logistics", ["logistics"], "en", notes="in-transit rows legitimately have no delivery date")
    ds.rule_cols = {"shipments": {"ship_date", "delivered_date"}}
    carriers = [("SMSA", 1.0), ("Aramex", 1.15), ("DHL", 1.6), ("SPL", 0.8)]
    regions = ["Central", "Western", "Eastern", "Southern", "Northern"]
    rows = []
    dts = days(date(2025, 1, 1), date(2025, 12, 20))
    for i in range(1, 9001):
        sd = dts[int(rng.integers(len(dts)))]
        car, mult = carriers[int(rng.integers(4))]
        promised = sd + timedelta(days=int(rng.integers(2, 6)))
        status = str(rng.choice(["Delivered", "In transit", "Returned"], p=[.88, .07, .05]))
        delivered = sd + timedelta(days=int(rng.integers(1, 9))) if status != "In transit" else None
        w = round(float(rng.gamma(2.0, 3.0)), 1) + 0.5
        rows.append({"shipment_id": f"SH{i:05d}", "ship_date": sd, "promised_date": promised, "delivered_date": delivered,
                     "carrier": car, "region": str(rng.choice(regions)), "weight_kg": w,
                     "cost": round((15 + w * 2.2) * mult, 2), "status": status})
    t = Table("shipments", pd.DataFrame(rows), "shipment_id")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.date_order("ship_date", "delivered_date", 6, days=3)
    e.negative("weight_kg", 5)
    e.outlier("cost", 5)
    e.duplicates(8)
    path = out / "shipments.csv"
    write_csv(t.df, path, date_cols=["ship_date", "promised_date", "delivered_date"])
    ds.files.append(path)

    c = ds.clean(t.name)
    c["dd"], c["pd"], c["cost_"], c["w"] = dt(c["delivered_date"]), dt(c["promised_date"]), num(c["cost"]), num(c["weight_kg"])
    deliv = c["dd"].notna()
    ds.expect_advice("carrier_choice", "DHL")
    ds.ask("Which shipping company should I use more?", ("advice", "carrier_choice", "DHL"))
    ds.fact("shipments", len(c), "integer")
    ds.fact("shipping cost", c["cost_"].sum(), "currency")
    dl = c["status"] == "Delivered"
    ds.ask("What is the on-time delivery rate?", ("value", [(c[deliv]["dd"] <= c[deliv]["pd"]).mean() * 100,
                                                          (c[dl]["dd"] <= c[dl]["pd"]).mean() * 100]))
    ds.ask("Which carrier is the most expensive per kg?", ("top", (c.groupby("carrier")["cost_"].sum() / c.groupby("carrier")["w"].sum()).idxmax()))
    ds.ask("How many shipments are still in transit?", ("value", int((c["status"] == "In transit").sum())))
    ds.ask("ما متوسط تكلفة الشحنة لكل منطقة؟", ("groups", c.groupby("region")["cost_"].mean().to_dict()))
    ds.ask("How many shipments were returned in Q4 2025?", ("value", int(((c["status"] == "Returned") & (dt(c["ship_date"]).dt.quarter == 4)).sum())))
    ds.ask("ما إجمالي الوزن المشحون عبر أرامكس؟", ("value", c[c["carrier"] == "Aramex"]["w"].sum()))
    ds.ask("What is the total shipping cost in March 2025?", ("value", c[dt(c["ship_date"]).dt.month == 3]["cost_"].sum()))
    return ds


# =============================================================== 11 real estate


def real_estate(out: Path, rng) -> Dataset:
    ds = Dataset("real_estate", ["real_estate"], "ar", notes="contract end dates are legitimately in the future")
    ds.rule_cols = {"العقود": {"تاريخ_البداية", "تاريخ_النهاية"}}
    cities = {"الرياض": 1.0, "جدة": 0.9, "الدمام": 0.75, "الخبر": 0.8}
    types = {"شقة": 3500, "فيلا": 9000, "محل تجاري": 6000, "مكتب": 5000}
    rows = []
    for i in range(1, 2501):
        city, cm = list(cities.items())[int(rng.integers(4))]
        typ, base = list(types.items())[int(rng.integers(4))]
        start = date(2022, 1, 1) + timedelta(days=int(rng.integers(0, 1400)))
        end = start + timedelta(days=365 * int(rng.integers(1, 4)))
        rows.append({"رقم_العقد": f"C{i:05d}", "الوحدة": f"U{i:05d}", "المدينة": city, "نوع_الوحدة": typ,
                     "الإيجار_الشهري": float(round(base * cm * (0.55 if (city == "الرياض" and typ == "شقة" and i % 7 == 0)
                                                                else float(rng.uniform(0.8, 1.25))) / 50) * 50),
                     "تاريخ_البداية": start, "تاريخ_النهاية": end,
                     "الحالة": "ساري" if end >= date(2025, 12, 31) else "منتهي"})
    t = Table("العقود", pd.DataFrame(rows), "رقم_العقد")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.date_order("تاريخ_البداية", "تاريخ_النهاية", 5, days=30)
    e.negative("الإيجار_الشهري", 4)
    e.outlier("الإيجار_الشهري", 4)
    e.missing("المدينة", 6)
    e.duplicates(5)
    path = out / "rentals_ar.xlsx"
    write_xlsx({"العقود": t.df}, path)
    ds.files.append(path)

    c = ds.clean(t.name)
    c["r"], c["end"] = num(c["الإيجار_الشهري"]), dt(c["تاريخ_النهاية"])
    act = c["الحالة"] == "ساري"
    ds.expect_advice("rent_benchmark", "الرياض", "شقة")
    ds.ask("هل هناك عقود إيجارها أقل من السوق؟", ("advice", "rent_benchmark"))
    ds.fact("active contracts", int(act.sum()), "integer")
    ds.fact("average rent", c["r"].mean(), "currency")
    ds.ask("ما متوسط الإيجار الشهري للشقق في الرياض؟", ("value", c[(c["نوع_الوحدة"] == "شقة") & (c["المدينة"] == "الرياض")]["r"].mean()))
    ds.ask("كم عقداً ينتهي في 2026؟", ("value", int((c["end"].dt.year == 2026).sum())))
    ds.ask("Which city has the highest total monthly rent from active contracts?",
           ("top", max(nn(c[act].groupby("المدينة")["r"].sum().to_dict()).items(), key=lambda kv: kv[1])[0]))
    ds.ask("كم عدد العقود السارية؟", ("value", int(act.sum())))
    ds.ask("ما الدخل الشهري من العقود السارية؟", ("value", c[act]["r"].sum()))
    ds.ask("ما متوسط الإيجار حسب نوع الوحدة؟", ("groups", c.groupby("نوع_الوحدة")["r"].mean().to_dict()))
    return ds


# ================================================================== 12 telecom


def telecom(out: Path, rng) -> Dataset:
    ds = Dataset("telecom", ["subscriptions"], "en", notes="churn date only for churned customers")
    ds.rule_cols = {"subscribers": {"signup_date", "churn_date"}}
    plans = [("Basic", 49.0), ("Plus", 99.0), ("Max", 179.0), ("Family", 249.0)]
    rows = []
    for i in range(1, 6001):
        plan, fee = plans[int(rng.choice(4, p=[.4, .3, .2, .1]))]
        signup = date(2022, 1, 1) + timedelta(days=int(rng.integers(0, 1400)))
        churn_p = {"Basic": .3, "Plus": .2, "Max": .12, "Family": .08}[plan]
        churned = rng.random() < churn_p
        cd = signup + timedelta(days=int(rng.integers(30, 600))) if churned else None
        if cd and cd > date(2025, 12, 31):
            cd, churned = None, False
        rows.append({"customer_id": f"CU{i:05d}", "signup_date": signup, "plan": plan, "monthly_fee": fee,
                     "region": str(rng.choice(["Central", "Western", "Eastern"])), "age": int(rng.integers(18, 75)),
                     "churned": "Yes" if churned else "No", "churn_date": cd,
                     "support_tickets": int(rng.poisson(3 if churned else 1.2))})
    t = Table("subscribers", pd.DataFrame(rows), "customer_id")
    ds.tables[t.name] = t
    e = Errors(ds, t, rng)
    e.range_("age", 4, 150)
    e.negative("monthly_fee", 4)
    e.date_order("signup_date", "churn_date", 5, days=40)
    e.missing("region", 8)
    e.duplicates(6)
    path = out / "subscribers.csv"
    write_csv(t.df, path, date_cols=["signup_date", "churn_date"])
    ds.files.append(path)

    c = ds.clean(t.name)
    c["fee"] = num(c["monthly_fee"])
    act = c["churned"] == "No"
    ds.expect_advice("churn_risk", "Basic")
    ds.ask("Which customers are at risk of leaving?", ("advice", "churn_risk", "Basic"))
    ds.fact("customers", len(c), "integer")
    ds.fact("monthly recurring revenue", c[act]["fee"].sum(), "currency")
    ds.ask("What is the churn rate?", ("value", (c["churned"] == "Yes").mean() * 100))
    ds.ask("Which plan has the highest churn rate?", ("top", c.groupby("plan")["churned"].apply(lambda s: (s == "Yes").mean()).idxmax()))
    ds.ask("ما الإيراد الشهري من العملاء النشطين؟", ("value", c[act]["fee"].sum()))
    ds.ask("What is the average number of support tickets for churned customers?", ("value", num(c[~act]["support_tickets"]).mean()))
    ds.ask("How many customers signed up in 2024?", ("value", int((dt(c["signup_date"]).dt.year == 2024).sum())))
    ds.ask("كم عدد المشتركين حسب الباقة؟", ("groups", c.groupby("plan").size().to_dict()))
    ds.ask("What is the average customer age?", ("value", num(c["age"]).mean()))
    return ds


DOMAINS = [supermarket, restaurant, ecommerce, pharmacy, inventory, finance, clinic, hr_leaves, education, logistics,
           real_estate, telecom]
