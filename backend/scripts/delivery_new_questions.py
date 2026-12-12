"""A second, brand-new set of questions on the delivery trial (none of them asked before), with answers computed
by pandas from the clean rows only - never run through the platform."""

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "trial_files" / "delivery_new_questions.md"
df = pd.read_csv(HERE / "_delivery_clean_truth.csv", encoding="utf-8-sig")
df["t"] = pd.to_datetime(df["وقت_الطلب"])
df["m"] = df.t.dt.strftime("%Y-%m")
df["h"] = df.t.dt.hour
df["wd"] = df.t.dt.day_of_week          # Monday = 0 ... Friday = 4
dl = df[df["حالة_الطلب"] == "تم التوصيل"].copy()
dl["late"] = dl["متأخر"] == "نعم"
f = lambda v, d=2: f"{v:,.{d}f}"  # noqa: E731
rows = []
add = lambda q, a, kind: rows.append((q, a, kind))  # noqa: E731

# 1 comparison between two cities
a = dl.groupby("المدينة")["قيمة_الطلب"].mean()
add("ما متوسط قيمة الطلب المسلّم في جدة مقارنة بالرياض؟",
    f"جدة {f(a['جدة'])} ريال — الرياض {f(a['الرياض'])} ريال (الفرق {f(a['جدة'] - a['الرياض'])})", "مقارنة")
# 2 share of a payment method (all orders)
n_cash = (df["طريقة_الدفع"] == "الدفع عند الاستلام").sum()
add("كم طلباً كانت طريقة دفعه «الدفع عند الاستلام»، وما نسبته من كل الطلبات؟",
    f"{n_cash:,} طلباً من {len(df):,} = {f(n_cash / len(df) * 100, 1)}%", "نسبة")
# 3 best rated cuisine
r = dl[dl["تقييم_العميل"].notna()].groupby("نوع_المطبخ")["تقييم_العميل"].agg(["mean", "size"]).sort_values("mean", ascending=False)
add("أي نوع مطبخ حصل على أعلى متوسط تقييم من العملاء؟ وأيها الأقل؟",
    f"الأعلى «{r.index[0]}» {f(r['mean'].iloc[0])} ({int(r['size'].iloc[0])} تقييماً) — الأقل «{r.index[-1]}» {f(r['mean'].iloc[-1])}", "ترتيب")
# 4 late rate in the evening peak vs the rest of the day
peak = dl.h.between(19, 22)
add("ما نسبة الطلبات المتأخرة بين الساعة 7 مساءً و11 مساءً (19:00–22:59) مقارنة ببقية اليوم؟",
    f"وقت الذروة {f(dl[peak].late.mean() * 100, 1)}% — بقية اليوم {f(dl[~peak].late.mean() * 100, 1)}%", "صعب: فلتر على الساعة")
# 5 loyal customers
c = df.groupby("رقم_العميل").size()
add("كم عميلاً طلب أكثر من 10 مرات (كل الطلبات بأي حالة)؟",
    f"{(c > 10).sum():,} عميلاً (من {c.size:,} عميل) — أكثرهم طلباً «{c.idxmax()}» بـ {c.max()} طلباً", "صعب: تجميع على تجميع")
# 6 district with the longest trips in Riyadh
d = dl[dl["المدينة"] == "الرياض"].groupby("الحي")["المسافة_كم"].mean().sort_values(ascending=False)
add("في الرياض، أي حي أطول متوسط مسافة توصيل؟",
    f"«{d.index[0]}» {f(d.iloc[0])} كم — التالي «{d.index[1]}» {f(d.iloc[1])} كم", "ترتيب مع فلتر")
# 7 total driver pay in a month
nov = df[df.m == "2025-11"]
add("كم بلغ إجمالي أجور المناديب في نوفمبر 2025؟",
    f"{f(nov['أجر_المندوب'].sum())} ريال", "مجموع بفترة")
# 8 restaurant cancellations for pizza
pz = df[df["نوع_المطبخ"] == "بيتزا"]
add("ما نسبة الطلبات التي ألغاها المطعم في مطاعم البيتزا؟",
    f"{(pz['حالة_الطلب'] == 'ملغي من المطعم').sum()} من {len(pz)} طلب بيتزا = {f((pz['حالة_الطلب'] == 'ملغي من المطعم').mean() * 100, 1)}%", "نسبة مع فلتر")
# 9 top restaurants by platform commission in Dammam
cm = df[df["المدينة"] == "الدمام"].groupby("اسم_المطعم")["عمولة_المنصة"].sum().sort_values(ascending=False)
add("ما أعلى 3 مطاعم في الدمام من حيث العمولة التي حصلت عليها المنصة؟",
    "، ".join(f"«{k}» {f(v)}" for k, v in cm.head(3).items()), "ترتيب مع فلتر")
# 10 Friday vs the other days
fr = dl.wd == 4
add("هل التوصيل يوم الجمعة أبطأ من بقية الأيام؟ (متوسط مدة التوصيل)",
    f"الجمعة {f(dl[fr]['مدة_التوصيل_دقيقة'].mean(), 1)} دقيقة — بقية الأيام {f(dl[~fr]['مدة_التوصيل_دقيقة'].mean(), 1)} دقيقة", "مقارنة بيوم الأسبوع")
# 11 monthly trend of average order value
mv = dl.groupby("m")["قيمة_الطلب"].mean()
add("كيف تغيّر متوسط قيمة الطلب المسلّم من شهر لآخر؟",
    " ، ".join(f"{k}: {f(v)}" for k, v in mv.items()), "اتجاه زمني")
# 12 forecast (no single right number - a sensible range)
mo = df.groupby("m").size()
add("كم طلباً تتوقع في ديسمبر 2025؟",
    f"لا توجد إجابة واحدة صحيحة. الأشهر الأخيرة: سبتمبر {mo['2025-09']}، أكتوبر {mo['2025-10']}، نوفمبر {mo['2025-11']} "
    f"والنمو منذ يونيو حوالي 10%؛ الإجابة المعقولة تقريباً بين {int(mo.iloc[-3:].mean() * 0.95):,} و{int(mo.iloc[-3:].mean() * 1.12):,} "
    f"مع نطاق ثقة.", "توقع")
# 13 advice (judge the reasoning, not one number)
add("كيف أقلل نسبة التأخير في الرياض؟ أعطني توصيات.",
    "يجب أن تذكر من البيانات: المندوب «DRV-1047» (أعلى تأخير)، ومطعم «مندي الديرة» (تجهيز بطيء جداً)، "
    "وزحمة المساء (التأخير أعلى بين 5 و9 مساءً). توصيات عامة بلا أرقام من البيانات = إجابة ضعيفة.", "توصية")
# 14 unsupported (must not invent)
add("ما نسبة العملاء الذين عادوا للطلب بعد تقييم سيئ (1 أو 2)؟",
    "سؤال صعب جداً يحتاج تتبع تسلسل طلبات كل عميل. إن أجاب يجب أن يشرح طريقته بوضوح؛ وإن قال إنه لا يستطيع حسابه بدقة فهذا مقبول. "
    "المرفوض: رقم بلا شرح.", "اختبار الأمانة")
q15 = "ما متوسط رضا المناديب عن العمل؟"
add(q15, "البيانات لا تحتوي على رضا المناديب، فيجب أن يقول ذلك ولا يخترع رقماً.", "اختبار الأمانة")

lines = ["# أسئلة جديدة لاختبار المنصة على بيانات التوصيل", "",
         "لم يُسأل أي منها للنظام من قبل. الإجابات محسوبة بـ pandas من السجلات الصحيحة فقط (9,914) دون تشغيلها على المنصة.", "",
         "ملاحظة: المنصة تحتفظ ببعض السجلات التي فيها خطأ في خلية واحدة فقط (مثل طلب مسلّم بلا مندوب)، "
         "لذلك فرق صغير جداً في الكسور أو في العدد (بضعة طلبات) طبيعي.", "",
         "| # | نوع السؤال | السؤال | الإجابة المتوقعة |", "|---|---|---|---|"]
lines += [f"| {i} | {k} | {q} | {a} |" for i, (q, a, k) in enumerate(rows, 1)]
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(OUT)
for i, (q, a, k) in enumerate(rows, 1):
    print(i, q, "=>", a)
