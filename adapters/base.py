"""
Base adapter class for odds providers.
"""
import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, List
import time

logger = logging.getLogger(__name__)


@dataclass
class MarketOutcome:
    """Represents one side of a market (e.g., Team A to win)."""
    team_name: str
    decimal_odds: float
    source: str
    url: str  # Direct link to place bet
    raw_data: dict = field(default_factory=dict)


@dataclass
class Market:
    """Represents a match/market with two outcomes."""
    team_a: str
    team_b: str
    event_name: str
    start_time: datetime
    is_live: bool
    market_type: str  # "match_winner"
    source: str
    outcome_a: MarketOutcome  # Team A wins
    outcome_b: MarketOutcome  # Team B wins
    raw_data: dict = field(default_factory=dict)
    
    @property
    def market_key(self) -> str:
        """Generate unique key for matching across sources."""
        # Normalize team names for matching
        teams = sorted([self.team_a.lower().strip(), self.team_b.lower().strip()])
        date_str = self.start_time.strftime("%Y-%m-%d") if self.start_time else "unknown"
        return f"{teams[0]}|{teams[1]}|{self.event_name.lower()}|{date_str}|{self.market_type}"


class RateLimiter:
    """Simple token bucket rate limiter."""
    
    def __init__(self, requests_per_minute: int):
        self.rate = requests_per_minute
        self.tokens = requests_per_minute
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()
    
    async def acquire(self):
        """Wait until a request can be made."""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_update
            self.tokens = min(self.rate, self.tokens + elapsed * (self.rate / 60))
            self.last_update = now
            
            if self.tokens < 1:
                wait_time = (1 - self.tokens) / (self.rate / 60)
                await asyncio.sleep(wait_time)
                self.tokens = 0
            else:
                self.tokens -= 1


class BaseAdapter(ABC):
    """Base class for all odds adapters."""
    
    def __init__(self, name: str, rate_limit: int = 60):
        self.name = name
        self.rate_limiter = RateLimiter(rate_limit)
        self.last_update: Optional[datetime] = None
        self.last_error: Optional[str] = None
        self._enabled = True
    
    @property
    def enabled(self) -> bool:
        return self._enabled
    
    @enabled.setter
    def enabled(self, value: bool):
        self._enabled = value
    
    @abstractmethod
    async def fetch_markets(self, live_only: bool = False) -> List[Market]:
        """Fetch all CS2 match winner markets."""
        pass
    
    @abstractmethod
    def supports_live(self) -> bool:
        """Whether this adapter supports live/in-play markets."""
        pass
    
    async def safe_fetch(self, live_only: bool = False) -> List[Market]:
        """Fetch with error handling and rate limiting."""
        if not self._enabled:
            return []
        
        try:
            await self.rate_limiter.acquire()
            markets = await self.fetch_markets(live_only)
            self.last_update = datetime.now()
            self.last_error = None
            logger.info(f"[{self.name}] Fetched {len(markets)} markets")
            return markets
        except Exception as e:
            self.last_error = str(e)
            logger.error(f"[{self.name}] Error fetching markets: {e}")
            return []
