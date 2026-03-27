from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, Optional, Tuple

import pandas as pd
import yfinance as yf

from .utils import retry

logger = logging.getLogger("etf_pullback_alert.data_service")



def _normalize_ohlcv(data: pd.DataFrame) -> pd.DataFrame:
    """Rename columns and ensure datetime index."""
    data = data.rename(
        columns={
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
    )
    data.index = pd.to_datetime(data.index)
    data.sort_index(inplace=True)
    return data


@retry((Exception,), tries=3, logger=logger)
def fetch_history(
    ticker: str,
    period: str,
    interval: str,
) -> Optional[pd.DataFrame]:
    """
    Fetch historical OHLCV data for a ticker using yfinance (period-based).

    Returns a DataFrame indexed by datetime with standard OHLCV columns.
    """
    try:
        data = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=False)
    except Exception as exc:  # pragma: no cover - network errors
        logger.error("Failed to download data for %s: %s", ticker, exc)
        return None

    if data.empty:
        logger.warning("No data returned for %s", ticker)
        return None

    return _normalize_ohlcv(data)


@retry((Exception,), tries=3, logger=logger)
def fetch_history_range(
    ticker: str,
    start_date: str,
    end_date: str,
    interval: str = "1d",
) -> Optional[pd.DataFrame]:
    """
    Fetch historical OHLCV data for a ticker using yfinance (start/end dates).

    start_date, end_date: strings like "2023-03-15". Returns a DataFrame
    indexed by datetime with standard OHLCV columns.
    """
    try:
        data = yf.Ticker(ticker).history(
            start=start_date,
            end=end_date,
            interval=interval,
            auto_adjust=False,
        )
    except Exception as exc:  # pragma: no cover - network errors
        logger.error("Failed to download data for %s: %s", ticker, exc)
        return None

    if data.empty:
        logger.warning("No data returned for %s", ticker)
        return None

    return _normalize_ohlcv(data)


def add_forward_returns(
    df: pd.DataFrame,
    horizons: Dict[str, int],
) -> pd.DataFrame:
    """Add forward return columns for given horizons (in trading days)."""
    for label, days in horizons.items():
        df[label] = df["close"].shift(-days) / df["close"] - 1.0
    return df


def fetch_reference_context(
    reference_assets: Dict[str, str],
    include_60d: bool = True,
    include_120d: bool = True,
) -> str:
    """
    Fetch reference assets (e.g. GLD, USO, BTC-USD) and return a short text summary
    over 60d and/or 120d lookback. For use in VOO dip alert email.
    """
    from datetime import date, timedelta

    end = date.today()
    end_inclusive = (end + timedelta(days=1)).isoformat()
    start = (end - timedelta(days=400)).isoformat()
    lines = []

    for name, ticker in reference_assets.items():
        try:
            data = yf.Ticker(ticker).history(start=start, end=end_inclusive, interval="1d", auto_adjust=False)
            if data.empty or len(data) < 20:
                lines.append(f"{name} ({ticker}): no data")
                continue
            if "Adj Close" in data.columns:
                close_series = data["Adj Close"]
            else:
                close_series = data["Close"]
            close_series.index = pd.to_datetime(close_series.index)
            close_series = close_series.sort_index().dropna()
            if close_series.empty:
                lines.append(f"{name} ({ticker}): no data")
                continue
            current = float(close_series.iloc[-1])
            parts = []
            if include_60d and len(close_series) >= 60:
                win60 = close_series.iloc[-60:]
                start60 = float(win60.iloc[0])
                ret60 = (current / start60 - 1.0) * 100
                trend60 = "up" if ret60 > 1 else ("down" if ret60 < -1 else "flat")
                parts.append(f"60d: {ret60:+.1f}%, range {win60.min():.2f}–{win60.max():.2f}, {trend60}")
            if include_120d and len(close_series) >= 120:
                win120 = close_series.iloc[-120:]
                start120 = float(win120.iloc[0])
                ret120 = (current / start120 - 1.0) * 100
                trend120 = "up" if ret120 > 1 else ("down" if ret120 < -1 else "flat")
                parts.append(f"120d: {ret120:+.1f}%, range {win120.min():.2f}–{win120.max():.2f}, {trend120}")
            if parts:
                lines.append(f"{name} ({ticker}): ${current:.2f} | " + " | ".join(parts))
            else:
                lines.append(f"{name} ({ticker}): ${current:.2f}")
        except Exception as exc:
            logger.warning("Reference asset %s (%s): %s", name, ticker, exc)
            lines.append(f"{name} ({ticker}): error")

    return "\n".join(lines) if lines else "No reference data."


@retry((Exception,), tries=2, logger=logger)
def get_current_reference_price(
    ticker: str,
    use_prior_close_when_premarket: bool = False,
) -> Tuple[Optional[float], Optional[datetime], Optional[str]]:
    """
    Get the best available reference price for signal evaluation.

    Returns (current_price, price_timestamp, price_source).
    price_source is one of:
      - "intraday_exact_3pm": bar at 3:00 PM ET today
      - "intraday_latest_today": latest intraday bar from today (no exact 3 PM bar)
      - "daily_close_fallback": no intraday; used latest daily close

    If no valid price (e.g. before market open and use_prior_close_when_premarket=False),
    returns (None, None, None).
    """
    import pytz
    et = pytz.timezone("America/New_York")
    now_et = datetime.now(et)
    today = now_et.date()
    market_open = et.localize(datetime(today.year, today.month, today.day, 9, 30, 0))

    try:
        data = yf.Ticker(ticker).history(period="1d", interval="5m", auto_adjust=False)
    except Exception as exc:
        logger.error("Failed to fetch intraday data for %s: %s", ticker, exc)
        data = pd.DataFrame()
    if not data.empty:
        data.index = pd.to_datetime(data.index)
        if data.index.tzinfo is None:
            data.index = data.index.tz_localize("UTC").tz_convert(et)
        else:
            data.index = data.index.tz_convert(et)
        today_bars = data.loc[data.index.date == today]
    else:
        today_bars = pd.DataFrame()

    if not today_bars.empty:
        close_col = "Close" if "Close" in today_bars.columns else "Adj Close"
        if close_col not in today_bars.columns:
            today_bars = pd.DataFrame()
        else:
            exact_3pm = today_bars.loc[(today_bars.index.hour == 15) & (today_bars.index.minute == 0)]
            if not exact_3pm.empty:
                price = float(exact_3pm[close_col].iloc[-1])
                ts = exact_3pm.index[-1]
                if hasattr(ts, "to_pydatetime"):
                    ts = ts.to_pydatetime()
                return price, ts, "intraday_exact_3pm"
            latest = today_bars.iloc[-1]
            price = float(latest[close_col])
            ts = today_bars.index[-1]
            if hasattr(ts, "to_pydatetime"):
                ts = ts.to_pydatetime()
            return price, ts, "intraday_latest_today"

    if now_et < market_open and not use_prior_close_when_premarket:
        logger.warning("Today's market session has not produced a valid price yet (pre-market). Skipping.")
        return None, None, None
    if now_et < market_open and use_prior_close_when_premarket:
        pass

    from datetime import timedelta
    end_inclusive = (today + timedelta(days=1)).isoformat()
    start = (today - timedelta(days=30)).isoformat()
    try:
        daily = yf.Ticker(ticker).history(start=start, end=end_inclusive, interval="1d", auto_adjust=False)
    except Exception as exc:
        logger.error("Failed to fetch daily data for fallback: %s", exc)
        return None, None, None
    if daily.empty:
        logger.warning("No daily data for %s; cannot use daily close fallback.", ticker)
        return None, None, None
    close_series = daily["Adj Close"] if "Adj Close" in daily.columns else daily["Close"]
    close_series = close_series.dropna()
    if close_series.empty:
        return None, None, None
    price = float(close_series.iloc[-1])
    ts = close_series.index[-1]
    if hasattr(ts, "to_pydatetime"):
        ts = ts.to_pydatetime()
    logger.info("Intraday data unavailable; using latest daily close fallback: %.2f (as of %s)", price, ts)
    return price, ts, "daily_close_fallback"

