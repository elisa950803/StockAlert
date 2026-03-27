from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import date, datetime
from typing import Dict, List, Optional

import pytz

from src.capital_backtest_engine import (
    compute_indicators,
    evaluate_live_signal_b_set2,
    fetch_adjusted_close_range,
)
from src.charting import plot_live_alert_chart, plot_voo_dip_alert_chart
from src.data_service import fetch_history, fetch_reference_context, get_current_reference_price
from src.live_voo_alert import build_voo_dip_alert
from src.notifier import (
    CompositeNotifier,
    ConsoleNotifier,
    EmailNotifier,
    TelegramNotifier,
    TwilioSmsNotifier,
    WebhookNotifier,
)
from src.models import HeartbeatAlert, VooDipAlert
from src.signal_engine import latest_alert_for_ticker
from src.state_store import (
    StateStore,
    load_signal_state,
    merge_signal_b_into_full,
    save_signal_state,
    signal_b_subset,
)
from src.scheduler_service import SchedulerService
from src.utils import get_timezone, load_yaml_config, setup_logging


logger = logging.getLogger("etf_pullback_alert.main")


def build_notifier(cfg: Dict, dry_run: bool = False) -> CompositeNotifier:
    notif_cfg = cfg["notifications"]

    notifiers = []
    if notif_cfg.get("console", {}).get("enabled", True):
        notifiers.append(ConsoleNotifier())
    notifiers.append(EmailNotifier({**notif_cfg.get("email", {}), **cfg.get("live_alert_chart", {})}, dry_run))
    sms_cfg = notif_cfg.get("sms", {})
    if sms_cfg:
        notifiers.append(TwilioSmsNotifier(sms_cfg, dry_run))
    notifiers.append(TelegramNotifier({**notif_cfg.get("telegram", {}), **cfg.get("live_alert_chart", {})}, dry_run))
    notifiers.append(WebhookNotifier(notif_cfg.get("webhook", {}), dry_run))
    return CompositeNotifier(notifiers)


def run_test_alert(cfg: Dict, notifier: CompositeNotifier) -> None:
    """
    Send a test email and test SMS without running any signal logic.
    Does not update signal_state.json or generate charts.
    """
    tz = get_timezone(cfg["app"].get("timezone", "America/New_York"))
    now = datetime.now(tz=tz)
    live_cfg = cfg.get("live_alert") or {}
    ticker = live_cfg.get("ticker", "VOO")
    deployment_a = float(live_cfg.get("signal_a_deployment", 5000))
    deployment_b = float(live_cfg.get("signal_b_deployment", 30000))
    ts = now.strftime("%Y-%m-%d %H:%M:%S %Z")

    email_subject = "[VOO Alert Test] Notification system check"
    email_body = f"""VOO Alert System Test

This is a test message to verify that the notification system is working correctly.

Time:
{ts}

Configured ticker:
{ticker}

Deployment configuration:
Signal A: ${deployment_a:,.0f}
Signal B: ${deployment_b:,.0f}

No trading signal was evaluated. This message was generated using --test-alert mode.

If you received this email and the corresponding SMS message, the alert system is functioning correctly.
"""
    sms_body = f"""VOO Alert Test

Notification system check successful.

Ticker: {ticker}
Signal A allocation: ${deployment_a/1000:.0f}k
Signal B allocation: ${deployment_b/1000:.0f}k

Time: {ts}
"""

    alert = VooDipAlert(
        ticker=ticker,
        timestamp=now,
        signal_a_triggered=False,
        signal_b_triggered=False,
        deployment_a=deployment_a,
        deployment_b=deployment_b,
        total_deployment=deployment_a + deployment_b,
        why_signal_a="(test)",
        why_signal_b="(test)",
        close=0.0,
        medium_ma_20=0.0,
        long_ma_120=0.0,
        rolling_high_60=0.0,
        rolling_high_120=0.0,
        drawdown_60=0.0,
        drawdown_120=0.0,
        zscore_20=0.0,
        explanation_a=None,
        explanation_b=None,
        reference_context="",
        email_subject=email_subject,
        email_body=email_body,
        sms_body=sms_body,
        chart_path=None,
    )
    logger.info("Sending test email...")
    logger.info("Sending test SMS...")
    notifier.send(alert)
    logger.info("Test notifications sent. Check your email and phone.")


def send_heartbeat_email(
    ticker: str,
    timestamp: datetime,
    current_price: float,
    price_timestamp,
    price_source: str,
    last_row: Dict,
    notifier: CompositeNotifier,
) -> None:
    """Send a heartbeat email only (no SMS) when no signal triggered. Controlled by config."""
    price_source_label = {
        "intraday_exact_3pm": "exact 3pm",
        "intraday_latest_today": "latest intraday",
        "daily_close_fallback": "daily close fallback",
    }.get(price_source, price_source)
    ts_str = timestamp.strftime("%Y-%m-%d %H:%M:%S %Z")
    price_ts_str = str(price_timestamp)
    zscore_20 = last_row.get("zscore_20", 0.0)
    drawdown_60 = last_row.get("drawdown_60", 0.0)
    drawdown_120 = last_row.get("drawdown_120", 0.0)
    medium_ma_20 = last_row.get("medium_ma_20", 0.0)
    long_ma_120 = last_row.get("long_ma_120", 0.0)
    subject = f"[{ticker} Heartbeat] System check - no signal"
    body = f"""VOO Alert Heartbeat – no signal

Timestamp: {ts_str}
Ticker: {ticker}
Current price used: {current_price:.2f}
Price timestamp: {price_ts_str}
Price source: {price_source_label}

zscore_20: {zscore_20:.2f}
drawdown_60: {drawdown_60 * 100:.2f}%
drawdown_120: {drawdown_120 * 100:.2f}%
medium_ma_20: {medium_ma_20:.2f}
long_ma_120: {long_ma_120:.2f}

Signal A status: not triggered
Signal B status: not triggered

This is a heartbeat email confirming the alert system ran successfully and no signal was triggered.
"""
    alert = HeartbeatAlert(ticker=ticker, email_subject=subject, email_body=body)
    notifier.send(alert)


def run_alert_at_intraday_snapshot(
    cfg: Dict,
    state: StateStore,
    notifier: CompositeNotifier,
) -> None:
    """
    Run one daily 3:00 PM ET evaluation: use intraday price at/before 3 PM vs historical
    daily-close indicators. Send alerts if triggered, then exit. Cron-friendly (no loop).
    """
    import pandas as pd
    from datetime import date, timedelta

    live_cfg = cfg.get("live_alert") or {}
    if not live_cfg.get("enabled", True):
        logger.info("Live VOO alert disabled; skipping.")
        return
    ticker = live_cfg.get("ticker", "VOO")
    cooldown_bars = int(live_cfg.get("cooldown_bars", 20))
    deployment_a = float(live_cfg.get("signal_a_deployment", 5000))
    deployment_b = float(live_cfg.get("signal_b_deployment", 30000))
    signal_state_path = live_cfg.get("signal_state_path") or "data/signal_state.json"
    min_signal_b_spacing = int(live_cfg.get("min_signal_b_spacing", 5))
    use_prior_close_when_premarket = live_cfg.get("use_prior_close_when_premarket", False)
    heartbeat_cfg = cfg.get("heartbeat") or {}
    heartbeat_enabled = heartbeat_cfg.get("enabled", False)
    heartbeat_send_when_no_signal = heartbeat_cfg.get("send_when_no_signal", True)
    if heartbeat_enabled:
        logger.info("Heartbeat email enabled")
    tz = get_timezone(cfg["app"].get("timezone", "America/New_York"))
    now = datetime.now(tz=tz)

    logger.info("Running daily VOO alert check (prefers 3:00 PM ET price; uses latest available if run later)")

    # 1) Historical daily data (closes only) for indicators
    end_date = date.today()
    start_date = (end_date - timedelta(days=400)).isoformat()
    end_inclusive = (end_date + timedelta(days=1)).isoformat()
    raw_daily = fetch_adjusted_close_range(ticker, start_date, end_inclusive)
    if raw_daily is None or raw_daily.empty or len(raw_daily) < 120:
        logger.warning("Insufficient daily history for %s; skipping.", ticker)
        return
    df_daily = compute_indicators(raw_daily)
    logger.info("Historical daily indicators updated")

    last_row_hist = df_daily.iloc[-1]
    medium_ma_20 = float(last_row_hist["medium_ma_20"])
    long_ma_120 = float(last_row_hist["long_ma_120"])
    rolling_high_60 = float(last_row_hist["rolling_high_60"])
    rolling_high_120 = float(last_row_hist["rolling_high_120"])
    rolling_std_20 = float(last_row_hist["rolling_std_20"])
    dd120_prev = float(last_row_hist["drawdown_120"])
    close_prev = float(last_row_hist["close"])
    date_prev = df_daily.index[-1]

    # 2) Best available reference price (3 PM bar, else latest today, else daily close)
    current_price, snapshot_time, price_source = get_current_reference_price(ticker, use_prior_close_when_premarket)
    if current_price is None or snapshot_time is None:
        logger.warning("No valid reference price available; skipping alert evaluation for this run.")
        return
    if price_source == "intraday_exact_3pm":
        logger.info("Using exact 3:00 PM intraday snapshot price: %.2f", current_price)
    elif price_source == "intraday_latest_today":
        logger.info("3:00 PM snapshot unavailable; using latest intraday price from today: %.2f (at %s)", current_price, snapshot_time)
    else:
        logger.info("Using daily close fallback price: %.2f (as of %s)", current_price, snapshot_time)
    logger.info("Price timestamp used for signal evaluation: %s", snapshot_time)

    # 3) Today's synthetic row: current_price vs historical series
    if rolling_std_20 <= 0:
        rolling_std_20 = 1e-9
    zscore_20 = (current_price - medium_ma_20) / rolling_std_20
    drawdown_60 = current_price / rolling_high_60 - 1.0
    drawdown_120 = current_price / rolling_high_120 - 1.0
    today_date = pd.Timestamp(end_date)
    last_row = {
        "close": current_price,
        "medium_ma_20": medium_ma_20,
        "long_ma_120": long_ma_120,
        "rolling_high_60": rolling_high_60,
        "rolling_high_120": rolling_high_120,
        "drawdown_60": drawdown_60,
        "drawdown_120": drawdown_120,
        "zscore_20": zscore_20,
    }
    logger.info(
        "zscore_20=%.2f drawdown_60=%.2f%% drawdown_120=%.2f%% medium_ma_20=%.2f long_ma_120=%.2f",
        zscore_20, drawdown_60 * 100, drawdown_120 * 100, medium_ma_20, long_ma_120,
    )

    # 4) Signal A: raw conditions + cooldown (trading days since last emit)
    raw_signal_a = (
        zscore_20 <= -2
        and drawdown_60 <= -0.05
        and medium_ma_20 > long_ma_120
    )
    last_a_time = state.get_last_alert_time(f"{ticker}:SignalA")
    bars_since_a = 999
    if last_a_time is not None:
        if last_a_time.tzinfo is None:
            last_a_time = last_a_time.replace(tzinfo=tz)
        last_a_date = last_a_time.date()
        bars_since_a = int((raw_daily.index > pd.Timestamp(last_a_date)).sum())
        if raw_daily.index.max().date() < end_date:
            bars_since_a += 1
    emit_a = raw_signal_a and (bars_since_a > cooldown_bars)

    # 5) Signal B: Set 2 bucket logic on 2-row df (yesterday + today)
    two_row = pd.DataFrame(
        [
            {
                "close": close_prev,
                "drawdown_120": dd120_prev,
            },
            {
                "close": current_price,
                "drawdown_120": drawdown_120,
            },
        ],
        index=[date_prev, today_date],
    )
    full_signal_state = load_signal_state(signal_state_path)
    signal_b_state = signal_b_subset(full_signal_state)
    emit_b, new_signal_b_state, signal_b_debug = evaluate_live_signal_b_set2(
        two_row, signal_b_state, min_spacing_bars=min_signal_b_spacing
    )
    merge_signal_b_into_full(full_signal_state, new_signal_b_state)
    if emit_a:
        full_signal_state["last_signal_a_date"] = end_date.isoformat()
    logger.info("Updated signal state: %s", json.dumps(full_signal_state, sort_keys=True))
    save_signal_state(full_signal_state, signal_state_path)

    if signal_b_debug.get("bucket_crossed") is not None:
        logger.info("Signal B bucket crossed: %d%%", int(signal_b_debug["bucket_crossed"] * 100))
    if not emit_b and signal_b_debug.get("reason"):
        if "5% below" in str(signal_b_debug.get("reason", "")) or "price not" in str(signal_b_debug.get("reason", "")).lower():
            logger.info("Signal B blocked: price not 5%% below previous entry")
        else:
            logger.info("Signal B: %s", signal_b_debug["reason"])
    if emit_a:
        logger.info("Signal A triggered")
    if emit_b:
        logger.info("Signal B triggered")

    effective_a = emit_a and not _already_sent_today(state, f"{ticker}:SignalA", now)
    effective_b = emit_b and not _already_sent_today(state, f"{ticker}:SignalB", now)
    if not effective_a and not effective_b:
        if heartbeat_enabled and heartbeat_send_when_no_signal:
            logger.info("No signal triggered; sending heartbeat email")
            send_heartbeat_email(
                ticker=ticker,
                timestamp=now,
                current_price=current_price,
                price_timestamp=snapshot_time,
                price_source=price_source,
                last_row=last_row,
                notifier=notifier,
            )
        elif heartbeat_enabled:
            pass
        else:
            logger.info("Heartbeat email skipped because disabled")
        logger.info("No VOO alert today (no signal or already notified today).")
        return

    logger.info("Signal triggered; heartbeat suppressed")
    ref_assets = cfg.get("reference_assets") or {"gold": "GLD", "crude_oil": "USO", "bitcoin": "BTC-USD"}
    reference_context = fetch_reference_context(ref_assets, include_60d=True, include_120d=True)

    chart_path = None
    chart_cfg = {**cfg.get("live_alert_chart", {}), "output_dir": cfg.get("live_alert_chart", {}).get("output_dir", "live_alert_charts")}
    try:
        df_for_chart = df_daily.copy()
        new_row = pd.Series(
            {
                "close": current_price,
                "medium_ma_20": medium_ma_20,
                "long_ma_120": long_ma_120,
                "rolling_high_60": rolling_high_60,
                "rolling_high_120": rolling_high_120,
                "drawdown_60": drawdown_60,
                "drawdown_120": drawdown_120,
                "rolling_std_20": rolling_std_20,
                "zscore_20": zscore_20,
            },
            name=today_date,
        )
        df_for_chart = pd.concat([df_for_chart, pd.DataFrame([new_row])])
        chart_path = plot_voo_dip_alert_chart(ticker, df_for_chart, effective_a, effective_b, chart_cfg)
    except Exception as exc:
        logger.warning("Failed to plot VOO dip chart: %s", exc)

    alert = build_voo_dip_alert(
        ticker=ticker,
        timestamp=now,
        signal_a=effective_a,
        signal_b=effective_b,
        deployment_a=deployment_a,
        deployment_b=deployment_b,
        last_row=last_row,
        reference_context=reference_context,
        chart_path=chart_path,
        signal_b_bucket_crossed=signal_b_debug.get("bucket_crossed"),
        last_signal_b_price=signal_b_state.get("last_signal_b_price"),
    )
    notifier.send(alert)
    if effective_a:
        state.update_alert_time(f"{ticker}:SignalA", now)
    if effective_b:
        state.update_alert_time(f"{ticker}:SignalB", now)
    logger.info("VOO dip alert sent: A=%s B=%s", effective_a, effective_b)


def _already_sent_today(state: StateStore, key: str, now: datetime) -> bool:
    tz = now.tzinfo
    last = state.get_last_alert_time(key)
    if not last:
        return False
    if tz and last.tzinfo is None:
        last = last.replace(tzinfo=tz)
    elif last.tzinfo and now.tzinfo is None:
        now = now.replace(tzinfo=last.tzinfo)
    return last.date() == now.date()


def run_live_voo_scan(cfg: Dict, state: StateStore, notifier: CompositeNotifier) -> None:
    """VOO-only live dip alert: Signal A ($5k) Set 1, Signal B ($30k) Set 2 bucket logic."""
    live_cfg = cfg.get("live_alert") or {}
    if not live_cfg.get("enabled", True):
        logger.info("Live VOO alert disabled; skipping.")
        return
    ticker = live_cfg.get("ticker", "VOO")
    cooldown_bars = int(live_cfg.get("cooldown_bars", 20))
    deployment_a = float(live_cfg.get("signal_a_deployment", 5000))
    deployment_b = float(live_cfg.get("signal_b_deployment", 30000))
    signal_state_path = live_cfg.get("signal_state_path") or "data/signal_state.json"
    min_signal_b_spacing = int(live_cfg.get("min_signal_b_spacing", 5))
    tz = get_timezone(cfg["app"].get("timezone", "America/New_York"))
    now = datetime.now(tz=tz)

    result = get_live_voo_signals(ticker, cooldown_bars)
    if result is None:
        logger.warning("No or insufficient VOO data; skipping live alert.")
        return
    df, emit_a, _, last_row = result

    # Signal B: Set 2 bucket logic with persistent state
    full_signal_state = load_signal_state(signal_state_path)
    signal_b_state = signal_b_subset(full_signal_state)
    emit_b, new_signal_b_state, signal_b_debug = evaluate_live_signal_b_set2(
        df, signal_b_state, min_spacing_bars=min_signal_b_spacing
    )
    merge_signal_b_into_full(full_signal_state, new_signal_b_state)
    if emit_a:
        ix = df.index[-1]
        try:
            last_a_str = ix.strftime("%Y-%m-%d") if hasattr(ix, "strftime") else str(ix)[:10]
        except Exception:
            last_a_str = date.today().isoformat()
        full_signal_state["last_signal_a_date"] = last_a_str
    logger.info("Updated signal state: %s", json.dumps(full_signal_state, sort_keys=True))
    save_signal_state(full_signal_state, signal_state_path)

    if signal_b_debug.get("bucket_crossed") is not None:
        pct = int(signal_b_debug["bucket_crossed"] * 100)
        logger.info("Signal B bucket crossed: %d%%", pct)
    if not emit_b and signal_b_debug.get("reason"):
        if "5% below" in signal_b_debug["reason"] or "price not" in signal_b_debug["reason"].lower():
            logger.info("Signal B blocked: price not 5%% below previous entry")
        else:
            logger.info("Signal B: %s", signal_b_debug["reason"])
    if emit_b:
        logger.info("Signal B triggered")

    # Same-day dedup: don't re-send if we already notified for A or B today
    effective_a = emit_a and not _already_sent_today(state, f"{ticker}:SignalA", now)
    effective_b = emit_b and not _already_sent_today(state, f"{ticker}:SignalB", now)
    if not effective_a and not effective_b:
        logger.info("No VOO alert today (no signal or already notified today).")
        return

    # Reference context (60d and 120d)
    ref_assets = cfg.get("reference_assets") or {"gold": "GLD", "crude_oil": "USO", "bitcoin": "BTC-USD"}
    reference_context = fetch_reference_context(ref_assets, include_60d=True, include_120d=True)

    # Chart
    chart_cfg = {**cfg.get("live_alert_chart", {}), "output_dir": cfg.get("live_alert_chart", {}).get("output_dir", "live_alert_charts")}
    chart_path: Optional[str] = None
    try:
        chart_path = plot_voo_dip_alert_chart(ticker, df, effective_a, effective_b, chart_cfg)
    except Exception as exc:
        logger.warning("Failed to plot VOO dip chart: %s", exc)

    # Build alert (include Set 2 B details: bucket crossed, last_signal_b_price)
    alert = build_voo_dip_alert(
        ticker=ticker,
        timestamp=now,
        signal_a=effective_a,
        signal_b=effective_b,
        deployment_a=deployment_a,
        deployment_b=deployment_b,
        last_row=last_row,
        reference_context=reference_context,
        chart_path=chart_path,
        signal_b_bucket_crossed=signal_b_debug.get("bucket_crossed"),
        last_signal_b_price=signal_b_state.get("last_signal_b_price"),
    )
    notifier.send(alert)
    if effective_a:
        state.update_alert_time(f"{ticker}:SignalA", now)
    if effective_b:
        state.update_alert_time(f"{ticker}:SignalB", now)
    logger.info("VOO dip alert sent: A=%s B=%s", effective_a, effective_b)


def run_scan(cfg: Dict, state: StateStore, notifier: CompositeNotifier) -> None:
    """Run one scan over the configured watchlist."""
    app_cfg = cfg["app"]
    trend_cfg = cfg["trend"]
    uptrend_cfg = cfg["uptrend_filter"]
    alerts_cfg = cfg["alerts"]
    chart_cfg = cfg["live_alert_chart"]
    tz = get_timezone(app_cfg["timezone"])
    now = datetime.now(tz=tz)

    last_alert_times = {}
    # load last alert times from state
    for key in list(state._state.keys()):
        dt = state.get_last_alert_time(key)
        if dt:
            last_alert_times[key] = dt.astimezone(tz)

    notifier_obj = notifier

    for ticker in cfg["watchlist"]["tickers"]:
        try:
            logger.info("Scanning %s", ticker)
            df = fetch_history(ticker, app_cfg["history_period"], app_cfg["history_interval"])
            if df is None or df.empty:
                continue

            # generate chart first so we can attach path
            chart_path = None
            if chart_cfg.get("enabled", True):
                # Indicators are computed inside signal engine as well; here we just use raw close for context
                recent_idx = df.index[-1]
                chart_path = plot_live_alert_chart(
                    ticker=ticker,
                    df=df,
                    alert_index=recent_idx,
                    cfg=cfg,
                    chart_cfg=chart_cfg,
                )

            event = latest_alert_for_ticker(
                ticker=ticker,
                df=df,
                trend_cfg=trend_cfg,
                uptrend_cfg=uptrend_cfg,
                alerts_cfg=alerts_cfg,
                now=now,
                cooldown_hours=app_cfg["cooldown_hours"],
                last_alert_times=last_alert_times,
                chart_path=chart_path,
            )
            if not event:
                continue

            key = f"{event.ticker}:{event.alert_level}"
            if event.cooldown_active:
                logger.info("Cooldown active for %s; not sending duplicate alert.", key)
                continue

            notifier_obj.send(event)
            state.update_alert_time(key, event.timestamp)
        except Exception as exc:
            logger.error("Error scanning %s: %s", ticker, exc)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ETF pullback alert engine")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to YAML config")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single scan and exit instead of starting scheduler",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Force dry-run: print email/SMS and generate chart but do not send (overrides config app.dry_run)",
    )
    parser.add_argument(
        "--test-alert",
        action="store_true",
        help="Send a test email and test SMS immediately without checking market signals; no state or charts.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_yaml_config(args.config)
    logger_ = setup_logging(cfg["app"].get("log_level", "INFO"))
    global logger
    logger = logger_

    # CLI flags are the single source of truth for dry-run behavior:
    # - Default run (no flags) sends real notifications.
    # - --dry-run or --test-alert keep everything in dry-run mode.
    dry_run = bool(args.dry_run or args.test_alert)

    if args.test_alert:
        notifier = build_notifier(cfg, dry_run=dry_run)
        run_test_alert(cfg, notifier)
        return

    state = StateStore(cfg["app"]["state_file"])
    notifier = build_notifier(cfg, dry_run=dry_run)

    # When live_alert is enabled: run one 3 PM snapshot evaluation and exit (cron-friendly).
    if cfg.get("live_alert", {}).get("enabled", False):
        run_alert_at_intraday_snapshot(cfg, state, notifier)
        return

    # Otherwise: watchlist scan (once or scheduled).
    if args.once:
        run_scan(cfg, state, notifier)
        return

    scheduler = SchedulerService(cfg, lambda: run_scan(cfg, state, notifier))
    scheduler.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Shutting down scheduler...")
        scheduler.shutdown()


if __name__ == "__main__":
    main()

