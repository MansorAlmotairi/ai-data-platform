"""Human-readable number formatting (the only place numbers are turned into text)."""

from __future__ import annotations

import math

UNITS = {
    "days": ("يوم", "days"),
    "percent": ("%", "%"),
}


def round_for(fmt: str, value):
    if value is None or not isinstance(value, (int, float)) or math.isnan(value):
        return value
    if fmt == "integer":
        return int(round(value))
    if fmt in ("currency", "number", "days", "score", "percent"):
        return round(float(value), 2 if fmt != "percent" else 1)
    return value


def fmt_number(value, fmt: str = "number", lang: str = "ar") -> str:
    if value is None:
        return "—"
    if not isinstance(value, (int, float)):
        return str(value)
    v = round_for(fmt, value)
    if fmt == "integer" or (isinstance(v, float) and v.is_integer() and fmt not in ("currency",)
                            and not (fmt == "percent" and value != 0 and abs(value) < 1)):
        text = f"{int(v):,}"
    elif fmt == "currency":
        text = f"{v:,.2f}"
    elif fmt == "percent":
        small = value != 0 and abs(value) < 1
        text = f"{value:,.2f}" if small else f"{v:,.1f}"
    else:
        text = f"{v:,.2f}".rstrip("0").rstrip(".")
    if fmt == "percent":
        return text + "%"
    if fmt == "currency":
        # the amount carries its currency; the interface shows the official Saudi Riyal symbol in its place
        return f"{text} {'ر.س' if lang == 'ar' else 'SAR'}"
    if fmt == "days":
        return f"{text} {UNITS['days'][0 if lang == 'ar' else 1]}"
    return text


def fmt_change(pct, lang: str = "ar") -> str:
    """+12.3% / -4.0% (sign always shown)."""
    if pct is None:
        return "—"
    return f"{'+' if pct >= 0 else '−'}{abs(pct):,.1f}%"
