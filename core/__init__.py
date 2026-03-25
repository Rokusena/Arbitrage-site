"""
Core package for arbitrage detection and calculation.
"""
from .arb_math import calculate_arb, is_arb_opportunity, ArbResult
from .stake_sizer import calculate_stakes, StakeSizing
from .matcher import MarketMatcher, MatchedMarket

__all__ = [
    "calculate_arb",
    "is_arb_opportunity", 
    "ArbResult",
    "calculate_stakes",
    "StakeSizing",
    "MarketMatcher",
    "MatchedMarket",
]
