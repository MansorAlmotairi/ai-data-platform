// Progress messages sent by the agents (English) -> Arabic.
const AR: [RegExp, string | ((m: RegExpMatchArray) => string)][] = [
  [/^started$/, "بدأ"],
  [/^done in ([\d.]+)s$/, (m) => `اكتمل خلال ${m[1]} ثانية`],
  [/^reading files$/, "قراءة الملفات"],
  [/^inferring column types and profiling$/, "تحديد أنواع الأعمدة ووصفها إحصائياً"],
  [/^understanding the meaning of the data$/, "فهم معنى البيانات"],
  [/^checking duplicates, types, missing values and ranges$/, "فحص التكرار والأنواع والقيم الناقصة والنطاقات"],
  [/^checking validation rules$/, "فحص قواعد التحقق"],
  [/^looking for outliers$/, "البحث عن القيم الشاذة"],
  [/^planning the key performance indicators$/, "تخطيط مؤشرات الأداء"],
  [/^computing and verifying (\d+) KPIs$/, (m) => `حساب ${m[1]} مؤشراً والتحقق منها`],
  [/^forecasting (\d+) time series$/, (m) => `توقع ${m[1]} سلسلة زمنية`],
  [/^writing findings and recommendations from (\d+) verified facts$/, (m) => `كتابة النتائج والتوصيات من ${m[1]} حقيقة محققة`],
  [/^fixing (\d+) problems in the generated text$/, (m) => `تصحيح ${m[1]} ملاحظة في النص المولّد`],
  [/^looking for opportunities and risks$/, "البحث عن الفرص والمخاطر"],
  [/^(\d+) recommendations$/, (m) => `${m[1]} توصية`],
];

export function agentMessage(msg: string, lang: string): string {
  if (lang !== "ar") return msg;
  for (const [re, out] of AR) {
    const m = msg.match(re);
    if (m) return typeof out === "string" ? out : out(m);
  }
  return msg;
}
