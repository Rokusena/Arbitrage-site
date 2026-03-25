"""Discord slash commands for the Polymarket scanner bot."""

import logging
from typing import Optional, Literal

import discord
from discord import app_commands
from discord.ext import commands

from config import BotState, ONLY_POLYMARKET_VS
from persistence import save_state
from .formatter import format_status_embed, format_hltv_odds_embed, format_cs2_arb_embed, format_cs2_arb_summary_embed

logger = logging.getLogger(__name__)


class ScannerCommands(commands.Cog):
    def __init__(self, bot: commands.Bot, state: BotState):
        self.bot = bot
        self.state = state

    @app_commands.command(name="scan", description="Turn scanning on or off (shows arbitrage when available)")
    @app_commands.describe(action="on/off")
    async def scan(self, interaction: discord.Interaction, action: Literal["on", "off"]):
        enabled = (action == "on")
        self.state.scanning = enabled
        # Default behavior: scanning == arbitrage scanning.
        # This avoids relying on new commands (Discord global command updates can be slow).
        setattr(self.state, "arb_enabled", enabled)
        save_state(self.state)
        await interaction.response.send_message(
            f" Scanning {'ON' if enabled else 'OFF'}{' (ARB mode)' if enabled else ''}",
            ephemeral=True,
        )

    @app_commands.command(name="arb", description="Turn NBA Polymarket-vs-Kalshi arbitrage scanning on or off")
    @app_commands.describe(action="on/off")
    async def arb(self, interaction: discord.Interaction, action: Literal["on", "off"]):
        enabled = (action == "on")
        setattr(self.state, "arb_enabled", enabled)
        self.state.scanning = enabled
        save_state(self.state)
        await interaction.response.send_message(
            f" Arb scanning {'ON' if enabled else 'OFF'} (NBA, Polymarket vs Kalshi)",
            ephemeral=True,
        )

    @app_commands.command(name="setchannel", description="Set this channel as the fallback/default alert channel")
    async def setchannel(self, interaction: discord.Interaction):
        if isinstance(interaction.channel, discord.TextChannel):
            self.bot.alert_channel = interaction.channel
            await interaction.response.send_message(
                f" Default channel set to **#{interaction.channel.name}**",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(" This must be used in a text channel.", ephemeral=True)

    @app_commands.command(name="polychannel", description="Set which channel is CS2 vs NBA for Polymarket posting")
    @app_commands.describe(sport="cs2 or nba", channel="Target channel (defaults to current channel)")
    async def polychannel(
        self,
        interaction: discord.Interaction,
        sport: Literal["cs2", "nba"],
        channel: Optional[discord.TextChannel] = None,
    ):
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message(" Please choose a text channel.", ephemeral=True)
            return

        if sport == "cs2":
            self.state.polymarket_cs2_channel_id = target.id
            if hasattr(self.bot, "cs2_channel"):
                self.bot.cs2_channel = target
        else:
            self.state.polymarket_nba_channel_id = target.id
            if hasattr(self.bot, "nba_channel"):
                self.bot.nba_channel = target

        save_state(self.state)
        await interaction.response.send_message(
            f" Polymarket **{sport.upper()}** channel set to **#{target.name}**",
            ephemeral=True,
        )

    @app_commands.command(name="polymarketscope", description="Choose whether to post live games only or all games")
    @app_commands.describe(scope="live = live only, all = live + pre-match")
    async def polymarketscope(self, interaction: discord.Interaction, scope: Literal["live", "all"]):
        self.state.polymarket_live_only = (scope == "live")
        save_state(self.state)
        await interaction.response.send_message(
            f" Polymarket scope set to **{scope.upper()}**",
            ephemeral=True,
        )

    @app_commands.command(name="minarb", description="Set the minimum arbitrage percentage threshold")
    @app_commands.describe(percent="Example: 0 (only real arbs) or -5 (near-arbs for debugging)")
    async def minarb(self, interaction: discord.Interaction, percent: float):
        self.state.min_arb_percent = float(percent)
        save_state(self.state)
        await interaction.response.send_message(
            f" Min arb threshold set to **{self.state.min_arb_percent:.2f}%**",
            ephemeral=True,
        )

    @app_commands.command(name="status", description="Show scanner status")
    async def status(self, interaction: discord.Interaction):
        arb_enabled = bool(getattr(self.state, "arb_enabled", False))
        arb_window_hours = int(getattr(self.state, "arb_window_hours", 48) or 48)
        embed = format_status_embed(
            scanning=self.state.scanning,
            polymarket_cs2_channel_id=getattr(self.state, "polymarket_cs2_channel_id", 0) or 0,
            polymarket_nba_channel_id=getattr(self.state, "polymarket_nba_channel_id", 0) or 0,
            polymarket_live_only=bool(getattr(self.state, "polymarket_live_only", False)),
            min_arb_percent=float(getattr(self.state, "min_arb_percent", 0.0) or 0.0),
            arb_pair_target=ONLY_POLYMARKET_VS or None,
            arb_enabled=arb_enabled,
            arb_window_hours=arb_window_hours,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hltvscan", description="Scrape betting odds from an HLTV match page")
    @app_commands.describe(link="Full HLTV match URL (e.g. https://www.hltv.org/matches/2389948/...)")
    async def hltvscan(self, interaction: discord.Interaction, link: str):
        await interaction.response.defer()  # scraping takes a few seconds
        try:
            from scrapers.hltv import scrape_hltv_odds_async
            data = await scrape_hltv_odds_async(link)

            if not data["odds"]:
                await interaction.followup.send("No odds found on that page. The match may not have betting data yet.")
                return

            embed = format_hltv_odds_embed(data)
            await interaction.followup.send(embed=embed)

        except ValueError as e:
            await interaction.followup.send(f"Invalid link: {e}")
        except Exception as e:
            logger.exception("hltvscan failed")
            await interaction.followup.send(f"Scraping failed: {e}")

    @app_commands.command(name="cs2arb", description="Scan HLTV + CSGO500 for CS2 arbitrage opportunities")
    @app_commands.describe(
        minarb="Minimum arb% threshold (default -5, use 0 for real arbs only)",
        event_url="HLTV event/matches URL (optional, uses default tournament)",
    )
    async def cs2arb(
        self,
        interaction: discord.Interaction,
        minarb: Optional[float] = -5.0,
        event_url: Optional[str] = None,
    ):
        await interaction.response.defer()  # scraping takes a while
        try:
            from scrapers.cs2_arb import scan_cs2_arbs_async

            opps = await scan_cs2_arbs_async(
                event_url=event_url,
                min_arb_percent=minarb,
            )

            if not opps:
                await interaction.followup.send(
                    "No arbitrage opportunities found. Try lowering the threshold with `minarb` (e.g. `-10`)."
                )
                return

            # Send summary embed first
            summary = format_cs2_arb_summary_embed(opps)
            await interaction.followup.send(embed=summary)

            # Send individual embeds for real arbs or top 3 near-arbs
            real_arbs = [o for o in opps if o.arb_result.is_arb]
            to_show = real_arbs if real_arbs else opps[:3]

            for opp in to_show:
                embed = format_cs2_arb_embed(opp)
                await interaction.followup.send(embed=embed)

        except Exception as e:
            logger.exception("cs2arb failed")
            await interaction.followup.send(f"CS2 arb scan failed: {e}")


async def setup_commands(bot: commands.Bot, state: BotState):
    cog = ScannerCommands(bot, state)
    await bot.add_cog(cog)
    logger.info("Slash commands registered")
    return cog
