"""Agent 4 - Forecasting (statistical, no LLM).

For each verified monthly/weekly/daily time series KPI that is additive (sum or count):
- drop an incomplete last period (e.g. data ends mid-month) so it does not look like a drop
- compare several models with rolling one-step-ahead backtesting on the most recent periods
- pick the most accurate model, forecast the next periods with 80% / 95% intervals
  derived from the backtest errors, and report the accuracy honestly
Output: forecast.json
"""

from __future__ import annotations

import math
import warnings
from datetime import date

import numpy as np

from app.agents.analyst import load_resolver
from app.engine.db import qi, safe_conn
from app.engine.storage import Project

HORIZON = 3
MAX_SERIES = 4
MIN_POINTS = 8
GOOD_HISTORY = 12
IMMATURE_SHARE = 0.75  # last periods whose value per record fell below 75% of usual = not complete yet
IMMATURE_MAX = 3
SPARSE_SHARE = 0.10   # a period with under 10% of the usual volume at the start/end = data not collected yet / anymore
MAX_MAPE = 50.0       # a model that missed past periods by more than this is not shown as a forecast
Z80, Z95 = 1.2816, 1.96
SEASON = {"month": 12, "week": 52, "day": 7}


# ------------------------------------------------------------------------ models


def _naive(y, h):
    return np.repeat(y[-1], h)


def _drift(y, h):
    slope = (y[-1] - y[0]) / (len(y) - 1)
    return y[-1] + slope * np.arange(1, h + 1)


def _seasonal_naive(y, h, m):
    return np.array([y[len(y) - m + (i % m)] for i in range(h)])


def _linear(y, h):
    x = np.arange(len(y))
    a, b = np.polyfit(x, y, 1)
    return a * np.arange(len(y), len(y) + h) + b


def _ets(y, h):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = ExponentialSmoothing(y, trend="add", damped_trend=True, initialization_method="estimated").fit()
    return np.asarray(fit.forecast(h))


def _ets_seasonal(y, h, m):
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = ExponentialSmoothing(y, trend="add", seasonal="add", seasonal_periods=m,
                                   initialization_method="estimated").fit()
    return np.asarray(fit.forecast(h))


def candidate_models(n_train: int, m: int | None) -> dict:
    models = {"naive": _naive, "drift": _drift, "linear_trend": _linear}
    if n_train >= 6:
        models["ets"] = _ets
    if m and n_train >= m + 1:
        models["seasonal_naive"] = lambda y, h: _seasonal_naive(y, h, m)
    if m and n_train >= 2 * m + 2:
        models["ets_seasonal"] = lambda y, h: _ets_seasonal(y, h, m)
    return models


MODEL_NAMES = {
    "naive": ("آخر قيمة", "Last value"),
    "drift": ("الاتجاه العام", "Drift"),
    "linear_trend": ("خط اتجاه", "Linear trend"),
    "ets": ("التمهيد الأسي (ETS)", "Exponential smoothing (ETS)"),
    "seasonal_naive": ("نفس الفترة من العام السابق", "Same period last season"),
    "ets_seasonal": ("التمهيد الأسي الموسمي", "Seasonal exponential smoothing"),
}


def backtest(y: np.ndarray, m: int | None, folds: int) -> dict:
    """Rolling one-step-ahead errors on the last `folds` points for every model that can run."""
    errors: dict[str, list[float]] = {}
    for k in range(len(y) - folds, len(y)):
        train, actual = y[:k], y[k]
        for name, fn in candidate_models(len(train), m).items():
            try:
                pred = float(fn(train, 1)[0])
            except Exception:  # a model that cannot fit this window is simply skipped
                continue
            if math.isfinite(pred):
                errors.setdefault(name, []).append(actual - pred)
    out = {}
    for name, errs in errors.items():
        if len(errs) < folds:  # only models evaluated on every fold are comparable
            continue
        e = np.array(errs)
        actuals = y[len(y) - folds:]
        nz = actuals != 0
        out[name] = {
            "mae": float(np.mean(np.abs(e))),
            "rmse": float(np.sqrt(np.mean(e ** 2))),
            "mape": float(np.mean(np.abs(e[nz] / actuals[nz])) * 100) if nz.any() else None,
            "errors": e,
        }
    return out


def _days(keys: list[str]) -> np.ndarray:
    import calendar
    return np.array([calendar.monthrange(int(k[:4]), int(k[5:7]))[1] for k in keys], dtype=float)


def forecast_series(keys: list[str], values: list[float], grain: str, non_negative: bool = True) -> dict:
    """Series are sums or counts. For monthly data the models are also tried on the daily rate (total / days in
    the month), since February has 28 days and March 31; the variant with the smaller backtest error in real
    totals is used, so the adjustment is applied only when the data shows it helps."""
    y = np.array(values, dtype=float)
    m = SEASON.get(grain)
    folds = max(3, min(6, len(y) // 4))
    future = next_keys(keys[-1], grain, HORIZON)
    variants = {"plain": (y, np.ones(len(y)), np.ones(HORIZON))}
    if grain == "month":
        d = _days(keys)
        variants["per_day"] = (y / d, d, _days(future))
    best, plain = None, {}
    for vname, (series, scale, _) in variants.items():
        for name, sc in backtest(series, m, folds).items():
            e = sc["errors"] * scale[len(y) - folds:]  # errors back in real totals
            actuals = y[len(y) - folds:]
            nz = actuals != 0
            score = {"mae": float(np.mean(np.abs(e))), "rmse": float(np.sqrt(np.mean(e ** 2))),
                     "mape": float(np.mean(np.abs(e[nz] / actuals[nz])) * 100) if nz.any() else None}
            if best is None or score["mae"] < best[2]["mae"] - 1e-9:
                best = (vname, name, score)
            if vname == "plain":
                plain[name] = score
    if best is None:
        raise ValueError("no model could be evaluated")
    vname, name, score = best
    series, _, fscale = variants[vname]
    pred = np.asarray(candidate_models(len(series), m)[name](series, HORIZON), dtype=float) * fscale
    sigma = score["rmse"]
    points = []
    for i, (k, v) in enumerate(zip(future, pred), start=1):
        spread = sigma * math.sqrt(i)
        lo80, hi80, lo95, hi95 = v - Z80 * spread, v + Z80 * spread, v - Z95 * spread, v + Z95 * spread
        if non_negative:
            v, lo80, lo95 = max(v, 0.0), max(lo80, 0.0), max(lo95, 0.0)
        points.append({"key": k, "value": v, "lo80": lo80, "hi80": hi80, "lo95": lo95, "hi95": hi95})
    mape = score["mape"]
    ar, en = MODEL_NAMES[name]
    if vname == "per_day":
        ar, en = ar + " (معدّل حسب عدد أيام الشهر)", en + " (adjusted for days in month)"
    return {
        "model": name,
        "calendar_adjusted": vname == "per_day",
        "model_name": {"ar": ar, "en": en},
        "accuracy": {
            "mape": mape,
            "accuracy_pct": None if mape is None else max(0.0, 100 - mape),
            "mae": score["mae"],
            "backtest_points": folds,
        },
        "models_compared": sorted(
            [{"model": n, "mae": s["mae"], "mape": s["mape"]} for n, s in plain.items()], key=lambda d: d["mae"]),
        "forecast": points,
    }


def next_keys(last: str, grain: str, h: int) -> list[str]:
    if grain == "month":
        y, mo = map(int, last.split("-"))
        out = []
        for _ in range(h):
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
            out.append(f"{y:04d}-{mo:02d}")
        return out
    if grain == "day":
        d = date.fromisoformat(last)
        return [date.fromordinal(d.toordinal() + i).isoformat() for i in range(1, h + 1)]
    if grain == "week":
        y, w = last.split("-W")
        d = date.fromisocalendar(int(y), int(w), 1)
        return [f"{x.isocalendar()[0]}-W{x.isocalendar()[1]:02d}"
                for x in (date.fromordinal(d.toordinal() + 7 * i) for i in range(1, h + 1))]
    raise ValueError(f"unsupported grain {grain}")


def _period_complete(key: str, grain: str, max_date: date) -> bool:
    """Is the period `key` fully covered by data that runs until `max_date`?"""
    if grain == "month":
        y, mo = map(int, key.split("-"))
        nxt = date(y + (mo == 12), 1 if mo == 12 else mo + 1, 1)
        return max_date.toordinal() >= nxt.toordinal() - 1
    if grain == "week":
        y, w = key.split("-W")
        return max_date >= date.fromisocalendar(int(y), int(w), 7)
    return True


# ------------------------------------------------------------------------- agent


def run_forecaster(project: Project, progress=None) -> dict:
    say = progress or (lambda *a, **k: None)
    metrics = project.load("metrics")
    resolver = load_resolver(project)
    candidates = [m for m in metrics["kpis"]
                  if m["shape"] == "timeseries" and m["verification"]["status"] == "verified"
                  and m["spec"].get("time", {}).get("grain") in ("month", "week", "day")
                  and m["spec"].get("measure", {}).get("agg") in ("sum", "count")][:MAX_SERIES]
    say("forecaster", f"forecasting {len(candidates)} time series")
    results, skipped = [], []
    with safe_conn(project) as con:
        for kpi in candidates:
            grain = kpi["spec"]["time"]["grain"]
            items = [i for i in kpi["items"] if i["key"] is not None]
            keys, values = [i["key"] for i in items], [float(i["value"] or 0) for i in items]
            warn = []
            table = kpi["table"]
            date_col = resolver.column(kpi["spec"]["time"]["column"], table)
            max_date = con.execute(f"SELECT max(CAST({qi(date_col)} AS DATE)) FROM {qi('clean__' + table)}").fetchone()[0]
            if keys and max_date and not _period_complete(keys[-1], grain, max_date):
                warn.append({"code": "partial_last_period", "period": keys[-1],
                             "ar": f"الفترة الأخيرة ({keys[-1]}) غير مكتملة في البيانات، فاستُبعدت من التدريب.",
                             "en": f"The last period ({keys[-1]}) is incomplete in the data and was left out of training."})
                keys, values = keys[:-1], values[:-1]
            keys, values, unripe = trim_immature(keys, values, period_activity(con, table, date_col, grain))
            if unripe:
                warn.append(immature_warning(unripe))
            keys, values, trimmed = trim_sparse(keys, values)
            if trimmed:
                warn.append({"code": "sparse_edges", "periods": trimmed,
                             "ar": f"استُبعدت فترات شبه فارغة في بداية البيانات أو نهايتها من التدريب: {', '.join(trimmed)}.",
                             "en": f"Nearly empty periods at the start or end of the data were left out of training: {', '.join(trimmed)}."})
            if len(keys) < MIN_POINTS:
                skipped.append({"kpi_id": kpi["id"], "reason": f"only {len(keys)} periods (need {MIN_POINTS})"})
                continue
            if _has_gaps(keys, grain):
                warn.append({"code": "gaps", "ar": "توجد فترات بلا بيانات داخل السلسلة.",
                             "en": "Some periods inside the series have no data."})
            try:
                fc = forecast_series(keys, values, grain)
            except Exception as exc:
                skipped.append({"kpi_id": kpi["id"], "reason": str(exc)[:200]})
                continue
            if len(keys) < GOOD_HISTORY:
                warn.append({"code": "short_history",
                             "ar": f"السلسلة قصيرة ({len(keys)} فترات)، فالتوقع أقل موثوقية.",
                             "en": f"Short history ({len(keys)} periods): the forecast is less reliable."})
            mape = fc["accuracy"]["mape"]
            if mape is not None and mape > MAX_MAPE:
                skipped.append({"kpi_id": kpi["id"], "reason": f"unreliable: past error {mape:.0f}% (limit {MAX_MAPE:.0f}%)"})
                continue
            if mape is not None and mape > 20:
                warn.append({"code": "low_accuracy", "ar": "دقة النموذج على الفترات السابقة منخفضة؛ استخدم التوقع بحذر.",
                             "en": "The model was not very accurate on past periods; use this forecast with care."})
            check = _verify(fc, keys, values, kpi)
            results.append({
                "kpi_id": kpi["id"], "name": kpi["name"], "format": kpi["format"], "grain": grain,
                "history": [{"key": k, "value": v} for k, v in zip(keys, values)],
                **fc, "warnings": warn, "verification": check,
            })
    out = {"horizon": HORIZON, "series": results, "skipped": skipped}
    project.save("forecast", out)
    return out


def period_activity(con, table: str, date_col: str, grain: str) -> dict[str, int]:
    """Number of records per period in the clean table - how much activity each period had."""
    fmt = {"day": "%Y-%m-%d", "week": "%G-W%V", "month": "%Y-%m"}[grain]
    rows = con.execute(f"SELECT strftime(CAST({qi(date_col)} AS DATE), '{fmt}'), count(*) FROM {qi('clean__' + table)} "
                       f"WHERE {qi(date_col)} IS NOT NULL GROUP BY 1").fetchall()
    return {k: n for k, n in rows}


def trim_immature(keys: list[str], values: list[float], activity: dict[str, int]) -> tuple[list[str], list[float], list[str]]:
    """Drop the last periods whose value is not final yet. Amounts that are completed later (paid, delivered,
    resolved) look low in the latest periods although activity did not drop: the value per record falls well
    below its usual level. A real decline lowers the number of records too, so it is kept."""
    ratios = [v / activity[k] if activity.get(k) else None for k, v in zip(keys, values)]
    base = [r for r in ratios[:-IMMATURE_MAX] if r is not None and r > 0]
    if len(base) < 6:
        return keys, values, []
    usual = float(np.median(base))
    hi = len(keys)
    while hi > 0 and len(keys) - hi < IMMATURE_MAX and ratios[hi - 1] is not None             and ratios[hi - 1] < IMMATURE_SHARE * usual:
        hi -= 1
    return keys[:hi], values[:hi], keys[hi:]


def immature_warning(trimmed: list[str]) -> dict:
    return {"code": "immature_last_periods", "periods": trimmed,
            "ar": f"الفترات الأخيرة ({', '.join(trimmed)}) لم تكتمل قيمها بعد: متوسط السجل فيها أقل بكثير من المعتاد "
                  "مع أن عدد السجلات طبيعي (مثل مبالغ لم تُسدَّد أو طلبات لم تُغلق بعد)، فاستُبعدت من التدريب، "
                  "والتوقع لها يمثّل قيمتها النهائية المتوقعة.",
            "en": f"The last periods ({', '.join(trimmed)}) are not final yet: the value per record is far below usual while "
                  "the number of records is normal (e.g. amounts not paid or orders not closed yet). They were left out of "
                  "training, and their forecast is the expected final value."}


def trim_sparse(keys: list[str], values: list[float]) -> tuple[list[str], list[float], list[str]]:
    """Drop nearly empty periods at the edges (e.g. data that starts or stops being collected)."""
    if len(values) < 4:
        return keys, values, []
    med = float(np.median(values))
    if med <= 0:
        return keys, values, []
    lo, hi = 0, len(values)
    while lo < hi and values[lo] < SPARSE_SHARE * med:
        lo += 1
    while hi > lo and values[hi - 1] < SPARSE_SHARE * med:
        hi -= 1
    return keys[lo:hi], values[lo:hi], keys[:lo] + keys[hi:]


def _has_gaps(keys: list[str], grain: str) -> bool:
    if grain != "month":
        return False
    expected = [keys[0]] + next_keys(keys[0], "month", len(keys) - 1)
    return expected != keys


def _verify(fc: dict, keys, values, kpi) -> dict:
    source = {i["key"]: float(i["value"] or 0) for i in kpi["items"]}
    hist_ok = all(k in source and math.isclose(source[k], v) for k, v in zip(keys, values))
    checks = [
        {"check": "history_matches_verified_kpi", "passed": bool(hist_ok)},
        {"check": "finite_values", "passed": all(math.isfinite(p[k]) for p in fc["forecast"]
                                                 for k in ("value", "lo80", "hi80", "lo95", "hi95"))},
        {"check": "intervals_ordered", "passed": all(p["lo95"] <= p["lo80"] <= p["value"] <= p["hi80"] <= p["hi95"]
                                                     for p in fc["forecast"])},
    ]
    return {"status": "verified" if all(c["passed"] for c in checks) else "failed", "checks": checks}
