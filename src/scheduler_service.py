from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Dict

import pytz
from apscheduler.schedulers.background import BackgroundScheduler

from .utils import get_timezone, is_market_open

logger = logging.getLogger("etf_pullback_alert.scheduler")


class SchedulerService:
    """Wrap APScheduler to run periodic scans with optional market-hours filter."""

    def __init__(self, cfg: Dict, scan_func: Callable[[], None]) -> None:
        self.cfg = cfg
        self.scan_func = scan_func
        self.scheduler = BackgroundScheduler(timezone=get_timezone(cfg["app"]["timezone"]))

    def _job_wrapper(self) -> None:
        now = datetime.now(tz=get_timezone(self.cfg["app"]["timezone"]))
        mh_cfg = self.cfg["market_hours"]
        if mh_cfg.get("enabled", False):
            if not is_market_open(
                now,
                mh_cfg["market_open"],
                mh_cfg["market_close"],
                mh_cfg["trading_days"],
            ):
                logger.info("Outside market hours; skipping scan at %s", now)
                return
        self.scan_func()

    def start(self) -> None:
        interval = int(self.cfg["app"]["polling_interval_minutes"])
        self.scheduler.add_job(
            self._job_wrapper,
            "interval",
            minutes=interval,
            id="etf_pullback_scan",
            replace_existing=True,
        )
        self.scheduler.start()
        logger.info("Scheduler started with interval=%d minutes", interval)

    def shutdown(self) -> None:
        self.scheduler.shutdown()

