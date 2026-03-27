#!/usr/bin/env python3
"""
Capital-deployment backtest: compare Strategy Set 1 vs Set 2 on VOO.

Set 1: Signal A (zscore_20<=-2, drawdown_60<=-5%, m20>l120) cooldown 20;
       Signal B (drawdown_120<=-15%) cooldown 20.
Set 2: Signal A same, cooldown 20;
       Signal B: bucket crossing (-15%/-20%/-25%) + 5% below last B price, min 5-bar cooldown.

Outputs: set1_trade_log.csv, set2_trade_log.csv, summary_by_strategy_set.csv,
         forward_return_summary.csv, monthly_capital_usage.csv, charts/, comparison_report.md
"""

from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

import pandas as pd

from src.capital_backtest_engine import (
    AMOUNT_SIGNAL_A,
    AMOUNT_SIGNAL_B,
    FORWARD_DAYS,
    build_trade_log,
    build_trade_log_rich,
    capital_metrics_from_trade_df,
    compute_indicators,
    compute_signals_set1,
    compute_signals_set2,
    fetch_adjusted_close_range,
    forward_returns_from_trade_df,
)
from src.utils import ensure_dir

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("capital_compare")

OUTPUT_DIR = "capital_backtest_results"
CHARTS_DIR = "capital_backtest_results/charts"
START_DATE = "2015-01-01"


def run_comparison(
    ticker: str = "VOO",
    start_date: str = START_DATE,
    end_date: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict, dict]:
    """Fetch data, run Set 1 and Set 2, return (df, trade1, trade2, fwd_all, metrics1, metrics2)."""
    if end_date is None:
        end_date = date.today().isoformat()
    raw = fetch_adjusted_close_range(ticker, start_date, end_date)
    if raw is None or raw.empty:
        raise ValueError(f"No data for {ticker} from {start_date} to {end_date}")
    df = compute_indicators(raw)
    df = df.loc[start_date:end_date]
    if df.empty:
        raise ValueError("No data in range")
    latest_close = float(df["close"].iloc[-1])

    # Set 1
    df1 = compute_signals_set1(df, cooldown_a=20, cooldown_b=20)
    trade1 = build_trade_log_rich(
        df1, df1["emit_signal_a"], df1["emit_signal_b"],
        strategy_set="set1",
        amount_a=AMOUNT_SIGNAL_A,
        amount_b=AMOUNT_SIGNAL_B,
    )
    metrics1 = capital_metrics_from_trade_df(trade1, df, latest_close)

    # Set 2
    df2 = compute_signals_set2(df, cooldown_a=20, min_cooldown_b=5)
    trade2 = build_trade_log_rich(
        df2, df2["emit_signal_a"], df2["emit_signal_b"],
        strategy_set="set2",
        amount_a=AMOUNT_SIGNAL_A,
        amount_b=AMOUNT_SIGNAL_B,
    )
    metrics2 = capital_metrics_from_trade_df(trade2, df, latest_close)

    # Forward returns (combined for summary)
    fwd1 = forward_returns_from_trade_df(df, trade1, FORWARD_DAYS)
    fwd2 = forward_returns_from_trade_df(df, trade2, FORWARD_DAYS)
    fwd1["strategy_set"] = "set1"
    fwd2["strategy_set"] = "set2"
    fwd_all = pd.concat([fwd1, fwd2], ignore_index=True)

    return df, trade1, trade2, fwd_all, metrics1, metrics2


def write_forward_return_summary(fwd_all: pd.DataFrame, out_dir: Path) -> None:
    """Summarize forward returns by strategy_set + signal_type and by strategy_set combined."""
    if fwd_all.empty:
        return
    rows = []
    for (strat, sig), grp in fwd_all.groupby(["strategy_set", "signal_type"]):
        n = len(grp)
        row = {
            "strategy_set": strat,
            "signal_type": sig,
            "trade_count": n,
            "avg_1m_return": grp["fwd_ret_1m"].mean() if "fwd_ret_1m" in grp else None,
            "avg_3m_return": grp["fwd_ret_3m"].mean() if "fwd_ret_3m" in grp else None,
            "avg_6m_return": grp["fwd_ret_6m"].mean() if "fwd_ret_6m" in grp else None,
            "avg_12m_return": grp["fwd_ret_12m"].mean() if "fwd_ret_12m" in grp else None,
            "avg_latest_to_date_return": grp["fwd_ret_to_latest"].mean(),
            "hit_rate_3m": (grp["fwd_ret_3m"] > 0).mean() if "fwd_ret_3m" in grp else None,
            "hit_rate_6m": (grp["fwd_ret_6m"] > 0).mean() if "fwd_ret_6m" in grp else None,
            "hit_rate_12m": (grp["fwd_ret_12m"] > 0).mean() if "fwd_ret_12m" in grp else None,
        }
        rows.append(row)
    for strat, grp in fwd_all.groupby("strategy_set"):
        n = len(grp)
        row = {
            "strategy_set": strat,
            "signal_type": "combined",
            "trade_count": n,
            "avg_1m_return": grp["fwd_ret_1m"].mean() if "fwd_ret_1m" in grp else None,
            "avg_3m_return": grp["fwd_ret_3m"].mean() if "fwd_ret_3m" in grp else None,
            "avg_6m_return": grp["fwd_ret_6m"].mean() if "fwd_ret_6m" in grp else None,
            "avg_12m_return": grp["fwd_ret_12m"].mean() if "fwd_ret_12m" in grp else None,
            "avg_latest_to_date_return": grp["fwd_ret_to_latest"].mean(),
            "hit_rate_3m": (grp["fwd_ret_3m"] > 0).mean() if "fwd_ret_3m" in grp else None,
            "hit_rate_6m": (grp["fwd_ret_6m"] > 0).mean() if "fwd_ret_6m" in grp else None,
            "hit_rate_12m": (grp["fwd_ret_12m"] > 0).mean() if "fwd_ret_12m" in grp else None,
        }
        rows.append(row)
    out = pd.DataFrame(rows)
    out.to_csv(out_dir / "forward_return_summary.csv", index=False)
    logger.info("Saved %s", out_dir / "forward_return_summary.csv")


def write_monthly_capital_usage(trade1: pd.DataFrame, trade2: pd.DataFrame, out_dir: Path) -> None:
    """Monthly deployment by strategy set: month, strategy_set, signal_a_deployed, signal_b_deployed, total_deployed."""
    rows = []
    for name, trade in [("set1", trade1), ("set2", trade2)]:
        if trade.empty:
            continue
        t = trade.copy()
        t["date"] = pd.to_datetime(t["date"])
        t["month"] = t["date"].dt.strftime("%Y-%m")
        a = t[t["signal_type"] == "A"].groupby("month")["dollars_invested"].sum()
        b = t[t["signal_type"] == "B"].groupby("month")["dollars_invested"].sum()
        months = sorted(set(a.index) | set(b.index))
        for m in months:
            rows.append({
                "month": m,
                "strategy_set": name,
                "signal_a_deployed": a.get(m, 0),
                "signal_b_deployed": b.get(m, 0),
                "total_deployed": a.get(m, 0) + b.get(m, 0),
            })
    if rows:
        out = pd.DataFrame(rows)
        out.to_csv(out_dir / "monthly_capital_usage.csv", index=False)
        logger.info("Saved %s", out_dir / "monthly_capital_usage.csv")


def generate_charts(
    df: pd.DataFrame,
    trade1: pd.DataFrame,
    trade2: pd.DataFrame,
    ticker: str,
    charts_dir: Path,
) -> None:
    """Generate set1_signals.png, set2_signals.png, cumulative_capital_compare.png, value_vs_cost_compare.png."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    ensure_dir(charts_dir)

    def _plot_signals(ax, df, trade, title_suffix):
        ax.plot(df.index, df["close"], color="black", linewidth=1, label="VOO close")
        if not trade.empty:
            for sig, color, marker in [("A", "blue", "o"), ("B", "red", "s")]:
                sub = trade[trade["signal_type"] == sig]
                if sub.empty:
                    continue
                dates = pd.to_datetime(sub["date"])
                prices = sub["close"].values
                ax.scatter(dates, prices, color=color, marker=marker, s=40 if sig == "A" else 60, label=f"Signal {sig}", zorder=5)
        ax.set_ylabel("Price")
        ax.set_title(f"{ticker} {title_suffix}")
        ax.legend(loc="best")
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
        plt.setp(ax.get_xticklabels(), rotation=45, ha="right")

    # 1) Set 1 signals
    fig, ax = plt.subplots(figsize=(10, 5))
    _plot_signals(ax, df, trade1, "Set 1 – Signal A & B markers")
    plt.tight_layout()
    plt.savefig(charts_dir / "set1_signals.png", dpi=120)
    plt.close()

    # 2) Set 2 signals
    fig, ax = plt.subplots(figsize=(10, 5))
    _plot_signals(ax, df, trade2, "Set 2 – Signal A & B markers")
    plt.tight_layout()
    plt.savefig(charts_dir / "set2_signals.png", dpi=120)
    plt.close()

    # 3) Cumulative capital: Set 1 vs Set 2
    fig, ax = plt.subplots(figsize=(10, 5))
    for name, trade, color in [("set1", trade1, "green"), ("set2", trade2, "blue")]:
        if trade.empty:
            continue
        t = trade.copy()
        t["date"] = pd.to_datetime(t["date"])
        daily = t.groupby("date")["dollars_invested"].sum()
        daily = daily.reindex(df.index).fillna(0)
        cum = daily.cumsum()
        ax.plot(cum.index, cum.values, color=color, linewidth=1.5, label=name)
    ax.set_ylabel("Cumulative $ deployed")
    ax.set_title("Cumulative capital deployed – Set 1 vs Set 2")
    ax.legend(loc="best")
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
    plt.tight_layout()
    plt.savefig(charts_dir / "cumulative_capital_compare.png", dpi=120)
    plt.close()



def _series_invested_and_shares(trade: pd.DataFrame, df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Return (cumulative_invested_series, shares_series) aligned to df.index (forward-filled after last trade)."""
    if trade.empty:
        return pd.Series(0.0, index=df.index), pd.Series(0.0, index=df.index)
    t = trade.copy()
    t["date"] = pd.to_datetime(t["date"])
    inv_series = pd.Series(index=df.index, dtype=float)
    share_series = pd.Series(index=df.index, dtype=float)
    last_inv = 0.0
    last_shares = 0.0
    for idx in df.index:
        # Cumulative as of this date = last trade on or before this date
        rows = t[t["date"] <= idx]
        if not rows.empty:
            last_inv = float(rows["cumulative_dollars_invested"].iloc[-1])
            last_shares = float(rows["cumulative_shares"].iloc[-1])
        inv_series.loc[idx] = last_inv
        share_series.loc[idx] = last_shares
    return inv_series, share_series


def generate_charts_value_vs_cost(
    df: pd.DataFrame,
    trade1: pd.DataFrame,
    trade2: pd.DataFrame,
    charts_dir: Path,
) -> None:
    """Portfolio value vs cost for Set 1 and Set 2 (cleaner)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(10, 5))
    for name, trade, color in [("set1", trade1, "green"), ("set2", trade2, "blue")]:
        if trade.empty:
            continue
        inv_series, share_series = _series_invested_and_shares(trade, df)
        mv_series = share_series * df["close"]
        ax.plot(df.index, inv_series, color=color, linewidth=1, linestyle="--", alpha=0.8, label=f"{name} invested")
        ax.plot(df.index, mv_series, color=color, linewidth=1.5, label=f"{name} market value")
    ax.set_ylabel("USD")
    ax.set_title("Portfolio market value vs cumulative invested – Set 1 vs Set 2")
    ax.legend(loc="best")
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
    plt.tight_layout()
    plt.savefig(charts_dir / "value_vs_cost_compare.png", dpi=120)
    plt.close()


def write_comparison_report(
    metrics1: dict,
    metrics2: dict,
    out_dir: Path,
) -> None:
    """Write comparison_report.md with short interpretation."""
    cap1 = metrics1.get("total_capital_deployed", 0) or metrics1.get("total_invested", 0)
    cap2 = metrics2.get("total_capital_deployed", 0) or metrics2.get("total_invested", 0)
    pnl1 = metrics1.get("pnl_dollars", 0)
    pnl2 = metrics2.get("pnl_dollars", 0)
    ret1 = metrics1.get("total_return_pct", 0)
    ret2 = metrics2.get("total_return_pct", 0)
    b1 = metrics1.get("signal_b_count", 0)
    b2 = metrics2.get("signal_b_count", 0)

    md = [
        "# VOO Capital Deployment: Set 1 vs Set 2",
        "",
        "## Summary",
        "",
        "| Metric | Set 1 | Set 2 |",
        "|--------|-------|-------|",
        f"| Signal A count | {metrics1.get('signal_a_count', 0)} | {metrics2.get('signal_a_count', 0)} |",
        f"| Signal B count | {b1} | {b2} |",
        f"| Total capital deployed | ${cap1:,.0f} | ${cap2:,.0f} |",
        f"| Final market value | ${metrics1.get('final_market_value', 0):,.0f} | ${metrics2.get('final_market_value', 0):,.0f} |",
        f"| PnL $ | ${pnl1:,.0f} | ${pnl2:,.0f} |",
        f"| Return % | {ret1:.1f}% | {ret2:.1f}% |",
        f"| Max 3m deployment | ${metrics1.get('max_rolling_3m_deployment', 0):,.0f} | ${metrics2.get('max_rolling_3m_deployment', 0):,.0f} |",
        f"| Max 12m deployment | ${metrics1.get('max_rolling_12m_deployment', 0):,.0f} | ${metrics2.get('max_rolling_12m_deployment', 0):,.0f} |",
        "",
        "## Interpretation",
        "",
        "- **Set 2 Signal B**: Fires only when drawdown_120 newly crosses -15%, -20%, or -25%, and (after first) price is 5% below last Signal B entry. Set 2 can have fewer or more B than Set 1 depending on how often drawdown resets above -15% and re-crosses.",
        f"- **Capital required**: " + (f"Set 2 deployed ${cap1 - cap2:,.0f} less than Set 1 ({(1 - cap2/cap1)*100:.0f}% less)." if cap2 < cap1 and cap1 > 0 else f"Set 2 deployed ${abs(cap2 - cap1):,.0f} " + ("more" if cap2 > cap1 else "less") + " than Set 1 in this run."),
        "- **Capital efficiency**: Set 2 aims to deploy at bucket crossings and 5% lower; return per dollar depends on timing.",
        "- **Set 1 in prolonged crashes**: Set 1's 20-bar cooldown can trigger multiple $30k buys in long drawdowns; Set 2 gates by bucket and 5% below last B.",
        "",
    ]
    path = out_dir / "comparison_report.md"
    path.write_text("\n".join(md), encoding="utf-8")
    logger.info("Saved %s", path)


def main() -> None:
    parser = argparse.ArgumentParser(description="VOO capital deployment: compare Set 1 vs Set 2")
    parser.add_argument("--ticker", type=str, default="VOO")
    parser.add_argument("--start", type=str, default=START_DATE)
    parser.add_argument("--output-dir", type=str, default=OUTPUT_DIR)
    args = parser.parse_args()

    out_dir = Path(args.output_dir)
    ensure_dir(out_dir)
    ensure_dir(out_dir / "charts")
    charts_dir = out_dir / "charts"

    end_date = date.today().isoformat()
    logger.info("Running comparison: %s from %s to %s", args.ticker, args.start, end_date)

    df, trade1, trade2, fwd_all, metrics1, metrics2 = run_comparison(
        ticker=args.ticker,
        start_date=args.start,
        end_date=end_date,
    )

    # Trade logs (with all required columns)
    trade1.to_csv(out_dir / "set1_trade_log.csv", index=False)
    trade2.to_csv(out_dir / "set2_trade_log.csv", index=False)
    logger.info("Saved set1_trade_log.csv, set2_trade_log.csv")

    # Summary by strategy set
    summary_rows = [
        {
            "strategy_set": "set1",
            "signal_a_count": metrics1["signal_a_count"],
            "signal_b_count": metrics1["signal_b_count"],
            "total_trades": metrics1["total_trades"],
            "total_capital_deployed": round(metrics1["total_capital_deployed"], 2),
            "total_shares_accumulated": round(metrics1["total_shares_accumulated"], 4),
            "average_cost_basis": round(metrics1["average_cost_basis"], 2),
            "latest_close": round(metrics1["latest_close"], 2),
            "final_market_value": round(metrics1["final_market_value"], 2),
            "pnl_dollars": round(metrics1["pnl_dollars"], 2),
            "total_return_pct": round(metrics1["total_return_pct"], 2),
            "max_single_month_deployment": round(metrics1["max_single_month_deployment"], 2),
            "max_rolling_3m_deployment": round(metrics1["max_rolling_3m_deployment"], 2),
            "max_rolling_12m_deployment": round(metrics1["max_rolling_12m_deployment"], 2),
        },
        {
            "strategy_set": "set2",
            "signal_a_count": metrics2["signal_a_count"],
            "signal_b_count": metrics2["signal_b_count"],
            "total_trades": metrics2["total_trades"],
            "total_capital_deployed": round(metrics2["total_capital_deployed"], 2),
            "total_shares_accumulated": round(metrics2["total_shares_accumulated"], 4),
            "average_cost_basis": round(metrics2["average_cost_basis"], 2),
            "latest_close": round(metrics2["latest_close"], 2),
            "final_market_value": round(metrics2["final_market_value"], 2),
            "pnl_dollars": round(metrics2["pnl_dollars"], 2),
            "total_return_pct": round(metrics2["total_return_pct"], 2),
            "max_single_month_deployment": round(metrics2["max_single_month_deployment"], 2),
            "max_rolling_3m_deployment": round(metrics2["max_rolling_3m_deployment"], 2),
            "max_rolling_12m_deployment": round(metrics2["max_rolling_12m_deployment"], 2),
        },
    ]
    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(out_dir / "summary_by_strategy_set.csv", index=False)
    logger.info("Saved summary_by_strategy_set.csv")

    write_forward_return_summary(fwd_all, out_dir)
    write_monthly_capital_usage(trade1, trade2, out_dir)
    generate_charts(df, trade1, trade2, args.ticker, charts_dir)
    generate_charts_value_vs_cost(df, trade1, trade2, charts_dir)
    write_comparison_report(metrics1, metrics2, out_dir)

    # Terminal table
    logger.info("")
    logger.info("Comparison table:")
    logger.info(
        "strategy_set | signal_a_count | signal_b_count | total_capital_deployed | final_market_value | pnl_$ | return_%% | max_3m_deployment | max_12m_deployment"
    )
    for _, r in summary_df.iterrows():
        logger.info(
            "%s | %s | %s | %s | %s | %s | %s | %s | %s",
            r["strategy_set"],
            r["signal_a_count"],
            r["signal_b_count"],
            r["total_capital_deployed"],
            round(r["final_market_value"], 0),
            round(r["pnl_dollars"], 0),
            round(r["total_return_pct"], 1),
            r["max_rolling_3m_deployment"],
            r["max_rolling_12m_deployment"],
        )
    logger.info("")
    logger.info("Interpretation:")
    cap1 = metrics1["total_capital_deployed"]
    cap2 = metrics2["total_capital_deployed"]
    b1 = metrics1["signal_b_count"]
    b2 = metrics2["signal_b_count"]
    if cap2 < cap1:
        logger.info("  Set 2 reduced capital: $%.0f less than Set 1 (%.0f%% less).", cap1 - cap2, (1 - cap2 / cap1) * 100)
    else:
        logger.info("  Set 2 deployed $%.0f more than Set 1 in this run (Set 2 Signal B: %d vs Set 1: %d).", cap2 - cap1, b2, b1)
    logger.info("  Set 2 gates Signal B on bucket crossing (-15%%/-20%%/-25%%) and 5%% below last B price; can reduce or increase B count vs Set 1 depending on regime.")
    logger.info("  Set 1 uses fixed 20-bar cooldown for B; can cluster B buys in prolonged crashes (2020/2022).")
    logger.info("")
    logger.info("Outputs saved to %s/", out_dir)


if __name__ == "__main__":
    main()
