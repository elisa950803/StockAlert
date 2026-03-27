#!/usr/bin/env python3
"""
Strategy logic inspection tool: interactive Plotly chart for day-by-day visualization.

Not a backtest — visualizes indicators, trend filters, raw threshold hits, final triggers,
and emitted alerts (with cooldown). No requirement that price > short MA.
Outputs: logic_inspection_VOO.html, logic_inspection_VOO.csv, logic_inspection_VOO_emitted_summary.csv.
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
logger = logging.getLogger("inspect_strategy")

TICKER = "VOO"
YEARS = 2
COOLDOWN_BARS = 10
HTML_PATH = f"logic_inspection_{TICKER}.html"
CSV_PATH = f"logic_inspection_{TICKER}.csv"
EMITTED_SUMMARY_PATH = f"logic_inspection_{TICKER}_emitted_summary.csv"

# Rule names for triggers/emitted (same order for trend_only and trend_plus_long)
RULE_NAMES = [
    "dd5_20", "dd10_20", "dd5_40", "dd10_40", "dd5_60", "dd10_60", "z1_20", "z2_20",
]


def fetch_data(ticker: str, years: int) -> pd.DataFrame:
    """Fetch daily OHLCV for the last N years."""
    end = datetime.now().date()
    start = end - timedelta(days=365 * years)
    data = yf.Ticker(ticker).history(start=start, end=end, interval="1d", auto_adjust=False)
    if data.empty:
        raise RuntimeError(f"No data for {ticker}")
    data = data.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})
    data.index = pd.to_datetime(data.index)
    data.sort_index(inplace=True)
    return data


def compute_indicators(df: pd.DataFrame, cooldown_bars: int = COOLDOWN_BARS) -> pd.DataFrame:
    """
    Compute indicators, trend filters (no short-MA requirement), raw thresholds,
    final triggers (trend-only and trend-plus-long), and emitted signals with cooldown.
    """
    out = df[["close"]].copy()

    # MAs and rolling highs
    out["short_ma"] = out["close"].rolling(10).mean()
    out["medium_ma"] = out["close"].rolling(20).mean()
    out["long_ma"] = out["close"].rolling(60).mean()
    out["rolling_high_20"] = out["close"].rolling(20).max()
    out["rolling_high_40"] = out["close"].rolling(40).max()
    out["rolling_high_60"] = out["close"].rolling(60).max()

    # Drawdowns and z-score
    out["drawdown_20"] = out["close"] / out["rolling_high_20"] - 1
    out["drawdown_40"] = out["close"] / out["rolling_high_40"] - 1
    out["drawdown_60"] = out["close"] / out["rolling_high_60"] - 1
    out["rolling_std_20"] = out["close"].rolling(20).std()
    out["zscore_20"] = (out["close"] - out["medium_ma"]) / out["rolling_std_20"]

    # Trend filters (no price > short_ma anywhere)
    out["filter_medium_above_long"] = out["medium_ma"] > out["long_ma"]
    out["filter_price_above_long"] = out["close"] > out["long_ma"]
    out["filter_trend_only"] = out["filter_medium_above_long"]
    out["filter_trend_plus_long"] = out["filter_medium_above_long"] & out["filter_price_above_long"]

    # Raw threshold hits (ignore trend)
    out["raw_dd5_20"] = out["drawdown_20"] <= -0.05
    out["raw_dd10_20"] = out["drawdown_20"] <= -0.10
    out["raw_dd5_40"] = out["drawdown_40"] <= -0.05
    out["raw_dd10_40"] = out["drawdown_40"] <= -0.10
    out["raw_dd5_60"] = out["drawdown_60"] <= -0.05
    out["raw_dd10_60"] = out["drawdown_60"] <= -0.10
    out["raw_z1_20"] = out["zscore_20"] <= -1
    out["raw_z2_20"] = out["zscore_20"] <= -2

    # Final trigger columns: trend-only
    out["trig_trend_only_dd5_20"] = out["filter_trend_only"] & out["raw_dd5_20"]
    out["trig_trend_only_dd10_20"] = out["filter_trend_only"] & out["raw_dd10_20"]
    out["trig_trend_only_dd5_40"] = out["filter_trend_only"] & out["raw_dd5_40"]
    out["trig_trend_only_dd10_40"] = out["filter_trend_only"] & out["raw_dd10_40"]
    out["trig_trend_only_dd5_60"] = out["filter_trend_only"] & out["raw_dd5_60"]
    out["trig_trend_only_dd10_60"] = out["filter_trend_only"] & out["raw_dd10_60"]
    out["trig_trend_only_z1_20"] = out["filter_trend_only"] & out["raw_z1_20"]
    out["trig_trend_only_z2_20"] = out["filter_trend_only"] & out["raw_z2_20"]

    # Final trigger columns: trend-plus-long
    out["trig_trend_plus_long_dd5_20"] = out["filter_trend_plus_long"] & out["raw_dd5_20"]
    out["trig_trend_plus_long_dd10_20"] = out["filter_trend_plus_long"] & out["raw_dd10_20"]
    out["trig_trend_plus_long_dd5_40"] = out["filter_trend_plus_long"] & out["raw_dd5_40"]
    out["trig_trend_plus_long_dd10_40"] = out["filter_trend_plus_long"] & out["raw_dd10_40"]
    out["trig_trend_plus_long_dd5_60"] = out["filter_trend_plus_long"] & out["raw_dd5_60"]
    out["trig_trend_plus_long_dd10_60"] = out["filter_trend_plus_long"] & out["raw_dd10_60"]
    out["trig_trend_plus_long_z1_20"] = out["filter_trend_plus_long"] & out["raw_z1_20"]
    out["trig_trend_plus_long_z2_20"] = out["filter_trend_plus_long"] & out["raw_z2_20"]

    # Emitted signals (cooldown per rule)
    trig_only_cols = [f"trig_trend_only_{r}" for r in RULE_NAMES]
    trig_long_cols = [f"trig_trend_plus_long_{r}" for r in RULE_NAMES]

    for col in trig_only_cols:
        emit_col = "emitted_" + col
        out[emit_col] = _emitted_series(out[col], cooldown_bars)
    for col in trig_long_cols:
        emit_col = "emitted_" + col
        out[emit_col] = _emitted_series(out[col], cooldown_bars)

    return out


def _emitted_series(trigger: pd.Series, cooldown_bars: int) -> pd.Series:
    """True only when trigger is True and no emitted signal in the prior cooldown_bars."""
    out = pd.Series(False, index=trigger.index)
    last_emit_idx = -9999
    for i in range(len(trigger)):
        if trigger.iloc[i] and (i - last_emit_idx > cooldown_bars):
            out.iloc[i] = True
            last_emit_idx = i
    return out


def add_diagnostic_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Add plain-English diagnostic_summary for each date."""
    def row_summary(idx: pd.Timestamp) -> str:
        r = df.loc[idx]
        parts = []

        raw_hits = [name for name in RULE_NAMES if r.get(f"raw_{name}", False)]
        if not raw_hits:
            return "threshold not hit"
        parts.append(", ".join(raw_hits) + " hit")

        if r["filter_trend_only"]:
            parts.append("trend-only filter passed")
        else:
            parts.append("trend-only filter failed")
        if r["filter_trend_plus_long"]:
            parts.append("long-MA filter passed")
        else:
            parts.append("long-MA filter failed")

        any_emit = any(r.get(f"emitted_trig_trend_only_{rule}", False) for rule in RULE_NAMES) or \
                   any(r.get(f"emitted_trig_trend_plus_long_{rule}", False) for rule in RULE_NAMES)
        if any_emit:
            parts.append("emitted alert triggered")
        else:
            any_trig = any(r.get(f"trig_trend_only_{rule}", False) for rule in RULE_NAMES) or \
                       any(r.get(f"trig_trend_plus_long_{rule}", False) for rule in RULE_NAMES)
            if any_trig:
                parts.append("no emitted alert (cooldown active)")
            else:
                parts.append("no emitted alert (filter not passed)")

        return ", ".join(parts)

    df = df.copy()
    df["diagnostic_summary"] = [row_summary(idx) for idx in df.index]
    return df


def _hover_columns(df: pd.DataFrame) -> list[str]:
    """All columns to show in hover (as strings)."""
    base = [
        "date", "close", "short_ma", "medium_ma", "long_ma",
        "rolling_high_20", "rolling_high_40", "rolling_high_60",
        "drawdown_20", "drawdown_40", "drawdown_60", "zscore_20",
        "filter_medium_above_long", "filter_price_above_long",
        "filter_trend_only", "filter_trend_plus_long",
    ]
    raw = [f"raw_{r}" for r in RULE_NAMES]
    trig_only = [f"trig_trend_only_{r}" for r in RULE_NAMES]
    trig_long = [f"trig_trend_plus_long_{r}" for r in RULE_NAMES]
    emit_only = [f"emitted_trig_trend_only_{r}" for r in RULE_NAMES]
    emit_long = [f"emitted_trig_trend_plus_long_{r}" for r in RULE_NAMES]
    return base + raw + trig_only + trig_long + emit_only + emit_long + ["diagnostic_summary"]


def build_hover_df(df: pd.DataFrame) -> pd.DataFrame:
    """DataFrame of string values for hover (date + numeric/bool as strings)."""
    hover = pd.DataFrame(index=df.index)
    hover["date"] = df.index.strftime("%Y-%m-%d")
    for col in ["close", "short_ma", "medium_ma", "long_ma", "rolling_high_20", "rolling_high_40", "rolling_high_60"]:
        if col in df.columns:
            hover[col] = df[col].round(2).astype(str)
    for col in ["drawdown_20", "drawdown_40", "drawdown_60"]:
        if col in df.columns:
            hover[col] = (df[col] * 100).round(2).astype(str) + "%"
    if "zscore_20" in df.columns:
        hover["zscore_20"] = df["zscore_20"].round(2).astype(str)
    for col in ["filter_medium_above_long", "filter_price_above_long", "filter_trend_only", "filter_trend_plus_long",
                "diagnostic_summary"]:
        if col in df.columns:
            hover[col] = df[col].astype(str)
    for col in df.columns:
        if col.startswith("raw_") or col.startswith("trig_") or col.startswith("emitted_"):
            hover[col] = df[col].astype(str)
    return hover


def _visibility_from_groups(
    trace_groups: dict,
    n_total: int,
    ma_on: bool,
    rh: bool,
    raw_dd: bool,
    raw_z: bool,
    trig_only: bool,
    trig_long: bool,
    emit_only: bool,
    emit_long: bool,
    lower: bool,
) -> list[bool]:
    """Build full visibility list. ma_lines includes close; ma_on=False means close only (no MA overlays). OFF = visible=False."""
    vis = [False] * n_total
    ma_lines = trace_groups.get("ma_lines", [])
    if ma_lines:
        vis[ma_lines[0]] = True  # close always on when chart is used
        for i in ma_lines[1:]:
            vis[i] = ma_on
    for i in trace_groups.get("rolling_highs", []):
        vis[i] = rh
    for i in trace_groups.get("raw_drawdown_markers", []):
        vis[i] = raw_dd
    for i in trace_groups.get("raw_zscore_markers", []):
        vis[i] = raw_z
    for i in trace_groups.get("trend_only_triggers", []):
        vis[i] = trig_only
    for i in trace_groups.get("trend_long_triggers", []):
        vis[i] = trig_long
    for i in trace_groups.get("emitted_trend_only", []):
        vis[i] = emit_only
    for i in trace_groups.get("emitted_trend_long", []):
        vis[i] = emit_long
    for i in trace_groups.get("lower_panel_lines", []):
        vis[i] = lower
    return vis


def build_figure(df: pd.DataFrame, ticker: str) -> go.Figure:
    """Build interactive figure with trace groups, presets, and compact dropdowns. OFF = visible=False."""
    hover_cols = [c for c in _hover_columns(df) if c in df.columns or (c == "date")]
    hover_df = build_hover_df(df)
    if "date" not in hover_df.columns:
        hover_df["date"] = df.index.strftime("%Y-%m-%d")
    available_hover = [c for c in hover_cols if c in hover_df.columns]
    hover_str = hover_df[available_hover].apply(lambda r: "<br>".join(f"{k}: {v}" for k, v in r.items()), axis=1)
    customdata = hover_str.values

    fig = make_subplots(
        rows=2, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.6, 0.4],
        subplot_titles=(f"{ticker} Price & logic (raw vs emitted)", "Drawdowns % & Z-Score"),
    )

    x = df.index
    ht = "%{customdata}<extra></extra>"

    trace_groups = {
        "ma_lines": [],
        "rolling_highs": [],
        "raw_drawdown_markers": [],
        "raw_zscore_markers": [],
        "trend_only_triggers": [],
        "trend_long_triggers": [],
        "emitted_trend_only": [],
        "emitted_trend_long": [],
        "lower_panel_lines": [],
    }

    def add_main(t):
        fig.add_trace(t, row=1, col=1)
        return len(fig.data) - 1

    def add_lower(t):
        fig.add_trace(t, row=2, col=1)
        return len(fig.data) - 1

    # ma_lines: close + short_ma, medium_ma, long_ma (4 traces)
    trace_groups["ma_lines"].append(add_main(go.Scatter(x=x, y=df["close"], name="Close", line=dict(color="black", width=2), customdata=customdata, hovertemplate=ht)))
    for col, label in [("short_ma", "Short MA"), ("medium_ma", "Medium MA"), ("long_ma", "Long MA")]:
        trace_groups["ma_lines"].append(add_main(go.Scatter(x=x, y=df[col], name=label, line=dict(width=1), customdata=customdata, hovertemplate=ht)))

    for col, label in [("rolling_high_20", "RH 20"), ("rolling_high_40", "RH 40"), ("rolling_high_60", "RH 60")]:
        trace_groups["rolling_highs"].append(add_main(go.Scatter(x=x, y=df[col], name=label, line=dict(dash="dash", width=1), customdata=customdata, hovertemplate=ht)))

    raw_dd_config = [
        ("raw_dd5_20", "raw DD 5% 20d", "blue", "circle"), ("raw_dd10_20", "raw DD 10% 20d", "red", "circle"),
        ("raw_dd5_40", "raw DD 5% 40d", "green", "triangle-up"), ("raw_dd10_40", "raw DD 10% 40d", "darkgreen", "triangle-up"),
        ("raw_dd5_60", "raw DD 5% 60d", "purple", "triangle-up"), ("raw_dd10_60", "raw DD 10% 60d", "darkviolet", "triangle-up"),
    ]
    for col, name, color, sym in raw_dd_config:
        mask = df[col]
        trace_groups["raw_drawdown_markers"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=name, mode="markers",
            marker=dict(symbol=sym, size=6, color=color, opacity=0.4, line=dict(width=0.5)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))
    for col, name in [("raw_z1_20", "raw Z≤-1"), ("raw_z2_20", "raw Z≤-2")]:
        mask = df[col]
        trace_groups["raw_zscore_markers"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=name, mode="markers",
            marker=dict(symbol="square", size=6, color="orange" if "z1" in col else "gray", opacity=0.4, line=dict(width=0.5)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))

    for r in RULE_NAMES:
        col = f"trig_trend_only_{r}"
        mask = df[col]
        trace_groups["trend_only_triggers"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=f"trig_only {r}", mode="markers",
            marker=dict(symbol="circle", size=8, color="steelblue", opacity=0.7, line=dict(width=1)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))
    for r in RULE_NAMES:
        col = f"trig_trend_plus_long_{r}"
        mask = df[col]
        trace_groups["trend_long_triggers"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=f"trig_long {r}", mode="markers",
            marker=dict(symbol="square", size=8, color="coral", opacity=0.7, line=dict(width=1)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))
    for r in RULE_NAMES:
        col = f"emitted_trig_trend_only_{r}"
        mask = df[col]
        trace_groups["emitted_trend_only"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=f"emit_only {r}", mode="markers",
            marker=dict(symbol="circle", size=12, color="blue", line=dict(width=2)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))
    for r in RULE_NAMES:
        col = f"emitted_trig_trend_plus_long_{r}"
        mask = df[col]
        trace_groups["emitted_trend_long"].append(add_main(go.Scatter(
            x=df.index[mask], y=df.loc[mask, "close"], name=f"emit_long {r}", mode="markers",
            marker=dict(symbol="square", size=12, color="red", line=dict(width=2)),
            customdata=customdata[mask] if mask.any() else [], hovertemplate=ht,
        )))

    trace_groups["lower_panel_lines"].append(add_lower(go.Scatter(x=x, y=df["drawdown_20"] * 100, name="DD 20d%", line=dict(color="blue", width=1), customdata=customdata, hovertemplate=ht)))
    trace_groups["lower_panel_lines"].append(add_lower(go.Scatter(x=x, y=df["drawdown_40"] * 100, name="DD 40d%", line=dict(color="green", width=1), customdata=customdata, hovertemplate=ht)))
    trace_groups["lower_panel_lines"].append(add_lower(go.Scatter(x=x, y=df["drawdown_60"] * 100, name="DD 60d%", line=dict(color="purple", width=1), customdata=customdata, hovertemplate=ht)))
    trace_groups["lower_panel_lines"].append(add_lower(go.Scatter(x=x, y=df["zscore_20"], name="Z-Score", line=dict(color="gray", width=1), customdata=customdata, hovertemplate=ht)))

    n_total = len(fig.data)

    # Reference lines (shapes, not traces)
    for y_val in [-5, -10]:
        fig.add_shape(type="line", x0=df.index[0], x1=df.index[-1], y0=y_val, y1=y_val, xref="x2", yref="y2", line=dict(dash="dot", color="lightgray", width=0.8))
    for y_val in [-1, -2]:
        fig.add_shape(type="line", x0=df.index[0], x1=df.index[-1], y0=y_val, y1=y_val, xref="x2", yref="y2", line=dict(dash="dot", color="lightgray", width=0.8))
    any_emit = df[[f"emitted_trig_trend_only_{r}" for r in RULE_NAMES] + [f"emitted_trig_trend_plus_long_{r}" for r in RULE_NAMES]].any(axis=1)
    for d in df.index[any_emit]:
        fig.add_shape(type="line", x0=d, x1=d, y0=0, y1=1, xref="x2", yref="y2 domain", line=dict(dash="dot", color="gray", width=0.8))

    def v(ma_on, rh, raw_dd, raw_z, to, tl, eo, el, lower):
        return _visibility_from_groups(trace_groups, n_total, ma_on, rh, raw_dd, raw_z, to, tl, eo, el, lower)

    # Presets: Show all, Price only, Core logic only, Hide all markers, Minimal (close + lower only), Diagnostic
    all_on = v(True, True, True, True, True, True, True, True, True)
    price_only = v(True, False, False, False, False, False, False, False, True)
    core_logic = v(True, False, False, False, False, False, True, True, True)
    hide_markers = v(True, True, False, False, False, False, False, False, True)
    minimal = v(False, False, False, False, False, False, False, False, True)
    diagnostic = all_on

    # Dropdown 1: Line overlays (4 options). ma_on=False => close only (no MA overlays).
    line_options = [
        ("All lines", v(True, True, True, True, True, True, True, True, True)),
        ("MA only", v(True, False, True, True, True, True, True, True, True)),
        ("Rolling highs only", v(False, True, True, True, True, True, True, True, True)),
        ("No overlays", v(False, False, True, True, True, True, True, True, True)),
    ]
    # Dropdown 2: Marker layers + filter mode combined (2 dropdowns total, compact)
    marker_options = [
        ("All markers", v(True, True, True, True, True, True, True, True, True)),
        ("Raw only", v(True, True, True, True, False, False, False, False, True)),
        ("Trigger (both)", v(True, True, False, False, True, True, False, False, True)),
        ("Trigger (trend-only)", v(True, True, False, False, True, False, False, False, True)),
        ("Trigger (trend+long)", v(True, True, False, False, False, True, False, False, True)),
        ("Emitted (both)", v(True, True, False, False, False, False, True, True, True)),
        ("Emitted (trend-only)", v(True, True, False, False, False, False, True, False, True)),
        ("Emitted (trend+long)", v(True, True, False, False, False, False, False, True, True)),
        ("No markers", v(True, True, False, False, False, False, False, False, True)),
    ]

    font = dict(size=10)
    preset_buttons = [
        dict(label="Show all", method="update", args=[{"visible": all_on}]),
        dict(label="Price only", method="update", args=[{"visible": price_only}]),
        dict(label="Core logic", method="update", args=[{"visible": core_logic}]),
        dict(label="Hide markers", method="update", args=[{"visible": hide_markers}]),
        dict(label="Minimal", method="update", args=[{"visible": minimal}]),
        dict(label="Diagnostic", method="update", args=[{"visible": diagnostic}]),
    ]

    updatemenus = [
        dict(
            type="buttons",
            direction="right",
            showactive=True,
            active=0,
            x=0.5, xanchor="center", y=-0.10, yanchor="top",
            pad=dict(t=1, b=1, l=2, r=2),
            font=font,
            buttons=preset_buttons,
        ),
        dict(
            type="dropdown",
            direction="down",
            x=0.5, xanchor="center", y=-0.16, yanchor="top",
            pad=dict(t=1, b=1, l=2, r=2),
            font=font,
            buttons=[dict(label=label, method="update", args=[{"visible": vis}]) for label, vis in line_options],
        ),
        dict(
            type="dropdown",
            direction="down",
            x=0.5, xanchor="center", y=-0.22, yanchor="top",
            pad=dict(t=1, b=1, l=2, r=2),
            font=font,
            buttons=[dict(label=label, method="update", args=[{"visible": vis}]) for label, vis in marker_options],
        ),
    ]

    fig.update_layout(
        title=dict(text=f"Strategy logic: {ticker} (relaxed; no price>short MA)", x=0.5),
        height=850,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        margin=dict(l=40, r=40, t=80, b=110),
        updatemenus=updatemenus,
    )
    fig.update_yaxes(title_text="Price", row=1, col=1)
    fig.update_yaxes(title_text="Drawdown % / Z-Score", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=2, col=1)

    # Debug: trace group counts (ma_lines = close + 3 MAs = 4)
    logger.info("Trace group counts:")
    for name, indices in trace_groups.items():
        logger.info("  - %s: %d", name, len(indices))
    logger.info("  Total traces: %d", n_total)

    return fig


def print_terminal_summary(df: pd.DataFrame) -> None:
    """Print counts: raw threshold days, final trigger days, emitted days per rule (answers why Aug 2024 shows many)."""
    logger.info("")
    logger.info("=== Rule summary: raw threshold hits vs final triggers vs emitted alerts ===")
    logger.info("(Many trigger points in Aug 2024 = raw condition true for many days; emitted applies cooldown.)")
    logger.info("")

    rows = []
    for r in RULE_NAMES:
        raw_col = f"raw_{r}"
        to_col = f"trig_trend_only_{r}"
        tl_col = f"trig_trend_plus_long_{r}"
        eo_col = f"emitted_trig_trend_only_{r}"
        el_col = f"emitted_trig_trend_plus_long_{r}"
        rows.append({
            "rule": r,
            "raw_hit_days": int(df[raw_col].sum()),
            "trig_trend_only_days": int(df[to_col].sum()),
            "trig_trend_plus_long_days": int(df[tl_col].sum()),
            "emitted_trend_only": int(df[eo_col].sum()),
            "emitted_trend_plus_long": int(df[el_col].sum()),
        })
    tbl = pd.DataFrame(rows)
    logger.info(tbl.to_string(index=False))
    logger.info("")
    return tbl


def main() -> None:
    logger.info("Fetching %s data for last %d years...", TICKER, YEARS)
    df = fetch_data(TICKER, YEARS)
    logger.info("Computing indicators, filters, raw thresholds, triggers, emitted (cooldown=%d bars)...", COOLDOWN_BARS)
    df = compute_indicators(df, cooldown_bars=COOLDOWN_BARS)
    df = add_diagnostic_summary(df)

    # Daily diagnostics CSV
    out_csv = Path(CSV_PATH)
    df.to_csv(out_csv)
    logger.info("Exported logic_inspection dataframe to %s", out_csv)

    # Emitted summary CSV
    summary_df = print_terminal_summary(df)
    out_emitted = Path(EMITTED_SUMMARY_PATH)
    summary_df.to_csv(out_emitted, index=False)
    logger.info("Exported emitted summary to %s", out_emitted)

    logger.info("Building interactive chart...")
    fig = build_figure(df, TICKER)

    out_html = Path(HTML_PATH)
    fig.write_html(str(out_html))
    logger.info("Saved chart to %s", out_html)

    webbrowser.open(f"file://{out_html.resolve()}")
    logger.info("Opened in browser.")

    logger.info("")
    logger.info("Relaxed logic: no price > short MA; trend-only vs trend-plus-long toggles let you compare filter strictness.")
    logger.info("April 2025-style pullbacks can trigger when threshold is hit and trend filter passes.")


if __name__ == "__main__":
    main()
