"""Kalshi adapter.

Kalshi Trade API uses header-based auth:
- KALSHI-ACCESS-KEY: API key ID
- KALSHI-ACCESS-TIMESTAMP: request timestamp in milliseconds
- KALSHI-ACCESS-SIGNATURE: RSA-PSS signature of the request

This adapter focuses on reading binary markets and converting YES/NO prices into
2-outcome `Market` objects compatible with the existing matcher/arb engine.

NBA markets on Kalshi:
- Located under Sports > Basketball > Pro Basketball (M)
- series_ticker: KXNBAM (Pro Basketball Men) or similar
- Market title format: "Brooklyn at Orlando" or "Lakers vs Celtics"

Notes:
- We use ask prices (YES_ASK / NO_ASK) when available since they represent the
  cost to buy the outcome.
- For NBA/sports markets, the title contains "Team A at Team B" format.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import os

import aiohttp
from yarl import URL

from config import KALSHI_API_KEY, KALSHI_API_SECRET, KALSHI_BASE_URL, RATE_LIMITS
from .base import BaseAdapter, Market, MarketOutcome

logger = logging.getLogger(__name__)


def _has_cryptography() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("cryptography") is not None
    except Exception:
        return False


def _parse_rfc3339(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        # Kalshi returns RFC3339 timestamps like 2025-01-01T00:00:00Z
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _parse_dollars(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


def _price_to_decimal_odds(price: Optional[float]) -> Optional[float]:
    if price is None:
        return None
    if price <= 0:
        return None
    if price >= 1:
        return 1.0
    return 1.0 / price


def _looks_like_yes_no(label: str) -> bool:
    low = (label or "").strip().lower()
    return low in {"yes", "no"}


def _parse_matchup_title(title: str) -> Optional[tuple]:
    """Parse 'Team A at Team B' or 'Team A vs Team B' from Kalshi title.
    
    Returns (team_a, team_b) or None if not a matchup.
    """
    import re
    title = (title or "").strip()
    
    # Try different separators: "at", "@", "vs", "vs."
    patterns = [
        r'^(.+?)\s+at\s+(.+?)$',
        r'^(.+?)\s*@\s*(.+?)$',
        r'^(.+?)\s+vs\.?\s+(.+?)$',
    ]
    
    for pattern in patterns:
        match = re.match(pattern, title, re.IGNORECASE)
        if match:
            team_a = match.group(1).strip()
            team_b = match.group(2).strip()
            if team_a and team_b:
                return (team_a, team_b)
    return None


# NBA-related series tickers on Kalshi (Pro Basketball)
NBA_SERIES_TICKERS = {
    "kxnbam",      # Pro Basketball (M) - main NBA
    "kxnba",       # NBA
    "nbam",        # NBA Men
    "nba",         # NBA general
    "probasketballm",
}


@dataclass
class _KalshiAuth:
    api_key_id: str
    private_key_pem: str


class KalshiClient:
    def __init__(self, base_url: str, auth: Optional[_KalshiAuth] = None):
        self.base_url = (base_url or "").rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        self._auth = auth
        self._private_key = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers={"Accept": "application/json"})
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _load_private_key(self):
        if self._private_key is not None:
            return self._private_key

        if not self._auth or not self._auth.private_key_pem:
            return None

        try:
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
        except ModuleNotFoundError as e:
            raise RuntimeError(
                "Missing dependency 'cryptography'. Install requirements and run the bot from the project venv."
            ) from e

        pem_str = self._auth.private_key_pem.strip()
        
        # Handle .env single-line format: replace literal \n with actual newlines
        if "\\n" in pem_str:
            pem_str = pem_str.replace("\\n", "\n")
        
        # If the key is base64 blob without headers, wrap it
        if not pem_str.startswith("-----BEGIN"):
            # Remove any whitespace and reassemble
            key_data = pem_str.replace(" ", "").replace("\n", "").replace("\r", "")
            # Wrap in PEM headers (try RSA first, then EC)
            pem_str = (
                "-----BEGIN PRIVATE KEY-----\n"
                + "\n".join(key_data[i:i+64] for i in range(0, len(key_data), 64))
                + "\n-----END PRIVATE KEY-----"
            )
        
        pem = pem_str.encode("utf-8")
        self._private_key = load_pem_private_key(pem, password=None)
        return self._private_key

    def _build_url(self, path: str, params: Optional[dict] = None) -> URL:
        path = "/" + (path or "").lstrip("/")
        url = URL(self.base_url + path)
        if params:
            url = url.update_query({k: v for k, v in params.items() if v is not None})
        return url

    def _sign(self, timestamp_ms: str, method: str, url: URL, body: str) -> str:
        if not self._auth or not self._auth.api_key_id:
            raise RuntimeError("Missing KALSHI_API_KEY")

        private_key = self._load_private_key()
        if private_key is None:
            raise RuntimeError("Missing Kalshi private key PEM (set KALSHI_API_SECRET)")

        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        method_u = (method or "GET").upper()
        path_with_query = url.raw_path_qs  # includes /trade-api/v2 prefix and query string
        payload = f"{timestamp_ms}{method_u}{path_with_query}{body}".encode("utf-8")

        signature = private_key.sign(
            payload,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
            hashes.SHA256(),
        )
        return base64.b64encode(signature).decode("ascii")

    async def request(self, method: str, path: str, params: Optional[dict] = None) -> dict:
        url = self._build_url(path, params=params)
        session = await self._get_session()

        headers: Dict[str, str] = {}
        body = ""

        if self._auth and self._auth.api_key_id:
            timestamp_ms = str(int(time.time() * 1000))
            headers["KALSHI-ACCESS-KEY"] = self._auth.api_key_id
            headers["KALSHI-ACCESS-TIMESTAMP"] = timestamp_ms
            headers["KALSHI-ACCESS-SIGNATURE"] = self._sign(timestamp_ms, method, url, body)

        async with session.request(method.upper(), str(url), headers=headers, timeout=20) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"Kalshi HTTP {resp.status}: {text[:500]}")
            try:
                return json.loads(text) if text else {}
            except Exception:
                return {}


class KalshiAdapter(BaseAdapter):
    def __init__(self):
        super().__init__("kalshi", RATE_LIMITS.get("kalshi", 30))

        if not _has_cryptography():
            # Avoid failing every scan cycle with noisy stack traces.
            self.enabled = False
            self.last_error = "cryptography not installed (Kalshi disabled)"
            logger.info("Kalshi adapter disabled: 'cryptography' package not installed")

        private_key_pem = (KALSHI_API_SECRET or "").strip()
        auth = None
        if (KALSHI_API_KEY or "").strip() and private_key_pem:
            auth = _KalshiAuth(api_key_id=KALSHI_API_KEY.strip(), private_key_pem=private_key_pem)

        self.client = KalshiClient(KALSHI_BASE_URL, auth=auth)

        raw_keywords = os.getenv("KALSHI_MARKET_KEYWORDS", "")
        self.keywords = [k.strip().lower() for k in (raw_keywords or "").split(",") if k.strip()]

    async def close(self):
        await self.client.close()

    def supports_live(self) -> bool:
        return False

    async def fetch_markets(self, live_only: bool = False) -> List[Market]:
        """Fetch NBA game markets from Kalshi.
        
        We specifically query the KXNBAGAME series which contains real NBA game
        winner markets like "Washington at Brooklyn Winner?"
        """
        all_markets: List[dict] = []
        cursor: Optional[str] = None

        # Fetch NBA game markets directly from the KXNBAGAME series
        max_pages = 5
        limit = 200

        for _ in range(max_pages):
            params = {
                "series_ticker": "KXNBAGAME",  # Real NBA game winner markets
                "status": "open",
                "limit": limit,
                "cursor": cursor,
            }
            try:
                data = await self.client.request("GET", "/markets", params=params)
                batch = data.get("markets") or []
                if isinstance(batch, list):
                    all_markets.extend([m for m in batch if isinstance(m, dict)])
                cursor = data.get("cursor") or ""
                if not cursor:
                    break
            except Exception as e:
                logger.error(f"Kalshi: Error fetching KXNBAGAME markets: {e}")
                break

        logger.info(f"Kalshi: fetched {len(all_markets)} NBA game markets from KXNBAGAME series")

        # Parse all markets from the KXNBAGAME series
        parsed: List[Market] = []
        for raw in all_markets:
            m = self._parse_market(raw)
            if m:
                if self.keywords:
                    blob = f"{m.event_name} {m.team_a} {m.team_b}".lower()
                    if not any(k in blob for k in self.keywords):
                        continue
                parsed.append(m)

        logger.info(f"Kalshi: parsed {len(parsed)} NBA matchup markets")
        return parsed

    def _parse_market(self, raw: dict) -> Optional[Market]:
        """Parse a Kalshi NBA game market.
        
        Market format: ticker like KXNBAGAME-26FEB06BKNORL-BKN
        The title is like "Brooklyn at Orlando Winner?" and the ticker suffix (-BKN or -ORL)
        indicates which team this specific market is for (YES = that team wins).
        
        For arbitrage, we need to pair up the two markets for the same game.
        """
        try:
            if (raw.get("market_type") or "").lower() != "binary":
                return None

            ticker = (raw.get("ticker") or "").strip()
            if not ticker:
                return None

            # Parse the ticker to get game info
            # Format: KXNBAGAME-26FEB06BKNORL-BKN
            # The middle part (26FEB06BKNORL) is the game identifier
            # The last part (BKN) is the team this market is for
            parts = ticker.split("-")
            if len(parts) < 3:
                return None
            
            game_id = parts[1]  # e.g., "26FEB06BKNORL"
            team_code = parts[2]  # e.g., "BKN"

            # Parse title for matchup: "Brooklyn at Orlando Winner?"
            title = (raw.get("title") or "").strip()
            # Remove "Winner?" suffix
            title_clean = title.replace(" Winner?", "").replace(" winner?", "").strip()
            matchup = _parse_matchup_title(title_clean)
            
            if not matchup:
                logger.debug(f"Kalshi: Could not parse matchup from title '{title}'")
                return None
            
            team_a, team_b = matchup  # e.g., ("Brooklyn", "Orlando")

            # Get prices
            yes_ask = _parse_dollars(raw.get("yes_ask_dollars"))
            no_ask = _parse_dollars(raw.get("no_ask_dollars"))

            # Fallback to bids
            if yes_ask is None:
                yes_ask = _parse_dollars(raw.get("yes_bid_dollars"))
            if no_ask is None:
                no_ask = _parse_dollars(raw.get("no_bid_dollars"))

            odds_yes = _price_to_decimal_odds(yes_ask)
            if not odds_yes:
                return None

            # Parse times
            open_time = _parse_rfc3339(raw.get("open_time"))
            close_time = _parse_rfc3339(raw.get("close_time"))
            start_time = close_time or open_time or datetime.now(timezone.utc)

            event_ticker = (raw.get("event_ticker") or "").strip()
            # Kalshi URL format: https://kalshi.com/markets/{series}/{slug}/{event_ticker}
            # For NBA games: https://kalshi.com/markets/kxnbagame/professional-basketball-game/{event_ticker}
            # Note: Use event_ticker (without team suffix), not the full market ticker
            market_url = f"https://kalshi.com/markets/kxnbagame/professional-basketball-game/{event_ticker.lower()}"

            # The YES side of this market is betting on team_code winning
            # We use the parsed team names and indicate which one this market is for
            return Market(
                team_a=team_a,  # Away team (from "X at Y" format)
                team_b=team_b,  # Home team
                event_name=event_ticker or f"NBA: {team_a} at {team_b}",
                start_time=start_time,
                is_live=False,
                market_type="match_winner",
                source="kalshi",
                outcome_a=MarketOutcome(
                    team_name=team_a,
                    decimal_odds=float(odds_yes) if team_code.upper() in team_a.upper()[:4] else 0.0,
                    source="kalshi",
                    url=market_url,
                    raw_data={"ask": yes_ask, "team_code": team_code, "game_id": game_id},
                ),
                outcome_b=MarketOutcome(
                    team_name=team_b,
                    decimal_odds=float(odds_yes) if team_code.upper() in team_b.upper()[:4] else 0.0,
                    source="kalshi",
                    url=market_url,
                    raw_data={"ask": yes_ask, "team_code": team_code, "game_id": game_id},
                ),
                raw_data=raw,
            )
        except Exception as e:
            logger.debug(f"Failed to parse Kalshi market: {e}")
            return None
