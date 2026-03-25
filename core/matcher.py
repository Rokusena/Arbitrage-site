"""
Market matching and normalization.

Matches markets from different sources based on:
- Normalized team names
- Event name
- Start time (within tolerance)
- Market type
"""
import re
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from collections import defaultdict

from adapters.base import Market, MarketOutcome
from .arb_math import calculate_arb, find_best_arb, ArbResult
from config import (
    SOURCE_FILTER_ENABLED,
    ALLOWED_SOURCES,
    normalize_source_name,
    ONLY_POLYMARKET_VS,
    ONLY_POLYMARKET_VS_ODDS_API,
)

logger = logging.getLogger(__name__)


# Common team name variations for normalization
TEAM_ALIASES = {
    # Add known aliases here
    "navi": "natus vincere",
    "na'vi": "natus vincere",
    "natus vincere": "natus vincere",
    "g2": "g2 esports",
    "g2 esports": "g2 esports",
    "faze": "faze clan",
    "faze clan": "faze clan",
    "vitality": "team vitality",
    "team vitality": "team vitality",
    "spirit": "team spirit",
    "team spirit": "team spirit",
    "mouz": "mouz",
    "mousesports": "mouz",
    "c9": "cloud9",
    "cloud9": "cloud9",
    "col": "complexity",
    "complexity": "complexity",
    "complexity gaming": "complexity",
    "liquid": "team liquid",
    "team liquid": "team liquid",
    "astralis": "astralis",
    "heroic": "heroic",
    "ence": "ence",
    "fnatic": "fnatic",
    "nip": "ninjas in pyjamas",
    "ninjas in pyjamas": "ninjas in pyjamas",
    "big": "big",
    "berlin international gaming": "big",
    "eternal fire": "eternal fire",
    "ef": "eternal fire",
    "virtus.pro": "virtus.pro",
    "vp": "virtus.pro",
    "monte": "monte",
    "9pandas": "9pandas",
    "9 pandas": "9pandas",

    # --- NBA aliases (city <-> nickname) ---
    # Canonical form: "{city} {nickname}" (normalized)
    "atlanta": "atlanta hawks",
    "hawks": "atlanta hawks",
    "atlanta hawks": "atlanta hawks",

    "boston": "boston celtics",
    "celtics": "boston celtics",
    "boston celtics": "boston celtics",

    "brooklyn": "brooklyn nets",
    "nets": "brooklyn nets",
    "brooklyn nets": "brooklyn nets",

    "charlotte": "charlotte hornets",
    "hornets": "charlotte hornets",
    "charlotte hornets": "charlotte hornets",

    "chicago": "chicago bulls",
    "bulls": "chicago bulls",
    "chicago bulls": "chicago bulls",

    "cleveland": "cleveland cavaliers",
    "cavs": "cleveland cavaliers",
    "cavaliers": "cleveland cavaliers",
    "cleveland cavaliers": "cleveland cavaliers",

    "dallas": "dallas mavericks",
    "mavs": "dallas mavericks",
    "mavericks": "dallas mavericks",
    "dallas mavericks": "dallas mavericks",

    "denver": "denver nuggets",
    "nuggets": "denver nuggets",
    "denver nuggets": "denver nuggets",

    "detroit": "detroit pistons",
    "pistons": "detroit pistons",
    "detroit pistons": "detroit pistons",

    "golden state": "golden state warriors",
    "warriors": "golden state warriors",
    "goldenstate": "golden state warriors",
    "golden state warriors": "golden state warriors",

    "houston": "houston rockets",
    "rockets": "houston rockets",
    "houston rockets": "houston rockets",

    "indiana": "indiana pacers",
    "pacers": "indiana pacers",
    "indiana pacers": "indiana pacers",

    "la lakers": "los angeles lakers",
    "los angeles lakers": "los angeles lakers",
    "lakers": "los angeles lakers",

    "la clippers": "los angeles clippers",
    "los angeles clippers": "los angeles clippers",
    "clippers": "los angeles clippers",

    "memphis": "memphis grizzlies",
    "grizzlies": "memphis grizzlies",
    "memphis grizzlies": "memphis grizzlies",

    "miami": "miami heat",
    "heat": "miami heat",
    "miami heat": "miami heat",

    "milwaukee": "milwaukee bucks",
    "bucks": "milwaukee bucks",
    "milwaukee bucks": "milwaukee bucks",

    "minnesota": "minnesota timberwolves",
    "wolves": "minnesota timberwolves",
    "timberwolves": "minnesota timberwolves",
    "minnesota timberwolves": "minnesota timberwolves",

    "new orleans": "new orleans pelicans",
    "pelicans": "new orleans pelicans",
    "neworleans": "new orleans pelicans",
    "new orleans pelicans": "new orleans pelicans",

    "new york": "new york knicks",
    "knicks": "new york knicks",
    "new york knicks": "new york knicks",

    "oklahoma city": "oklahoma city thunder",
    "okc": "oklahoma city thunder",
    "thunder": "oklahoma city thunder",
    "oklahoma city thunder": "oklahoma city thunder",

    "orlando": "orlando magic",
    "magic": "orlando magic",
    "orlando magic": "orlando magic",

    "philadelphia": "philadelphia 76ers",
    "76ers": "philadelphia 76ers",
    "sixers": "philadelphia 76ers",
    "philadelphia 76ers": "philadelphia 76ers",

    "phoenix": "phoenix suns",
    "suns": "phoenix suns",
    "phoenix suns": "phoenix suns",

    "portland": "portland trail blazers",
    "blazers": "portland trail blazers",
    "trail blazers": "portland trail blazers",
    "portland trail blazers": "portland trail blazers",

    "sacramento": "sacramento kings",
    "kings": "sacramento kings",
    "sacramento kings": "sacramento kings",

    "san antonio": "san antonio spurs",
    "spurs": "san antonio spurs",
    "sanantonio": "san antonio spurs",
    "san antonio spurs": "san antonio spurs",

    "toronto": "toronto raptors",
    "raptors": "toronto raptors",
    "toronto raptors": "toronto raptors",

    "utah": "utah jazz",
    "jazz": "utah jazz",
    "utah jazz": "utah jazz",

    "washington": "washington wizards",
    "wizards": "washington wizards",
    "washington wizards": "washington wizards",

    "dc": "washington wizards",

    "los angeles": "los angeles",  # ambiguous (lakers/clippers); keep as-is
}


def normalize_team_name(name: str) -> str:
    """
    Normalize a team name for matching.
    
    - Lowercase
    - Remove special characters
    - Apply known aliases
    - Strip whitespace
    """
    if not name:
        return ""
    
    # Lowercase and strip
    normalized = name.lower().strip()
    
    # Remove common suffixes/prefixes
    normalized = re.sub(r'\s*(esports|gaming|team|clan|org)\s*$', '', normalized, flags=re.IGNORECASE)
    normalized = re.sub(r'^(team|esports)\s+', '', normalized, flags=re.IGNORECASE)
    
    # Remove special characters but keep spaces
    normalized = re.sub(r'[^\w\s]', '', normalized)
    
    # Collapse multiple spaces
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    
    # Check aliases
    if normalized in TEAM_ALIASES:
        normalized = TEAM_ALIASES[normalized]
    
    return normalized


def normalize_event_name(name: str) -> str:
    """Normalize event name for matching."""
    if not name:
        return ""
    
    normalized = name.lower().strip()
    
    # Remove year suffixes
    normalized = re.sub(r'\s*20\d{2}\s*', ' ', normalized)
    
    # Remove special characters
    normalized = re.sub(r'[^\w\s]', '', normalized)
    
    # Collapse spaces
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    
    return normalized


@dataclass
class MatchedMarket:
    """
    A market matched across multiple sources.
    Contains the best odds for each outcome from any source.
    """
    team_a: str
    team_b: str
    event_name: str
    start_time: datetime
    is_live: bool
    market_type: str
    
    # Best odds for team A from all sources
    best_odds_a: float = 0
    best_source_a: str = ""
    best_url_a: str = ""
    
    # Best odds for team B from all sources
    best_odds_b: float = 0
    best_source_b: str = ""
    best_url_b: str = ""
    
    # All odds collected
    all_odds_a: List[Tuple[float, str, str]] = field(default_factory=list)  # (odds, source, url)
    all_odds_b: List[Tuple[float, str, str]] = field(default_factory=list)
    
    # Arbitrage info (if exists)
    arb_result: Optional[ArbResult] = None
    
    @property
    def market_key(self) -> str:
        """Generate unique key for this matched market."""
        teams = sorted([normalize_team_name(self.team_a), normalize_team_name(self.team_b)])
        date_str = self.start_time.strftime("%Y-%m-%d") if self.start_time else "unknown"
        event_norm = normalize_event_name(self.event_name)
        return f"{teams[0]}|{teams[1]}|{event_norm}|{date_str}|{self.market_type}"
    
    @property
    def display_key(self) -> str:
        """Human readable key."""
        return f"{self.team_a} vs {self.team_b} | {self.event_name}"
    
    def has_arb(self, min_percent: float = 0) -> bool:
        """Check if this market has an arbitrage opportunity."""
        return self.arb_result is not None and self.arb_result.arb_percent >= min_percent
    
    def calculate_arb(self, min_percent: float = 0) -> Optional[ArbResult]:
        """
        Calculate best arbitrage from all available odds.
        Updates internal state and returns result.
        """
        if not self.all_odds_a or not self.all_odds_b:
            return None
        
        best = find_best_arb(self.all_odds_a, self.all_odds_b, min_percent)
        
        if best:
            arb_result, best_a, best_b = best
            self.arb_result = arb_result
            self.best_odds_a, self.best_source_a, self.best_url_a = best_a
            self.best_odds_b, self.best_source_b, self.best_url_b = best_b
            return arb_result
        
        # No arb found, but still track best odds for each side
        self.best_odds_a = max(o[0] for o in self.all_odds_a)
        self.best_odds_b = max(o[0] for o in self.all_odds_b)
        for odds, source, url in self.all_odds_a:
            if odds == self.best_odds_a:
                self.best_source_a, self.best_url_a = source, url
                break
        for odds, source, url in self.all_odds_b:
            if odds == self.best_odds_b:
                self.best_source_b, self.best_url_b = source, url
                break
        
        self.arb_result = None
        return None


class MarketMatcher:
    """
    Matches markets from different sources and finds arbitrage opportunities.
    """
    
    def __init__(self, time_tolerance_minutes: int = 60):
        self.time_tolerance = timedelta(minutes=time_tolerance_minutes)
        self._matched_markets: Dict[str, MatchedMarket] = {}
    
    def _generate_match_key(self, market: Market) -> str:
        """Generate a key for matching markets.
        
        NOTE: Date is NOT included in the key so markets with the same teams
        but different dates will be matched for cross-platform arbitrage.
        """
        team_a_norm = normalize_team_name(market.team_a)
        team_b_norm = normalize_team_name(market.team_b)
        teams = sorted([team_a_norm, team_b_norm])
        
        # Don't include date - match by teams + market_type only
        return f"{teams[0]}|{teams[1]}|{market.market_type}"
    
    def _teams_match(self, team1: str, team2: str) -> bool:
        """Check if two team names refer to the same team."""
        norm1 = normalize_team_name(team1)
        norm2 = normalize_team_name(team2)
        
        if norm1 == norm2:
            return True
        
        # Fuzzy match - check if one contains the other
        if len(norm1) > 3 and len(norm2) > 3:
            if norm1 in norm2 or norm2 in norm1:
                return True
        
        return False
    
    def _determine_team_mapping(
        self, 
        existing: MatchedMarket, 
        new_market: Market
    ) -> Optional[Tuple[str, str]]:
        """
        Determine which team in new_market maps to team_a/team_b in existing.
        Returns (maps_to_a, maps_to_b) team names from new_market, or None if no match.
        """
        # Check if new market's team_a matches existing team_a
        if self._teams_match(new_market.team_a, existing.team_a):
            if self._teams_match(new_market.team_b, existing.team_b):
                return (new_market.team_a, new_market.team_b)
        
        # Check if new market's team_a matches existing team_b (swapped)
        if self._teams_match(new_market.team_a, existing.team_b):
            if self._teams_match(new_market.team_b, existing.team_a):
                return (new_market.team_b, new_market.team_a)
        
        return None
    
    def add_markets(self, markets: List[Market]) -> None:
        """Add markets from a source and match with existing."""
        def encode_source(provider: str, display: str) -> str:
            provider_key = (provider or "").strip().lower()
            display_name = (display or "").strip()
            if provider_key and display_name:
                return f"{provider_key}:{display_name}"
            return display_name or provider_key

        for market in markets:
            if SOURCE_FILTER_ENABLED:
                candidates = [
                    market.source,
                    market.outcome_a.source if market.outcome_a else "",
                    market.outcome_b.source if market.outcome_b else "",
                ]
                if not any(normalize_source_name(c) in ALLOWED_SOURCES for c in candidates if c):
                    continue

            key = self._generate_match_key(market)
            
            if key in self._matched_markets:
                # Add odds to existing matched market
                existing = self._matched_markets[key]
                mapping = self._determine_team_mapping(existing, market)
                
                if mapping:
                    team_for_a, team_for_b = mapping
                    
                    # Add odds for outcome A
                    if team_for_a == market.team_a:
                        existing.all_odds_a.append((
                            market.outcome_a.decimal_odds,
                            encode_source(market.source, market.outcome_a.source),
                            market.outcome_a.url
                        ))
                        existing.all_odds_b.append((
                            market.outcome_b.decimal_odds,
                            encode_source(market.source, market.outcome_b.source),
                            market.outcome_b.url
                        ))
                    else:
                        # Swapped
                        existing.all_odds_a.append((
                            market.outcome_b.decimal_odds,
                            encode_source(market.source, market.outcome_b.source),
                            market.outcome_b.url
                        ))
                        existing.all_odds_b.append((
                            market.outcome_a.decimal_odds,
                            encode_source(market.source, market.outcome_a.source),
                            market.outcome_a.url
                        ))
                    
                    # Update live status if any source says it's live
                    existing.is_live = existing.is_live or market.is_live
            else:
                # Create new matched market
                matched = MatchedMarket(
                    team_a=market.team_a,
                    team_b=market.team_b,
                    event_name=market.event_name,
                    start_time=market.start_time,
                    is_live=market.is_live,
                    market_type=market.market_type,
                    all_odds_a=[(
                        market.outcome_a.decimal_odds,
                        encode_source(market.source, market.outcome_a.source),
                        market.outcome_a.url
                    )],
                    all_odds_b=[(
                        market.outcome_b.decimal_odds,
                        encode_source(market.source, market.outcome_b.source),
                        market.outcome_b.url
                    )]
                )
                self._matched_markets[key] = matched
    
    def clear(self) -> None:
        """Clear all matched markets."""
        self._matched_markets.clear()
    
    def get_all_matched(self) -> List[MatchedMarket]:
        """Get all matched markets."""
        return list(self._matched_markets.values())
    
    def find_arbitrage_opportunities(
        self, 
        min_arb_percent: float = 0
    ) -> List[MatchedMarket]:
        """
        Find all opportunities above minimum percentage.

        Note: If min_arb_percent is negative (e.g. -5), this will also include
        "near-arbs" where S >= 1 but within the threshold.
        
        Args:
            min_arb_percent: Minimum arb percentage to include
        
        Returns:
            List of MatchedMarket objects with arbitrage opportunities
        """
        opportunities = []
        any_poly_target_overlap = False
        target_provider = ONLY_POLYMARKET_VS or ("odds_api" if ONLY_POLYMARKET_VS_ODDS_API else "")

        def _provider_of(label: str) -> str:
            low = (label or "").lower()
            if ":" in low:
                return low.split(":", 1)[0].strip()
            return normalize_source_name(low)

        def _poly_vs_target_only(source_a: str, source_b: str) -> bool:
            if not target_provider:
                return True
            providers = {_provider_of(source_a), _provider_of(source_b)}
            return providers == {"polymarket", target_provider}
        
        for matched in self._matched_markets.values():
            # Need at least 2 different sources to arb
            sources_a = set(s for _, s, _ in matched.all_odds_a)
            sources_b = set(s for _, s, _ in matched.all_odds_b)
            
            if len(sources_a) < 1 or len(sources_b) < 1:
                continue

            if target_provider:
                providers_present = {_provider_of(s) for s in sources_a | sources_b}
                if "polymarket" in providers_present and target_provider in providers_present:
                    any_poly_target_overlap = True
            
            if target_provider:
                best = find_best_arb(matched.all_odds_a, matched.all_odds_b, min_arb_percent, pair_filter=_poly_vs_target_only)
                if best:
                    arb_result, best_a, best_b = best
                    matched.arb_result = arb_result
                    matched.best_odds_a, matched.best_source_a, matched.best_url_a = best_a
                    matched.best_odds_b, matched.best_source_b, matched.best_url_b = best_b
                    arb = arb_result
                else:
                    arb = None
            else:
                arb = matched.calculate_arb(min_arb_percent)

            if arb and arb.arb_percent >= min_arb_percent:
                opportunities.append(matched)

        if target_provider and not any_poly_target_overlap:
            logger.warning(
                "Polymarket-vs-single-provider mode is enabled, but no matched markets contain both Polymarket and the target provider. "
                f"Target provider: '{target_provider}'."
            )
        
        # Sort by arb percentage descending
        opportunities.sort(key=lambda m: m.arb_result.arb_percent if m.arb_result else 0, reverse=True)
        
        return opportunities
    
    def is_blacklisted(
        self, 
        market: MatchedMarket, 
        blacklist_matches: List[str], 
        blacklist_events: List[str]
    ) -> bool:
        """Check if a market is blacklisted."""
        # Check match blacklist
        match_str = f"{market.team_a} vs {market.team_b}".lower()
        match_str_rev = f"{market.team_b} vs {market.team_a}".lower()
        
        for bl in blacklist_matches:
            bl_lower = bl.lower()
            if bl_lower in match_str or bl_lower in match_str_rev:
                return True
        
        # Check event blacklist
        event_lower = market.event_name.lower()
        for bl in blacklist_events:
            if bl.lower() in event_lower:
                return True
        
        return False
