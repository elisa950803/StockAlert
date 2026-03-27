from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .models import AlertEvent

logger = logging.getLogger("etf_pullback_alert.signal_engine")


@dataclass
class TrendSettings:
    short_ma_window: int
    medium_ma_window: int
    long_ma_window: int
    high_lookback_window: int
    volatility_window: Optional[int] = None


def compute_indicators(df: pd.DataFrame, trend_cfg: Dict) -> pd.DataFrame:
    """Compute moving averages, rolling high, drawdown, volatility, z-score, and long MA slope."""
    settings = TrendSettings(**trend_cfg)
    out = df.copy()

    out["short_ma"] = out["close"].rolling(settings.short_ma_window).mean()
    out["medium_ma"] = out["close"].rolling(settings.medium_ma_window).mean()
    out["long_ma"] = out["close"].rolling(settings.long_ma_window).mean()

    out["recent_high"] = out["close"].rolling(settings.high_lookback_window).max()
    out["drawdown_pct"] = out["close"] / out["recent_high"] - 1.0

    if settings.volatility_window:
        out["rolling_std"] = out["close"].rolling(settings.volatility_window).std()
        out["zscore"] = (out["close"] - out["medium_ma"]) / out["rolling_std"]
    else:
        out["rolling_std"] = np.nan
        out["zscore"] = np.nan

    # Approximate slope of long MA over lookback as pct change
    out["long_ma_slope"] = (
        out["long_ma"] / out["long_ma"].shift(trend_cfg.get("long_slope_lookback", 5)) - 1.0
    )

    return out


def evaluate_uptrend_filter(row: pd.Series, cfg: Dict) -> Tuple[bool, Dict[str, bool]]:
    """Evaluate whether the row passes the long-term uptrend filter."""
    if not cfg.get("enabled", True):
        return True, {}

    conditions: Dict[str, bool] = {}

    if cfg.get("require_short_above_medium", False):
        conditions["short_above_medium"] = bool(row["short_ma"] > row["medium_ma"])
    if cfg.get("require_medium_above_long", False):
        conditions["medium_above_long"] = bool(row["medium_ma"] > row["long_ma"])
    if cfg.get("require_price_above_long", False):
        conditions["price_above_long"] = bool(row["close"] > row["long_ma"])
    if cfg.get("require_positive_long_slope", False):
        conditions["positive_long_slope"] = bool(row["long_ma_slope"] > 0)

    passed = all(conditions.values()) if conditions else True
    return passed, conditions


def evaluate_pullback_levels(
    row: pd.Series,
    alerts_cfg: Dict,
) -> Tuple[Optional[str], Dict[str, Dict[str, bool]]]:
    """
    Evaluate all configured alert levels for a single bar.

    Returns highest-priority triggered level and per-level condition maps.
    """
    levels_cfg: Dict[str, Dict] = alerts_cfg.get("levels", {})
    triggered: List[Tuple[int, str]] = []
    per_level_conditions: Dict[str, Dict[str, bool]] = {}

    for level_name, level_cfg in levels_cfg.items():
        if not level_cfg.get("enabled", False):
            continue

        conds: Dict[str, bool] = {}
        # Drawdown threshold
        dd_thresh = level_cfg["drawdown_threshold_pct"]
        conds["drawdown_below_threshold"] = bool(row["drawdown_pct"] <= dd_thresh)

        if level_cfg.get("require_price_below_short_ma", False):
            conds["price_below_short_ma"] = bool(row["close"] < row["short_ma"])
        if level_cfg.get("require_price_below_medium_ma", False):
            conds["price_below_medium_ma"] = bool(row["close"] < row["medium_ma"])

        z_req = level_cfg.get("require_zscore_below")
        if z_req is not None:
            conds["zscore_below"] = bool(row["zscore"] <= z_req)

        if level_cfg.get("require_volatility_adjusted_drawdown", False):
            mult = level_cfg.get("volatility_multiplier") or 1.0
            conds["vol_adj_drawdown"] = bool(
                abs(row["drawdown_pct"]) >= mult * (row["rolling_std"] / row["close"])
            )

        per_level_conditions[level_name] = conds

        if all(conds.values()):
            triggered.append((int(level_cfg["priority"]), level_name))

    if not triggered:
        return None, per_level_conditions

    # highest priority = max priority value
    triggered.sort(key=lambda x: x[0], reverse=True)
    return triggered[0][1], per_level_conditions


def build_explanation(
    ticker: str,
    date: datetime,
    level: str,
    row: pd.Series,
    uptrend_conditions: Dict[str, bool],
    pullback_conditions: Dict[str, bool],
) -> str:
    """Plain-English explanation for why an alert fired."""
    parts: List[str] = []
    parts.append(
        f"{ticker} triggered a {level} pullback alert on {date.date()} with close "
        f"{row['close']:.2f}, recent high {row['recent_high']:.2f}, "
        f"drawdown {row['drawdown_pct'] * 100:.1f}%."
    )

    if uptrend_conditions:
        passed = [k for k, v in uptrend_conditions.items() if v]
        parts.append(
            "Uptrend filter passed based on: "
            + ", ".join(passed)
            + "."
        )
    else:
        parts.append("Uptrend filter disabled.")

    pb_passed = [k for k, v in pullback_conditions.items() if v]
    parts.append("Pullback conditions satisfied: " + ", ".join(pb_passed) + ".")

    if not np.isnan(row.get("zscore", np.nan)):
        parts.append(f"Z-score vs medium MA: {row['zscore']:.2f}.")

    if not np.isnan(row.get("long_ma_slope", np.nan)):
        parts.append(f"Long MA slope over lookback: {row['long_ma_slope'] * 100:.2f}% change.")

    return " ".join(parts)


def latest_alert_for_ticker(
    ticker: str,
    df: pd.DataFrame,
    trend_cfg: Dict,
    uptrend_cfg: Dict,
    alerts_cfg: Dict,
    now: datetime,
    cooldown_hours: int,
    last_alert_times: Dict[str, datetime],
    chart_path: Optional[str] = None,
) -> Optional[AlertEvent]:
    """Evaluate latest bar and produce at most one alert event for the ticker."""
    if df.empty:
        return None

    enriched = compute_indicators(df, trend_cfg)
    row = enriched.iloc[-1]
    date = row.name.to_pydatetime()

    uptrend_ok, uptrend_conds = evaluate_uptrend_filter(row, uptrend_cfg)
    if not uptrend_ok:
        return None

    level, per_level_conds = evaluate_pullback_levels(row, alerts_cfg)
    if not level:
        return None

    key = f"{ticker}:{level}"
    cooldown_active = False
    if key in last_alert_times:
        if now - last_alert_times[key] < timedelta(hours=cooldown_hours):
            cooldown_active = True

    explanation = build_explanation(
        ticker=ticker,
        date=date,
        level=level,
        row=row,
        uptrend_conditions=uptrend_conds,
        pullback_conditions=per_level_conds.get(level, {}),
    )

    event = AlertEvent(
        ticker=ticker,
        alert_level=level,
        timestamp=now,
        close=float(row["close"]),
        short_ma=float(row["short_ma"]),
        medium_ma=float(row["medium_ma"]),
        long_ma=float(row["long_ma"]),
        recent_high=float(row["recent_high"]),
        drawdown_pct=float(row["drawdown_pct"]),
        zscore=float(row["zscore"]) if not np.isnan(row.get("zscore", np.nan)) else None,
        long_ma_slope=float(row["long_ma_slope"])
        if not np.isnan(row.get("long_ma_slope", np.nan))
        else None,
        uptrend_conditions_passed=uptrend_conds,
        pullback_conditions_passed=per_level_conds.get(level, {}),
        explanation=explanation,
        cooldown_active=cooldown_active,
        chart_path=chart_path,
    )
    return event


def historical_alerts_for_ticker(
    ticker: str,
    df: pd.DataFrame,
    trend_cfg: Dict,
    uptrend_cfg: Dict,
    alerts_cfg: Dict,
    cooldown_bars: Optional[int] = None,
) -> Tuple[pd.DataFrame, List[AlertEvent]]:
    """
    Run historical backtest for one ticker, returning enriched df and cooled-down events.
    """
    enriched = compute_indicators(df, trend_cfg)
    alerts: List[AlertEvent] = []

    last_index_by_level: Dict[str, pd.Timestamp] = {}
    cooldown_bars = cooldown_bars or 0

    for idx, row in enriched.iterrows():
        uptrend_ok, uptrend_conds = evaluate_uptrend_filter(row, uptrend_cfg)
        if not uptrend_ok:
            continue

        level, per_level_conds = evaluate_pullback_levels(row, alerts_cfg)
        if not level:
            continue

        # cooldown in bars
        if level in last_index_by_level:
            last_idx = last_index_by_level[level]
            if (enriched.index.get_loc(idx) - enriched.index.get_loc(last_idx)) <= cooldown_bars:
                continue

        event = AlertEvent(
            ticker=ticker,
            alert_level=level,
            timestamp=idx.to_pydatetime(),
            close=float(row["close"]),
            short_ma=float(row["short_ma"]),
            medium_ma=float(row["medium_ma"]),
            long_ma=float(row["long_ma"]),
            recent_high=float(row["recent_high"]),
            drawdown_pct=float(row["drawdown_pct"]),
            zscore=float(row["zscore"]) if not np.isnan(row.get("zscore", np.nan)) else None,
            long_ma_slope=float(row["long_ma_slope"])
            if not np.isnan(row.get("long_ma_slope", np.nan))
            else None,
            uptrend_conditions_passed=uptrend_conds,
            pullback_conditions_passed=per_level_conds.get(level, {}),
            explanation=build_explanation(
                ticker,
                idx.to_pydatetime(),
                level,
                row,
                uptrend_conds,
                per_level_conds.get(level, {}),
            ),
            cooldown_active=False,
            chart_path=None,
        )
        alerts.append(event)
        last_index_by_level[level] = idx

    return enriched, alerts

