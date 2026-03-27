from __future__ import annotations

import logging
from datetime import datetime
from typing import Iterable, Optional

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from .models import AlertEvent
from .utils import ensure_dir

logger = logging.getLogger("etf_pullback_alert.charting")


def _style_date_axis(ax: plt.Axes) -> None:
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    for label in ax.get_xticklabels():
        label.set_rotation(45)
        label.set_ha("right")


def plot_live_alert_chart(
    ticker: str,
    df: pd.DataFrame,
    alert_index: pd.Timestamp,
    cfg: dict,
    chart_cfg: dict,
) -> Optional[str]:
    """Generate a compact chart around the alert index and return output path."""
    if not chart_cfg.get("enabled", True):
        return None

    lookback_days = int(chart_cfg.get("lookback_days", 90))
    start_idx = max(0, len(df) - lookback_days)
    window = df.iloc[start_idx:]

    ensure_dir(chart_cfg.get("output_dir", "live_alert_charts"))
    image_format = chart_cfg.get("image_format", "png")
    path = f"{chart_cfg.get('output_dir', 'live_alert_charts')}/{ticker}_{alert_index.date()}_{alert_index.strftime('%Y%m%d')}.{image_format}"

    fig, ax = plt.subplots(figsize=(8, 4))
    ax.plot(window.index, window["close"], label="Close", color="black", linewidth=1.2)

    if chart_cfg.get("include_short_ma", True) and "short_ma" in window:
        ax.plot(window.index, window["short_ma"], label="Short MA", color="blue", linewidth=1.0)
    if chart_cfg.get("include_medium_ma", True) and "medium_ma" in window:
        ax.plot(window.index, window["medium_ma"], label="Medium MA", color="orange", linewidth=1.0)
    if chart_cfg.get("include_long_ma", True) and "long_ma" in window:
        ax.plot(window.index, window["long_ma"], label="Long MA", color="green", linewidth=1.0)
    if chart_cfg.get("include_recent_high", True) and "recent_high" in window:
        ax.plot(window.index, window["recent_high"], label="Recent High", color="red", linestyle="--", linewidth=0.9)

    if chart_cfg.get("annotate_trigger_bar", True):
        if alert_index in window.index:
            y = window.loc[alert_index, "close"]
            ax.scatter([alert_index], [y], color="red", marker="v", s=60, label="Alert")
            ax.annotate(
                f"{ticker} alert\n{y:.2f}",
                xy=(alert_index, y),
                xytext=(10, 10),
                textcoords="offset points",
                fontsize=8,
                bbox=dict(boxstyle="round", fc="w", ec="0.5", alpha=0.8),
            )

    ax.set_title(f"{ticker} price & pullback alert")
    ax.set_ylabel("Price")
    ax.legend(loc="best", fontsize=8)
    _style_date_axis(ax)
    fig.tight_layout()

    try:
        fig.savefig(path, dpi=120)
        plt.close(fig)
    except Exception as exc:  # pragma: no cover - IO
        logger.error("Failed to save live alert chart: %s", exc)
        plt.close(fig)
        return None

    return path


def plot_voo_dip_alert_chart(
    ticker: str,
    df: pd.DataFrame,
    signal_a_triggered: bool,
    signal_b_triggered: bool,
    chart_cfg: dict,
) -> Optional[str]:
    """
    VOO dip alert chart: close, medium_ma_20, long_ma_120, rolling_high_60/120,
    and markers for Signal A/B on the trigger bar (last bar).
    """
    if not chart_cfg.get("enabled", True):
        return None

    lookback_days = int(chart_cfg.get("lookback_days", 90))
    start_idx = max(0, len(df) - lookback_days)
    window = df.iloc[start_idx:].copy()
    if window.empty:
        return None

    ensure_dir(chart_cfg.get("output_dir", "live_alert_charts"))
    image_format = chart_cfg.get("image_format", "png")
    alert_index = window.index[-1]
    path = (
        f"{chart_cfg.get('output_dir', 'live_alert_charts')}/{ticker}_dip_alert_"
        f"{alert_index.strftime('%Y%m%d')}.{image_format}"
    )

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(window.index, window["close"], label="Close", color="black", linewidth=1.2)
    if "medium_ma_20" in window:
        ax.plot(window.index, window["medium_ma_20"], label="MA 20", color="blue", linewidth=1.0)
    if "long_ma_120" in window:
        ax.plot(window.index, window["long_ma_120"], label="MA 120", color="green", linewidth=1.0)
    if "rolling_high_60" in window:
        ax.plot(window.index, window["rolling_high_60"], label="60d high", color="red", linestyle="--", linewidth=0.9)
    if "rolling_high_120" in window:
        ax.plot(window.index, window["rolling_high_120"], label="120d high", color="darkred", linestyle=":", linewidth=0.8)

    if signal_a_triggered or signal_b_triggered:
        y = float(window.loc[alert_index, "close"])
        labels = []
        if signal_a_triggered:
            labels.append("A")
        if signal_b_triggered:
            labels.append("B")
        ax.scatter([alert_index], [y], color="red", marker="v", s=80, zorder=5)
        ax.annotate(
            f"Signal(s) {', '.join(labels)}\n{y:.2f}",
            xy=(alert_index, y),
            xytext=(10, 10),
            textcoords="offset points",
            fontsize=9,
            bbox=dict(boxstyle="round", fc="w", ec="0.5", alpha=0.9),
        )

    ax.set_title(f"{ticker} dip alert – Signal A/B")
    ax.set_ylabel("Price")
    ax.legend(loc="best", fontsize=8)
    _style_date_axis(ax)
    fig.tight_layout()

    try:
        fig.savefig(path, dpi=120)
        plt.close(fig)
    except Exception as exc:
        logger.error("Failed to save VOO dip alert chart: %s", exc)
        plt.close(fig)
        return None
    return path


def plot_backtest_chart(
    ticker: str,
    df: pd.DataFrame,
    alerts: Iterable[AlertEvent],
    chart_cfg: dict,
) -> Optional[str]:
    """Generate backtest chart with alert markers."""
    if not chart_cfg.get("generate_charts", True):
        return None

    ensure_dir(chart_cfg.get("output_dir", "backtest_results"))
    basename = chart_cfg.get("chart_basename") or f"{ticker}_backtest"
    fmt = chart_cfg.get("chart_format", "png")
    path = f"{chart_cfg.get('output_dir', 'backtest_results')}/{basename}.{fmt}"

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(df.index, df["close"], label="Close", color="black", linewidth=1.0)

    if chart_cfg.get("include_moving_averages_on_chart", True):
        if "short_ma" in df:
            ax.plot(df.index, df["short_ma"], label="Short MA", color="blue", linewidth=0.9)
        if "medium_ma" in df:
            ax.plot(df.index, df["medium_ma"], label="Medium MA", color="orange", linewidth=0.9)
        if "long_ma" in df:
            ax.plot(df.index, df["long_ma"], label="Long MA", color="green", linewidth=0.9)

    if chart_cfg.get("include_recent_high_on_chart", True) and "recent_high" in df:
        ax.plot(df.index, df["recent_high"], label="Recent High", color="red", linestyle="--", linewidth=0.8)

    # Alert markers
    markers = {
        "mild": ("o", "blue"),
        "deep": ("s", "orange"),
        "severe": ("v", "red"),
    }
    for alert in alerts:
        if alert.timestamp not in df.index:
            continue
        marker, color = markers.get(alert.alert_level, ("x", "purple"))
        price = df.loc[alert.timestamp, "close"]
        ax.scatter([alert.timestamp], [price], marker=marker, color=color, s=40, label=alert.alert_level)

    ax.set_title(f"{ticker} pullback alerts backtest")
    ax.set_ylabel("Price")
    handles, labels = ax.get_legend_handles_labels()
    # Deduplicate legend entries
    seen = {}
    for h, l in zip(handles, labels):
        if l not in seen:
            seen[l] = h
    ax.legend(seen.values(), seen.keys(), fontsize=8, loc="best")
    _style_date_axis(ax)
    fig.tight_layout()

    try:
        fig.savefig(path, dpi=130)
        plt.close(fig)
    except Exception as exc:  # pragma: no cover - IO
        logger.error("Failed to save backtest chart: %s", exc)
        plt.close(fig)
        return None

    return path

