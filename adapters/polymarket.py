"""\
Polymarket adapter for fetching CS2 prediction market data.

For market discovery we use Polymarket's public Gamma API (no trading auth).
Prices are probabilities in [0, 1] which convert to decimal odds as 1 / price.
"""

import asyncio
import json
import logging
import re
import os
from datetime import datetime, timezone
from typing import List, Optional, Tuple

import aiohttp

from .base import BaseAdapter, Market, MarketOutcome
from config import RATE_LIMITS, POLYMARKET_CS2_TAG_ID

logger = logging.getLogger(__name__)


class PolymarketAdapter(BaseAdapter):
    """
    Adapter for Polymarket prediction markets.
    
    Polymarket prices are 0-1 (probability).
    Price of 0.65 = 1.538 decimal odds (1/0.65)
    """
    
    def __init__(self):
        super().__init__("polymarket", RATE_LIMITS.get("polymarket", 60))
        # Gamma API is the most stable for reading markets.
        self.base_url = "https://gamma-api.polymarket.com"
        self._session: Optional[aiohttp.ClientSession] = None
    
    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers={"Accept": "application/json"})
        return self._session
    
    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
    
    def supports_live(self) -> bool:
        # We infer "live" from timestamps (started and not ended / not too old).
        return True
    
    def _price_to_decimal_odds(self, price: float) -> float:
        """Convert Polymarket price (probability) to decimal odds."""
        if price <= 0:
            return float('inf')
        if price >= 1:
            return 1.0
        return 1 / price

    def _parse_iso_datetime(self, value) -> Optional[datetime]:
        if not value:
            return None
        try:
            if isinstance(value, str):
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            if isinstance(value, (int, float)):
                return datetime.fromtimestamp(value, tz=timezone.utc)
        except Exception:
            return None
        return None

    def _is_match_winner_market(self, market: dict, outcome_a: str, outcome_b: str) -> bool:
        question = (market.get("question") or "")
        slug = (market.get("slug") or "").lower()
        combined = f"{question} {slug}".lower()

        # Must be a real 2-sided market (not Yes/No)
        oa = (outcome_a or "").strip().lower()
        ob = (outcome_b or "").strip().lower()
        if {oa, ob} == {"yes", "no"}:
            return False

        # Exclude totals / over-under and common derivatives.
        if "o/u" in combined or "over under" in combined or "over/under" in combined:
            return False
        if oa.startswith("over") or oa.startswith("under") or ob.startswith("over") or ob.startswith("under"):
            return False

        # Exclude map-specific markets and derivatives.
        if "map handicap" in combined:
            return False
        if re.search(r"\bmap\s*[1-9]\b", combined):
            return False
        if "map 1 winner" in combined or "map 2 winner" in combined or "map 3 winner" in combined:
            return False
        if " - map " in combined:
            return False
        if slug.endswith("-game1") or slug.endswith("-game2") or slug.endswith("-game3"):
            return False
        if "map-handicap" in slug:
            return False

        # We want matchups.
        # NBA (and some other tags) commonly use "X at Y" or "X @ Y".
        if (
            " vs " not in combined
            and " vs." not in combined
            and " at " not in combined
            and " @ " not in combined
        ):
            return False

        return True

    def _extract_tags(self, market: dict) -> List[str]:
        tags = market.get("tags") or market.get("tag") or []
        normalized: List[str] = []
        if isinstance(tags, list):
            for t in tags:
                if isinstance(t, str):
                    normalized.append(t.lower())
                elif isinstance(t, dict):
                    # Gamma tags often look like {"id":..., "label":...}
                    label = t.get("label") or t.get("name")
                    if isinstance(label, str):
                        normalized.append(label.lower())
        elif isinstance(tags, str):
            normalized.append(tags.lower())
        return normalized

    def _extract_outcomes_and_prices(self, market: dict) -> Optional[Tuple[Tuple[str, str], Tuple[float, float]]]:
        """Try to extract two outcome names and two prices from various Gamma formats."""
        # Outcome names
        outcome_names: List[str] = []

        raw_outcomes = market.get("outcomes")
        if isinstance(raw_outcomes, str):
            try:
                parsed = json.loads(raw_outcomes)
                raw_outcomes = parsed
            except Exception:
                raw_outcomes = None

        if isinstance(raw_outcomes, list):
            for o in raw_outcomes:
                if isinstance(o, str):
                    outcome_names.append(o.strip())
                elif isinstance(o, dict):
                    title = o.get("title") or o.get("name")
                    if isinstance(title, str):
                        outcome_names.append(title.strip())

        # Some Gamma markets have outcome titles in separate fields
        if len(outcome_names) != 2:
            alt = market.get("outcomeTitles") or market.get("outcome_titles")
            if isinstance(alt, str):
                try:
                    alt = json.loads(alt)
                except Exception:
                    alt = None
            if isinstance(alt, list):
                outcome_names = [str(x).strip() for x in alt if str(x).strip()]

        if len(outcome_names) != 2:
            return None

        # Prices (probabilities)
        raw_prices = (
            market.get("outcomePrices")
            or market.get("outcome_prices")
            or market.get("prices")
            or market.get("price")
        )

        if isinstance(raw_prices, str):
            try:
                raw_prices = json.loads(raw_prices)
            except Exception:
                raw_prices = None

        prices: List[float] = []
        if isinstance(raw_prices, list):
            for p in raw_prices:
                try:
                    prices.append(float(p))
                except Exception:
                    continue
        elif isinstance(raw_prices, dict):
            # Sometimes keyed by outcome
            for k in outcome_names:
                try:
                    prices.append(float(raw_prices.get(k)))
                except Exception:
                    pass

        if len(prices) != 2:
            # Fallback to per-outcome embedded prices (rare)
            if isinstance(raw_outcomes, list) and len(raw_outcomes) == 2:
                for o in raw_outcomes:
                    if isinstance(o, dict) and "price" in o:
                        try:
                            prices.append(float(o.get("price")))
                        except Exception:
                            continue

        if len(prices) != 2:
            return None

        return (outcome_names[0], outcome_names[1]), (prices[0], prices[1])
    
    def _parse_market(self, market: dict, sport: str = "cs2") -> Optional[Market]:
        """Parse a Polymarket market into our Market format."""
        try:
            sport_key = (sport or "").strip().lower() or "cs2"

            # For CS2 we do keyword gating to avoid noise.
            question = (market.get("question") or "").lower()
            description = (market.get("description") or "").lower()
            group = (market.get("groupItemTitle") or market.get("groupTitle") or "").lower()
            tags = self._extract_tags(market)

            cs2_keywords = [
                "cs2",
                "counter-strike",
                "counter strike",
                "counter strike 2",
                "csgo",
                "esports",
            ]

            combined = f"{question} {description} {group} {' '.join(tags)}"

            if sport_key == "cs2":
                if not any(kw in combined for kw in cs2_keywords):
                    return None

                # Skip map winner / series props
                if "map" in combined:
                    if re.search(r"\bmap\s*[1-5]\b", combined) or "map winner" in combined:
                        return None
            
            extracted = self._extract_outcomes_and_prices(market)
            if not extracted:
                # Try to extract from question if outcomes not in expected format
                teams = self._extract_teams(market.get("question", ""))
                if not teams:
                    return None
                team_a, team_b = teams
                return None

            (team_a, team_b), (price_a, price_b) = extracted

            if not self._is_match_winner_market(market, team_a, team_b):
                return None

            if price_a <= 0 or price_b <= 0:
                return None
            
            # Convert to decimal odds
            odds_a = self._price_to_decimal_odds(price_a)
            odds_b = self._price_to_decimal_odds(price_b)
            
            # Parse timestamps (prefer scheduled game start)
            start_time = (
                self._parse_iso_datetime(market.get("gameStartTime"))
                or self._parse_iso_datetime(market.get("startDate"))
            )
            if not start_time:
                events = market.get("events")
                if isinstance(events, list) and events:
                    start_time = self._parse_iso_datetime(events[0].get("startDate"))
            if not start_time:
                end_date = market.get("endDate") or market.get("end_date_iso") or market.get("end_date")
                start_time = self._parse_iso_datetime(end_date) or datetime.now(timezone.utc)

            # Determine "live" status from timestamps.
            now = datetime.now(timezone.utc)
            end_time = self._parse_iso_datetime(
                market.get("endDate") or market.get("end_date_iso") or market.get("end_date")
            )
            max_age_hours = float(os.getenv("POLY_LIVE_MAX_AGE_HOURS", "6"))
            too_old = (now - start_time).total_seconds() > max_age_hours * 3600
            is_live = (start_time <= now) and not too_old and (end_time is None or now <= end_time)
            
            # Build market URL
            market_id = market.get("id") or market.get("condition_id") or market.get("slug")
            slug = market.get("slug", market_id)
            market_url = f"https://polymarket.com/market/{slug}"

            # Gamma API generally doesn't provide per-outcome deep links; use market URL.
            url_a = market_url
            url_b = market_url
            
            # Extract order-book best ask/bid for slippage-aware pricing.
            best_ask = market.get("bestAsk")   # ask for outcome A (first outcome)
            best_bid = market.get("bestBid")   # bid for outcome A (first outcome)
            try:
                best_ask = float(best_ask) if best_ask is not None else None
            except (ValueError, TypeError):
                best_ask = None
            try:
                best_bid = float(best_bid) if best_bid is not None else None
            except (ValueError, TypeError):
                best_bid = None

            # For outcome B in a binary market: ask_B ≈ 1 - bid_A
            best_ask_b = None
            if best_bid is not None and 0 < best_bid < 1:
                best_ask_b = round(1.0 - best_bid, 4)

            return Market(
                team_a=team_a,
                team_b=team_b,
                event_name=market.get(
                    "groupItemTitle",
                    market.get("question", f"{sport_key.upper()} Match")[:50],
                ),
                start_time=start_time,
                is_live=is_live,
                market_type="match_winner",
                source="polymarket",
                outcome_a=MarketOutcome(
                    team_name=team_a,
                    decimal_odds=odds_a,
                    source="polymarket",
                    url=url_a,
                    raw_data={"price": price_a, "bestAsk": best_ask}
                ),
                outcome_b=MarketOutcome(
                    team_name=team_b,
                    decimal_odds=odds_b,
                    source="polymarket",
                    url=url_b,
                    raw_data={"price": price_b, "bestAsk": best_ask_b}
                ),
                raw_data=market
            )
        except Exception as e:
            logger.debug(f"Failed to parse Polymarket market: {e}")
            return None
    
    def _extract_teams(self, question: str) -> Optional[tuple]:
        """Extract team names from market question."""
        patterns = [
            r"Will (.+?) (?:beat|defeat|win against) (.+?)\??$",
            r"(.+?) vs\.? (.+?)(?:\?|$| -)",
            r"Who will win[:\s]+(.+?) (?:vs\.?|or) (.+?)\??$",
            r"(.+?) to win against (.+)",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, question, re.IGNORECASE)
            if match:
                team_a = match.group(1).strip()
                team_b = match.group(2).strip()
                return (team_a, team_b)
        
        return None
    
    async def resolve_tag_id(self, query: str) -> Optional[str]:
        """Best-effort resolve a Gamma tag id by searching tag labels."""
        q = (query or "").strip().lower()
        if not q:
            return None

        # Prefer exact or whole-word matches to avoid substring accidents
        # like "nba" matching "sheinbaum".
        q_norm = re.sub(r"\s+", " ", q)
        q_token = re.sub(r"[^a-z0-9]+", "", q_norm)
        word_re = None
        if q_token and " " not in q_norm and len(q_token) <= 6:
            word_re = re.compile(rf"\b{re.escape(q_token)}\b", re.IGNORECASE)

        try:
            session = await self._get_session()
            endpoint = f"{self.base_url}/tags"

            best_id: Optional[str] = None
            best_score: int = -1

            limit = 200
            max_pages = 30
            for page in range(max_pages):
                offset = page * limit
                params = {"limit": limit, "offset": offset}
                async with session.get(endpoint, params=params, timeout=15) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    if not isinstance(data, list) or not data:
                        return None

                    for tag in data:
                        if not isinstance(tag, dict):
                            continue
                        label = (tag.get("label") or tag.get("name") or "").strip().lower()
                        if not label:
                            continue

                        score = -1
                        # Exact match
                        if label == q_norm:
                            score = 100
                        # Starts-with match
                        elif label.startswith(q_norm + " "):
                            score = 90
                        # Whole-word match (for short tokens)
                        elif word_re is not None:
                            label_tokenized = re.sub(r"[^a-z0-9\s]+", " ", label)
                            label_tokenized = re.sub(r"\s+", " ", label_tokenized).strip()
                            if word_re.search(label_tokenized):
                                score = 80
                        # Fallback substring match
                        if score < 0 and q_norm in label:
                            score = 50

                        if score >= 0:
                            tid = tag.get("id")
                            if tid is None:
                                continue
                            if score > best_score:
                                best_score = score
                                best_id = str(tid)

                    # If we found an exact match, stop early.
                    if best_score >= 100 and best_id:
                        return best_id
        except Exception:
            return None

        return best_id

    async def fetch_markets_for_tag(
        self,
        tag_id: str,
        live_only: bool = False,
        label: str = "",
        sport: str = "cs2",
    ) -> List[Market]:
        """Fetch match-winner markets from Polymarket Gamma API for a given tag_id."""
        markets: List[Market] = []
        total_seen = 0
        
        try:
            session = await self._get_session()
            endpoint = f"{self.base_url}/markets"

            tag_id = (tag_id or "").strip()
            if not tag_id:
                return []

            # Paginate; CS2 has lots of markets. Bound it, but high enough to catch scheduled games.
            limit = 100
            max_pages = 40  # 4,000 markets max per scan
            for page in range(max_pages):
                offset = page * limit
                params = {
                    "active": "true",
                    "closed": "false",
                    "tag_id": tag_id,
                    "limit": limit,
                    "offset": offset,
                }

                async with session.get(endpoint, params=params, timeout=15) as resp:
                    if resp.status != 200:
                        logger.warning(f"Polymarket Gamma API returned {resp.status}")
                        break

                    data = await resp.json()
                    if not isinstance(data, list):
                        logger.warning("Unexpected response format from Polymarket Gamma API")
                        break

                    if not data:
                        break

                    total_seen += len(data)
                    for market_data in data:
                        parsed = self._parse_market(market_data, sport=sport)
                        if parsed:
                            if not live_only or parsed.is_live:
                                markets.append(parsed)

                # Small delay between pages
                await asyncio.sleep(0.05)
        
        except asyncio.TimeoutError:
            logger.warning("Timeout fetching from Polymarket Gamma API")
        except aiohttp.ClientError as e:
            logger.error(f"Polymarket API error: {e}")
            raise

        label_part = f" {label}" if label else ""
        logger.info(
            f"[polymarket] Parsed {len(markets)}{label_part} match-winner markets (tag_id={tag_id}, seen {total_seen} total)"
        )
        return markets

    async def fetch_markets(self, live_only: bool = False) -> List[Market]:
        """Fetch CS2 match winner markets from Polymarket (default behavior)."""
        return await self.fetch_markets_for_tag(POLYMARKET_CS2_TAG_ID, live_only=live_only, label="CS2", sport="cs2")
