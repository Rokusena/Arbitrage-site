"""Persistence layer for bot state."""

import json
import logging
import os
from pathlib import Path

from config import DATA_DIR, STATE_FILE, BotState, DEFAULT_MIN_ARB_PERCENT

logger = logging.getLogger(__name__)


def ensure_data_dir() -> None:
    Path(DATA_DIR).mkdir(parents=True, exist_ok=True)


def load_state() -> BotState:
    ensure_data_dir()
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            state = BotState.from_dict(data)
        else:
            state = BotState()
    except Exception as e:
        logger.error(f"Error loading state: {e}")
        state = BotState()

    # Optional override (useful for debugging)
    if "MIN_ARB_PERCENT" in os.environ:
        try:
            state.min_arb_percent = float(os.environ["MIN_ARB_PERCENT"])
        except ValueError:
            state.min_arb_percent = DEFAULT_MIN_ARB_PERCENT

    return state


def save_state(state: BotState) -> bool:
    ensure_data_dir()
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state.to_dict(), f, indent=2)
        return True
    except Exception as e:
        logger.error(f"Error saving state: {e}")
        return False
