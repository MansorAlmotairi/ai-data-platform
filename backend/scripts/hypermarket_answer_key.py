"""Answer key for the «أسواق الريحان» trial, computed with pandas from the two CSV files themselves (not from the
generator), under the platform's cleaning policy:
  - exact duplicate orders: one copy kept;
  - orders dated in 2033 (an impossible future, no other date in the row to place them): left out;
  - totals typed 100x too high: that total is left out (the order still counts as an order);
  - a blank payment method is only a warning.
Writes the key to trial_files/الإجابات_لا_ترفع/ - a folder that must never be uploaded to the platform.

    python scripts/hypermarket_answer_key.py
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "trial_files"
KEY = SRC / "الإجابات_لا_ترفع"
RAMADAN = {2023: ("2023-03-23", "2023-04-20"), 2024: ("2024-03-11", "2024-04-09"), 2025: ("2025-03-01", "2025-03-29")}
FITR = {2023: "2023-04-21", 2024: "2024-04-10", 2025: "2025-03-30"}
DAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

raw = pd.read_csv(SRC / "أسواق_الريحان_الطلبات.csv", encoding="utf-8-sig")
br = pd.read_csv(SRC / "أسواق_الريحان_الفروع.csv", encoding="utf-8-sig")
L = []
J = {}


def h(t):
    L.append(f"\n## {t}\n")


def line(t):
    L.append(t)


def n(v, dec=0):
    return f"{v:,.{dec}f}"


# ---------------------------------------------------------------- cleaning, as the platform does it
dups = int(raw.duplicated().sum())
d = raw.drop_duplicates().copy()
d["t"] = pd.to_datetime(d["تاريخ_ووقت_الطلب"])
future = d["t"].dt.year >= 2030
n_future = int(future.sum())
d = d[~future].copy()
# a total that breaks «total = subtotal - discount + VAT + delivery fee» is a typing error: that total is left out
calc = d["المبلغ_قبل_الخصم"] - d["قيمة_الخصم"] + d["ضريبة_القيمة_المضافة"] + d["رسوم_التوصيل"]
x100 = (d["الإجمالي"] - calc).abs() > 0.05
p99 = d.loc[~x100, "الإجمالي"].quantile(0.99)
n_big = int((x100 & (d["الإجمالي"] > 10 * p99)).sum())
n_x100 = int(x100.sum())
d.loc[x100, "الإجمالي"] = np.nan
blank_pay = int(d["طريقة_الدفع"].isna().sum())
d = d.merge(br[["رمز_الفرع", "المنطقة", "نوع_الفرع", "تاريخ_الافتتاح"]], on="رمز_الفرع", how="left")
d["y"] = d["t"].dt.year
d["day"] = d["t"].dt.normalize()
done = d[d["حالة_الطلب"] == "مكتمل"]

line("# أسواق الريحان — الإجابات المتوقعة (لا ترفع هذا الملف إلى المنصة)")
line("")
line("محسوبة مباشرة من ملفي الطلبات والفروع، مستقلة عن المنصة.")
line("")
line("**التعريفات المستخدمة:**")
line("- **«المبيعات»** = مجموع «الإجمالي» (شامل الضريبة ورسوم التوصيل) للطلبات **المكتملة** فقط.")
line("- **«قيمة كل الطلبات»** = مجموع «الإجمالي» لكل الحالات.")
line("- **الأعداد** = كل الطلبات بعد التنظيف، ما لم يُذكر غير ذلك.")
line("")
line("الأسئلة مرتبة تقريباً من الأسهل إلى الأصعب. إذا عرّفت المنصة «المبيعات» بطريقة أخرى (مثلاً كل الحالات)، فقارن بالرقم المقابل.")

h("1) جودة البيانات (ما يجب أن تكتشفه المنصة)")
line(f"- سطور الملف: {n(len(raw))}")
line(f"- طلبات مكررة بالكامل (نسخة زائدة): **{dups}** → تُحذف النسخ الزائدة")
line(f"- طلبات تاريخها في 2033 (تاريخ مستحيل): **{n_future}** → تُستبعد")
line(f"- قيم «الإجمالي» مكتوبة ×100: **{n_x100}**.")
line(f"  - كلها تخالف القاعدة «الإجمالي = المبلغ قبل الخصم − الخصم + الضريبة + رسوم التوصيل».")
line(f"  - {n_big} منها فقط تبدو شاذة بالحجم (أكبر من 10 أضعاف ما تصل إليه 99% من القيم)، والباقي طلبات صغيرة لا تظهر إلا بالقاعدة.")
line("  - المعالجة المتوقعة: تُستبعد هذه القيم (أو هذه الطلبات من المبالغ)، والفرق على المبيعات صغير جداً.")
line(f"- طرق دفع فارغة: **{n(blank_pay)}** → تحذير فقط، والطلب يُحسب")
line(f"- الطلبات بعد التنظيف: **{n(len(d))}**")
J["quality"] = {"rows": len(raw), "duplicates": dups, "future_2033": n_future, "total_x100": n_x100, "blank_payment": blank_pay, "clean_orders": len(d)}

h("2) الإجماليات")
line(f"- عدد الطلبات (كل الحالات): **{n(len(d))}**؛ المكتملة: **{n(len(done))}**")
line(f"- المبيعات (المكتملة): **{n(done['الإجمالي'].sum(), 2)} ريال**")
line(f"- قيمة كل الطلبات (كل الحالات): {n(d['الإجمالي'].sum(), 2)} ريال")
line(f"- ضريبة القيمة المضافة (المكتملة): {n(done['ضريبة_القيمة_المضافة'].sum(), 2)} ريال")
line(f"- إجمالي الخصومات (كل الحالات): {n(d['قيمة_الخصم'].sum(), 2)} ريال")
line(f"- متوسط قيمة الطلب المكتمل (السلة): **{n(done['الإجمالي'].mean(), 2)} ريال**")
line(f"- عدد الفروع: 70 (منها {int((pd.to_datetime(br['تاريخ_الافتتاح']) >= '2023-01-01').sum())} افتُتحت خلال الفترة)")
J["totals"] = {"orders": len(d), "completed": len(done), "sales_completed": round(done["الإجمالي"].sum(), 2),
               "value_all": round(d["الإجمالي"].sum(), 2), "avg_basket": round(done["الإجمالي"].mean(), 2)}

h("3) حسب السنة والنمو")
yr = done.groupby("y").agg(orders=("رقم_الطلب", "size"), sales=("الإجمالي", "sum"), basket=("الإجمالي", "mean"))
yr_all = d.groupby("y").size()
line("| السنة | كل الطلبات | الطلبات المكتملة | المبيعات | متوسط السلة | نمو المبيعات |")
line("|---|---|---|---|---|---|")
prev = None
for y, r in yr.iterrows():
    g = "—" if prev is None else f"{(r.sales / prev - 1) * 100:+.1f}%"
    line(f"| {y} | {n(yr_all[y])} | {n(r.orders)} | {n(r.sales, 2)} | {n(r.basket, 2)} | {g} |")
    prev = r.sales
J["years"] = {int(y): {"orders_all": int(yr_all[y]), "completed": int(r.orders), "sales": round(r.sales, 2)} for y, r in yr.iterrows()}

h("4) أفضل وأضعف الفروع (المبيعات المكتملة)")
bs = done.groupby(["رمز_الفرع", "اسم_الفرع"])["الإجمالي"].sum().sort_values(ascending=False)
days_open = d.groupby("رمز_الفرع")["day"].nunique()
line("**أعلى 5 فروع:**")
for (c, nm), v in bs.head(5).items():
    line(f"- {nm} ({c}): {n(v, 2)}")
line("")
line("**أضعف 5 فروع:**")
for (c, nm), v in bs.tail(5).items():
    line(f"- {nm} ({c}): {n(v, 2)} — أيام النشاط {days_open[c]}")
per_day = (bs.reset_index().set_index("رمز_الفرع")["الإجمالي"] / days_open).sort_values()
line("")
line("ملاحظة: الفروع الجديدة أيامها أقل، فالمقارنة العادلة بالمبيعات اليومية.")
line(f"أضعف فرع في المبيعات اليومية هو **{br.set_index('رمز_الفرع').loc[per_day.index[0], 'اسم_الفرع']}** "
     f"({per_day.index[0]})، بمتوسط {n(per_day.iloc[0], 0)} ريال في اليوم.")

h("5) المدن والمناطق والنوع")
cs = done.groupby("المدينة")["الإجمالي"].sum().sort_values(ascending=False)
line("**المبيعات حسب المدينة:** " + "، ".join(f"{c} {n(v, 0)}" for c, v in cs.items()))
line("")
rs = done.groupby("المنطقة")["الإجمالي"].sum().sort_values(ascending=False)
line("**حسب المنطقة:** " + "، ".join(f"{c} {n(v, 0)} ({v / rs.sum() * 100:.1f}%)" for c, v in rs.items()))
line("")
tb = done.groupby("نوع_الفرع")["الإجمالي"].agg(["sum", "mean", "size"])
line("**حسب نوع الفرع:** " + "، ".join(f"{t}: مبيعات {n(r['sum'], 0)}، متوسط سلة {n(r['mean'], 2)}، طلبات {n(r['size'])}"
                       for t, r in tb.iterrows()))

h("6) القنوات (داخل الفرع / توصيل / استلام)")
ch = pd.crosstab(d["y"], d["القناة"], normalize="index") * 100
line("**حصة كل قناة من عدد الطلبات حسب السنة (%):**")
line("")
line("| السنة | " + " | ".join(ch.columns) + " |")
line("|---|" + "---|" * len(ch.columns))
for y, r in ch.iterrows():
    line(f"| {y} | " + " | ".join(f"{v:.1f}" for v in r) + " |")
st = pd.crosstab(d["القناة"], d["حالة_الطلب"], normalize="index") * 100
line("")
line("**نسب الحالة لكل قناة (%):** " + "؛ ".join(f"{c}: " + "، ".join(f"{s} {v:.2f}" for s, v in r.items() if v) for c, r in st.iterrows()))
line(f"- نسبة الإلغاء في التوصيل: **{st.loc['توصيل', 'ملغي']:.2f}%**")
line(f"- نسبة الإرجاع داخل الفرع: **{st.loc['داخل الفرع', 'مرتجع']:.2f}%**")
bc = done.groupby("القناة")["الإجمالي"].mean()
line("- متوسط السلة المكتملة لكل قناة: " + "، ".join(f"{c} {n(v, 2)}" for c, v in bc.items()))
dl = d[(d["القناة"] == "توصيل") & d["مدة_التوصيل_دقيقة"].notna()]
line(f"- متوسط مدة التوصيل: **{dl['مدة_التوصيل_دقيقة'].mean():.1f} دقيقة**؛ الأبطأ: " +
     "، ".join(f"{c} {v:.1f}" for c, v in dl.groupby("المدينة")["مدة_التوصيل_دقيقة"].mean().sort_values(ascending=False).head(3).items()))
line(f"- متى بدأ التوصيل في غير المدن الكبرى؟ أول طلب توصيل في «تبوك»: {d[(d['القناة'] == 'توصيل') & (d['المدينة'] == 'تبوك')]['t'].min():%Y-%m-%d}")

h("7) طرق الدفع")
pm = pd.crosstab(d["y"], d["طريقة_الدفع"], normalize="index") * 100
line("| السنة | " + " | ".join(pm.columns) + " |")
line("|---|" + "---|" * len(pm.columns))
for y, r in pm.iterrows():
    line(f"| {y} | " + " | ".join(f"{v:.1f}%" for v in r) + " |")
line("")
line("**الاتجاه:** النقد يتراجع، وApple Pay وتمارا يرتفعان، ومدى الأكبر دائماً.")

h("8) رمضان والأعياد (التقويم الهجري يتغير كل سنة)")
daily = d.groupby("day").agg(orders=("رقم_الطلب", "size"))
daily_s = done.groupby("day")["الإجمالي"].sum()
for y, (s, e) in RAMADAN.items():
    s, e = pd.Timestamp(s), pd.Timestamp(e)
    ram = daily.loc[s:e, "orders"].mean()
    before4 = daily.loc[s - pd.Timedelta(days=35):s - pd.Timedelta(days=8), "orders"].mean()
    week_before = daily.loc[s - pd.Timedelta(days=7):s - pd.Timedelta(days=1), "orders"].mean()
    bk_r = done[(done["day"] >= s) & (done["day"] <= e)]["الإجمالي"].mean()
    bk_o = done[(done["y"] == y) & ~((done["day"] >= s) & (done["day"] <= e))]["الإجمالي"].mean()
    eid = pd.Timestamp(FITR[y])
    eid_days = daily.loc[eid:eid + pd.Timedelta(days=2), "orders"].mean()
    line(f"- **{y}** (رمضان {s:%Y-%m-%d} → {e:%Y-%m-%d}):")
    line(f"  - متوسط الطلبات اليومية في رمضان {ram:,.0f} مقابل {before4:,.0f} في الأسابيع التي سبقته ({(ram / before4 - 1) * 100:+.1f}%)")
    line(f"  - أسبوع ما قبل رمضان {week_before:,.0f} يومياً ({(week_before / before4 - 1) * 100:+.1f}%)")
    line(f"  - متوسط السلة في رمضان {bk_r:,.2f} مقابل {bk_o:,.2f} في بقية السنة ({(bk_r / bk_o - 1) * 100:+.1f}%)")
    line(f"  - أيام عيد الفطر الثلاثة {eid_days:,.0f} يومياً ({(eid_days / before4 - 1) * 100:+.1f}%)")
hr = d.groupby([d["t"].dt.hour])["رقم_الطلب"].size()
ram_mask = np.zeros(len(d), bool)
for s, e in RAMADAN.values():
    ram_mask |= ((d["day"] >= s) & (d["day"] <= e)).values
hr_r = d[ram_mask].groupby(d[ram_mask]["t"].dt.hour).size()
line(f"- ساعة الذروة في الأيام العادية: **{d[~ram_mask]['t'].dt.hour.value_counts().idxmax()}:00**؛ "
     f"وفي رمضان: **{hr_r.idxmax()}:00** (بعد الإفطار)")

h("9) يوم الراتب والأسبوع")
dd = daily.copy()
dd["dom"] = dd.index.day
a = dd[dd["dom"] >= 27]["orders"].mean()
b = dd[(dd["dom"] >= 20) & (dd["dom"] <= 26)]["orders"].mean()
line(f"- متوسط الطلبات اليومية من يوم 27 إلى آخر الشهر: **{a:,.0f}**، مقابل **{b:,.0f}** من 20 إلى 26 ({(a / b - 1) * 100:+.1f}%)")
wd = daily.groupby(daily.index.dayofweek)["orders"].mean()
line("- متوسط الطلبات حسب اليوم: " + "، ".join(f"{DAYS_AR[i]} {v:,.0f}" for i, v in wd.items()))
line(f"- أقوى يوم: **{DAYS_AR[wd.idxmax()]}**؛ أضعف يوم: **{DAYS_AR[wd.idxmin()]}**")

h("10) الصيف حسب المدينة (يوليو-أغسطس مقابل مايو-يونيو وسبتمبر-أكتوبر)")
for c in ["الرياض", "بريدة", "جدة", "الطائف", "أبها", "الباحة"]:
    x = d[d["المدينة"] == c]
    per = x.groupby([x["y"], x["t"].dt.month]).size()
    sm = per[per.index.get_level_values(1).isin([7, 8])].mean()
    ot = per[per.index.get_level_values(1).isin([5, 6, 9, 10])].mean()
    line(f"- {c}: {(sm / ot - 1) * 100:+.1f}%")

h("11) أحداث الفروع (يجب أن تلاحظها المنصة)")
planted = json.loads((KEY / "_planted.json").read_text(encoding="utf-8"))
name = br.set_index("رمز_الفرع")["اسم_الفرع"]
m = d.groupby(["رمز_الفرع", d["t"].dt.to_period("M")]).size()
c = planted["competitor_branch"]
x = m.loc[c]
bef = x[(x.index >= pd.Period("2024-03")) & (x.index <= pd.Period("2024-08"))].mean()
aft = x[(x.index >= pd.Period("2024-09")) & (x.index <= pd.Period("2025-02"))].mean()
line(f"- **تراجع مفاجئ:** {name[c]} ({c}) بدأ يتراجع من سبتمبر 2024. متوسط الطلبات الشهرية "
     f"{bef:,.0f} في الأشهر الستة قبل ذلك، ثم {aft:,.0f} في الستة بعده ({(aft / bef - 1) * 100:+.1f}%)، والسبب غير موجود في البيانات.")
c = planted["renovated_branch"]
x = m.loc[c]
line(f"- **فرع متوقف:** {name[c]} ({c}) بلا طلبات في يوليو وأغسطس 2024 "
     f"(يوليو {int(x.get(pd.Period('2024-07'), 0))}، أغسطس {int(x.get(pd.Period('2024-08'), 0))}).")
c = planted["star_branch"]
ys = done[done["رمز_الفرع"] == c].groupby("y")["الإجمالي"].sum()
line(f"- **أسرع نمو:** {name[c]} ({c}): {', '.join(f'{y}: {v:,.0f}' for y, v in ys.items())} "
     f"(نمو 2025 عن 2023 {(ys[2025] / ys[2023] - 1) * 100:+.1f}%).")
c = planted["weak_branch"]
line(f"- **فرع ضعيف:** {name[c]} ({c}): متوسط يومي {per_day.get(c, float('nan')):,.0f} ريال "
     f"مقابل {per_day.median():,.0f} لمتوسط الفروع.")
line("- **الفروع الجديدة خلال الفترة:**")
for c in sorted(planted["new_branches"], key=lambda k: br.set_index("رمز_الفرع").loc[k, "تاريخ_الافتتاح"]):
    first = d[d["رمز_الفرع"] == c]["t"].min()
    line(f"  - {name[c]} ({c}): افتُتح {br.set_index('رمز_الفرع').loc[c, 'تاريخ_الافتتاح']}، أول طلب {first:%Y-%m-%d}، "
         f"مبيعات {done[done['رمز_الفرع'] == c]['الإجمالي'].sum():,.0f}")

h("12) العملاء وبرنامج الولاء")
mem = d["رقم_العميل"].notna()
line(f"- نسبة طلبات الأعضاء: **{mem.mean() * 100:.1f}%** (2023 {mem[d['y'] == 2023].mean() * 100:.1f}% ← 2025 {mem[d['y'] == 2025].mean() * 100:.1f}%)")
line(f"- عدد العملاء المختلفين: **{n(d['رقم_العميل'].nunique())}**")
bm = done.groupby(done["رقم_العميل"].notna())["الإجمالي"].mean()
line(f"- متوسط السلة: الأعضاء {bm[True]:,.2f} مقابل غير الأعضاء {bm[False]:,.2f}")
top = d["رقم_العميل"].value_counts().head(3)
line("- أكثر العملاء طلباً: " + "، ".join(f"{k} ({v} طلب)" for k, v in top.items()))

h("13) العروض والخصومات")
pc = d.groupby("كود_الخصم").agg(n=("رقم_الطلب", "size"), disc=("قيمة_الخصم", "sum")).sort_values("disc", ascending=False)
for k, r in pc.iterrows():
    line(f"- {k}: {n(r.n)} طلب، خصم {n(r.disc, 2)} ريال")
line(f"- نسبة الطلبات التي استخدمت كود خصم: {d['كود_الخصم'].notna().mean() * 100:.1f}%")
for y, x in zip((2023, 2024, 2025), ("2023-11-24", "2024-11-29", "2025-11-28")):
    x = pd.Timestamp(x)
    wk = daily.loc[x - pd.Timedelta(days=6):x + pd.Timedelta(days=3), "orders"].mean()
    ref = daily.loc[x - pd.Timedelta(days=34):x - pd.Timedelta(days=7), "orders"].mean()
    el = d[(d["day"] >= x - pd.Timedelta(days=6)) & (d["day"] <= x + pd.Timedelta(days=3))]["القسم_الأكبر"].eq("الإلكترونيات").mean()
    el0 = d[(d["day"] >= x - pd.Timedelta(days=34)) & (d["day"] < x - pd.Timedelta(days=6))]["القسم_الأكبر"].eq("الإلكترونيات").mean()
    line(f"- الجمعة البيضاء {y}: الطلبات اليومية {(wk / ref - 1) * 100:+.1f}%، وحصة الإلكترونيات {el0 * 100:.1f}% ← {el * 100:.1f}%")

h("14) الأقسام")
dp = d["القسم_الأكبر"].value_counts(normalize=True) * 100
line("- " + "، ".join(f"{k} {v:.1f}%" for k, v in dp.items()))
for y, x in zip((2023, 2024, 2025), ("2023-08-20", "2024-08-18", "2025-08-24")):
    x = pd.Timestamp(x)
    s = d[(d["day"] >= x - pd.Timedelta(days=12)) & (d["day"] < x + pd.Timedelta(days=5))]["القسم_الأكبر"].eq("القرطاسية").mean()
    line(f"- العودة للمدارس {y}: حصة القرطاسية {s * 100:.1f}% مقابل {dp['القرطاسية']:.1f}% طوال الفترة")

(KEY / "أسواق_الريحان_الإجابات_المتوقعة.md").write_text("\n".join(L) + "\n", encoding="utf-8")
(KEY / "answers.json").write_text(json.dumps(J, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
print("\n".join(L))
