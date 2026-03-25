"""Test script to directly query Kalshi API for NBA markets."""
import asyncio
import json
from datetime import datetime, timezone, timedelta
from adapters.kalshi import KalshiAdapter
from adapters.polymarket import PolymarketAdapter
from core.matcher import MarketMatcher, normalize_team_name

async def main():
    kalshi = KalshiAdapter()
    poly = PolymarketAdapter()
    
    now = datetime.now(timezone.utc)
    window_end = now + timedelta(hours=48)
    
    print(f"Current time: {now}")
    print(f"48h window ends: {window_end}")
    
    print("\n" + "="*60)
    print("KALSHI NBA MARKETS")
    print("="*60)
    
    kalshi_markets = await kalshi.fetch_markets()
    print(f"Total Kalshi markets: {len(kalshi_markets)}")
    
    # Group by game (event_name)
    games = {}
    for m in kalshi_markets:
        game = m.event_name
        if game not in games:
            games[game] = []
        games[game].append(m)
    
    print(f"Unique Kalshi games: {len(games)}")
    for game, markets in sorted(games.items(), key=lambda x: x[1][0].start_time)[:5]:
        m = markets[0]
        print(f"  {m.team_a} @ {m.team_b} (normalized: {normalize_team_name(m.team_a)} @ {normalize_team_name(m.team_b)})")
    
    print("\n" + "="*60)
    print("POLYMARKET NBA MARKETS (tag_id=745)")
    print("="*60)
    
    poly_markets = await poly.fetch_markets_for_tag("745", live_only=False, label="NBA", sport="nba")
    print(f"Total Polymarket markets: {len(poly_markets)}")
    
    for m in poly_markets[:5]:
        print(f"  {m.team_a} @ {m.team_b} (normalized: {normalize_team_name(m.team_a)} @ {normalize_team_name(m.team_b)})")
    
    print("\n" + "="*60)
    print("TESTING ARBITRAGE MATCHING (ignoring time window)")
    print("="*60)
    
    # Check for normalized team name overlap manually
    kalshi_matchups = set()
    for m in kalshi_markets:
        norm_a = normalize_team_name(m.team_a)
        norm_b = normalize_team_name(m.team_b)
        key = tuple(sorted([norm_a, norm_b]))
        kalshi_matchups.add(key)
    
    poly_matchups = set()
    for m in poly_markets:
        norm_a = normalize_team_name(m.team_a)
        norm_b = normalize_team_name(m.team_b)
        key = tuple(sorted([norm_a, norm_b]))
        poly_matchups.add(key)
    
    overlap = kalshi_matchups & poly_matchups
    print(f"Kalshi unique matchups: {len(kalshi_matchups)}")
    print(f"Polymarket unique matchups: {len(poly_matchups)}")
    print(f"Overlap: {len(overlap)} matchups")
    
    if overlap:
        print("Overlapping matchups:")
        for key in list(overlap)[:10]:
            print(f"  {key[0]} vs {key[1]}")
    
    # Check dates
    print("\nChecking dates:")
    kalshi_dates = set()
    for m in kalshi_markets:
        kalshi_dates.add(m.start_time.strftime("%Y-%m-%d"))
    poly_dates = set()
    for m in poly_markets:
        poly_dates.add(m.start_time.strftime("%Y-%m-%d"))
    
    print(f"Kalshi dates: {sorted(kalshi_dates)}")
    print(f"Polymarket dates: {sorted(poly_dates)[:15]}")
    
    date_overlap = kalshi_dates & poly_dates
    print(f"Date overlap: {sorted(date_overlap)}")
    
    # Add markets to matcher and find arbitrage opportunities
    matcher = MarketMatcher()
    matcher.add_markets(poly_markets)
    matcher.add_markets(kalshi_markets)
    
    arb_opps = matcher.find_arbitrage_opportunities(min_arb_percent=-100.0)
    print(f"Found {len(arb_opps)} potential arb opportunities")
    
    for opp in arb_opps[:5]:
        print(f"\n  {opp.team_a} vs {opp.team_b}")
        print(f"    Market A: {opp.market_a.source} - {opp.market_a.team_a} @ {opp.market_a.outcome_a.decimal_odds:.2f}")
        print(f"    Market B: {opp.market_b.source} - {opp.market_b.team_a} @ {opp.market_b.outcome_a.decimal_odds:.2f}")
        print(f"    Arb%: {opp.arb_percent:.2f}%")
    
    await kalshi.close()
    await poly.close()

if __name__ == "__main__":
    asyncio.run(main())
