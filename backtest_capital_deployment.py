#!/usr/bin/env python3
"""
Capital-deployment backtest: VOO buy-on-dip (Signal A $5k, Signal B $30k).

Long-only staged accumulation. Run for multiple start dates; save trade logs,
summary tables, and charts to capital_backtest_results/.
"""

from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

import pandas as pd

from src.capital_backtest_engine import (
    run_backtest,
    AMOUNT_SIGNAL_A,
    AMOUNT_SIGNAL_B,
    FORWARD_DAYS,
)
from src.utils import ensure_dir

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("capital_deployment")

DEFAULT_START_DATES = ["2015-01-01", "2018-01-01", "2020-01-01", "2025-01-01"]
OUTPUT_DIR = "capital_backtest_results"
CHARTS_DIR = "capital_backtest_results/charts"


def _save_trade_log(trade_df: pd.DataFrame, start_label: str, out_dir: str) -> None:
    path = Path(out_dir) / f"trade_log_{start_label}.csv"
    trade_df.to_csv(path, index=False)
    logger.info("Saved %s", path)


def _monthly_capital_usage(records_by_start: dict, out_dir: str) -> pd.DataFrame:
    """Aggregate deployment by month across all start dates."""
    all_rows = []
    for start_date, (_, records, _, trade_df, _) in records_by_start.items():
        if trade_df.empty:
            continue
        trade_df = trade_df.copy()
        trade_df["date"] = pd.to_datetime(trade_df["date"])
        trade_df["month"] = trade_df["date"].dt.strftime("%Y-%m")
        monthly = trade_df.groupby("month").agg(
            dollars_invested=("dollars_invested", "sum"),
            trades=("date", "count"),
        ).reset_index()
        monthly["start_date"] = start_date
        all_rows.append(monthly)
    if not all_rows:
        return pd.DataFrame()
    out = pd.concat(all_rows, ignore_index=True)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out.to_csv(Path(out_dir) / "monthly_capital_usage.csv", index=False)
    return out


def _forward_return_summary(fwd_by_start: dict, out_dir: str) -> pd.DataFrame:
    """Summarize forward returns by signal type and start date."""
    rows = []
    for start_date, fwd_df in fwd_by_start.items():
        if fwd_df.empty:
            continue
        for sig in ["A", "B"]:
            sub = fwd_df[fwd_df["signal_type"] == sig]
            if sub.empty:
                continue
            row = {"start_date": start_date, "signal_type": sig, "n_trades": len(sub)}
            for label in FORWARD_DAYS:
                col = f"fwd_ret_{label}"
                if col in sub.columns:
                    row[f"avg_{col}"] = sub[col].mean()
                    row[f"median_{col}"] = sub[col].median()
            if "fwd_ret_to_latest" in sub.columns:
                row["avg_fwd_ret_to_latest"] = sub["fwd_ret_to_latest"].mean()
            rows.append(row)
    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out.to_csv(Path(out_dir) / "forward_return_summary.csv", index=False)
    return out


def _signal_summary(records_by_start: dict, out_dir: str) -> pd.DataFrame:
    """Counts and totals by signal type per start date."""
    rows = []
    for start_date, (_, records, metrics, _, _) in records_by_start.items():
        rows.append({
            "start_date": start_date,
            "num_signal_a": metrics["num_signal_a"],
            "num_signal_b": metrics["num_signal_b"],
            "total_invested": metrics["total_invested"],
            "total_shares": metrics["total_shares"],
            "final_value": metrics["final_value"],
            "pnl_dollars": metrics["pnl_dollars"],
            "total_return_pct": metrics["total_return_pct"],
            "max_3m_deployment": metrics["max_3m_deployment"],
            "max_12m_deployment": metrics["max_12m_deployment"],
        })
    out = pd.DataFrame(rows)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    out.to_csv(Path(out_dir) / "signal_summary.csv", index=False)
    return out


def _generate_charts(
    df_full: pd.DataFrame,
    records_by_start: dict,
    ticker: str,
    charts_dir: str,
) -> None:
    """Generate 4 charts: VOO with markers, cumulative capital, portfolio value vs invested, underwater."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    ensure_dir(charts_dir)
    # Use 2015 run for full-history charts if present
    start_2015 = next((s for s in records_by_start if s.startswith("2015")), None)
    if start_2015 is None:
        return
    df, records, _, _, _ = records_by_start[start_2015]
    if df.empty:
        return

    # 1) VOO price with Signal A and B markers
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(df.index, df["close"], color="black", linewidth=1, label="VOO close")
    dates_a = [r.date for r in records if r.signal_type == "A"]
    dates_b = [r.date for r in records if r.signal_type == "B"]
    if dates_a:
        prices_a = [float(df.loc[d, "close"]) for d in dates_a if d in df.index]
        ax.scatter(dates_a, prices_a, color="blue", marker="o", s=30, label="Signal A", zorder=5)
    if dates_b:
        prices_b = [float(df.loc[d, "close"]) for d in dates_b if d in df.index]
        ax.scatter(dates_b, prices_b, color="red", marker="s", s=50, label="Signal B", zorder=5)
    ax.set_ylabel("Price")
    ax.set_title(f"{ticker} with Signal A and B markers (from 2015)")
    ax.legend(loc="best")
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    plt.xticks(rotation=45)
    plt.tight_layout()
    plt.savefig(Path(charts_dir) / "voo_price_with_signals.png", dpi=120)
    plt.close()

    # 2) Cumulative capital deployed over time (2015 run)
    log_df = pd.DataFrame([{"date": r.date, "dollars_invested": r.dollars_invested} for r in records])
    if not log_df.empty:
        log_df["date"] = pd.to_datetime(log_df["date"])
        log_df = log_df.set_index("date")
        daily = log_df.groupby(log_df.index).sum()
        daily = daily.reindex(df.index).fillna(0)
        cum = daily.cumsum()
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.fill_between(cum.index, 0, cum["dollars_invested"], alpha=0.5, color="green")
        ax.plot(cum.index, cum["dollars_invested"], color="darkgreen", linewidth=1)
        ax.set_ylabel("Cumulative $ deployed")
        ax.set_title("Cumulative capital deployed over time")
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig(Path(charts_dir) / "cumulative_capital_deployed.png", dpi=120)
        plt.close()

    # 3) Portfolio market value vs cumulative invested (from records + df)
    if records and not df.empty:
        shares_at = {}
        inv_at = {}
        run_shares = 0.0
        run_inv = 0.0
        for r in records:
            run_inv += r.dollars_invested
            run_shares += r.shares_purchased
            inv_at[r.date] = run_inv
            shares_at[r.date] = run_shares
        idx = df.index
        inv_series = pd.Series(index=idx, dtype=float)
        share_series = pd.Series(index=idx, dtype=float)
        last_inv = 0.0
        last_shares = 0.0
        for i in idx:
            if i in inv_at:
                last_inv = inv_at[i]
                last_shares = shares_at[i]
            inv_series.loc[i] = last_inv
            share_series.loc[i] = last_shares
        mv_series = share_series * df["close"]
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.plot(idx, inv_series, color="blue", linewidth=1, label="Cumulative invested")
        ax.plot(idx, mv_series, color="green", linewidth=1, label="Portfolio market value")
        ax.set_ylabel("USD")
        ax.set_title("Portfolio market value vs cumulative invested")
        ax.legend(loc="best")
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig(Path(charts_dir) / "portfolio_value_vs_invested.png", dpi=120)
        plt.close()

        # 4) Underwater (drawdown of portfolio value from peak)
        peak = mv_series.cummax()
        underwater = (mv_series - peak) / peak.replace(0, float("nan"))
        fig, ax = plt.subplots(figsize=(10, 4))
        ax.fill_between(underwater.index, underwater, 0, alpha=0.5, color="red")
        ax.plot(underwater.index, underwater, color="darkred", linewidth=1)
        ax.axhline(0, color="gray", linestyle="--")
        ax.set_ylabel("Drawdown")
        ax.set_title("Portfolio underwater (drawdown from peak)")
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig(Path(charts_dir) / "portfolio_underwater.png", dpi=120)
        plt.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Capital deployment backtest (VOO buy-on-dip)")
    parser.add_argument("--ticker", type=str, default="VOO")
    parser.add_argument("--cooldown", type=int, default=20)
    parser.add_argument("--start", type=str, help="Single start date (YYYY-MM-DD); else use defaults")
    parser.add_argument("--output-dir", type=str, default=OUTPUT_DIR)
    args = parser.parse_args()

    out_dir = args.output_dir
    ensure_dir(out_dir)
    ensure_dir(Path(out_dir) / "charts")

    if args.start:
        start_dates = [args.start]
    else:
        start_dates = DEFAULT_START_DATES

    ticker = args.ticker
    cooldown = args.cooldown
    end_date = date.today().isoformat()

    records_by_start = {}
    summary_rows = []
    fwd_by_start = {}
    df_full = None

    for start_date in start_dates:
        logger.info("Backtesting %s from %s to %s (cooldown=%d)...", ticker, start_date, end_date, cooldown)
        try:
            df, records, metrics, trade_df, fwd_df = run_backtest(
                ticker, start_date, end_date, cooldown_bars=cooldown
            )
        except Exception as e:
            logger.error("Backtest failed for %s: %s", start_date, e)
            continue
        if df_full is None:
            df_full = df
        start_label = start_date[:4]  # 2015, 2018, etc. for filenames
        records_by_start[start_date] = (df, records, metrics, trade_df, fwd_df)
        fwd_by_start[start_date] = fwd_df
        _save_trade_log(trade_df, start_label, out_dir)
        summary_rows.append({
            "start_date": start_date,
            "signal_a_count": metrics["num_signal_a"],
            "signal_b_count": metrics["num_signal_b"],
            "total_invested": round(metrics["total_invested"], 2),
            "total_shares": round(metrics["total_shares"], 4),
            "avg_cost_basis": round(metrics["avg_cost_basis"], 2),
            "final_value": round(metrics["final_value"], 2),
            "pnl_dollars": round(metrics["pnl_dollars"], 2),
            "total_return_pct": round(metrics["total_return_pct"], 2),
            "max_3m_deployment": round(metrics["max_3m_deployment"], 2),
            "max_12m_deployment": round(metrics["max_12m_deployment"], 2),
        })
        logger.info(
            "  Signal A: %d, Signal B: %d, Invested: $%.0f, Final: $%.0f, PnL: $%.0f (%.1f%%)",
            metrics["num_signal_a"],
            metrics["num_signal_b"],
            metrics["total_invested"],
            metrics["final_value"],
            metrics["pnl_dollars"],
            metrics["total_return_pct"],
        )

    if not summary_rows:
        logger.warning("No backtest results.")
        return

    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(Path(out_dir) / "summary_by_start_date.csv", index=False)
    _signal_summary(records_by_start, out_dir)
    _monthly_capital_usage(records_by_start, out_dir)
    _forward_return_summary(fwd_by_start, out_dir)

    if df_full is not None:
        _generate_charts(df_full, records_by_start, ticker, Path(out_dir) / "charts")

    # Terminal table
    logger.info("")
    logger.info("Summary table:")
    logger.info(summary_df.to_string(index=False))
    logger.info("")

    # Latest close (from a run that has data) and total shares per start
    if df_full is not None and not df_full.empty:
        logger.info("Latest close used: %.2f", float(df_full["close"].iloc[-1]))
        logger.info("Total shares by start date: see summary_by_start_date.csv")
        logger.info("Max capital in worst cluster: see max_3m_deployment / max_12m_deployment")
    logger.info("")

    # Interpretation
    logger.info("Interpretation:")
    a_total = summary_df["signal_a_count"].sum()
    b_total = summary_df["signal_b_count"].sum()
    logger.info("  Signal A fired %d times across runs; Signal B %d times.", a_total, b_total)
    logger.info("  Signal B is rarer but deploys $30k per event (vs $5k for A).")
    logger.info("  Capital required: check max_3m_deployment and max_12m_deployment for dry powder needs.")
    logger.info("  Crises (e.g. 2020, 2022) can cluster Signal B; strategy needs large cash reserves.")
    logger.info("  Returns are mark-to-market on deployed capital (buy-and-hold, no selling).")
    logger.info("")
    logger.info("Outputs saved to %s/", out_dir)


if __name__ == "__main__":
    main()
