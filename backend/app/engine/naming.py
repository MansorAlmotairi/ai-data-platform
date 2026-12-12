"""Clear names for the numbers on a dashboard, for any domain.

A column's name describes ONE record ("قيمة الطلب" = the value of an order). A card shows an aggregate of many,
so its name must say so: "إجمالي قيمة الطلبات", "عدد الطلبات", "عدد العملاء" - never the column's own name,
never a technical word ("السجلات", "عدد مختلف"). Arabic plurals are irregular, so the nouns businesses count are
listed; anything else falls back to a neutral but correct phrasing."""

from __future__ import annotations

import re

# singular -> plural (both without the article); the article is put back as in the original word
PLURALS = {
    "طلب": "طلبات", "فاتورة": "فواتير", "عميل": "عملاء", "زبون": "زبائن", "مريض": "مرضى", "طالب": "طلاب",
    "موظف": "موظفين", "منتج": "منتجات", "صنف": "أصناف", "زيارة": "زيارات", "مندوب": "مناديب", "مطعم": "مطاعم",
    "طبيب": "أطباء", "فرع": "فروع", "سائق": "سائقين", "مورد": "موردين", "شحنة": "شحنات", "حجز": "حجوزات",
    "مطالبة": "مطالبات", "عضو": "أعضاء", "اشتراك": "اشتراكات", "سيارة": "سيارات", "عقد": "عقود", "وحدة": "وحدات",
    "مستأجر": "مستأجرين", "سجل": "سجلات", "عملية": "عمليات", "معاملة": "معاملات", "مكالمة": "مكالمات",
    "تذكرة": "تذاكر", "رحلة": "رحلات", "شكوى": "شكاوى", "مشروع": "مشاريع", "قسم": "أقسام", "مستشفى": "مستشفيات",
    "فني": "فنيين", "مدرب": "مدربين", "معلم": "معلمين", "مادة": "مواد", "دورة": "دورات", "مخزن": "مخازن",
    "مستودع": "مستودعات", "حساب": "حسابات", "قرض": "قروض", "دفعة": "دفعات", "إيصال": "إيصالات", "شحنات": "شحنات",
    "توصيلة": "توصيلات", "غرفة": "غرف", "ضيف": "ضيوف", "نزيل": "نزلاء", "مشترك": "مشتركين", "مستخدم": "مستخدمين",
    "حادث": "حوادث", "مهمة": "مهام", "خدمة": "خدمات", "سطر": "أسطر",
    "مدينة": "مدن", "منطقة": "مناطق", "حي": "أحياء", "محافظة": "محافظات", "دولة": "دول", "عيادة": "عيادات",
    "وكيل": "وكلاء", "شركة": "شركات", "ممرض": "ممرضين", "مركز": "مراكز", "متجر": "متاجر", "نقطة": "نقاط", "مكتب": "مكاتب",
}
EN_PLURAL = {"Order": "Orders", "Customer": "Customers", "Patient": "Patients", "Student": "Students", "Employee": "Employees",
             "Product": "Products", "Visit": "Visits", "Driver": "Drivers", "Restaurant": "Restaurants", "Doctor": "Doctors",
             "Branch": "Branches", "Invoice": "Invoices", "Claim": "Claims", "Booking": "Bookings", "Member": "Members"}
PREFIXES = ("رقم ", "معرف ", "معرّف ", "كود ", "رمز ", "اسم ", "هوية ")
AGGREGATE_WORDS = ("إجمالي", "مجموع", "عدد", "متوسط", "نسبة", "معدل", "المبيعات", "الإيرادات")


def _plural_word(w: str) -> str | None:
    art = w.startswith("ال")
    base = w[2:] if art else w
    p = PLURALS.get(base)
    return ("ال" + p if art else p) if p else None


def entity_plural(label_ar: str) -> str | None:
    """«رقم العميل» -> «العملاء», «رقم الطلب» -> «الطلبات», «اسم المطعم» -> «المطاعم»; None when unknown."""
    s = re.sub(r"\s*\(.*?\)\s*", " ", label_ar).strip()
    for p in PREFIXES:
        if s.startswith(p):
            s = s[len(p):].strip()
            break
    words = s.split()
    if not words:
        return None
    pl = _plural_word(words[0]) or _plural_word("ال" + words[0])
    if not pl:
        return None
    if not pl.startswith("ال"):
        pl = "ال" + pl
    # a following adjective would need its own plural («الطبيب المعالج» -> «الأطباء المعالجين»): the noun alone
    # is clear and always correct; a following noun («طلب التوصيل» -> «طلبات التوصيل») is kept
    rest = [w for w in words[1:] if not w.startswith("ال") or _plural_word(w) is None and not w.endswith(("ي", "ية", "ة"))]
    rest = words[1:] if rest == words[1:] and not any(w.startswith("ال") for w in words[1:]) else []
    return " ".join([pl] + rest)


def count_label(label: dict) -> dict:
    """The number of distinct things a column identifies: «رقم العميل» -> «عدد العملاء»."""
    ar = entity_plural(label["ar"])
    en_base = re.sub(r"\s*(ID|Id|Number|No\.?|Name|Code)\s*$", "", label["en"]).strip()
    en = EN_PLURAL.get(en_base, en_base + "s" if en_base and not en_base.endswith("s") else en_base)
    return {"ar": f"عدد {ar}" if ar else f"عدد القيم المختلفة في «{label['ar']}»",
            "en": f"Number of {en}" if en else f"Distinct values of «{label['en']}»"}


def total_label(label: dict, bare: dict | None = None) -> dict:
    """A sum of a per-record amount: «قيمة الطلب» -> «إجمالي قيمة الطلبات», «المسافة (كم)» -> «إجمالي المسافة (كم)».
    A name that already says total («التكلفة الإجمالية») stays; a bare «الإجمالي» becomes `bare` (e.g. total sales)."""
    ar = label["ar"].strip()
    if bare and re.sub(r"\s*\(.*?\)", "", ar).strip() in ("الإجمالي", "إجمالي", "المجموع", "المبلغ", "المبلغ الإجمالي"):
        return bare
    if any(ar.startswith(w) for w in AGGREGATE_WORDS) or any(w in ar for w in ("إجمالي", "الإجمالي", "الإجمالية", "مجموع")):
        out_ar = ar
    else:
        words = ar.split()
        words = [(_plural_word(w) or w) if i > 0 else w for i, w in enumerate(words)]  # the thing counted, not the measure
        out_ar = "إجمالي " + " ".join(words)
    en = label["en"].strip()
    out_en = en if re.search(r"\b(Total|Sum|Number|Average|Count)\b", en, re.I) else f"Total {en}"
    return {"ar": out_ar, "en": out_en}


def rows_label(id_label: dict | None, table_label: dict, table: str, grain: dict | None) -> dict:
    """What one row is, counted: «عدد الطلبات» from the id column («رقم الطلب») or the grain («صف واحد = طلب
    توصيل واحد»), else the table's own name, else a neutral word."""
    if id_label:
        c = count_label(id_label)
        if not c["ar"].startswith("عدد القيم"):
            return c
    if grain and grain.get("ar"):
        m = re.search(r"=\s*(\S+)", grain["ar"])
        if m:
            pl = _plural_word(m.group(1)) or _plural_word("ال" + m.group(1))
            if pl:
                en = re.search(r"=\s*one\s+(.+)$", grain.get("en", ""), re.I)
                en_n = (en.group(1).strip().rstrip(".") + "s") if en else "records"
                return {"ar": f"عدد {pl if pl.startswith('ال') else 'ال' + pl}", "en": f"Number of {en_n}"}
    readable = table_label["ar"] != table or ("_" not in table and any("؀" <= ch <= "ۿ" for ch in table))
    if readable:
        en = table_label["en"]
        ar = table_label["ar"]
        ar = re.sub(r"ون$", "ين", ar) if " " not in ar else ar  # «عدد الموظفون» -> «عدد الموظفين» (genitive)
        return {"ar": f"عدد {ar}",
                "en": "Records" if any("؀" <= ch <= "ۿ" for ch in en) else f"{en} (records)"}
    return {"ar": "عدد السجلات", "en": "Records"}


def unit_noun(label: dict) -> dict:
    """The thing a column names, without «رقم / رمز / اسم»: «رمز الفرع» -> «الفرع», «Branch Code» -> «Branch»."""
    ar = re.sub(r"\s*\(.*?\)\s*", " ", label["ar"]).strip()
    for p in PREFIXES:
        if ar.startswith(p):
            ar = ar[len(p):].strip()
            break
    en = re.sub(r"\s*\b(ID|Id|Number|No\.?|Name|Code)\s*$", "", label["en"]).strip() or label["en"]
    return {"ar": ar or label["ar"], "en": en}


def plural_noun(label: dict) -> dict | None:
    """«رمز الفرع» -> «الفروع» / «branches»; None when the Arabic plural is not known (never a wrong plural)."""
    ar = entity_plural(label["ar"])
    if not ar:
        return None
    en = unit_noun(label)["en"]
    en = EN_PLURAL.get(en, en if en.endswith("s") else (en[:-1] + "ies" if en.endswith("y") else en + "es" if en.endswith(("ch", "sh", "x")) else en + "s"))
    return {"ar": ar, "en": en.lower()}


AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]


def month_label(d) -> dict:
    """date(2025, 12, 1) -> «ديسمبر 2025» / «December 2025»."""
    return {"ar": f"{AR_MONTHS[d.month - 1]} {d.year}", "en": f"{EN_MONTHS[d.month - 1]} {d.year}"}


def one_of(rows: dict) -> dict:
    """«عدد الطلبات» -> «لكل طلب» / «per order»; «لكل سجل» when the noun is not known."""
    ar = rows["ar"].removeprefix("عدد ").strip()
    base = ar[2:] if ar.startswith("ال") else ar
    single = next((s for s, p in PLURALS.items() if p == base and s != p), None)
    en = re.sub(r"^Number of\s+", "", rows["en"]).strip()
    en = en[:-1] if en.endswith("s") and " " not in en else "record"
    return {"ar": f"لكل {single}" if single else "لكل سجل", "en": f"per {en.lower()}"}


def singular(plural_ar: str) -> str | None:
    """«الأطباء» -> «طبيب», «الزيارات» -> «زيارة»; None when unknown."""
    w = plural_ar.strip().split()[0] if plural_ar.strip() else ""
    base = w[2:] if w.startswith("ال") else w
    return next((s for s, p in PLURALS.items() if p == base and s != p), None)


FEMININE_WORDS = {"رسوم", "أرباح", "مصاريف", "مصروفات", "نفقات", "خسائر", "أجور", "رواتب", "عوائد", "حوافز"}


def is_feminine(label_ar: str) -> bool:
    """Grammatical gender of an Arabic measure name, from its first word: «التكلفة الإجمالية», «المبيعات» and
    «الرسوم» take a feminine verb (ارتفعت), «إجمالي المبيعات» and «عدد الطلبات» a masculine one (ارتفع)."""
    words = str(label_ar or "").replace("«", "").replace("»", "").split()
    if not words:
        return False
    w = words[0]
    w = w[2:] if w.startswith("ال") and len(w) > 3 else w
    w = w.rstrip("،.:")
    return w.endswith("ة") or w.endswith("ات") or w in FEMININE_WORDS


def verb(label_ar: str, masc: str) -> str:
    """The verb agreeing with the measure: verb("التكلفة الإجمالية", "ارتفع") -> «ارتفعت»."""
    return masc + "ت" if is_feminine(label_ar) else masc
