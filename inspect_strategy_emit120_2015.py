#!/usr/bin/env python3
"""
Focused historical inspection: VOO emit_long_120_z1_20 from 2015-01-01 to today.

Signal:
- short MA = 10
- medium MA = 20
- long MA = 120
- zscore_20 based on 20-day rolling std
- raw_z1_20 = zscore_20 <= -1
- filter_trend_plus_long_120 = (medium_ma_20 > long_ma_120) & (close > long_ma_120)
- trig_long_120_z1_20 = raw_z1_20 & filter_trend_plus_long_120
- emit_long_120_z1_20 = cooled-down trigger (default cooldown_bars = 10)

Outputs:
- logic_inspection_VOO_2015_emit_long_120_z1_20.csv
- logic_inspection_VOO_2015_emit_long_120_z1_20.html
"""

from __future__ import annotations

import logging
import webbrowser
from datetime import date, datetime
from pathlib import Path
from collections import Counter

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import yfinance as yf

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("inspect_emit120_2015")

TICKER = "VOO"
START_DATE = "2015-01-01"
COOLDOWN_BARS = 10
CSV_PATH = "logic_inspection_VOO_2015_emit_long_120_z1_20.csv"
HTML_PATH = "logic_inspection_VOO_2015_emit_long_120_z1_20.html"


def fetch_data(ticker: str, start: str) -> pd.DataFrame:
    """Fetch daily OHLCV from start date to today."""
    end = date.today().isoformat()
    data = yf.Ticker(ticker).history(start=start, end=end, interval="1d", auto_adjust=False)
    if data.empty:
        raise RuntimeError(f"No data for {ticker}")
    data = data.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
    data.index = pd.to_datetime(data.index)
    data.sort_index(inplace=True)
    return data


def _emitted_series(trigger: pd.Series, cooldown_bars: int) -> pd.Series:
    """Emit True only when trigger is True and no emit in prior cooldown_bars."""
    out = pd.Series(False, index=trigger.index)
    last_emit_idx = -9999
    for i in range(len(trigger)):
        if trigger.iloc[i] and (i - last_emit_idx > cooldown_bars):
            out.iloc[i] = True
            last_emit_idx = i
    return out


def compute_indicators(df: pd.DataFrame, cooldown_bars: int) -> pd.DataFrame:
    """Compute indicators, filters, trigger, and emitted signal for long=120."""
    out = df[["close"]].copy()
    out["short_ma_10"] = out["close"].rolling(10).mean()
    out["medium_ma_20"] = out["close"].rolling(20).mean()
    out["long_ma_120"] = out["close"].rolling(120).mean()
    out["rolling_std_20"] = out["close"].rolling(20).std()
    out["zscore_20"] = (out["close"] - out["medium_ma_20"]) / out["rolling_std_20"]

    out["raw_z1_20"] = out["zscore_20"] <= -1
    out["filter_medium_above_long_120"] = out["medium_ma_20"] > out["long_ma_120"]
    out["filter_price_above_long_120"] = out["close"] > out["long_ma_120"]
    out["filter_trend_plus_long_120"] = out["filter_medium_above_long_120"] & out["filter_price_above_long_120"]
    out["trig_long_120_z1_20"] = out["raw_z1_20"] & out["filter_trend_plus_long_120"]
    out["emit_long_120_z1_20"] = _emitted_series(out["trig_long_120_z1_20"], cooldown_bars)
    return out


def build_figure(df: pd.DataFrame, ticker: str) -> go.Figure:
    """Two-panel Plotly figure: price + MAs + emitted markers; z-score below."""
    hover_cols = [
        "date",
        "close",
        "medium_ma_20",
        "long_ma_120",
        "zscore_20",
        "raw_z1_20",
        "filter_medium_above_long_120",
        "filter_price_above_long_120",
        "filter_trend_plus_long_120",
        "trig_long_120_z1_20",
        "emit_long_120_z1_20",
    ]
    hover_df = pd.DataFrame(index=df.index)
    hover_df["date"] = df.index.strftime("%Y-%m-%d")
    for c in hover_cols:
        if c == "date":
            continue
        if c in df.columns:
            if df[c].dtype == bool:
                hover_df[c] = df[c].astype(str)
            else:
                hover_df[c] = df[c].round(4).astype(str)
    hover_str = hover_df[hover_cols].apply(lambda r: "<br> ".join(f"{k}: {v}" for k, v in r.items()), axis=1)
    customdata = hover_str.values
    ht = "%{customdata}<extra></extra>"

    x = df.index
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.6, 0.4],
        subplot_titles=(f"{ticker} emit_long_120_z1_20 since 2015", "Z-Score 20d"),
    )

    # Top panel
    fig.add_trace(
        go.Scatter(x=x, y=df["close"], name="Close", line=dict(color="black", width=2), customdata=customdata, hovertemplate=ht),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=df["medium_ma_20"],
            name="Medium MA 20",
            line=dict(color="gray", width=1),
            customdata=customdata,
            hovertemplate=ht,
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=df["long_ma_120"],
            name="Long MA 120",
            line=dict(color="blue", width=1),
            customdata=customdata,
            hovertemplate=ht,
        ),
        row=1,
        col=1,
    )

    # Markers: emitted alerts only
    mask_emit = df["emit_long_120_z1_20"]
    fig.add_trace(
        go.Scatter(
            x=df.index[mask_emit],
            y=df.loc[mask_emit, "close"],
            name="Emit long=120 z<=-1",
            mode="markers",
            marker=dict(symbol="diamond", size=10, color="red", line=dict(width=1.5)),
            customdata=customdata[mask_emit] if mask_emit.any() else [],
            hovertemplate=ht,
        ),
        row=1,
        col=1,
    )

    # Bottom panel: zscore_20 and reference line at -1
    fig.add_trace(
        go.Scatter(
            x=x,
            y=df["zscore_20"],
            name="Z-Score 20",
            line=dict(color="gray", width=1),
            customdata=customdata,
            hovertemplate=ht,
        ),
        row=2,
        col=1,
    )
    fig.add_shape(
        type="line",
        x0=df.index[0],
        x1=df.index[-1],
        y0=-1,
        y1=-1,
        xref="x2",
        yref="y2",
        line=dict(dash="dash", color="lightgray", width=1),
    )

    # Optional faint vertical lines at emitted dates
    for d in df.index[mask_emit]:
        fig.add_shape(
            type="line",
            x0=d,
            x1=d,
            y0=0,
            y1=1,
            xref="x2",
            yref="y2 domain",
            line=dict(dash="dot", color="lightgray", width=0.7),
        )

    fig.update_layout(
        title=dict(
            text=f"{ticker} emit_long_120_z1_20 (2015–{date.today().year}, cooldown={COOLDOWN_BARS} bars)",
            x=0.5,
        ),
        height=700,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=50, r=40, t=80, b=50),
    )
    fig.update_yaxes(title_text="Price", row=1, col=1)
    fig.update_yaxes(title_text="Z-Score 20", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=2, col=1)
    return fig


def print_summary(df: pd.DataFrame) -> None:
    """Print global counts and simple clustering by year."""
    raw_days = int(df["raw_z1_20"].sum())
    trig_days = int(df["trig_long_120_z1_20"].sum())
    emit_days = int(df["emit_long_120_z1_20"].sum())

    logger.info("")
    logger.info("Summary counts:")
    logger.info("  raw_z1_20 days          : %d", raw_days)
    logger.info("  trig_long_120_z1_20 days: %d", trig_days)
    logger.info("  emit_long_120_z1_20 days: %d", emit_days)
    logger.info("")

    emit_dates = df.index[df["emit_long_120_z1_20"]].to_pydatetime().tolist()
    if not emit_dates:
        logger.info("No emitted alerts.")
        return

    logger.info("Emitted alert dates (chronological):")
    for d in emit_dates:
        logger.info("  %s", d.date().isoformat())

    # Years with most emitted alerts
    years = [d.year for d in emit_dates]
    counts = Counter(years)
    logger.info("")
    logger.info("Emitted alerts by year:")
    for y in sorted(counts):
        logger.info("  %d: %d", y, counts[y])

    most_years = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:3]
    logger.info("")
    logger.info("Years with most emitted alerts (top 3): %s", most_years)

    # Simple clustering comment: look for multi-alert years around known corrections
    logger.info("")
    logger.info(
        "Qualitative clustering: multiple alerts in the same year (e.g., %s) often line up with major pullbacks.",
        ", ".join(str(y) for y, c in most_years if c >= 3),
    )


def main() -> None:
    logger.info("Fetching %s from %s to today...", TICKER, START_DATE)
    df_raw = fetch_data(TICKER, START_DATE)
    logger.info("Computing indicators and emit_long_120_z1_20 (cooldown=%d bars)...", COOLDOWN_BARS)
    df = compute_indicators(df_raw, COOLDOWN_BARS)

    Path(CSV_PATH).write_text(df.to_csv())
    logger.info("Saved %s", CSV_PATH)

    print_summary(df)

    logger.info("Building chart...")
    fig = build_figure(df, TICKER)
    fig.write_html(HTML_PATH)
    logger.info("Saved %s", HTML_PATH)

    webbrowser.open(f"file://{Path(HTML_PATH).resolve()}")
    logger.info("Opened in browser.")


if __name__ == "__main__":
    main()

