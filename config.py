"""Configuration settings for the CS2 Arbitrage Bot."""

import os
import re
from dataclasses import dataclass, field
from typing import Optional


def _get_env_first(*names: str) -> str:
    """Return the first non-empty env var value from a list of names."""
    for n in names:
        v = os.environ.get(n)
        if v is not None and str(v).strip():
            return str(v)
    return ""

# Load from environment variables
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
DISCORD_GUILD_ID = int(os.getenv("DISCORD_GUILD_ID", "0") or "0")
KALSHI_API_KEY = os.getenv("KALSHI_API_KEY", "")

# Kalshi private key: try file first, then env var
_kalshi_key_file = os.path.join(os.path.dirname(__file__), "kalshi_private_key.pem")
if os.path.exists(_kalshi_key_file):
    with open(_kalshi_key_file, "r", encoding="utf-8") as f:
        KALSHI_API_SECRET = f.read().strip()
else:
    KALSHI_API_SECRET = _get_env_first(
        "KALSHI_API_SECRET",
        "KALSHI_API_PRIVATE_KEY",
        "KALSHI_API_PrivateKey",
        "KALSHI_PRIVATE_KEY",
        "KALSHI_PRIVATE_KEY_PEM",
    )
POLYMARKET_API_KEY = os.getenv("POLYMARKET_API_KEY", "")
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "")  # the-odds-api.com

# Bot settings
DEFAULT_MIN_ARB_PERCENT = float(os.getenv("MIN_ARB_PERCENT", "-5"))
SCAN_INTERVAL_SECONDS = 10
MESSAGE_EXPIRE_TIMEOUT = 60  # seconds to keep message alive while arb exists
NO_ARB_TIMEOUT = 30  # seconds before marking as EXPIRED
MESSAGE_COOLDOWN = 60  # don't create new messages for same market within this time

# Arb/NBA scan settings
ARB_WINDOW_HOURS = int(os.getenv("ARB_WINDOW_HOURS", "48") or "48")

# Bot mode
# - polymarket_live: post Polymarket odds for live matches (no arb needed)
# - polymarket_live_split: post Polymarket LIVE odds for CS2 + NBA into separate channels
# - arb: full arbitrage scanner (requires at least two sources)
BOT_MODE = (os.getenv("BOT_MODE", "polymarket_live") or "polymarket_live").strip().lower()

# Polymarket live odds mode settings
MAX_POLYMARKET_LIVE_ALERTS = int(os.getenv("MAX_POLYMARKET_LIVE_ALERTS", "10"))

# Polymarket live split mode (two different Discord channels)
POLYMARKET_CS2_CHANNEL_ID = int(os.getenv("POLYMARKET_CS2_CHANNEL_ID", "0") or "0")
POLYMARKET_NBA_CHANNEL_ID = int(os.getenv("POLYMARKET_NBA_CHANNEL_ID", "0") or "0")

# Polymarket Gamma tag IDs
# CS2 tag is known and stable.
POLYMARKET_CS2_TAG_ID = (os.getenv("POLYMARKET_CS2_TAG_ID", "100780") or "100780").strip()
# NBA tag can be provided; if empty, the bot will attempt to auto-discover it via Gamma /tags.
POLYMARKET_NBA_TAG_ID = (os.getenv("POLYMARKET_NBA_TAG_ID", "") or "").strip()

# Source filtering
# Comma-separated allowlist. If set to an empty string, filtering is disabled.
# Default is "allow all".
DEFAULT_ALLOWED_SOURCES = ""
_ALLOWED_SOURCES_RAW = os.environ.get("ALLOWED_SOURCES")
if _ALLOWED_SOURCES_RAW is None:
    _ALLOWED_SOURCES_RAW = DEFAULT_ALLOWED_SOURCES


def normalize_source_name(value: str) -> str:
    """Normalize a sportsbook/source name for allowlist matching."""
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


# Comparison mode helper: lock arbs to Polymarket vs a single other provider.
# Example: ONLY_POLYMARKET_VS=kalshi
ONLY_POLYMARKET_VS = normalize_source_name(os.getenv("ONLY_POLYMARKET_VS", ""))


def parse_allowed_sources(value: str) -> set[str]:
    normalized: set[str] = set()
    for part in (value or "").split(","):
        norm = normalize_source_name(part.strip())
        if norm:
            normalized.add(norm)
    return normalized


SOURCE_FILTER_ENABLED = bool(_ALLOWED_SOURCES_RAW and _ALLOWED_SOURCES_RAW.strip())
ALLOWED_SOURCES = parse_allowed_sources(_ALLOWED_SOURCES_RAW) if SOURCE_FILTER_ENABLED else set()

# Comparison mode
# When enabled, only consider arbitrage pairs where one leg is Polymarket and the other leg
# is from the Odds API (any bookmaker).
ONLY_POLYMARKET_VS_ODDS_API = os.getenv("ONLY_POLYMARKET_VS_ODDS_API", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# Rate limiting (requests per minute)
RATE_LIMITS = {
    "kalshi": 30,
    "polymarket": 60,
    "odds_api": 10,  # the-odds-api free tier is limited
    "csgo500": 30,
    "stake": 30,
    "csgoempire": 30,
}

# Data paths
DATA_DIR = "data"
STATE_FILE = f"{DATA_DIR}/state.json"
BLACKLIST_FILE = f"{DATA_DIR}/blacklist.json"

# Adapter URLs
KALSHI_BASE_URL = (os.getenv("KALSHI_BASE_URL", "https://api.elections.kalshi.com/trade-api/v2") or "").strip()
POLYMARKET_BASE_URL = "https://clob.polymarket.com"
ODDS_API_BASE_URL = "https://api.the-odds-api.com/v4"

# CS2 identifiers for different sources
CS2_IDENTIFIERS = {
    "odds_api": "counterstrike_2",
    "kalshi": "cs2",
    "polymarket": "counter-strike",
}


@dataclass
class BotState:
    """Runtime state for the bot."""
    scanning: bool = False
    live_mode: bool = False
    arb_enabled: bool = False
    arb_window_hours: int = ARB_WINDOW_HOURS
    min_arb_percent: float = DEFAULT_MIN_ARB_PERCENT
    max_stake: Optional[float] = None
    # Polymarket split-channel routing (settable via slash commands)
    polymarket_cs2_channel_id: int = 0
    polymarket_nba_channel_id: int = 0
    # Whether Polymarket scan should include only live markets (True) or all markets (False)
    polymarket_live_only: bool = False
    balances: dict = field(default_factory=dict)
    last_updates: dict = field(default_factory=dict)  # adapter -> timestamp
    
    def to_dict(self) -> dict:
        return {
            "scanning": self.scanning,
            "live_mode": self.live_mode,
            "arb_enabled": self.arb_enabled,
            "arb_window_hours": self.arb_window_hours,
            "min_arb_percent": self.min_arb_percent,
            "max_stake": self.max_stake,
            "polymarket_cs2_channel_id": self.polymarket_cs2_channel_id,
            "polymarket_nba_channel_id": self.polymarket_nba_channel_id,
            "polymarket_live_only": self.polymarket_live_only,
            "balances": self.balances,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "BotState":
        return cls(
            scanning=data.get("scanning", False),
            live_mode=data.get("live_mode", False),
            arb_enabled=bool(data.get("arb_enabled", False)),
            arb_window_hours=int(data.get("arb_window_hours", ARB_WINDOW_HOURS) or ARB_WINDOW_HOURS),
            min_arb_percent=data.get("min_arb_percent", DEFAULT_MIN_ARB_PERCENT),
            max_stake=data.get("max_stake"),
            polymarket_cs2_channel_id=int(data.get("polymarket_cs2_channel_id", 0) or 0),
            polymarket_nba_channel_id=int(data.get("polymarket_nba_channel_id", 0) or 0),
            polymarket_live_only=bool(data.get("polymarket_live_only", False)),
            balances=data.get("balances", {}),
        )
