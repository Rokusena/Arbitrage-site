"""
Adapters package for fetching odds from various sources.
"""
from .polymarket import PolymarketAdapter
from .custom_feed import CustomFeedAdapter
from .kalshi import KalshiAdapter

__all__ = [
	"PolymarketAdapter",
	"CustomFeedAdapter",
	"KalshiAdapter",
]
