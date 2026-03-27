from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, Optional

from .utils import ensure_dir, load_json, save_json

logger = logging.getLogger("etf_pullback_alert.state_store")

# Default path for Signal A/B persistent state (VOO live path)
DEFAULT_SIGNAL_STATE_PATH = "data/signal_state.json"

# Full document stored in signal_state.json (Signal B keys match evaluate_live_signal_b_set2)
DEFAULT_SIGNAL_STATE: Dict[str, Any] = {
    "last_signal_a_date": None,
    "last_signal_b_date": None,
    "last_signal_b_price": None,
    "last_crossed_bucket": None,
}

SIGNAL_B_KEYS = ("last_signal_b_price", "last_crossed_bucket", "last_signal_b_date")


class StateStore:
    """Persist last alert times per ticker+level in a JSON file."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._state: Dict[str, str] = load_json(path)

    def get_last_alert_time(self, key: str) -> Optional[datetime]:
        value = self._state.get(key)
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except Exception:
            logger.warning("Invalid datetime in state for %s: %s", key, value)
            return None

    def update_alert_time(self, key: str, ts: datetime) -> None:
        self._state[key] = ts.isoformat()
        save_json(self.path, self._state)


def _merge_and_normalize_signal_state(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Merge file contents with defaults; normalize types for Signal B fields."""
    out: Dict[str, Any] = {**DEFAULT_SIGNAL_STATE}
    for k in DEFAULT_SIGNAL_STATE:
        if k in raw:
            out[k] = raw[k]

    if out["last_signal_b_price"] is not None:
        try:
            out["last_signal_b_price"] = float(out["last_signal_b_price"])
        except (TypeError, ValueError):
            out["last_signal_b_price"] = None
    if out["last_crossed_bucket"] is not None:
        try:
            out["last_crossed_bucket"] = float(out["last_crossed_bucket"])
        except (TypeError, ValueError):
            out["last_crossed_bucket"] = None

    if out["last_signal_a_date"] is not None and not isinstance(out["last_signal_a_date"], str):
        out["last_signal_a_date"] = str(out["last_signal_a_date"])
    if out["last_signal_b_date"] is not None and not isinstance(out["last_signal_b_date"], str):
        out["last_signal_b_date"] = str(out["last_signal_b_date"])

    return out


def _write_signal_state_file(path: str, data: Dict[str, Any]) -> None:
    """Pretty-print JSON for signal_state.json."""
    parent = path.rsplit("/", 1)[0] if "/" in path else "data"
    ensure_dir(parent)
    ordered = {k: data.get(k) for k in DEFAULT_SIGNAL_STATE}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ordered, f, indent=2, sort_keys=True)
        f.write("\n")


def load_signal_state(path: str = DEFAULT_SIGNAL_STATE_PATH) -> Dict[str, Any]:
    """
    Load full signal state from JSON. If missing, create with defaults.
    If corrupt or unreadable, use defaults and log a warning (file is overwritten on next save).
    """
    if not os.path.exists(path):
        state = {**DEFAULT_SIGNAL_STATE}
        _write_signal_state_file(path, state)
        logger.info('Loaded signal state: %s', json.dumps(state, sort_keys=True))
        logger.info("Saved signal state to %s", path)
        return state

    try:
        raw = load_json(path)
        if not isinstance(raw, dict):
            raise ValueError("root must be an object")
        state = _merge_and_normalize_signal_state(raw)
    except Exception as exc:
        logger.warning("signal_state.json missing or corrupt (%s); using defaults", exc)
        state = {**DEFAULT_SIGNAL_STATE}

    logger.info('Loaded signal state: %s', json.dumps(state, sort_keys=True))
    return state


def save_signal_state(state: Dict[str, Any], path: str = DEFAULT_SIGNAL_STATE_PATH) -> None:
    """Persist full signal state with pretty-printed JSON."""
    to_save = _merge_and_normalize_signal_state(state)
    _write_signal_state_file(path, to_save)
    logger.info("Saved signal state to %s", path)


def signal_b_subset(full_state: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the dict expected by evaluate_live_signal_b_set2."""
    return {
        "last_signal_b_price": full_state.get("last_signal_b_price"),
        "last_crossed_bucket": full_state.get("last_crossed_bucket"),
        "last_signal_b_date": full_state.get("last_signal_b_date"),
    }


def merge_signal_b_into_full(full_state: Dict[str, Any], new_b: Dict[str, Any]) -> None:
    """Apply Signal B engine output to full state (in place)."""
    for k in SIGNAL_B_KEYS:
        full_state[k] = new_b.get(k)


def load_signal_b_state(path: str = DEFAULT_SIGNAL_STATE_PATH) -> Dict[str, Any]:
    """Load Signal B (Set 2) slice; prefer load_signal_state + signal_b_subset in new code."""
    full = load_signal_state(path)
    return signal_b_subset(full)


def save_signal_b_state(state: Dict[str, Any], path: str = DEFAULT_SIGNAL_STATE_PATH) -> None:
    """Merge Signal B keys into file and save (preserves last_signal_a_date)."""
    if not os.path.exists(path):
        full: Dict[str, Any] = {**DEFAULT_SIGNAL_STATE}
    else:
        try:
            raw = load_json(path)
            if not isinstance(raw, dict):
                raise ValueError("root must be an object")
            full = _merge_and_normalize_signal_state(raw)
        except Exception:
            full = {**DEFAULT_SIGNAL_STATE}
    merge_signal_b_into_full(full, state)
    save_signal_state(full, path)
