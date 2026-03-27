from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Dict, Iterable, List, Tuple

import numpy as np
import pandas as pd

from .charting import plot_backtest_chart
from .data_service import add_forward_returns, fetch_history_range
from .models import AlertEvent
from .signal_engine import historical_alerts_for_ticker
from .utils import ensure_dir

logger = logging.getLogger("etf_pullback_alert.backtest_engine")


FORWARD_HORIZONS = {
    "fwd_ret_5d": 5,
    "fwd_ret_10d": 10,
    "fwd_ret_20d": 20,
}


def _empty_summary_row(ticker: str, alerts_cfg: Dict) -> Dict:
    """Build a summary row for a ticker with no alerts."""
    row: Dict = {"ticker": ticker, "num_alerts": 0}
    for lvl in alerts_cfg.get("levels", {}).keys():
        row[f"num_{lvl}_alerts"] = 0
    row["avg_drawdown_pct"] = np.nan
    row["median_drawdown_pct"] = np.nan
    for label in FORWARD_HORIZONS.keys():
        row[f"avg_{label}"] = np.nan
        row[f"hit_rate_{label}"] = np.nan
    row["max_cluster_30d"] = 0
    return row


def _alerts_to_dataframe(alerts: Iterable[AlertEvent]) -> pd.DataFrame:
    rows = []
    for ev in alerts:
        row = asdict(ev)
        row["timestamp"] = ev.timestamp
        rows.append(row)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df = df.rename(columns={"timestamp": "date"})
    df.set_index("date", inplace=True)
    return df


def run_single_backtest(
    tickers: Iterable[str],
    cfg: Dict,
) -> Tuple[Dict[str, pd.DataFrame], pd.DataFrame, pd.DataFrame]:
    """Run backtest for a list of tickers; return per-ticker signals, event tables, and summary."""
    app_cfg = cfg["app"]
    trend_cfg = cfg["trend"]
    uptrend_cfg = cfg["uptrend_filter"]
    alerts_cfg = cfg["alerts"]
    bt_cfg = cfg["backtest"]

    ensure_dir(bt_cfg["output_dir"])

    # Cooldown: match live logic (cooldown_hours) when override not set; 24h -> 1 bar
    cooldown_bars = bt_cfg.get("cooldown_bars_override")
    if cooldown_bars is None:
        cooldown_hours = int(app_cfg.get("cooldown_hours", 24))
        cooldown_bars = max(1, round(cooldown_hours / 24))

    per_ticker_signals: Dict[str, pd.DataFrame] = {}
    events_frames: List[pd.DataFrame] = []
    summary_rows: List[Dict] = []
    all_tickers = list(tickers)

    for ticker in all_tickers:
        logger.info("Backtesting %s", ticker)
        data = fetch_history_range(
            ticker,
            start_date=bt_cfg["start_date"],
            end_date=bt_cfg["end_date"],
            interval=app_cfg["history_interval"],
        )
        if data is None or data.empty:
            logger.warning("Skipping %s; no data", ticker)
            summary_rows.append(_empty_summary_row(ticker, alerts_cfg))
            continue

        data = data.loc[bt_cfg["start_date"] : bt_cfg["end_date"]]
        if data.empty:
            logger.warning("No data in range for %s", ticker)
            summary_rows.append(_empty_summary_row(ticker, alerts_cfg))
            continue

        data = add_forward_returns(data, FORWARD_HORIZONS)

        enriched, alerts = historical_alerts_for_ticker(
            ticker=ticker,
            df=data,
            trend_cfg=trend_cfg,
            uptrend_cfg=uptrend_cfg,
            alerts_cfg=alerts_cfg,
            cooldown_bars=cooldown_bars,
        )
        per_ticker_signals[ticker] = enriched

        alert_df = _alerts_to_dataframe(alerts)
        if not alert_df.empty:
            alert_df = alert_df.join(enriched[FORWARD_HORIZONS.keys()], how="left")

        # Summary row for every ticker
        row = {
            "ticker": ticker,
            "num_alerts": len(alert_df),
        }
        for lvl in alerts_cfg.get("levels", {}).keys():
            row[f"num_{lvl}_alerts"] = (alert_df["alert_level"] == lvl).sum() if not alert_df.empty else 0

        if not alert_df.empty:
            row["avg_drawdown_pct"] = alert_df["drawdown_pct"].mean()
            row["median_drawdown_pct"] = alert_df["drawdown_pct"].median()
            for label in FORWARD_HORIZONS.keys():
                row[f"avg_{label}"] = alert_df[label].mean()
                row[f"hit_rate_{label}"] = (alert_df[label] > 0).mean()
            if len(alert_df) > 1:
                dates = alert_df.index.sort_values()
                counts = [len(dates[(dates >= d) & (dates <= d + pd.Timedelta(days=30))]) for d in dates]
                row["max_cluster_30d"] = max(counts)
            else:
                row["max_cluster_30d"] = len(alert_df)
        else:
            row["avg_drawdown_pct"] = np.nan
            row["median_drawdown_pct"] = np.nan
            for label in FORWARD_HORIZONS.keys():
                row[f"avg_{label}"] = np.nan
                row[f"hit_rate_{label}"] = np.nan
            row["max_cluster_30d"] = 0

        summary_rows.append(row)
        if not alert_df.empty:
            events_frames.append(alert_df.assign(ticker=ticker))

        if bt_cfg.get("generate_charts", True):
            plot_backtest_chart(
                ticker=ticker,
                df=enriched,
                alerts=alerts,
                chart_cfg={
                    "output_dir": bt_cfg["output_dir"],
                    "chart_format": bt_cfg.get("chart_format", "png"),
                    "chart_basename": f"{ticker}_alert_chart",
                    "include_moving_averages_on_chart": bt_cfg.get(
                        "include_moving_averages_on_chart", True
                    ),
                    "include_recent_high_on_chart": bt_cfg.get(
                        "include_recent_high_on_chart", True
                    ),
                    "generate_charts": True,
                },
            )

        if bt_cfg.get("save_csv", True):
            if not alert_df.empty:
                alert_df.to_csv(f"{bt_cfg['output_dir']}/{ticker}_alerts.csv")
        if bt_cfg.get("save_signal_table", True):
            enriched.to_csv(f"{bt_cfg['output_dir']}/{ticker}_signals.csv")

    events_table = pd.concat(events_frames) if events_frames else pd.DataFrame()
    summary_table = pd.DataFrame(summary_rows) if summary_rows else pd.DataFrame()

    if bt_cfg.get("save_csv", True):
        if not events_table.empty:
            events_table.to_csv(f"{bt_cfg['output_dir']}/event_table.csv")
            events_table.to_csv(f"{bt_cfg['output_dir']}/all_alert_events.csv")  # keep legacy name
        if not summary_table.empty:
            summary_table.to_csv(f"{bt_cfg['output_dir']}/summary_table.csv", index=False)
            summary_table.to_csv(f"{bt_cfg['output_dir']}/summary_by_ticker.csv", index=False)  # legacy

    return per_ticker_signals, events_table, summary_table


def run_parameter_sweep(
    base_cfg: Dict,
    tickers: Iterable[str],
) -> None:
    """Simple grid-search style parameter sweep over selected windows and thresholds."""
    sweep_cfg = base_cfg["backtest"]["parameter_sweep"]
    if not sweep_cfg or not sweep_cfg.get("enabled", False):
        logger.info("Parameter sweep disabled.")
        return

    from itertools import product, islice

    short_vals = sweep_cfg["short_ma_window_values"]
    med_vals = sweep_cfg["medium_ma_window_values"]
    long_vals = sweep_cfg["long_ma_window_values"]
    high_vals = sweep_cfg["high_lookback_window_values"]
    dd_vals = sweep_cfg["drawdown_threshold_values"]
    z_vals = sweep_cfg["zscore_threshold_values"]

    combinations = product(short_vals, med_vals, long_vals, high_vals, dd_vals, z_vals)
    max_comb = sweep_cfg.get("max_combinations", 100)

    ranking_rows: List[Dict] = []

    for i, (s, m, l, h, dd, z) in enumerate(islice(combinations, max_comb)):
        cfg = base_cfg.copy()
        cfg["trend"] = dict(cfg["trend"])
        cfg["trend"]["short_ma_window"] = s
        cfg["trend"]["medium_ma_window"] = m
        cfg["trend"]["long_ma_window"] = l
        cfg["trend"]["high_lookback_window"] = h

        # adjust only mild level drawdown/zscore as a simple example
        cfg["alerts"] = dict(cfg["alerts"])
        cfg["alerts"]["levels"] = dict(cfg["alerts"]["levels"])
        if "mild" in cfg["alerts"]["levels"]:
            cfg["alerts"]["levels"]["mild"] = dict(cfg["alerts"]["levels"]["mild"])
            cfg["alerts"]["levels"]["mild"]["drawdown_threshold_pct"] = dd
            cfg["alerts"]["levels"]["mild"]["require_zscore_below"] = z

        logger.info(
            "Sweep combo %d: short=%d medium=%d long=%d high=%d dd=%.3f z=%.2f",
            i + 1,
            s,
            m,
            l,
            h,
            dd,
            z,
        )

        _, events_table, summary_table = run_single_backtest(tickers, cfg)
        metric = sweep_cfg.get("ranking_metric", "avg_forward_return_10d")

        if summary_table.empty:
            score = np.nan
        else:
            # For now treat metric as column name, average across tickers
            col = None
            if metric in summary_table.columns:
                col = metric
            elif metric == "avg_forward_return_10d" and "avg_fwd_ret_10d" in summary_table.columns:
                col = "avg_fwd_ret_10d"
            if col:
                score = summary_table[col].mean()
            else:
                score = np.nan

        ranking_rows.append(
            {
                "short_ma_window": s,
                "medium_ma_window": m,
                "long_ma_window": l,
                "high_lookback_window": h,
                "drawdown_threshold": dd,
                "zscore_threshold": z,
                "score": score,
            }
        )

    ranking_df = pd.DataFrame(ranking_rows)
    out_dir = base_cfg["backtest"]["output_dir"]
    ensure_dir(out_dir)
    ranking_df.to_csv(f"{out_dir}/parameter_sweep_ranking.csv", index=False)

