#!/usr/bin/env python3
"""
Focused inspection: compare emit_long_z1_20 across long MA windows (60, 120, 150, 200).

Single signal only: trend+long filter & zscore_20 <= -1, with cooldown.
Outputs: logic_inspection_VOO_long_window_compare.html, logic_inspection_VOO_long_window_compare.csv
"""

from __future__ import annotations

import logging
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import yfinance as yf

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("inspect_long_window")

TICKER = "VOO"
YEARS = 2
COOLDOWN_BARS = 10
LONG_WINDOWS = [60, 120, 150, 200]
HTML_PATH = "logic_inspection_VOO_long_window_compare.html"
CSV_PATH = "logic_inspection_VOO_long_window_compare.csv"


def fetch_data(ticker: str, years: int) -> pd.DataFrame:
    end = datetime.now().date()
    start = end - timedelta(days=365 * years)
    data = yf.Ticker(ticker).history(start=start, end=end, interval="1d", auto_adjust=False)
    if data.empty:
        raise RuntimeError(f"No data for {ticker}")
    data = data.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
    data.index = pd.to_datetime(data.index)
    data.sort_index(inplace=True)
    return data


def _emitted_series(trigger: pd.Series, cooldown_bars: int) -> pd.Series:
    out = pd.Series(False, index=trigger.index)
    last_emit_idx = -9999
    for i in range(len(trigger)):
        if trigger.iloc[i] and (i - last_emit_idx > cooldown_bars):
            out.iloc[i] = True
            last_emit_idx = i
    return out


def compute_indicators(df: pd.DataFrame, cooldown_bars: int) -> pd.DataFrame:
    out = df[["close"]].copy()
    out["short_ma"] = out["close"].rolling(10).mean()
    out["medium_ma"] = out["close"].rolling(20).mean()
    out["rolling_std_20"] = out["close"].rolling(20).std()
    out["zscore_20"] = (out["close"] - out["medium_ma"]) / out["rolling_std_20"]
    out["raw_z1_20"] = out["zscore_20"] <= -1

    for w in LONG_WINDOWS:
        out[f"long_ma_{w}"] = out["close"].rolling(w).mean()
        out[f"filter_medium_above_long_{w}"] = out["medium_ma"] > out[f"long_ma_{w}"]
        out[f"filter_price_above_long_{w}"] = out["close"] > out[f"long_ma_{w}"]
        out[f"filter_trend_plus_long_{w}"] = out[f"filter_medium_above_long_{w}"] & out[f"filter_price_above_long_{w}"]
        out[f"trig_long_{w}_z1_20"] = out[f"filter_trend_plus_long_{w}"] & out["raw_z1_20"]
        out[f"emit_long_{w}_z1_20"] = _emitted_series(out[f"trig_long_{w}_z1_20"], cooldown_bars)

    return out


def build_figure(df: pd.DataFrame, ticker: str) -> go.Figure:
    wanted = [
        "close", "medium_ma", "long_ma_60", "long_ma_120", "long_ma_150", "long_ma_200",
        "zscore_20", "raw_z1_20",
        "filter_trend_plus_long_60", "filter_trend_plus_long_120",
        "filter_trend_plus_long_150", "filter_trend_plus_long_200",
        "trig_long_60_z1_20", "trig_long_120_z1_20", "trig_long_150_z1_20", "trig_long_200_z1_20",
        "emit_long_60_z1_20", "emit_long_120_z1_20", "emit_long_150_z1_20", "emit_long_200_z1_20",
    ]
    hover_df = pd.DataFrame(index=df.index)
    hover_df["date"] = df.index.strftime("%Y-%m-%d")
    for c in wanted:
        if c not in df.columns:
            continue
        if df[c].dtype == bool:
            hover_df[c] = df[c].astype(str)
        else:
            hover_df[c] = df[c].round(4).astype(str)
    hover_cols = ["date"] + [c for c in wanted if c in hover_df.columns]
    hover_str = hover_df[hover_cols].apply(lambda r: "<br>".join(f"{k}: {v}" for k, v in r.items()), axis=1)
    customdata = hover_str.values
    ht = "%{customdata}<extra></extra>"
    x = df.index

    fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.6, 0.4],
        subplot_titles=(f"{ticker} Price & long MA comparison (emit_long_z1_20)", "Z-Score 20d"),
    )

    # Main panel: close, medium_ma, long_ma_60, 120, 150, 200
    fig.add_trace(go.Scatter(x=x, y=df["close"], name="Close", line=dict(color="black", width=2), customdata=customdata, hovertemplate=ht), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=df["medium_ma"], name="Medium MA (20)", line=dict(color="gray", width=1), customdata=customdata, hovertemplate=ht), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=df["long_ma_60"], name="Long MA 60", line=dict(color="blue", width=1), customdata=customdata, hovertemplate=ht), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=df["long_ma_120"], name="Long MA 120", line=dict(color="red", width=1), customdata=customdata, hovertemplate=ht), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=df["long_ma_150"], name="Long MA 150", line=dict(color="green", width=1), customdata=customdata, hovertemplate=ht), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=df["long_ma_200"], name="Long MA 200", line=dict(color="purple", width=1), customdata=customdata, hovertemplate=ht), row=1, col=1)

    # Markers: emit_long_60_z1_20 (blue circle), 120 (red square), 150 (green diamond), 200 (purple triangle)
    marker_config = [
        (60, "emit_long_60_z1_20", "Emit long=60", "blue", "circle"),
        (120, "emit_long_120_z1_20", "Emit long=120", "red", "square"),
        (150, "emit_long_150_z1_20", "Emit long=150", "green", "diamond"),
        (200, "emit_long_200_z1_20", "Emit long=200", "purple", "triangle-up"),
    ]
    for _w, col, name, color, symbol in marker_config:
        mask = df[col]
        fig.add_trace(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=name, mode="markers",
            marker=dict(symbol=symbol, size=11, color=color, line=dict(width=1.5)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        ), row=1, col=1)

    # Lower panel: zscore_20, ref line at -1
    fig.add_trace(go.Scatter(x=x, y=df["zscore_20"], name="Z-Score 20", line=dict(color="gray", width=1), customdata=customdata, hovertemplate=ht), row=2, col=1)
    fig.add_shape(type="line", x0=df.index[0], x1=df.index[-1], y0=-1, y1=-1, xref="x2", yref="y2", line=dict(dash="dash", color="lightgray", width=1))

    # Optional: vertical lines on dates where any of the four emitted
    any_emit = df[[f"emit_long_{w}_z1_20" for w in LONG_WINDOWS]].any(axis=1)
    for d in df.index[any_emit]:
        fig.add_shape(type="line", x0=d, x1=d, y0=0, y1=1, xref="x2", yref="y2 domain", line=dict(dash="dot", color="lightgray", width=0.6))

    fig.update_layout(
        title=dict(text=f"{ticker} Long-window comparison: emit_long_z1_20 only (cooldown={COOLDOWN_BARS})", x=0.5),
        height=700,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=50, r=40, t=70, b=50),
    )
    fig.update_yaxes(title_text="Price", row=1, col=1)
    fig.update_yaxes(title_text="Z-Score", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=2, col=1)
    return fig


def print_summary(df: pd.DataFrame) -> None:
    logger.info("")
    logger.info("long_window | trigger_days | emitted_days")
    logger.info("------------|--------------|-------------")
    for w in LONG_WINDOWS:
        trig_col = f"trig_long_{w}_z1_20"
        emit_col = f"emit_long_{w}_z1_20"
        trig_days = int(df[trig_col].sum())
        emit_days = int(df[emit_col].sum())
        logger.info("%11d | %12d | %11d", w, trig_days, emit_days)
    logger.info("")
    for w in LONG_WINDOWS:
        emit_col = f"emit_long_{w}_z1_20"
        dates = df.index[df[emit_col]].strftime("%Y-%m-%d").tolist()
        logger.info("Emitted dates (long=%d): %s", w, dates if dates else "none")
    logger.info("")


def main() -> None:
    logger.info("Fetching %s for last %d years...", TICKER, YEARS)
    df = fetch_data(TICKER, YEARS)
    logger.info("Computing indicators and emit_long_z1_20 for long windows %s (cooldown=%d bars)...", LONG_WINDOWS, COOLDOWN_BARS)
    df = compute_indicators(df, COOLDOWN_BARS)

    df.to_csv(CSV_PATH)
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
