"""
Build VooDipAlert payload for live VOO Signal A / B notifications.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, Optional

from .models import VooDipAlert


def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def build_voo_dip_alert(
    ticker: str,
    timestamp: datetime,
    signal_a: bool,
    signal_b: bool,
    deployment_a: float,
    deployment_b: float,
    last_row: Dict[str, Any],
    reference_context: str,
    chart_path: Optional[str],
    signal_b_bucket_crossed: Optional[float] = None,
    last_signal_b_price: Optional[float] = None,
) -> VooDipAlert:
    """Build full VooDipAlert for email and SMS. Set 2 Signal B: bucket + 5% below last entry."""
    total = (deployment_a if signal_a else 0.0) + (deployment_b if signal_b else 0.0)

    # Why triggered (handle NaN from pandas)
    z20 = _safe_float(last_row.get("zscore_20"))
    dd60 = _safe_float(last_row.get("drawdown_60"))
    dd120 = _safe_float(last_row.get("drawdown_120"))
    m20 = _safe_float(last_row.get("medium_ma_20"))
    l120 = _safe_float(last_row.get("long_ma_120"))
    m20_gt_l120 = m20 > l120

    why_a = (
        f"zscore_20={z20:.2f} (<=-2), drawdown_60={dd60*100:.1f}% (<=-5%), "
        f"medium_ma_20={m20:.2f}, long_ma_120={l120:.2f}, medium_ma_20 > long_ma_120 = {m20_gt_l120}"
    )
    bucket_str = f"{int((signal_b_bucket_crossed or 0) * 100)}%" if signal_b_bucket_crossed is not None else "N/A"
    why_b = (
        f"drawdown_120={dd120*100:.1f}%, bucket crossed={bucket_str}, "
        f"last_signal_b_price={last_signal_b_price or 'N/A'}, deployment=${deployment_b:,.0f}"
    )

    # Plain-English (Set 2: A = 5% dd60, B = bucket + 5% below previous)
    expl_a = (
        "Signal A triggered because VOO is deeply below its short-term trend (zscore <= -2), "
        "is more than 5% below its 60-day high, and the medium-term trend remains above the 120-day trend."
    )
    expl_b = (
        "Signal B triggered because VOO crossed a new deep correction threshold relative to its 120-day high. "
        "The system only triggers at progressively deeper drawdown buckets (-15%, -20%, -25%) and requires "
        "the price to be at least 5% lower than the previous crash entry."
    )

    # Subject
    if signal_a and signal_b:
        subject = f"[VOO Alert] Signals A + B triggered - Deploy ${total:,.0f}"
    elif signal_a:
        subject = f"[VOO Alert] Signal A triggered - Deploy ${deployment_a:,.0f}"
    else:
        subject = f"[VOO Alert] Signal B triggered - Deploy ${deployment_b:,.0f}"

    # Email body
    close = last_row.get("close")
    body_lines = [
        "--- Trigger summary ---",
        f"Ticker: {ticker}",
        f"Alert time: {timestamp.isoformat()}",
        f"Signals triggered: {'A' if signal_a else ''}{' B' if signal_b else ''}".strip(),
        f"Suggested deployment: Signal A=${deployment_a:,.0f}, Signal B=${deployment_b:,.0f}",
        f"Total suggested today: ${total:,.0f}",
        "",
        "--- Why this triggered ---",
    ]
    if signal_a:
        body_lines.append(f"Signal A: {why_a}")
        body_lines.append(expl_a)
        body_lines.append("")
    if signal_b:
        body_lines.append(f"Signal B: {why_b}")
        body_lines.append(expl_b)
        if signal_b_bucket_crossed is not None:
            body_lines.append(f"Current bucket crossed: {int(signal_b_bucket_crossed * 100)}%")
        if last_signal_b_price is not None:
            body_lines.append(f"Last Signal B entry price: ${last_signal_b_price:.2f}")
        body_lines.append("")

    body_lines.extend([
        "--- VOO current stats ---",
        f"close={_safe_float(close):.2f}",
        f"medium_ma_20={last_row.get('medium_ma_20', 0):.2f}",
        f"long_ma_120={last_row.get('long_ma_120', 0):.2f}",
        f"rolling_high_60={last_row.get('rolling_high_60', 0):.2f}",
        f"rolling_high_120={last_row.get('rolling_high_120', 0):.2f}",
        f"drawdown_60={last_row.get('drawdown_60', 0)*100:.1f}%",
        f"drawdown_120={last_row.get('drawdown_120', 0)*100:.1f}%",
        f"zscore_20={last_row.get('zscore_20', 0):.2f}",
        "",
        "--- Reference market context ---",
        reference_context,
        "",
        "--- Suggested capital deployment ---",
        f"Signal A = ${deployment_a:,.0f}",
        f"Signal B = ${deployment_b:,.0f}",
        f"Total (if both) = ${deployment_a + deployment_b:,.0f}",
    ])
    if chart_path:
        body_lines.append(f"\nChart attached: {chart_path}")

    email_body = "\n".join(body_lines)

    # SMS (short) — match spec: include "Signal B not triggered" / "Signal A not triggered" when only one fires
    if signal_a and signal_b:
        sms_body = (
            f"VOO Alert: Signals A+B triggered. Deploy ${total:,.0f} total. "
            "Check email for full details."
        )
    elif signal_a:
        sms_body = (
            f"VOO Alert: Signal A triggered. Deploy ${deployment_a/1000:.0f}k. "
            f"z20={z20:.1f}, dd60={dd60*100:.1f}%, m20>l120 passed. Signal B not triggered. Check email for full details."
        )
    else:
        sms_body = (
            f"VOO Alert: Signal B triggered. Deploy ${deployment_b/1000:.0f}k. "
            f"dd120={dd120*100:.1f}%. Signal A not triggered. Check email for full details."
        )

    return VooDipAlert(
        ticker=ticker,
        timestamp=timestamp,
        signal_a_triggered=signal_a,
        signal_b_triggered=signal_b,
        deployment_a=deployment_a,
        deployment_b=deployment_b,
        total_deployment=total,
        why_signal_a=why_a,
        why_signal_b=why_b,
        close=_safe_float(close),
        medium_ma_20=_safe_float(last_row.get("medium_ma_20")),
        long_ma_120=_safe_float(last_row.get("long_ma_120")),
        rolling_high_60=_safe_float(last_row.get("rolling_high_60")),
        rolling_high_120=_safe_float(last_row.get("rolling_high_120")),
        drawdown_60=_safe_float(last_row.get("drawdown_60")),
        drawdown_120=_safe_float(last_row.get("drawdown_120")),
        zscore_20=_safe_float(last_row.get("zscore_20")),
        explanation_a=expl_a if signal_a else None,
        explanation_b=expl_b if signal_b else None,
        reference_context=reference_context,
        email_subject=subject,
        email_body=email_body,
        sms_body=sms_body,
        chart_path=chart_path,
    )
