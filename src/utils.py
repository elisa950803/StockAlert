from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from datetime import datetime, time
from functools import wraps
from typing import Any, Callable, Dict, Iterable, Optional

import pytz
import yaml


Logger = logging.Logger


def load_yaml_config(path: str) -> Dict[str, Any]:
    """Load YAML configuration file."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def setup_logging(level: str) -> Logger:
    """Configure root logger."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    )
    return logging.getLogger("etf_pullback_alert")


def get_timezone(tz_name: str) -> pytz.timezone:
    """Return pytz timezone with fallback to UTC."""
    try:
        return pytz.timezone(tz_name)
    except Exception:
        return pytz.UTC


def is_market_open(
    now: datetime,
    market_open: str,
    market_close: str,
    trading_days: Iterable[int],
) -> bool:
    """Check if current time is within configured market hours."""
    if now.weekday() not in trading_days:
        return False

    open_h, open_m = [int(x) for x in market_open.split(":")]
    close_h, close_m = [int(x) for x in market_close.split(":")]
    open_t = time(open_h, open_m)
    close_t = time(close_h, close_m)
    return open_t <= now.time() <= close_t


def ensure_dir(path: str) -> None:
    """Create directory if it doesn't exist."""
    os.makedirs(path, exist_ok=True)


def retry(
    exceptions: tuple[type[BaseException], ...],
    tries: int = 3,
    logger: Optional[Logger] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Simple retry decorator with fixed number of attempts."""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: Optional[BaseException] = None
            for attempt in range(1, tries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:  # type: ignore[misc]
                    last_exc = exc
                    if logger:
                        logger.warning(
                            "Error in %s (attempt %d/%d): %s",
                            func.__name__,
                            attempt,
                            tries,
                            exc,
                        )
            if last_exc:
                raise last_exc
            return None

        return wrapper

    return decorator


def dataclass_to_clean_dict(obj: Any) -> Dict[str, Any]:
    """Convert dataclass to dict, dropping None values."""
    raw = asdict(obj)
    return {k: v for k, v in raw.items() if v is not None}


def save_json(path: str, data: Dict[str, Any]) -> None:
    """Save dictionary as JSON."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True, default=str)


def load_json(path: str) -> Dict[str, Any]:
    """Load JSON file or return empty dict if missing."""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

