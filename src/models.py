from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional


@dataclass
class AppConfig:
    polling_interval_minutes: int
    timezone: str
    log_level: str
    state_file: str
    history_period: str
    history_interval: str
    cooldown_hours: int
    dry_run: bool = True


@dataclass
class TrendConfig:
    short_ma_window: int
    medium_ma_window: int
    long_ma_window: int
    high_lookback_window: int
    volatility_window: Optional[int] = None


@dataclass
class UptrendFilterConfig:
    enabled: bool = True
    require_short_above_medium: bool = True
    require_medium_above_long: bool = True
    require_price_above_long: bool = True
    require_positive_long_slope: bool = False
    long_slope_lookback: int = 5


@dataclass
class AlertLevelConfig:
    enabled: bool
    drawdown_threshold_pct: float
    require_price_below_short_ma: bool
    require_price_below_medium_ma: bool
    require_zscore_below: Optional[float]
    require_volatility_adjusted_drawdown: bool
    volatility_multiplier: Optional[float]
    priority: int


@dataclass
class NotificationChannelConfig:
    enabled: bool


@dataclass
class EmailConfig(NotificationChannelConfig):
    smtp_host: str = ""
    smtp_port: int = 587
    username: str = ""
    password: str = ""
    from_email: str = ""
    to_email: str = ""


@dataclass
class TelegramConfig(NotificationChannelConfig):
    bot_token: str = ""
    chat_id: str = ""


@dataclass
class WebhookConfig(NotificationChannelConfig):
    url: str = ""
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class NotificationsConfig:
    console: NotificationChannelConfig
    email: EmailConfig
    telegram: TelegramConfig
    webhook: WebhookConfig


@dataclass
class MarketHoursConfig:
    enabled: bool
    market_open: str
    market_close: str
    trading_days: List[int]


@dataclass
class LiveAlertChartConfig:
    enabled: bool
    lookback_days: int
    include_short_ma: bool
    include_medium_ma: bool
    include_long_ma: bool
    include_recent_high: bool
    image_format: str
    output_dir: str
    attach_chart_to_email_if_possible: bool
    send_chart_url_or_path_for_telegram_and_webhook: bool
    annotate_trigger_bar: bool


@dataclass
class ParameterSweepConfig:
    enabled: bool
    short_ma_window_values: List[int]
    medium_ma_window_values: List[int]
    long_ma_window_values: List[int]
    high_lookback_window_values: List[int]
    drawdown_threshold_values: List[float]
    zscore_threshold_values: List[float]
    max_combinations: int
    ranking_metric: str


@dataclass
class BacktestConfig:
    enabled: bool
    start_date: str
    end_date: str
    initial_capital: float
    output_dir: str
    save_csv: bool
    save_signal_table: bool
    generate_charts: bool
    include_moving_averages_on_chart: bool
    include_recent_high_on_chart: bool
    chart_format: str
    benchmark_ticker: Optional[str] = None
    cooldown_bars_override: Optional[int] = None
    parameter_sweep: ParameterSweepConfig | None = None


@dataclass
class RootConfig:
    app: AppConfig
    watchlist: Dict[str, List[str]]
    trend: TrendConfig
    uptrend_filter: UptrendFilterConfig
    alerts: Dict[str, Dict[str, AlertLevelConfig]]
    notifications: NotificationsConfig
    market_hours: MarketHoursConfig
    live_alert_chart: LiveAlertChartConfig
    backtest: BacktestConfig


@dataclass
class AlertEvent:
    ticker: str
    alert_level: str
    timestamp: datetime
    close: float
    short_ma: float
    medium_ma: float
    long_ma: float
    recent_high: float
    drawdown_pct: float
    zscore: Optional[float]
    long_ma_slope: Optional[float]
    uptrend_conditions_passed: Dict[str, bool]
    pullback_conditions_passed: Dict[str, bool]
    explanation: str
    cooldown_active: bool
    chart_path: Optional[str]


@dataclass
class HeartbeatAlert:
    """Heartbeat email only (no SMS). Used when no signal triggers and heartbeat is enabled."""

    ticker: str
    email_subject: str
    email_body: str


@dataclass
class VooDipAlert:
    """Live VOO dip alert: Signal A and/or B triggered with deployment amounts."""

    ticker: str
    timestamp: datetime
    signal_a_triggered: bool
    signal_b_triggered: bool
    deployment_a: float
    deployment_b: float
    total_deployment: float
    # Trigger details for reporting
    why_signal_a: str
    why_signal_b: str
    # Current bar metrics (for email body)
    close: float
    medium_ma_20: float
    long_ma_120: float
    rolling_high_60: float
    rolling_high_120: float
    drawdown_60: float
    drawdown_120: float
    zscore_20: float
    # Plain-English explanation(s)
    explanation_a: Optional[str]
    explanation_b: Optional[str]
    # Reference market context (60d / 120d summary text)
    reference_context: str
    # Preformatted for notifiers
    email_subject: str
    email_body: str
    sms_body: str
    chart_path: Optional[str]

