"""Turning period expressions from a question into exact date ranges (pure code, no LLM).

The LLM only *names* the period ("latest month", "Q2 2025"); the dates are computed here,
and relative expressions are anchored to the end of the data (not today), with the
assumption stated in the answer.
"""

from __future__ import annotations

from datetime import date, timedelta

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
             "نوفمبر", "ديسمبر"]
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December"]
UNITS = ("day", "week", "month", "quarter", "year")


class PeriodError(ValueError):
    pass


def month_end(y: int, m: int) -> date:
    return (date(y + (m == 12), 1 if m == 12 else m + 1, 1)) - timedelta(days=1)


def unit_start(d: date, unit: str) -> date:
    if unit == "day":
        return d
    if unit == "week":
        return d - timedelta(days=d.weekday())
    if unit == "month":
        return date(d.year, d.month, 1)
    if unit == "quarter":
        return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    if unit == "year":
        return date(d.year, 1, 1)
    raise PeriodError(f"unknown unit {unit}")


def shift(start: date, unit: str, n: int) -> date:
    """Start of the unit `n` units after the unit that starts at `start` (n may be negative)."""
    if unit == "day":
        return start + timedelta(days=n)
    if unit == "week":
        return start + timedelta(weeks=n)
    months = {"month": 1, "quarter": 3, "year": 12}[unit] * n
    idx = start.year * 12 + start.month - 1 + months
    return date(idx // 12, idx % 12 + 1, 1)


def unit_end(start: date, unit: str) -> date:
    return shift(start, unit, 1) - timedelta(days=1)


def _int(p: dict, key: str, lo: int, hi: int) -> int:
    try:
        v = int(p[key])
    except (KeyError, TypeError, ValueError):
        raise PeriodError(f"period needs an integer '{key}'") from None
    if not lo <= v <= hi:
        raise PeriodError(f"period '{key}' out of range: {v}")
    return v


def resolve_period(p: dict | None, dmin: date, dmax: date) -> dict | None:
    """Returns {start, end (inclusive), label, assumption?, relative} or None for 'all data'."""
    if not p or p.get("kind", "all") == "all":
        return None
    kind = p["kind"]
    relative = False
    if kind == "year":
        y = _int(p, "year", 1900, 2200)
        start, end = date(y, 1, 1), date(y, 12, 31)
    elif kind == "quarter":
        y, q = _int(p, "year", 1900, 2200), _int(p, "quarter", 1, 4)
        start = date(y, 3 * q - 2, 1)
        end = month_end(y, 3 * q)
    elif kind == "month":
        y, m = _int(p, "year", 1900, 2200), _int(p, "month", 1, 12)
        start, end = date(y, m, 1), month_end(y, m)
    elif kind == "range":
        try:
            start, end = date.fromisoformat(str(p["from"])[:10]), date.fromisoformat(str(p["to"])[:10])
        except (KeyError, ValueError):
            raise PeriodError("range needs 'from' and 'to' as YYYY-MM-DD") from None
        if end < start:
            start, end = end, start
    elif kind in ("latest", "current"):
        unit = p.get("unit", "month")
        if unit not in UNITS:
            raise PeriodError(f"unknown unit {unit}")
        relative = True
        if kind == "current":
            start = unit_start(dmax, unit)
            end = unit_end(start, unit)
        else:
            count = _int(p, "count", 1, 1000) if "count" in p else 1
            skip = _int(p, "skip", 0, 1000) if "skip" in p else 0
            last = unit_start(dmax, unit)
            if unit_end(last, unit) > dmax:  # the unit holding the last date is not complete
                last = shift(last, unit, -1)
            last = shift(last, unit, -skip)
            start, end = shift(last, unit, -(count - 1)), unit_end(last, unit)
    else:
        raise PeriodError(f"unknown period kind {kind}")

    out = {"start": start.isoformat(), "end": end.isoformat(), "label": label(start, end), "relative": relative,
           "covered": "none" if (end < dmin or start > dmax) else ("partial" if (start < dmin or end > dmax) else "full")}
    if relative:
        what = {"ar": "آخر فترة مكتملة في البيانات" if kind == "latest" else "الفترة الأخيرة في البيانات",
                "en": "the latest complete period in the data" if kind == "latest" else "the latest period in the data"}
        out["assumption"] = {
            "ar": f"الفترة المستخدمة: {out['label']['ar']} ({what['ar']}، التي تنتهي في {dmax.isoformat()}).",
            "en": f"Period used: {out['label']['en']} ({what['en']}, which ends on {dmax.isoformat()}).",
        }
    return out


def label(start: date, end: date) -> dict:
    if start.day == 1 and end == month_end(end.year, end.month):
        if start.month == 1 and end.month == 12 and start.year == end.year:
            return {"ar": str(start.year), "en": str(start.year)}
        if start.year == end.year and start.month == end.month:
            return {"ar": f"{AR_MONTHS[start.month - 1]} {start.year}", "en": f"{EN_MONTHS[start.month - 1]} {start.year}"}
        if start.year == end.year and start.month % 3 == 1 and end.month == start.month + 2:
            q = (start.month + 2) // 3
            return {"ar": f"الربع {q} من {start.year}", "en": f"Q{q} {start.year}"}
        if start.month == 1 and end.month == 12:
            return {"ar": f"{start.year}–{end.year}", "en": f"{start.year}–{end.year}"}
        a = {"ar": f"{AR_MONTHS[start.month - 1]} {start.year}", "en": f"{EN_MONTHS[start.month - 1]} {start.year}"}
        b = {"ar": f"{AR_MONTHS[end.month - 1]} {end.year}", "en": f"{EN_MONTHS[end.month - 1]} {end.year}"}
        return {"ar": f"من {a['ar']} إلى {b['ar']}", "en": f"{a['en']} to {b['en']}"}
    if start == end:
        return {"ar": start.isoformat(), "en": start.isoformat()}
    return {"ar": f"من {start.isoformat()} إلى {end.isoformat()}", "en": f"{start.isoformat()} to {end.isoformat()}"}
