"""Bilingual (ar/en) texts for data-quality issues."""

ISSUE_TEXT = {
    "duplicate_row": (
        "{count} صفاً مكرراً بالكامل في جدول {table} ({why})",
        "{count} fully duplicated rows in table {table} ({why})",
        "احذف النسخ المكررة واحتفظ بنسخة واحدة.",
        "Remove the extra copies and keep one.",
    ),
    "duplicate_block": (
        "{count} صفاً في جدول {table} ضمن {blocks} كتلة منسوخة من أسطر سابقة (يبدو أن جزءاً من الملف لُصق مرتين)",
        "{count} rows in table {table} form {blocks} block(s) copied from earlier rows (part of the file seems pasted twice)",
        "احذف الكتلة المكررة من الملف المصدر.",
        "Remove the repeated block from the source file.",
    ),
    "identical_rows": (
        "{count} صفاً مطابقاً تماماً لصفوف أخرى في جدول {table}، {why}",
        "{count} rows in table {table} are identical to other rows, {why}",
        "إذا كانت نسخاً خاطئة فاختر «استبعاد النسخ الزائدة» في صفحة فهم البيانات.",
        "If they are wrong copies, choose 'exclude extra copies' on the Understanding page.",
    ),
    "filled_value": (
        "{count} قيمة ناقصة في «{column}» كُملت حسابياً ({formula})",
        "{count} missing values in «{column}» were filled by calculation ({formula})",
        "القيم المكمّلة محسوبة بيقين من أعمدة السطر نفسه؛ أكمل الملف المصدر إن أمكن.",
        "Filled values are computed exactly from the same row; complete the source file if possible.",
    ),
    "duplicate_key": (
        "{count} قيمة مكررة في العمود «{column}» الذي يجب أن يكون فريداً",
        "{count} repeated values in «{column}», which should be unique",
        "تأكد من أن لكل سجل معرّفاً فريداً.",
        "Make sure every record has its own identifier.",
    ),
    "invalid_type": (
        "{count} قيمة غير صالحة في العمود «{column}» (المتوقع: {expected})",
        "{count} invalid values in «{column}» (expected: {expected})",
        "صحّح القيم لتكون بالصيغة الصحيحة.",
        "Correct the values to the expected format.",
    ),
    "missing_value": (
        "{count} قيمة ناقصة في العمود «{column}» ({pct}%)",
        "{count} missing values in «{column}» ({pct}%)",
        "أكمل القيم الناقصة إن أمكن.",
        "Fill in the missing values if possible.",
    ),
    "explained_missing": (
        "{count} خلية فارغة في «{column}» وهذا طبيعي: الفراغ يحدث فقط عندما {condition}",
        "{count} empty cells in «{column}», which is expected: they occur only when {condition}",
        "لا يلزم إجراء؛ هذه الخلايا لم تُستبعد، والحسابات تتجاهل الفراغ ولا تعتبره صفراً.",
        "No action needed; nothing was excluded, and calculations skip blanks instead of treating them as zero.",
    ),
    "negative_value": (
        "{count} قيمة سالبة في العمود «{column}» ولا يمكن أن يكون سالباً",
        "{count} negative values in «{column}», which cannot be negative",
        "راجع هذه القيم وصحّحها.",
        "Review and correct these values.",
    ),
    "non_positive_value": (
        "{count} قيمة صفرية أو سالبة في العمود «{column}» ويجب أن يكون أكبر من صفر",
        "{count} zero or negative values in «{column}», which must be above zero",
        "راجع هذه القيم وصحّحها.",
        "Review and correct these values.",
    ),
    "out_of_range": (
        "{count} قيمة خارج المدى المقبول ({range}) في العمود «{column}»",
        "{count} values outside the valid range ({range}) in «{column}»",
        "راجع هذه القيم، فهي مستحيلة منطقياً.",
        "Review these values; they are logically impossible.",
    ),
    "future_date": (
        "{count} تاريخاً في المستقبل في العمود «{column}»",
        "{count} future dates in «{column}»",
        "تحقق من التواريخ، فقد تكون أخطاء إدخال.",
        "Check these dates; they are likely entry mistakes.",
    ),
    "possible_future_date": (
        "{count} تاريخاً في المستقبل في العمود «{column}»؛ قد تكون صحيحة لكنها قليلة جداً مقارنة ببقية القيم",
        "{count} future dates in «{column}»; they may be valid but are very rare compared to the rest",
        "تحقق منها. لم تُستبعد من التحليل.",
        "Check them. They were NOT excluded from analysis.",
    ),
    "rule_violation": (
        "{count} سجلاً يخالف القاعدة: {rule}",
        "{count} records break the rule: {rule}",
        "راجع القيم المرتبطة في هذه السجلات.",
        "Review the related values in these records.",
    ),
    "suspicious_rule": (
        "القاعدة «{rule}» تنطبق على {count} سجلاً ({pct}%)، وهذا كثير؛ قد تكون القاعدة نفسها غير دقيقة",
        "The rule «{rule}» flags {count} records ({pct}%), which is a lot; the rule itself may be wrong",
        "لم تُستبعد هذه السجلات من التحليل. راجع القاعدة.",
        "These records were NOT excluded from analysis. Review the rule.",
    ),
    "referential_integrity": (
        "{count} سجلاً في «{column}» تشير إلى قيم غير موجودة في {target}",
        "{count} records in «{column}» point to values missing from {target}",
        "أضف السجلات الناقصة في الجدول المرتبط أو صحّح المعرّفات.",
        "Add the missing records to the related table or fix the identifiers.",
    ),
    "outlier": (
        "{count} قيمة شاذة في العمود «{column}» (تختلف أكثر من {factor} مرات عن المعتاد لنفس «{group}»)",
        "{count} outliers in «{column}» (over {factor}x away from the usual value for the same «{group}»)",
        "تحقق من هذه القيم، فقد تكون أخطاء إدخال (مثل فاصلة عشرية في غير مكانها).",
        "Check these values; they may be entry mistakes (e.g. a misplaced decimal point).",
    ),
    "gross_outlier": (
        "{count} قيمة مستحيلة تقريباً في «{column}»: أكبر من {factor} أضعاف ما تصل إليه 99% من القيم (حتى {p99})",
        "{count} near-impossible values in «{column}»: over {factor}x what 99% of the values reach (up to {p99})",
        "صحّح هذه القيم من المصدر؛ استُبعدت هذه الخلايا فقط من الحسابات وبقي باقي السجل.",
        "Correct these values at the source; only these cells were left out of the calculations, the rest of each record stays.",
    ),
    "unexpected_missing": (
        "{count} سجلاً فيها «{group}» = {value} بلا «{column}»، مع أن هذه الحالة تحمل قيمة في {share}% من سجلاتها",
        "{count} records with «{group}» = {value} have no «{column}», although this case has one in {share}% of its records",
        "أكمل هذه القيم من المصدر؛ غالباً سقطت أثناء الإدخال. لم تُستبعد السجلات من التحليل.",
        "Fill these in at the source; they were most likely lost on entry. The records were NOT excluded from analysis.",
    ),
    "possible_outlier": (
        "{count} قيمة متطرفة جداً في العمود «{column}» مقارنة ببقية القيم",
        "{count} extreme values in «{column}» compared to the rest",
        "راجعها؛ قد تكون صحيحة. لم تُستبعد من التحليل.",
        "Review them; they may be correct. They were NOT excluded from analysis.",
    ),
}

TYPE_NAMES = {
    "integer": ("عدد صحيح", "whole number"),
    "float": ("رقم", "number"),
    "date": ("تاريخ", "date"),
    "timestamp": ("تاريخ ووقت", "date-time"),
}


def issue_text(kind: str, **fmt) -> tuple[dict, dict]:
    ar, en, fix_ar, fix_en = ISSUE_TEXT[kind]
    fmt_ar = {k: (v[0] if isinstance(v, tuple) else v) for k, v in fmt.items()}
    fmt_en = {k: (v[1] if isinstance(v, tuple) else v) for k, v in fmt.items()}
    return ({"ar": ar.format(**fmt_ar), "en": en.format(**fmt_en)}, {"ar": fix_ar, "en": fix_en})
