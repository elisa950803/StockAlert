"""
Capital-deployment backtest engine: buy-on-dip signals (A and B) with dollar amounts and cooldown.

Long-only staged accumulation. Uses adjusted close. Produces trade logs, capital metrics,
and forward-return summaries per start date.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf

from .utils import ensure_dir, retry

logger = logging.getLogger("etf_pullback_alert.capital_backtest")

# Deployment amounts (USD)
AMOUNT_SIGNAL_A = 5_000
AMOUNT_SIGNAL_B = 30_000
DEFAULT_COOLDOWN_BARS = 20

# Forward return horizons (trading days ~ calendar months)
FORWARD_DAYS = {"1m": 21, "3m": 63, "6m": 126, "12m": 252}


@dataclass
class TradeRecord:
    date: pd.Timestamp
    signal_type: str
    close: float
    dollars_invested: float
    shares_purchased: float
    cumulative_dollars: float
    cumulative_shares: float


@retry((Exception,), tries=3, logger=logger)
def fetch_adjusted_close_range(
    ticker: str,
    start_date: str,
    end_date: str,
) -> Optional[pd.DataFrame]:
    """Fetch daily data and use Adjusted Close as close (for splits/dividends)."""
    try:
        data = yf.Ticker(ticker).history(
            start=start_date,
            end=end_date,
            interval="1d",
            auto_adjust=False,
        )
    except Exception as exc:
        logger.error("Failed to download %s: %s", ticker, exc)
        return None
    if data.empty:
        return None
    data.index = pd.to_datetime(data.index)
    data.sort_index(inplace=True)
    if "Adj Close" in data.columns:
        data = data.rename(columns={"Adj Close": "close"})
        data = data[["close"]].copy()
    else:
        data = data.rename(columns={"Close": "close"})
        data = data[["close"]].copy()
    return data


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute MAs, rolling highs, drawdowns, z-score for capital backtest signals."""
    out = df.copy()
    out["medium_ma_20"] = out["close"].rolling(20).mean()
    out["long_ma_120"] = out["close"].rolling(120).mean()
    out["rolling_high_60"] = out["close"].rolling(60).max()
    out["rolling_high_120"] = out["close"].rolling(120).max()
    out["drawdown_60"] = out["close"] / out["rolling_high_60"] - 1.0
    out["drawdown_120"] = out["close"] / out["rolling_high_120"] - 1.0
    out["rolling_std_20"] = out["close"].rolling(20).std()
    out["zscore_20"] = (out["close"] - out["medium_ma_20"]) / out["rolling_std_20"]
    return out


def _emitted_series(trigger: pd.Series, cooldown_bars: int) -> pd.Series:
    out = pd.Series(False, index=trigger.index)
    last = -9999
    for i in range(len(trigger)):
        if trigger.iloc[i] and (i - last > cooldown_bars):
            out.iloc[i] = True
            last = i
    return out


def compute_signals(df: pd.DataFrame, cooldown_bars: int) -> pd.DataFrame:
    """Add raw and emitted Signal A and Signal B (legacy: drawdown_60 <= -8%)."""
    return _compute_signals_common(
        df,
        cooldown_a=cooldown_bars,
        cooldown_b=cooldown_bars,
        drawdown_60_threshold=-0.08,
        signal_b_style="simple",
    )


def _raw_signal_a(
    df: pd.DataFrame,
    drawdown_60_threshold: float = -0.05,
) -> pd.Series:
    """Signal A: zscore_20 <= -2, drawdown_60 <= threshold, medium_ma_20 > long_ma_120."""
    return (
        (df["zscore_20"] <= -2)
        & (df["drawdown_60"] <= drawdown_60_threshold)
        & (df["medium_ma_20"] > df["long_ma_120"])
    )


def compute_signals_set1(
    df: pd.DataFrame,
    cooldown_a: int = 20,
    cooldown_b: int = 20,
) -> pd.DataFrame:
    """Set 1: Signal A (dd60<=-5%) with cooldown_a; Signal B (dd120<=-15%) with cooldown_b."""
    out = df.copy()
    out["raw_signal_a"] = _raw_signal_a(out, drawdown_60_threshold=-0.05)
    out["raw_signal_b"] = out["drawdown_120"] <= -0.15
    out["emit_signal_a"] = _emitted_series(out["raw_signal_a"], cooldown_a)
    out["emit_signal_b"] = _emitted_series(out["raw_signal_b"], cooldown_b)
    return out


def _emit_signal_b_set2(
    df: pd.DataFrame,
    min_cooldown_b: int = 5,
) -> pd.Series:
    """
    Set 2 Signal B: emit only when drawdown_120 newly crosses -15%, -20%, or -25%.
    First crossing of -15%: emit. Later crossings: also require close < last_signal_b_price * 0.95.
    Optional min_cooldown_b bars between B emissions. Reset when dd120 > -15%.
    """
    out = pd.Series(False, index=df.index)
    dd = df["drawdown_120"]
    close = df["close"]
    last_emit_bucket = None  # -0.15, -0.20, -0.25 once we've emitted there
    last_signal_b_price = None
    last_emit_bar = -999

    for i in range(1, len(df)):
        d = dd.iloc[i]
        d_prev = dd.iloc[i - 1]
        c = float(close.iloc[i])

        # Reset when we're above -15%
        if d > -0.15:
            last_emit_bucket = None
            last_signal_b_price = None
            continue

        if d <= -0.15 and d_prev > -0.15:
            crossed_15 = True
        else:
            crossed_15 = False
        if d <= -0.20 and d_prev > -0.20:
            crossed_20 = True
        else:
            crossed_20 = False
        if d <= -0.25 and d_prev > -0.25:
            crossed_25 = True
        else:
            crossed_25 = False

        if i - last_emit_bar <= min_cooldown_b:
            continue

        if crossed_15 and last_emit_bucket is None:
            out.iloc[i] = True
            last_emit_bucket = -0.15
            last_signal_b_price = c
            last_emit_bar = i
        elif crossed_20 and last_emit_bucket == -0.15 and last_signal_b_price is not None and c < last_signal_b_price * 0.95:
            out.iloc[i] = True
            last_emit_bucket = -0.20
            last_signal_b_price = c
            last_emit_bar = i
        elif crossed_25 and last_emit_bucket == -0.20 and last_signal_b_price is not None and c < last_signal_b_price * 0.95:
            out.iloc[i] = True
            last_emit_bucket = -0.25
            last_signal_b_price = c
            last_emit_bar = i
    return out


def compute_signals_set2(
    df: pd.DataFrame,
    cooldown_a: int = 20,
    min_cooldown_b: int = 5,
) -> pd.DataFrame:
    """Set 2: Signal A same as Set 1 with cooldown_a; Signal B bucket crossing + 5% below last B price."""
    out = df.copy()
    out["raw_signal_a"] = _raw_signal_a(out, drawdown_60_threshold=-0.05)
    out["emit_signal_a"] = _emitted_series(out["raw_signal_a"], cooldown_a)
    out["emit_signal_b"] = _emit_signal_b_set2(out, min_cooldown_b=min_cooldown_b)
    out["raw_signal_b"] = out["emit_signal_b"]  # for consistency
    return out


def build_trade_log(
    df: pd.DataFrame,
    emit_a: pd.Series,
    emit_b: pd.Series,
    amount_a: float = AMOUNT_SIGNAL_A,
    amount_b: float = AMOUNT_SIGNAL_B,
) -> List[TradeRecord]:
    """Build chronological trade log. Same date can have both A and B (two rows)."""
    records: List[TradeRecord] = []
    cum_dollars = 0.0
    cum_shares = 0.0
    for idx in df.index:
        close = float(df.loc[idx, "close"])
        if emit_a.loc[idx]:
            dollars = amount_a
            shares = dollars / close
            cum_dollars += dollars
            cum_shares += shares
            records.append(
                TradeRecord(
                    date=idx,
                    signal_type="A",
                    close=close,
                    dollars_invested=dollars,
                    shares_purchased=shares,
                    cumulative_dollars=cum_dollars,
                    cumulative_shares=cum_shares,
                )
            )
        if emit_b.loc[idx]:
            dollars = amount_b
            shares = dollars / close
            cum_dollars += dollars
            cum_shares += shares
            records.append(
                TradeRecord(
                    date=idx,
                    signal_type="B",
                    close=close,
                    dollars_invested=dollars,
                    shares_purchased=shares,
                    cumulative_dollars=cum_dollars,
                    cumulative_shares=cum_shares,
                )
            )
    return records


def trade_log_to_dataframe(records: List[TradeRecord]) -> pd.DataFrame:
    out = []
    for r in records:
        out.append({
            "date": r.date,
            "signal_type": r.signal_type,
            "close": r.close,
            "dollars_invested": r.dollars_invested,
            "shares_purchased": r.shares_purchased,
            "cumulative_dollars_invested": r.cumulative_dollars,
            "cumulative_shares": r.cumulative_shares,
        })
    return pd.DataFrame(out)


def build_trade_log_rich(
    df: pd.DataFrame,
    emit_a: pd.Series,
    emit_b: pd.Series,
    strategy_set: str,
    amount_a: float = AMOUNT_SIGNAL_A,
    amount_b: float = AMOUNT_SIGNAL_B,
) -> pd.DataFrame:
    """Build trade log with strategy_set and indicator columns (zscore_20, drawdown_60, etc.)."""
    rows = []
    cum_dollars = 0.0
    cum_shares = 0.0
    for idx in df.index:
        close = float(df.loc[idx, "close"])
        z20 = float(df.loc[idx, "zscore_20"]) if "zscore_20" in df.columns else None
        dd60 = float(df.loc[idx, "drawdown_60"]) if "drawdown_60" in df.columns else None
        dd120 = float(df.loc[idx, "drawdown_120"]) if "drawdown_120" in df.columns else None
        m20 = float(df.loc[idx, "medium_ma_20"]) if "medium_ma_20" in df.columns else None
        l120 = float(df.loc[idx, "long_ma_120"]) if "long_ma_120" in df.columns else None
        if emit_a.loc[idx]:
            dollars = amount_a
            shares = dollars / close
            cum_dollars += dollars
            cum_shares += shares
            rows.append({
                "date": idx,
                "strategy_set": strategy_set,
                "signal_type": "A",
                "close": close,
                "dollars_invested": dollars,
                "shares_purchased": shares,
                "cumulative_dollars_invested": cum_dollars,
                "cumulative_shares": cum_shares,
                "zscore_20": z20,
                "drawdown_60": dd60,
                "drawdown_120": dd120,
                "medium_ma_20": m20,
                "long_ma_120": l120,
            })
        if emit_b.loc[idx]:
            dollars = amount_b
            shares = dollars / close
            cum_dollars += dollars
            cum_shares += shares
            rows.append({
                "date": idx,
                "strategy_set": strategy_set,
                "signal_type": "B",
                "close": close,
                "dollars_invested": dollars,
                "shares_purchased": shares,
                "cumulative_dollars_invested": cum_dollars,
                "cumulative_shares": cum_shares,
                "zscore_20": z20,
                "drawdown_60": dd60,
                "drawdown_120": dd120,
                "medium_ma_20": m20,
                "long_ma_120": l120,
            })
    return pd.DataFrame(rows)


def capital_metrics(
    records: List[TradeRecord],
    latest_close: float,
    df: pd.DataFrame,
    emit_a: pd.Series,
    emit_b: pd.Series,
) -> Dict:
    """Compute capital required and mark-to-market metrics."""
    if not records:
        return {
            "total_invested": 0.0,
            "max_cumulative_capital": 0.0,
            "num_signal_a": 0,
            "num_signal_b": 0,
            "final_value": 0.0,
            "total_shares": 0.0,
            "pnl_dollars": 0.0,
            "total_return_pct": 0.0,
            "avg_cost_basis": 0.0,
            "max_1m_deployment": 0.0,
            "max_3m_deployment": 0.0,
            "max_12m_deployment": 0.0,
        }
    total_invested = records[-1].cumulative_dollars
    total_shares = records[-1].cumulative_shares
    final_value = total_shares * latest_close
    pnl = final_value - total_invested
    ret_pct = (pnl / total_invested * 100) if total_invested else 0.0
    avg_cost = total_invested / total_shares if total_shares else 0.0

    # Rolling deployment from trade log (dollars deployed per day, then rolling sums)
    log_df = trade_log_to_dataframe(records)
    log_df["date"] = pd.to_datetime(log_df["date"])
    log_df = log_df.set_index("date")
    daily_cap = log_df.groupby(log_df.index)["dollars_invested"].sum()
    daily_cap = daily_cap.reindex(df.index).fillna(0)
    cum_cap = daily_cap.cumsum()
    max_cum = float(cum_cap.max()) if not cum_cap.empty else 0.0

    roll_1m = daily_cap.rolling(21, min_periods=1).sum()
    roll_3m = daily_cap.rolling(63, min_periods=1).sum()
    roll_12m = daily_cap.rolling(252, min_periods=1).sum()
    max_1m = float(roll_1m.max()) if not roll_1m.empty else 0.0
    max_3m = float(roll_3m.max()) if not roll_3m.empty else 0.0
    max_12m = float(roll_12m.max()) if not roll_12m.empty else 0.0

    return {
        "total_invested": total_invested,
        "max_cumulative_capital": max_cum,
        "num_signal_a": int(emit_a.sum()),
        "num_signal_b": int(emit_b.sum()),
        "final_value": final_value,
        "total_shares": total_shares,
        "pnl_dollars": pnl,
        "total_return_pct": ret_pct,
        "avg_cost_basis": avg_cost,
        "max_1m_deployment": max_1m,
        "max_3m_deployment": max_3m,
        "max_12m_deployment": max_12m,
    }


def capital_metrics_from_trade_df(
    trade_df: pd.DataFrame,
    df: pd.DataFrame,
    latest_close: float,
) -> Dict:
    """Compute summary metrics from a rich trade log DataFrame (with date, dollars_invested, cumulative_shares)."""
    if trade_df.empty:
        return {
            "total_trades": 0,
            "signal_a_count": 0,
            "signal_b_count": 0,
            "total_capital_deployed": 0.0,
            "total_shares_accumulated": 0.0,
            "average_cost_basis": 0.0,
            "latest_close": latest_close,
            "final_market_value": 0.0,
            "pnl_dollars": 0.0,
            "total_return_pct": 0.0,
            "max_single_month_deployment": 0.0,
            "max_rolling_3m_deployment": 0.0,
            "max_rolling_12m_deployment": 0.0,
        }
    trade_df = trade_df.copy()
    trade_df["date"] = pd.to_datetime(trade_df["date"])
    total_cap = trade_df["dollars_invested"].sum()
    last_row = trade_df.iloc[-1]
    total_shares = last_row["cumulative_shares"]
    final_value = total_shares * latest_close
    pnl = final_value - total_cap
    ret_pct = (pnl / total_cap * 100) if total_cap else 0.0
    avg_cost = total_cap / total_shares if total_shares else 0.0
    signal_a_count = int((trade_df["signal_type"] == "A").sum())
    signal_b_count = int((trade_df["signal_type"] == "B").sum())

    daily_cap = trade_df.groupby(trade_df["date"])["dollars_invested"].sum()
    daily_cap = daily_cap.reindex(df.index).fillna(0)
    roll_3m = daily_cap.rolling(63, min_periods=1).sum()
    roll_12m = daily_cap.rolling(252, min_periods=1).sum()
    max_3m = float(roll_3m.max()) if not roll_3m.empty else 0.0
    max_12m = float(roll_12m.max()) if not roll_12m.empty else 0.0

    trade_df["month"] = trade_df["date"].dt.strftime("%Y-%m")
    monthly = trade_df.groupby("month")["dollars_invested"].sum()
    max_single_month = float(monthly.max()) if not monthly.empty else 0.0

    return {
        "total_trades": len(trade_df),
        "signal_a_count": signal_a_count,
        "signal_b_count": signal_b_count,
        "total_capital_deployed": total_cap,
        "total_shares_accumulated": total_shares,
        "average_cost_basis": avg_cost,
        "latest_close": latest_close,
        "final_market_value": final_value,
        "pnl_dollars": pnl,
        "total_return_pct": ret_pct,
        "max_single_month_deployment": max_single_month,
        "max_rolling_3m_deployment": max_3m,
        "max_rolling_12m_deployment": max_12m,
    }


def forward_returns_for_trades(
    df: pd.DataFrame,
    records: List[TradeRecord],
    horizons: Dict[str, int],
) -> pd.DataFrame:
    """For each trade, compute forward returns from entry date. Returns a table with one row per trade."""
    if not records:
        return pd.DataFrame()
    out = []
    for r in records:
        entry_date = r.date
        if entry_date not in df.index:
            continue
        entry_close = float(df.loc[entry_date, "close"])
        row = {
            "date": entry_date,
            "signal_type": r.signal_type,
            "close": entry_close,
            "dollars_invested": r.dollars_invested,
            "shares_purchased": r.shares_purchased,
        }
        idx_loc = df.index.get_loc(entry_date)
        for label, days in horizons.items():
            future_idx = idx_loc + days
            if future_idx < len(df):
                future_close = float(df.iloc[future_idx]["close"])
                row[f"fwd_ret_{label}"] = future_close / entry_close - 1.0
            else:
                row[f"fwd_ret_{label}"] = None
        # Latest-to-date return
        last_close = float(df["close"].iloc[-1])
        row["fwd_ret_to_latest"] = last_close / entry_close - 1.0
        out.append(row)
    return pd.DataFrame(out)


def forward_returns_from_trade_df(
    df: pd.DataFrame,
    trade_df: pd.DataFrame,
    horizons: Dict[str, int],
) -> pd.DataFrame:
    """Compute forward returns for each row in trade_df (must have date, signal_type, strategy_set, close, etc.)."""
    if trade_df.empty or "date" not in trade_df.columns:
        return pd.DataFrame()
    trade_df = trade_df.copy()
    trade_df["date"] = pd.to_datetime(trade_df["date"])
    out = []
    for _, row in trade_df.iterrows():
        entry_date = row["date"]
        if entry_date not in df.index:
            continue
        entry_close = float(row["close"])
        new_row = {
            "date": entry_date,
            "strategy_set": row.get("strategy_set"),
            "signal_type": row["signal_type"],
            "close": entry_close,
            "dollars_invested": row["dollars_invested"],
            "shares_purchased": row["shares_purchased"],
        }
        idx_loc = df.index.get_loc(entry_date)
        for label, days in horizons.items():
            future_idx = idx_loc + days
            if future_idx < len(df):
                future_close = float(df.iloc[future_idx]["close"])
                new_row[f"fwd_ret_{label}"] = future_close / entry_close - 1.0
            else:
                new_row[f"fwd_ret_{label}"] = None
        last_close = float(df["close"].iloc[-1])
        new_row["fwd_ret_to_latest"] = last_close / entry_close - 1.0
        out.append(new_row)
    return pd.DataFrame(out)


def run_backtest(
    ticker: str,
    start_date: str,
    end_date: Optional[str] = None,
    cooldown_bars: int = DEFAULT_COOLDOWN_BARS,
) -> Tuple[pd.DataFrame, List[TradeRecord], Dict, pd.DataFrame, pd.DataFrame]:
    """
    Run capital backtest from start_date to end_date (default: latest).
    Returns: (price df with signals), trade_log, capital_metrics, trade_log_df, forward_returns_df.
    """
    from datetime import date
    if end_date is None:
        end_date = date.today().isoformat()
    raw = fetch_adjusted_close_range(ticker, start_date, end_date)
    if raw is None or raw.empty:
        raise ValueError(f"No data for {ticker} from {start_date} to {end_date}")
    df = compute_indicators(raw)
    df = compute_signals(df, cooldown_bars)
    df = df.loc[start_date:end_date]
    if df.empty:
        raise ValueError("No data in range after slice")
    emit_a = df["emit_signal_a"]
    emit_b = df["emit_signal_b"]
    records = build_trade_log(df, emit_a, emit_b)
    latest_close = float(df["close"].iloc[-1])
    metrics = capital_metrics(records, latest_close, df, emit_a, emit_b)
    fwd = forward_returns_for_trades(df, records, FORWARD_DAYS)
    return df, records, metrics, trade_log_to_dataframe(records), fwd


def get_live_voo_signals(
    ticker: str,
    cooldown_bars: int,
) -> Optional[Tuple[pd.DataFrame, bool, bool, Dict]]:
    """
    Fetch recent data, compute indicators and signals. For use in live alert.

    Returns (df, emit_signal_a on last bar, emit_signal_b on last bar, last_row as dict).
    Signal A uses Set 1 (dd60<=-5%, cooldown). Signal B is NOT computed here;
    use evaluate_live_signal_b_set2() in main for Set 2 bucket logic.
    Returns None if insufficient data.
    """
    from datetime import date, timedelta

    end_date = date.today()
    end_inclusive = (end_date + timedelta(days=1)).isoformat()
    start_date = (end_date - timedelta(days=730)).isoformat()
    raw = fetch_adjusted_close_range(ticker, start_date, end_inclusive)
    if raw is None or raw.empty or len(raw) < 120:
        return None
    df = compute_indicators(raw)
    df = compute_signals_set1(df, cooldown_a=cooldown_bars, cooldown_b=cooldown_bars)
    last = df.iloc[-1]
    last_dict = {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)
                 for k, v in last.items()}
    return (
        df,
        bool(last["emit_signal_a"]),
        False,  # B is evaluated separately via evaluate_live_signal_b_set2
        last_dict,
    )


# Buckets for live Signal B (Set 2)
SIGNAL_B_BUCKETS = (-0.15, -0.20, -0.25)


def evaluate_live_signal_b_set2(
    df: pd.DataFrame,
    state: Dict,
    min_spacing_bars: int = 5,
) -> Tuple[bool, Dict, Dict]:
    """
    Evaluate Signal B (Set 2) on the last bar: bucket crossing + 5% below last B price.

    state: dict with last_signal_b_price (float|None), last_crossed_bucket (-0.15|-0.20|-0.25|None),
           last_signal_b_date (str|None).
    Returns (emit_b, new_state, debug_dict with bucket_crossed, price_ok, bars_since_last, etc.).
    When drawdown_120 > -15% we reset state for the next cycle.
    """
    debug: Dict = {
        "bucket_crossed": None,
        "price_ok": None,
        "bars_since_last": None,
        "emit": False,
        "reason": "",
    }
    if df.empty or len(df) < 2 or "drawdown_120" not in df.columns:
        return False, state, debug
    dd = df["drawdown_120"]
    close = df["close"]
    dd_curr = float(dd.iloc[-1])
    dd_prev = float(dd.iloc[-2])
    close_curr = float(close.iloc[-1])
    date_curr = df.index[-1]
    date_curr_str = date_curr.strftime("%Y-%m-%d") if hasattr(date_curr, "strftime") else str(date_curr)

    last_price = state.get("last_signal_b_price")
    last_bucket = state.get("last_crossed_bucket")
    last_date = state.get("last_signal_b_date")

    # Reset when above -15%
    if dd_curr > -0.15:
        new_state = {
            "last_signal_b_price": None,
            "last_crossed_bucket": None,
            "last_signal_b_date": None,
        }
        debug["reason"] = "drawdown above -15%, state reset"
        return False, new_state, debug

    # Which bucket did we cross this bar? (deepest one crossed)
    crossed_bucket = None
    for b in SIGNAL_B_BUCKETS:
        if dd_prev > b and dd_curr <= b:
            crossed_bucket = b
            break
    debug["bucket_crossed"] = crossed_bucket
    if crossed_bucket is None:
        debug["reason"] = "no bucket crossed"
        return False, state, debug

    # Only trigger if we crossed into a deeper bucket than last (or first time at -15%)
    if last_bucket is not None and crossed_bucket >= last_bucket:
        debug["reason"] = "same or shallower bucket than last trigger"
        return False, state, debug

    # Price filter: after first B, require close < last_signal_b_price * 0.95
    if last_price is not None:
        threshold = last_price * 0.95
        price_ok = close_curr < threshold
        debug["price_ok"] = price_ok
        debug["last_signal_b_price"] = last_price
        if not price_ok:
            debug["reason"] = "price not 5% below previous entry"
            return False, state, debug
    else:
        debug["price_ok"] = True

    # Min spacing: trading bars since last_signal_b_date
    if last_date is not None:
        try:
            ts_last = pd.Timestamp(last_date)
            mask = (df.index > ts_last) & (df.index <= date_curr)
            bars_since = int(mask.sum())
            debug["bars_since_last"] = bars_since
            if bars_since < min_spacing_bars:
                debug["reason"] = f"min spacing {min_spacing_bars} bars not met"
                return False, state, debug
        except Exception:
            debug["bars_since_last"] = None
    else:
        debug["bars_since_last"] = None

    new_state = {
        "last_signal_b_price": close_curr,
        "last_crossed_bucket": crossed_bucket,
        "last_signal_b_date": date_curr_str,
    }
    debug["emit"] = True
    debug["reason"] = "Signal B triggered"
    return True, new_state, debug
