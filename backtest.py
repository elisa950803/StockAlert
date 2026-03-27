from __future__ import annotations

import argparse
import logging
from datetime import datetime, timedelta
from typing import Dict, List

import pandas as pd

from src.backtest_engine import run_parameter_sweep, run_single_backtest
from src.utils import load_yaml_config, setup_logging


logger = logging.getLogger("etf_pullback_alert.backtest_cli")

DEFAULT_TICKERS = ["VTV", "VOO", "ARKK", "QQQ", "IWM"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ETF pullback alert backtester")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config YAML")
    parser.add_argument(
        "--tickers",
        nargs="*",
        default=None,
        help="Tickers to backtest (default: VTV VOO ARKK QQQ IWM)",
    )
    parser.add_argument("--start", type=str, help="Backtest start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, help="Backtest end date (YYYY-MM-DD)")
    parser.add_argument(
        "--last-2y",
        action="store_true",
        help="Use last 2 years from today as date range (overrides config start/end)",
    )
    parser.add_argument("--output-dir", type=str, help="Override backtest output directory")
    parser.add_argument(
        "--run-sweep",
        action="store_true",
        help="Run parameter sweep based on config.backtest.parameter_sweep",
    )
    return parser.parse_args()


def _print_summary_table(summary_table: pd.DataFrame, out_dir: str) -> None:
    """Print a clean summary table to the terminal."""
    if summary_table.empty:
        print("\nNo summary data (no alerts or no data).")
        return

    df = summary_table.copy()
    df["Avg Drawdown"] = df["avg_drawdown_pct"].apply(
        lambda x: f"{x*100:.1f}%" if pd.notna(x) else "N/A"
    )
    df["Avg +5d Return"] = df["avg_fwd_ret_5d"].apply(
        lambda x: f"{x*100:.2f}%" if pd.notna(x) else "N/A"
    )
    df["Avg +10d Return"] = df["avg_fwd_ret_10d"].apply(
        lambda x: f"{x*100:.2f}%" if pd.notna(x) else "N/A"
    )
    df["Hit Rate 10d"] = df["hit_rate_fwd_ret_10d"].apply(
        lambda x: f"{x*100:.0f}%" if pd.notna(x) else "N/A"
    )

    mild_col = "num_mild_alerts"
    deep_col = "num_deep_alerts"
    if mild_col not in df.columns:
        df[mild_col] = 0
    if deep_col not in df.columns:
        df[deep_col] = 0

    display = df[["ticker", mild_col, deep_col, "Avg Drawdown", "Avg +5d Return", "Avg +10d Return", "Hit Rate 10d"]]
    display = display.rename(columns={
        "ticker": "Ticker",
        mild_col: "Mild Alerts",
        deep_col: "Deep Alerts",
    })

    print("\n" + "=" * 90)
    print("BACKTEST SUMMARY (last 2 years, default config)")
    print("=" * 90)
    print(display.to_string(index=False))
    print("=" * 90)
    print(f"\nOutputs saved to: {out_dir}/")
    print("  - summary_table.csv")
    print("  - event_table.csv")
    print("  - <TICKER>_alert_chart.png per ETF")
    print()


def _print_interpretation(summary_table: pd.DataFrame, events_table: pd.DataFrame) -> None:
    """Print a short interpretation summary."""
    if summary_table.empty:
        print("No data to interpret.")
        return

    print("INTERPRETATION SUMMARY")
    print("-" * 60)

    # Most alerts
    total = summary_table.set_index("ticker")["num_alerts"]
    if total.sum() == 0:
        print("- No alerts triggered in the backtest period.")
        return
    most_ticker = total.idxmax()
    print(f"- Most alerts: {most_ticker} ({int(total[most_ticker])} alerts)")

    # Strongest average rebound (10d)
    if "avg_fwd_ret_10d" in summary_table.columns:
        valid = summary_table[summary_table["num_alerts"] > 0]
        if not valid.empty:
            best = valid.loc[valid["avg_fwd_ret_10d"].idxmax()]
            print(f"- Strongest avg 10-day rebound after alerts: {best['ticker']} ({best['avg_fwd_ret_10d']*100:.2f}%)")

    # Near local bottoms vs ongoing selloffs: qualitative
    if not events_table.empty and "fwd_ret_5d" in events_table.columns:
        early = (events_table["fwd_ret_5d"] > 0).mean()
        if "fwd_ret_20d" in events_table.columns:
            later = (events_table["fwd_ret_20d"] > 0).mean()
            if later > early:
                print("- Alerts tend to occur before further weakness (5d) then recovery (20d): possible ongoing selloff then bounce.")
            elif early > 0.5:
                print("- Alerts often followed by positive 5d returns: consistent with catching near-term bounces.")
            else:
                print("- Mixed 5d/20d forward returns: alerts occur both near local bottoms and during extended drawdowns.")
    print()


def main() -> None:
    args = parse_args()
    cfg = load_yaml_config(args.config)
    logger_ = setup_logging(cfg["app"].get("log_level", "INFO"))
    global logger
    logger = logger_

    if args.tickers is not None:
        cfg["watchlist"]["tickers"] = args.tickers
    else:
        cfg["watchlist"]["tickers"] = DEFAULT_TICKERS

    if args.last_2y:
        end_d = datetime.now().date()
        start_d = end_d - timedelta(days=365 * 2)
        cfg["backtest"]["start_date"] = start_d.isoformat()
        cfg["backtest"]["end_date"] = end_d.isoformat()
    else:
        if args.start:
            cfg["backtest"]["start_date"] = args.start
        if args.end:
            cfg["backtest"]["end_date"] = args.end

    if args.output_dir:
        cfg["backtest"]["output_dir"] = args.output_dir

    tickers: List[str] = cfg["watchlist"]["tickers"]
    out_dir = cfg["backtest"]["output_dir"]

    if args.run_sweep:
        run_parameter_sweep(cfg, tickers)
    else:
        _, events_table, summary_table = run_single_backtest(tickers, cfg)
        _print_summary_table(summary_table, out_dir)
        _print_interpretation(summary_table, events_table)


if __name__ == "__main__":
    main()

