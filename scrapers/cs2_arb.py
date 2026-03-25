"""
CS2 Arbitrage Detector.

Scrapes HLTV + CSGO500 + Polymarket odds, then checks every cross-provider pair
for arbitrage opportunities (sum of inverse odds < 1).

Provider whitelist: only trusted bookmakers are included in arb calculations.
"""

import asyncio
import json
import os
import re
import logging
from dataclasses import dataclass
from typing import Optional

from core.arb_math import calculate_arb, ArbResult
from core.stake_sizer import calculate_stakes, StakeSizing

logger = logging.getLogger(__name__)

# ── Provider whitelist ───────────────────────────────────────────────
# Only these providers are used for arb calculations.
# Names are normalized (lowercase, no spaces/special chars) for matching.
ALLOWED_PROVIDERS = {
    "1xbet",
    "ggbet",
    "gg.bet",
    "roobet",
    "stake",
    "rainbet",
    "duelbits",
    "csgo500",
    "polymarket",
}

# ── Polymarket slippage adjustment ───────────────────────────────────
# The Gamma API returns mid-market prices, but actual buy (ask) prices
# are higher due to order-book spread.  We prefer the API's bestAsk
# when available; otherwise we add this flat slippage to the mid-price.
# 0.02 = 2¢ (typical for $100 bets on CS2 markets).
POLYMARKET_SLIPPAGE = 0.02


def _normalize_provider(name: str) -> str:
    """Normalize provider name for whitelist matching."""
    return re.sub(r"[^a-z0-9.]", "", (name or "").lower())


def is_allowed_provider(name: str) -> bool:
    """Check if a provider is in the whitelist."""
    norm = _normalize_provider(name)
    return any(norm == a or a in norm or norm in a for a in ALLOWED_PROVIDERS)


@dataclass
class CS2ArbOpportunity:
    """A single CS2 arbitrage opportunity."""
    team1: str
    team2: str
    hltv_url: str
    provider_team1: str       # bet on team1 here
    provider_team2: str       # bet on team2 here
    odds_team1: float         # decimal odds for team1
    odds_team2: float         # decimal odds for team2
    arb_result: ArbResult
    stake_info: Optional[StakeSizing] = None
    url_team1: str = ""       # direct link to place bet on team1
    url_team2: str = ""       # direct link to place bet on team2


def find_cs2_arbs(
    match_data: list[dict],
    min_arb_percent: float = -5.0,
    stake: float = 100.0,
) -> list[CS2ArbOpportunity]:
    """
    Given match data (list of dicts from scrape_hltv_event),
    find all cross-provider arbitrage opportunities.

    Each match dict has:
        {
            "team1": "...", "team2": "...", "url": "...",
            "odds": [
                {"provider": "bet365", "{team1}_odds": 1.45, "{team2}_odds": 2.6},
                {"provider": "CSGO500", "{team1}_odds": 1.5, "{team2}_odds": 2.46},
            ]
        }

    Args:
        match_data: list of result dicts from scrape_hltv_event
        min_arb_percent: minimum arb% to include (negative = near-arbs)
        stake: hypothetical total stake for sizing calculation

    Returns:
        list of CS2ArbOpportunity sorted by arb_percent descending
    """
    opportunities: list[CS2ArbOpportunity] = []

    for match in match_data:
        t1 = match["team1"]
        t2 = match["team2"]
        url = match.get("hltv_url") or match.get("url", "")
        odds_entries = match.get("odds", [])

        if len(odds_entries) < 2:
            continue  # need at least 2 providers to cross-compare

        # Build list of (provider, team1_odds, team2_odds, url) — whitelist filtered
        provider_odds: list[tuple[str, float, float, str]] = []
        for entry in odds_entries:
            provider = entry.get("provider", "")
            if not is_allowed_provider(provider):
                continue
            o1 = entry.get(f"{t1}_odds")
            o2 = entry.get(f"{t2}_odds")
            bet_url = entry.get("url", "")
            if provider and o1 and o2 and o1 > 1 and o2 > 1:
                provider_odds.append((provider, float(o1), float(o2), bet_url))

        if len(provider_odds) < 2:
            continue

        # Check every cross-provider pair
        best_for_match: Optional[CS2ArbOpportunity] = None

        for i, (prov_a, a_t1, a_t2, url_a) in enumerate(provider_odds):
            for j, (prov_b, b_t1, b_t2, url_b) in enumerate(provider_odds):
                if i == j:
                    continue  # can't arb against same provider

                # Option 1: team1 @ provider A, team2 @ provider B
                arb1 = calculate_arb(a_t1, b_t2)
                if arb1.arb_percent >= min_arb_percent:
                    sizing = calculate_stakes(a_t1, b_t2, stake, prov_a, prov_b)
                    opp = CS2ArbOpportunity(
                        team1=t1,
                        team2=t2,
                        hltv_url=url,
                        provider_team1=prov_a,
                        provider_team2=prov_b,
                        odds_team1=a_t1,
                        odds_team2=b_t2,
                        arb_result=arb1,
                        stake_info=sizing,
                        url_team1=url_a,
                        url_team2=url_b,
                    )
                    if best_for_match is None or arb1.arb_percent > best_for_match.arb_result.arb_percent:
                        best_for_match = opp

                # Option 2: team1 @ provider B, team2 @ provider A
                arb2 = calculate_arb(b_t1, a_t2)
                if arb2.arb_percent >= min_arb_percent:
                    sizing = calculate_stakes(b_t1, a_t2, stake, prov_b, prov_a)
                    opp = CS2ArbOpportunity(
                        team1=t1,
                        team2=t2,
                        hltv_url=url,
                        provider_team1=prov_b,
                        provider_team2=prov_a,
                        odds_team1=b_t1,
                        odds_team2=a_t2,
                        arb_result=arb2,
                        stake_info=sizing,
                        url_team1=url_b,
                        url_team2=url_a,
                    )
                    if best_for_match is None or arb2.arb_percent > best_for_match.arb_result.arb_percent:
                        best_for_match = opp

        if best_for_match:
            opportunities.append(best_for_match)

    # Sort by arb% descending (best opportunities first)
    opportunities.sort(key=lambda o: o.arb_result.arb_percent, reverse=True)
    return opportunities


def _adjust_poly_price(mid_price: float, best_ask: float | None) -> float:
    """
    Return the realistic buy price for a Polymarket outcome.
    Prefers the API's bestAsk; falls back to mid_price + POLYMARKET_SLIPPAGE.
    """
    if best_ask is not None and 0 < best_ask < 1:
        return best_ask
    return min(mid_price + POLYMARKET_SLIPPAGE, 0.99)


def _fetch_polymarket_cs2_odds() -> list[dict]:
    """
    Fetch CS2 match odds from Polymarket Gamma API.
    Returns list of dicts with slippage-adjusted odds:
        [{"team1": ..., "team2": ..., "odds1": ..., "odds2": ...,
          "mid1": ..., "mid2": ..., "ask1": ..., "ask2": ...}, ...]
    """
    import asyncio
    import aiohttp

    async def _fetch():
        results = []
        try:
            from adapters.polymarket import PolymarketAdapter
            adapter = PolymarketAdapter()
            try:
                markets = await adapter.fetch_markets(live_only=False)
                for m in markets:
                    if m.outcome_a.decimal_odds > 1 and m.outcome_b.decimal_odds > 1:
                        mid_a = m.outcome_a.raw_data.get("price", 1 / m.outcome_a.decimal_odds)
                        mid_b = m.outcome_b.raw_data.get("price", 1 / m.outcome_b.decimal_odds)
                        ask_a = _adjust_poly_price(mid_a, m.outcome_a.raw_data.get("bestAsk"))
                        ask_b = _adjust_poly_price(mid_b, m.outcome_b.raw_data.get("bestAsk"))
                        odds_a = round(1.0 / ask_a, 3) if ask_a > 0 else 999.0
                        odds_b = round(1.0 / ask_b, 3) if ask_b > 0 else 999.0
                        results.append({
                            "team1": m.team_a,
                            "team2": m.team_b,
                            "odds1": odds_a,
                            "odds2": odds_b,
                            "mid1": round(mid_a, 4),
                            "mid2": round(mid_b, 4),
                            "ask1": round(ask_a, 4),
                            "ask2": round(ask_b, 4),
                            "url": m.outcome_a.url or m.outcome_b.url or "",
                        })
            finally:
                await adapter.close()
        except Exception as e:
            print(f"[Polymarket] Fetch failed: {e}")
        return results

    # Run the async function in a new event loop (safe from threads)
    try:
        loop = asyncio.new_event_loop()
        return loop.run_until_complete(_fetch())
    except Exception as e:
        print(f"[Polymarket] Failed: {e}")
        return []
    finally:
        loop.close()


def scan_cs2_arbs(
    event_url: str | None = None,
    csgo500_url: str | None = None,
    min_arb_percent: float = -5.0,
    stake: float = 100.0,
) -> list[CS2ArbOpportunity]:
    """
    Full pipeline: scrape HLTV + CSGO500 (in parallel) + Polymarket, then detect arbitrage.
    Only providers in ALLOWED_PROVIDERS are used for arb calculations.
    """
    from scrapers.hltv import scrape_hltv_event, CSGO500_URL as DEFAULT_C5

    event = event_url or "https://www.hltv.org/events/8047/matches"
    c5 = csgo500_url if csgo500_url is not None else DEFAULT_C5

    logger.info("Starting CS2 arb scan  event=%s", event)

    # HLTV + CSGO500 run in parallel inside scrape_hltv_event
    results = scrape_hltv_event(event, csgo500_url=c5)

    # Fetch Polymarket CS2 odds
    print("[Polymarket] Fetching CS2 odds...")
    poly_odds = _fetch_polymarket_cs2_odds()
    print(f"[Polymarket] Found {len(poly_odds)} CS2 markets")

    # Build match_data
    match_data = []
    for r in results:
        match_data.append({
            "team1": r["team1"],
            "team2": r["team2"],
            "url": r["url"],
            "hltv_url": r["url"],
            "odds": r["odds"],
        })

    # Merge Polymarket odds into match data
    from scrapers.hltv import _match_teams, _normalize
    poly_merged = 0
    for md in match_data:
        t1, t2 = md["team1"], md["team2"]
        for pm in poly_odds:
            if _match_teams(t1, t2, pm["team1"], pm["team2"]):
                if _normalize(t1) == _normalize(pm["team1"]):
                    o1, o2 = pm["odds1"], pm["odds2"]
                    mid1, mid2 = pm.get("mid1"), pm.get("mid2")
                    ask1, ask2 = pm.get("ask1"), pm.get("ask2")
                else:
                    o1, o2 = pm["odds2"], pm["odds1"]
                    mid1, mid2 = pm.get("mid2"), pm.get("mid1")
                    ask1, ask2 = pm.get("ask2"), pm.get("ask1")
                md["odds"].append({
                    "provider": "Polymarket",
                    f"{t1}_odds": o1,
                    f"{t2}_odds": o2,
                    "url": pm.get("url", ""),
                })
                if mid1 and ask1:
                    print(f"  [Poly] {t1} mid={mid1:.0%} ask={ask1:.0%} → odds {o1:.3f}  |  "
                          f"{t2} mid={mid2:.0%} ask={ask2:.0%} → odds {o2:.3f}")
                poly_merged += 1
                break
    print(f"[Polymarket] Merged {poly_merged}/{len(match_data)} matches  (slippage={POLYMARKET_SLIPPAGE:.0%})")

    opps = find_cs2_arbs(match_data, min_arb_percent=min_arb_percent, stake=stake)

    # Log provider filter info
    allowed_str = ", ".join(sorted(ALLOWED_PROVIDERS))
    logger.info("CS2 arb scan complete: %d matches, %d opportunities (providers: %s)",
                len(match_data), len(opps), allowed_str)
    return opps


async def scan_cs2_arbs_async(
    event_url: str | None = None,
    csgo500_url: str | None = None,
    min_arb_percent: float = -5.0,
    stake: float = 100.0,
) -> list[CS2ArbOpportunity]:
    """Async wrapper for Discord bot usage."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, scan_cs2_arbs, event_url, csgo500_url, min_arb_percent, stake
    )


# ── CLI ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    event = sys.argv[1] if len(sys.argv) > 1 else None
    c5 = sys.argv[2] if len(sys.argv) > 2 else None
    min_pct = float(sys.argv[3]) if len(sys.argv) > 3 else -5.0

    opps = scan_cs2_arbs(event_url=event, csgo500_url=c5, min_arb_percent=min_pct)

    print(f"\n{'='*60}")
    print(f"Allowed providers: {', '.join(sorted(ALLOWED_PROVIDERS))}")
    print(f"Found {len(opps)} opportunities (min arb% = {min_pct})")
    print(f"{'='*60}")

    for opp in opps:
        is_real = "REAL ARB" if opp.arb_result.is_arb else "near-arb"
        print(f"\n[{is_real}] {opp.team1} vs {opp.team2}  —  {opp.arb_result.arb_percent:+.2f}%")
        print(f"  Bet {opp.team1} @ {opp.provider_team1}: {opp.odds_team1}")
        print(f"  Bet {opp.team2} @ {opp.provider_team2}: {opp.odds_team2}")
        print(f"  S = {opp.arb_result.sum_inverse:.4f}")
        if opp.stake_info:
            si = opp.stake_info
            print(f"  $100 stake → ${si.stake_a:.2f} on {opp.team1}, ${si.stake_b:.2f} on {opp.team2}")
            print(f"  Guaranteed profit: ${si.guaranteed_profit:.2f} ({si.profit_percent:.2f}%)")
