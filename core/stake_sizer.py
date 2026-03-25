"""
Stake sizing calculations for arbitrage betting.

Given:
- Total stake T
- Odds oA and oB
- S = 1/oA + 1/oB

Stake allocation:
- sA = T * (1/oA) / S
- sB = T * (1/oB) / S

This ensures equal payout regardless of outcome.
"""
from dataclasses import dataclass
from typing import Optional

from .arb_math import calculate_arb


@dataclass
class StakeSizing:
    """Result of stake size calculation."""
    total_stake: float
    stake_a: float
    stake_b: float
    payout_if_a_wins: float
    payout_if_b_wins: float
    guaranteed_profit: float
    profit_percent: float
    odds_a: float
    odds_b: float
    source_a: str
    source_b: str


def calculate_stakes(
    odds_a: float,
    odds_b: float,
    total_stake: float,
    source_a: str = "",
    source_b: str = ""
) -> Optional[StakeSizing]:
    """
    Calculate optimal stake sizes for an arbitrage bet.
    
    Args:
        odds_a: Decimal odds for outcome A
        odds_b: Decimal odds for outcome B
        total_stake: Total amount to stake across both bets
        source_a: Name of bookmaker for outcome A
        source_b: Name of bookmaker for outcome B
    
    Returns:
        StakeSizing with all details, or None if not valid arb
    """
    arb = calculate_arb(odds_a, odds_b)
    
    if not arb.is_arb:
        return None
    
    S = arb.sum_inverse
    
    # Stake allocation
    # sA = T * (1/oA) / S
    # sB = T * (1/oB) / S
    stake_a = total_stake * (1 / odds_a) / S
    stake_b = total_stake * (1 / odds_b) / S
    
    # Calculate payouts
    payout_if_a_wins = stake_a * odds_a
    payout_if_b_wins = stake_b * odds_b
    
    # Guaranteed profit (should be same regardless of outcome)
    guaranteed_profit = payout_if_a_wins - total_stake
    profit_percent = (guaranteed_profit / total_stake) * 100
    
    return StakeSizing(
        total_stake=round(total_stake, 2),
        stake_a=round(stake_a, 2),
        stake_b=round(stake_b, 2),
        payout_if_a_wins=round(payout_if_a_wins, 2),
        payout_if_b_wins=round(payout_if_b_wins, 2),
        guaranteed_profit=round(guaranteed_profit, 2),
        profit_percent=round(profit_percent, 2),
        odds_a=odds_a,
        odds_b=odds_b,
        source_a=source_a,
        source_b=source_b
    )


def calculate_max_stake(
    odds_a: float,
    odds_b: float,
    balance_a: float,
    balance_b: float,
    max_stake: Optional[float] = None
) -> float:
    """
    Calculate maximum total stake based on balances.
    
    Tmax = min(bA * S * oA, bB * S * oB)
    Then T = min(Tmax, user_maxstake if set)
    
    Args:
        odds_a: Decimal odds for outcome A
        odds_b: Decimal odds for outcome B
        balance_a: Available balance at source A
        balance_b: Available balance at source B
        max_stake: Optional user-defined maximum stake
    
    Returns:
        Maximum total stake that can be placed
    """
    arb = calculate_arb(odds_a, odds_b)
    
    if not arb.is_arb:
        return 0
    
    S = arb.sum_inverse
    
    # Maximum stake limited by each balance
    # If stake_a = T * (1/oA) / S, then T = stake_a * S * oA
    # So max T from balance_a = balance_a * S * oA / (1/oA) = balance_a * S * oA * oA / 1
    # Wait, let's recalculate:
    # stake_a = T * (1/oA) / S
    # balance_a >= stake_a
    # balance_a >= T * (1/oA) / S
    # T <= balance_a * S / (1/oA)
    # T <= balance_a * S * oA
    
    max_from_a = balance_a * S * odds_a
    max_from_b = balance_b * S * odds_b
    
    Tmax = min(max_from_a, max_from_b)
    
    if max_stake is not None and max_stake > 0:
        Tmax = min(Tmax, max_stake)
    
    return Tmax


def calculate_stakes_with_balances(
    odds_a: float,
    odds_b: float,
    balance_a: float,
    balance_b: float,
    source_a: str = "",
    source_b: str = "",
    max_stake: Optional[float] = None
) -> Optional[StakeSizing]:
    """
    Calculate stakes considering available balances.
    
    Args:
        odds_a: Decimal odds for outcome A
        odds_b: Decimal odds for outcome B
        balance_a: Available balance at source A
        balance_b: Available balance at source B
        source_a: Name of bookmaker for outcome A
        source_b: Name of bookmaker for outcome B
        max_stake: Optional user-defined maximum stake
    
    Returns:
        StakeSizing with all details, or None if not valid arb
    """
    total_stake = calculate_max_stake(odds_a, odds_b, balance_a, balance_b, max_stake)
    
    if total_stake <= 0:
        return None
    
    return calculate_stakes(odds_a, odds_b, total_stake, source_a, source_b)
