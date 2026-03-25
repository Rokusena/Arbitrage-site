"""Discord embed formatting for the Polymarket scanner."""

from datetime import datetime
from typing import Optional

import discord

from adapters.base import Market
from core.matcher import MatchedMarket


def format_polymarket_live_odds_message(market: Market, updated_at: Optional[datetime] = None) -> discord.Embed:
    is_live = bool(getattr(market, "is_live", False))
    status_label = "LIVE" if is_live else "PRE"
    status_emoji = "" if is_live else ""

    embed = discord.Embed(
        title=f"{status_emoji} {status_label} (Polymarket): {market.team_a} vs {market.team_b}",
        description=f"**{market.event_name}**",
        color=discord.Color.blurple(),
        timestamp=updated_at or datetime.utcnow(),
    )

    if market.start_time:
        try:
            embed.add_field(
                name=" Start Time",
                value=market.start_time.strftime("%Y-%m-%d %H:%M UTC"),
                inline=True,
            )
        except Exception:
            pass

    embed.add_field(name="Status", value=status_label, inline=True)

    embed.add_field(name=f" {market.team_a}", value=f"**{market.outcome_a.decimal_odds:.3f}**", inline=True)
    embed.add_field(name=f" {market.team_b}", value=f"**{market.outcome_b.decimal_odds:.3f}**", inline=True)

    market_url = market.outcome_a.url or market.outcome_b.url
    if market_url:
        embed.add_field(name=" Market", value=f"[Open on Polymarket]({market_url})", inline=False)

    embed.set_footer(text="Source: Polymarket")
    return embed


def format_polymarket_live_expired_message(market: Market) -> discord.Embed:
    embed = discord.Embed(
        title=f" NO LONGER SEEN: {market.team_a} vs {market.team_b}",
        description=f"**{market.event_name}**\n\nThis market is no longer being posted/updated.",
        color=discord.Color.dark_grey(),
        timestamp=datetime.utcnow(),
    )
    market_url = market.outcome_a.url or market.outcome_b.url
    if market_url:
        embed.add_field(name=" Market", value=f"[Open on Polymarket]({market_url})", inline=False)
    embed.set_footer(text="Source: Polymarket")
    return embed


def format_status_embed(
    scanning: bool,
    polymarket_cs2_channel_id: int = 0,
    polymarket_nba_channel_id: int = 0,
    polymarket_live_only: bool = False,
    min_arb_percent: float | None = None,
    arb_pair_target: str | None = None,
    arb_enabled: bool = False,
    arb_window_hours: int = 48,
) -> discord.Embed:
    embed = discord.Embed(
        title=" Polymarket Scanner Status",
        color=discord.Color.green() if scanning else discord.Color.red(),
        timestamp=datetime.utcnow(),
    )

    embed.add_field(name="Scanning", value=" ON" if scanning else " OFF", inline=True)
    embed.add_field(name="Scope", value="LIVE only" if polymarket_live_only else "ALL (live + pre)", inline=True)

    embed.add_field(name="ARB Mode", value=" ON" if arb_enabled else " OFF", inline=True)
    if arb_enabled:
        embed.add_field(name="ARB Window", value=f"Next {int(arb_window_hours)}h", inline=True)

    if min_arb_percent is not None:
        embed.add_field(name="Min Arb%", value=f"{min_arb_percent:.2f}%", inline=True)
    if arb_pair_target:
        embed.add_field(name="Arb Pair", value=f"Polymarket vs {arb_pair_target}", inline=True)

    embed.add_field(name="CS2 Channel ID", value=str(polymarket_cs2_channel_id or "(not set)"), inline=True)
    embed.add_field(name="NBA Channel ID", value=str(polymarket_nba_channel_id or "(not set)"), inline=True)

    return embed


def format_arb_opportunity_embed(matched: MatchedMarket, updated_at: Optional[datetime] = None) -> discord.Embed:
    arb = matched.arb_result
    arb_text = f"{arb.arb_percent:.2f}%" if arb else "(no arb)"

    embed = discord.Embed(
        title=f"ARB {arb_text}: {matched.team_a} vs {matched.team_b}",
        description=f"**{matched.event_name}**",
        color=discord.Color.gold() if arb and arb.is_arb else discord.Color.orange(),
        timestamp=updated_at or datetime.utcnow(),
    )

    if matched.start_time:
        try:
            embed.add_field(name="Start Time", value=matched.start_time.strftime("%Y-%m-%d %H:%M UTC"), inline=True)
        except Exception:
            pass

    if arb:
        embed.add_field(name="S", value=f"{arb.sum_inverse:.4f}", inline=True)

    embed.add_field(
        name=f"{matched.team_a}",
        value=f"**{matched.best_odds_a:.3f}**\n{matched.best_source_a}\n[Open]({matched.best_url_a})" if matched.best_url_a else f"**{matched.best_odds_a:.3f}**\n{matched.best_source_a}",
        inline=True,
    )
    embed.add_field(
        name=f"{matched.team_b}",
        value=f"**{matched.best_odds_b:.3f}**\n{matched.best_source_b}\n[Open]({matched.best_url_b})" if matched.best_url_b else f"**{matched.best_odds_b:.3f}**\n{matched.best_source_b}",
        inline=True,
    )

    embed.set_footer(text="Sources: best available per side")
    return embed


def format_arb_expired_embed(matched: MatchedMarket) -> discord.Embed:
    embed = discord.Embed(
        title=f"NO LONGER SEEN (ARB): {matched.team_a} vs {matched.team_b}",
        description=f"**{matched.event_name}**\n\nThis opportunity is no longer being posted/updated.",
        color=discord.Color.dark_grey(),
        timestamp=datetime.utcnow(),
    )
    return embed


def format_hltv_odds_embed(data: dict) -> discord.Embed:
    """Format scraped HLTV odds into a Discord embed."""
    team1 = data["team1"]
    team2 = data["team2"]

    embed = discord.Embed(
        title=f"HLTV Odds: {team1} vs {team2}",
        description=f"[Match Page]({data['url']})",
        color=discord.Color.blue(),
        timestamp=datetime.utcnow(),
    )

    for entry in data["odds"][:25]:  # Discord max 25 fields
        odds1 = entry.get(f"{team1}_odds", "—")
        odds2 = entry.get(f"{team2}_odds", "—")
        provider_name = entry["provider"]
        provider_url = entry.get("url", "")
        provider_display = _provider_link(provider_name, provider_url)
        embed.add_field(
            name=provider_name,
            value=_truncate(f"{provider_display}: **{team1}** {odds1}  |  **{team2}** {odds2}"),
            inline=False,
        )

    footer_extra = f" (showing 25/{len(data['odds'])})" if len(data['odds']) > 25 else ""
    embed.set_footer(text=f"Source: HLTV  •  {len(data['odds'])} provider(s) found{footer_extra}")
    return embed


def _provider_link(name: str, url: str) -> str:
    """Return a Discord markdown link for a provider, or plain name if no URL."""
    if url:
        return f"[{name}]({url})"
    return name


def _truncate(text: str, limit: int = 1024) -> str:
    """Ensure text doesn't exceed Discord embed field value limit."""
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def format_cs2_arb_embed(opp) -> discord.Embed:
    """Format a CS2ArbOpportunity into a Discord embed."""
    arb = opp.arb_result
    is_real = arb.is_arb
    arb_text = f"{arb.arb_percent:+.2f}%"

    if is_real:
        color = discord.Color.green()
        tag = "ARB"
    elif arb.arb_percent >= -2.0:
        color = discord.Color.gold()
        tag = "NEAR-ARB"
    else:
        color = discord.Color.orange()
        tag = "NEAR-ARB"

    embed = discord.Embed(
        title=f"{tag} {arb_text} — {opp.team1} vs {opp.team2}",
        description=f"[HLTV Match Page]({opp.hltv_url})",
        color=color,
        timestamp=datetime.utcnow(),
    )

    embed.add_field(name="S (sum of inverses)", value=f"`{arb.sum_inverse:.4f}`", inline=True)
    embed.add_field(name="Arb %", value=f"**{arb_text}**", inline=True)
    embed.add_field(name="\u200b", value="\u200b", inline=True)  # spacer

    prov1_display = _provider_link(opp.provider_team1, opp.url_team1)
    prov2_display = _provider_link(opp.provider_team2, opp.url_team2)

    embed.add_field(
        name=f"Bet {opp.team1}",
        value=_truncate(f"**{opp.odds_team1:.2f}** @ {prov1_display}"),
        inline=True,
    )
    embed.add_field(
        name=f"Bet {opp.team2}",
        value=_truncate(f"**{opp.odds_team2:.2f}** @ {prov2_display}"),
        inline=True,
    )
    embed.add_field(name="\u200b", value="\u200b", inline=True)  # spacer

    if opp.stake_info:
        si = opp.stake_info
        embed.add_field(
            name="$100 Stake Sizing",
            value=_truncate(
                f"**{opp.team1}:** ${si.stake_a:.2f} @ {prov1_display}\n"
                f"**{opp.team2}:** ${si.stake_b:.2f} @ {prov2_display}\n"
                f"Guaranteed profit: **${si.guaranteed_profit:.2f}** ({si.profit_percent:.2f}%)"
            ),
            inline=False,
        )

    embed.set_footer(text="CS2 Arb Scanner  •  HLTV + CSGO500 + Polymarket")
    return embed


def format_cs2_arb_summary_embed(opportunities: list, total_matches: int = 0) -> discord.Embed:
    """Summary embed for a CS2 arb scan showing all results."""
    real_arbs = [o for o in opportunities if o.arb_result.is_arb]
    near_arbs = [o for o in opportunities if not o.arb_result.is_arb]

    if real_arbs:
        color = discord.Color.green()
        title = f"CS2 Arb Scan — {len(real_arbs)} arbitrage(s) found!"
    elif near_arbs:
        color = discord.Color.gold()
        title = f"CS2 Arb Scan — {len(near_arbs)} near-arb(s) found"
    else:
        color = discord.Color.red()
        title = "CS2 Arb Scan — no opportunities found"

    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=datetime.utcnow(),
    )

    if total_matches:
        embed.description = f"Scanned **{total_matches}** matches across HLTV + CSGO500"

    for opp in opportunities[:10]:  # cap at 10 to stay within embed limits
        arb = opp.arb_result
        tag = "ARB" if arb.is_arb else "near"
        # Summary uses plain names (no URLs) to stay under 1024-char field limit
        embed.add_field(
            name=f"[{tag}] {opp.team1} vs {opp.team2}",
            value=_truncate(
                f"**{arb.arb_percent:+.2f}%** | S={arb.sum_inverse:.4f}\n"
                f"{opp.team1} **{opp.odds_team1:.2f}** @ {opp.provider_team1}\n"
                f"{opp.team2} **{opp.odds_team2:.2f}** @ {opp.provider_team2}"
            ),
            inline=False,
        )

    if len(opportunities) > 10:
        embed.set_footer(text=f"Showing top 10 of {len(opportunities)} | CS2 Arb Scanner")
    else:
        embed.set_footer(text="CS2 Arb Scanner  •  HLTV + CSGO500")

    return embed
