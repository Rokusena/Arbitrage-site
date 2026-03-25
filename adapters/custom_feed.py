"""Custom feed adapter utilities.

These adapters are used for sportsbooks that don't offer stable public odds APIs.
You can point an adapter at a JSON URL or a local JSON file.

Expected JSON formats (either is accepted):

1) List of matches:
[
  {
    "team_a": "Team A",
    "team_b": "Team B",
    "event_name": "Tournament name (optional)",
    "start_time": "2026-02-03T18:00:00Z",
    "is_live": false,
    "odds_a": 2.05,
    "odds_b": 1.92,
    "url": "https://example.com/match/123"
  }
]

2) Object with "matches" key:
{ "matches": [ ... ] }

Optional per-leg URLs:
- url_a, url_b (if omitted, url is used for both)

Notes:
- Only 2-outcome match winner markets are supported.
- Odds must be decimal odds (e.g. 2.10).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import aiohttp

from .base import BaseAdapter, Market, MarketOutcome

logger = logging.getLogger(__name__)


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        if isinstance(value, str):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except Exception:
        return None
    return None


def _coerce_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


@dataclass
class FeedConfig:
    env_url: str
    env_file: str
    default_event_name: str


class CustomFeedAdapter(BaseAdapter):
    """Adapter that loads match odds from a JSON feed (URL or file)."""

    def __init__(
        self,
        adapter_key: str,
        display_name: str,
        feed: FeedConfig,
        rate_limit: int = 30,
    ):
        super().__init__(adapter_key, rate_limit)
        self.display_name = display_name
        self.feed = feed
        self._session: Optional[aiohttp.ClientSession] = None

    def supports_live(self) -> bool:
        return True

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers={"Accept": "application/json"})
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def _load_feed_json(self) -> Any:
        url = os.getenv(self.feed.env_url, "").strip()
        file_path = os.getenv(self.feed.env_file, "").strip()

        if url:
            session = await self._get_session()
            async with session.get(url, timeout=20) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Feed HTTP {resp.status} for {url}")
                return await resp.json()

        if file_path:
            with open(file_path, "r", encoding="utf-8") as f:
                return json.load(f)

        # No config provided
        return None

    def _iter_matches(self, payload: Any) -> List[Dict[str, Any]]:
        if payload is None:
            return []
        if isinstance(payload, list):
            return [x for x in payload if isinstance(x, dict)]
        if isinstance(payload, dict):
            matches = payload.get("matches")
            if isinstance(matches, list):
                return [x for x in matches if isinstance(x, dict)]
        return []

    def _parse_match(self, item: Dict[str, Any]) -> Optional[Market]:
        team_a = (item.get("team_a") or item.get("home") or "").strip()
        team_b = (item.get("team_b") or item.get("away") or "").strip()
        if not team_a or not team_b:
            return None

        odds_a = _coerce_float(item.get("odds_a") or item.get("price_a"))
        odds_b = _coerce_float(item.get("odds_b") or item.get("price_b"))
        if not odds_a or not odds_b:
            return None
        if odds_a <= 1 or odds_b <= 1:
            return None

        start_time = _parse_iso_datetime(item.get("start_time") or item.get("commence_time"))
        if not start_time:
            start_time = datetime.now(timezone.utc)

        is_live = bool(item.get("is_live")) if "is_live" in item else (start_time <= datetime.now(timezone.utc))

        event_name = (item.get("event_name") or item.get("event") or self.feed.default_event_name).strip()

        url = (item.get("url") or "").strip() or "https://www.google.com/search?q=" + self.display_name + "+cs2+betting"
        url_a = (item.get("url_a") or url).strip()
        url_b = (item.get("url_b") or url).strip()

        return Market(
            team_a=team_a,
            team_b=team_b,
            event_name=event_name,
            start_time=start_time,
            is_live=is_live,
            market_type="match_winner",
            source=self.name,
            outcome_a=MarketOutcome(
                team_name=team_a,
                decimal_odds=float(odds_a),
                source=self.display_name,
                url=url_a,
                raw_data=item,
            ),
            outcome_b=MarketOutcome(
                team_name=team_b,
                decimal_odds=float(odds_b),
                source=self.display_name,
                url=url_b,
                raw_data=item,
            ),
            raw_data=item,
        )

    async def fetch_markets(self, live_only: bool = False) -> List[Market]:
        payload = await self._load_feed_json()
        if payload is None:
            # Keep quiet to avoid log spam: many users won't configure these.
            logger.debug(f"[{self.name}] No feed configured ({self.feed.env_url} or {self.feed.env_file})")
            return []

        markets: List[Market] = []
        for item in self._iter_matches(payload):
            market = self._parse_match(item)
            if not market:
                continue
            if live_only and not market.is_live:
                continue
            markets.append(market)

        return markets
