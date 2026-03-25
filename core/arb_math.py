"""
Arbitrage mathematics calculations.

For decimal odds oA and oB:
- S = 1/oA + 1/oB (sum of implied probabilities)
- Arbitrage exists when S < 1
- Arb% = (1 - S) * 100
"""
from dataclasses import dataclass
from typing import Optional, Callable


@dataclass
class ArbResult:
    """Result of arbitrage calculation."""
    is_arb: bool
    sum_inverse: float  # S value
    arb_percent: float  # (1-S)*100
    odds_a: float
    odds_b: float
    
    @property
    def guaranteed_profit_percent(self) -> float:
        """Return the guaranteed profit as a percentage of total stake."""
        return self.arb_percent


def calculate_arb(odds_a: float, odds_b: float) -> ArbResult:
    """
    Calculate arbitrage opportunity between two decimal odds.
    
    Args:
        odds_a: Decimal odds for outcome A (e.g., 2.10)
        odds_b: Decimal odds for outcome B (e.g., 2.05)
    
    Returns:
        ArbResult with calculation details
    
    Example:
        >>> result = calculate_arb(2.10, 2.05)
        >>> print(f"S = {result.sum_inverse:.4f}")
        >>> print(f"Arb% = {result.arb_percent:.2f}%")
        >>> print(f"Is Arb: {result.is_arb}")
    """
    if odds_a <= 1 or odds_b <= 1:
        return ArbResult(
            is_arb=False,
            sum_inverse=float('inf'),
            arb_percent=0,
            odds_a=odds_a,
            odds_b=odds_b
        )
    
    # S = 1/oA + 1/oB
    sum_inverse = (1 / odds_a) + (1 / odds_b)
    
    # Arb% = (1 - S) * 100
    arb_percent = (1 - sum_inverse) * 100
    
    # Arbitrage exists when S < 1
    is_arb = sum_inverse < 1
    
    return ArbResult(
        is_arb=is_arb,
        sum_inverse=sum_inverse,
        arb_percent=arb_percent,
        odds_a=odds_a,
        odds_b=odds_b
    )


def is_arb_opportunity(odds_a: float, odds_b: float, min_arb_percent: float = 0.0) -> bool:
    """
    Quick check if an arbitrage opportunity exists.
    
    Args:
        odds_a: Decimal odds for outcome A
        odds_b: Decimal odds for outcome B
        min_arb_percent: Minimum arb percentage to consider (default 0)
    
    Returns:
        True if arb exists and meets minimum threshold
    """
    result = calculate_arb(odds_a, odds_b)
    return result.is_arb and result.arb_percent >= min_arb_percent


def find_best_arb(
    odds_list_a: list,
    odds_list_b: list,
    min_arb_percent: float = 0.0,
    pair_filter: Optional[Callable[[str, str], bool]] = None,
) -> Optional[tuple]:
    """
    Find the best arbitrage opportunity from lists of odds.
    
    Args:
        odds_list_a: List of (odds, source, url) tuples for outcome A
        odds_list_b: List of (odds, source, url) tuples for outcome B
        min_arb_percent: Minimum arb percentage to consider
    
    Returns:
        Tuple of (ArbResult, best_a_tuple, best_b_tuple) or None
    """
    best_result = None
    best_a = None
    best_b = None
    best_arb_percent = min_arb_percent
    
    for odds_a, source_a, url_a in odds_list_a:
        for odds_b, source_b, url_b in odds_list_b:
            # Skip same source (can't arb against yourself)
            if source_a == source_b:
                continue

            if pair_filter and not pair_filter(source_a, source_b):
                continue

            # Skip invalid odds
            if odds_a <= 1 or odds_b <= 1:
                continue
            
            result = calculate_arb(odds_a, odds_b)
            
            # Note: We intentionally do NOT require result.is_arb here.
            # If min_arb_percent is negative (e.g. -5), we want to surface
            # "near-arb" pairs for debugging.
            if result.arb_percent > best_arb_percent:
                best_arb_percent = result.arb_percent
                best_result = result
                best_a = (odds_a, source_a, url_a)
                best_b = (odds_b, source_b, url_b)
    
    if best_result:
        return (best_result, best_a, best_b)
    return None
