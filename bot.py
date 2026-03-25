"""\
Discord bot runtime.\
\
Modes:\
- BOT_MODE=polymarket_live: post Polymarket odds for CS2 (single channel)\
- BOT_MODE=polymarket_live_split: post Polymarket odds for CS2 + NBA (split channels)\
- BOT_MODE=arb_polymarket_kalshi: compute and post Polymarket-vs-Kalshi arbitrage\
\
The arbitrage/matching engine lives in core/.\
"""\

import asyncio
import logging
import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional

# Load .env file if it exists
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

import discord
from discord.ext import commands, tasks

import aiohttp

from config import (
    DISCORD_TOKEN,
    DISCORD_GUILD_ID,
    SCAN_INTERVAL_SECONDS,
    NO_ARB_TIMEOUT,
    MESSAGE_COOLDOWN,
    BOT_MODE,
    MAX_POLYMARKET_LIVE_ALERTS,
    POLYMARKET_CS2_CHANNEL_ID,
    POLYMARKET_NBA_CHANNEL_ID,
    POLYMARKET_CS2_TAG_ID,
    POLYMARKET_NBA_TAG_ID,
)
from adapters import PolymarketAdapter
from discord_bot import (
    setup_commands,
    format_polymarket_live_odds_message,
    format_polymarket_live_expired_message,
    format_arb_opportunity_embed,
    format_arb_expired_embed,
)
from persistence import load_state, save_state

from core.matcher import MarketMatcher


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("bot.log", encoding="utf-8")],
)
logger = logging.getLogger(__name__)


def _has_module(name: str) -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


class ActivePostedMessage:
    def __init__(self, message: discord.Message, key: str):
        self.message = message
        self.key = key
        self.created_at = datetime.now(timezone.utc)
        self.last_seen = datetime.now(timezone.utc)
        self.last_update = datetime.now(timezone.utc)
        self.expired = False

    def should_expire(self) -> bool:
        if self.expired:
            return False
        no_seen_seconds = (datetime.now(timezone.utc) - self.last_seen).total_seconds()
        return no_seen_seconds >= NO_ARB_TIMEOUT

    def is_on_cooldown(self) -> bool:
        age = (datetime.now(timezone.utc) - self.created_at).total_seconds()
        return age < MESSAGE_COOLDOWN


class PolymarketScannerBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents, description="Polymarket Scanner")

        self.state = load_state()
        self.adapters = {"polymarket": PolymarketAdapter()}
        # Always create Kalshi adapter so `/arb on` can work without restarting.
        try:
            from adapters import KalshiAdapter

            self.adapters["kalshi"] = KalshiAdapter()
        except Exception as e:
            logger.warning(f"Kalshi adapter not available: {e}")

        self.alert_channel: Optional[discord.TextChannel] = None
        self.cs2_channel: Optional[discord.TextChannel] = None
        self.nba_channel: Optional[discord.TextChannel] = None

        # key -> ActivePostedMessage
        self.active_messages: Dict[str, ActivePostedMessage] = {}
        self.message_cooldowns: Dict[str, datetime] = {}
        self._did_guild_sync = False

    async def setup_hook(self):
        logger.info("Setting up bot...")
        await setup_commands(self, self.state)

        try:
            if DISCORD_GUILD_ID:
                guild = discord.Object(id=DISCORD_GUILD_ID)
                synced = await self.tree.sync(guild=guild)
                logger.info(f"Synced {len(synced)} command(s) to guild {DISCORD_GUILD_ID}")
            else:
                synced = await self.tree.sync()
                logger.info(f"Synced {len(synced)} global command(s)")
        except Exception as e:
            logger.error(f"Failed to sync commands: {e}")

        self.scan_loop.start()

    async def on_ready(self):
        logger.info(f"Bot is ready! Logged in as {self.user}")
        logger.info(f"Python: {sys.executable}")

        # If DISCORD_GUILD_ID isn't set, global slash-command propagation can take a while.
        # Sync per-guild once to make new commands (like /arb) appear immediately.
        if not self._did_guild_sync and not DISCORD_GUILD_ID:
            try:
                total = 0
                for g in self.guilds:
                    synced = await self.tree.sync(guild=discord.Object(id=g.id))
                    total += len(synced)
                logger.info(f"Per-guild command sync complete (total commands synced per guild: {total})")
            except Exception as e:
                logger.warning(f"Per-guild command sync failed: {e}")
            self._did_guild_sync = True

        # Pick a default channel if not configured
        for guild in self.guilds:
            for channel in guild.text_channels:
                if channel.permissions_for(guild.me).send_messages:
                    self.alert_channel = channel
                    logger.info(f"Default alert channel: #{channel.name} ({guild.name})")
                    break
            if self.alert_channel:
                break

        # Resolve split channels (state overrides env)
        cs2_id = getattr(self.state, "polymarket_cs2_channel_id", 0) or POLYMARKET_CS2_CHANNEL_ID
        nba_id = getattr(self.state, "polymarket_nba_channel_id", 0) or POLYMARKET_NBA_CHANNEL_ID
        self.cs2_channel = await self._resolve_text_channel(int(cs2_id)) if cs2_id else None
        self.nba_channel = await self._resolve_text_channel(int(nba_id)) if nba_id else None

        if self.cs2_channel:
            logger.info(f"CS2 channel: #{self.cs2_channel.name}")
        if self.nba_channel:
            logger.info(f"NBA channel: #{self.nba_channel.name}")

    async def close(self):
        logger.info("Shutting down bot...")
        self.scan_loop.cancel()

        for adapter in self.adapters.values():
            if hasattr(adapter, "close"):
                await adapter.close()

        save_state(self.state)
        await super().close()

    async def _resolve_text_channel(self, channel_id: int) -> Optional[discord.TextChannel]:
        if not channel_id:
            return None
        ch = self.get_channel(channel_id)
        if isinstance(ch, discord.TextChannel):
            return ch
        for guild in self.guilds:
            candidate = guild.get_channel(channel_id)
            if isinstance(candidate, discord.TextChannel):
                return candidate
        return None

    def _market_key(self, market, sport: str) -> str:
        raw = getattr(market, "raw_data", None) or {}
        market_id = raw.get("id") or raw.get("condition_id") or raw.get("slug")
        sport_part = (sport or "default").strip().lower()
        return f"polymarket|{sport_part}|{market_id or market.market_key}"

    @tasks.loop(seconds=SCAN_INTERVAL_SECONDS)
    async def scan_loop(self):
        if not getattr(self.state, "scanning", False):
            return
        if not self.alert_channel and not self.cs2_channel and not self.nba_channel:
            logger.warning("No Discord channel available; skipping scan")
            return

        try:
            if bool(getattr(self.state, "arb_enabled", False)):
                await self._scan_arb_polymarket_kalshi_nba()
            elif BOT_MODE == "polymarket_live_split":
                await self._scan_split()
            else:
                await self._scan_single()
        except Exception as e:
            logger.error(f"Error in scan loop: {e}", exc_info=True)

    async def _scan_arb_polymarket_kalshi_nba(self):
        channel = self.nba_channel or self.alert_channel or self.cs2_channel
        if not channel:
            return

        min_percent = float(getattr(self.state, "min_arb_percent", 0.0) or 0.0)
        # Use a very large window (30 days) to allow cross-platform matching regardless of game date
        # Arbitrage opportunities exist when the same teams play - exact date matching is optional
        window_hours = int(getattr(self.state, "arb_window_hours", 720) or 720)  # 30 days default

        poly: PolymarketAdapter = self.adapters["polymarket"]
        kalshi = self.adapters.get("kalshi")
        if kalshi is None:
            return

        # Pick a tag id that actually yields matchup markets.
        nba_tag_candidates: list[str] = []
        if (POLYMARKET_NBA_TAG_ID or "").strip():
            nba_tag_candidates.append((POLYMARKET_NBA_TAG_ID or "").strip())
        # Stable Gamma tag for "NBA" is commonly 745.
        # We include it as a strong fallback to avoid accidentally choosing "NBA Championship", etc.
        nba_tag_candidates.append("745")
        if hasattr(poly, "resolve_tag_id"):
            resolved_nba = await poly.resolve_tag_id("nba")
            resolved_basketball = await poly.resolve_tag_id("basketball")
            if resolved_nba:
                nba_tag_candidates.append(resolved_nba)
            if resolved_basketball:
                nba_tag_candidates.append(resolved_basketball)

        # De-dup while preserving order
        seen_tags: set[str] = set()
        nba_tag_candidates = [t for t in nba_tag_candidates if not (t in seen_tags or seen_tags.add(t))]

        poly_markets = []
        chosen_tag = ""
        for candidate in nba_tag_candidates:
            try:
                pm = await poly.fetch_markets_for_tag(candidate, live_only=False, label="NBA", sport="nba")
            except Exception:
                pm = []
            if pm:
                poly_markets = pm
                chosen_tag = candidate
                break

        if not poly_markets:
            logger.warning(
                "Could not find any Polymarket NBA matchup markets via tag_id. "
                "Set POLYMARKET_NBA_TAG_ID to the Polymarket 'Sports > NBA > Games' tag id."
            )
            return

        logger.info(f"Using Polymarket NBA tag_id={chosen_tag} (parsed {len(poly_markets)} matchup markets)")

        # Fetch upcoming NBA markets from Polymarket + Kalshi.
        kalshi_markets = await kalshi.safe_fetch(live_only=False)

        now = datetime.now(timezone.utc)
        window_end = now + timedelta(hours=max(1, window_hours))
        window_start = now - timedelta(hours=6)

        def _to_aware(dt: Optional[datetime]) -> Optional[datetime]:
            if dt is None:
                return None
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt

        def _in_window(m) -> bool:
            st = _to_aware(getattr(m, "start_time", None))
            if st is None:
                return False
            return window_start <= st <= window_end

        # Filter Polymarket to the window.
        poly_markets = [m for m in poly_markets if _in_window(m)]

        # For Kalshi, DON'T filter by time window - we want to match by teams regardless of date
        # This allows cross-platform arbitrage even when the same teams play on different dates
        from core.matcher import normalize_team_name, TEAM_ALIASES
        
        # Build set of canonical NBA team names
        NBA_TEAMS = {
            "atlanta hawks", "boston celtics", "brooklyn nets", "charlotte hornets",
            "chicago bulls", "cleveland cavaliers", "dallas mavericks", "denver nuggets",
            "detroit pistons", "golden state warriors", "houston rockets", "indiana pacers",
            "los angeles lakers", "los angeles clippers", "memphis grizzlies", "miami heat",
            "milwaukee bucks", "minnesota timberwolves", "new orleans pelicans", "new york knicks",
            "oklahoma city thunder", "orlando magic", "philadelphia 76ers", "phoenix suns",
            "portland trail blazers", "sacramento kings", "san antonio spurs", "toronto raptors",
            "utah jazz", "washington wizards"
        }
        
        def _is_nba_market(m) -> bool:
            team_a = normalize_team_name(getattr(m, "team_a", ""))
            team_b = normalize_team_name(getattr(m, "team_b", ""))
            return team_a in NBA_TEAMS and team_b in NBA_TEAMS
        
        # Use ALL Kalshi markets (no time window filter) - match by teams only
        kalshi_in_window_raw = kalshi_markets
        
        logger.info(f"Using {len(kalshi_in_window_raw)} Kalshi markets (no time window filter for cross-platform matching)")
        
        kalshi_in_window = kalshi_in_window_raw
        kalshi_markets = [m for m in kalshi_in_window if _is_nba_market(m)]

        matcher = MarketMatcher(time_tolerance_minutes=180)
        matcher.add_markets(poly_markets)
        matcher.add_markets(kalshi_markets)

        opportunities = matcher.find_arbitrage_opportunities(min_percent)
        logger.info(f"Found {len(opportunities)} arb opportunities (min {min_percent}%)")

        # If Kalshi is disabled or returned no markets, fall back to posting Polymarket odds directly
        if not kalshi_markets or not opportunities:
            logger.info("No cross-platform arbs found; posting Polymarket NBA markets directly")
            seen = await self._post_market_list(channel, poly_markets[:MAX_POLYMARKET_LIVE_ALERTS], sport="nba")
            await self._expire_missing(seen)
            return

        opportunities = opportunities[:MAX_POLYMARKET_LIVE_ALERTS]

        seen: set[str] = set()
        for matched in opportunities:
            key = f"arb|{matched.market_key}"
            seen.add(key)
            await self._upsert_arb_message(channel, key, matched)

        await self._expire_missing(seen)

    async def _upsert_arb_message(self, channel: discord.TextChannel, key: str, matched):
        embed = format_arb_opportunity_embed(matched, datetime.now(timezone.utc))

        if key in self.active_messages:
            active = self.active_messages[key]
            active.last_seen = datetime.now(timezone.utc)
            setattr(active, "_last_arb", matched)
            if not active.expired:
                try:
                    await active.message.edit(embed=embed)
                    active.last_update = datetime.now(timezone.utc)
                except discord.NotFound:
                    del self.active_messages[key]
                except discord.HTTPException as e:
                    logger.warning(f"Failed to edit message: {e}")
                except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                    logger.warning(f"Transient network error editing message (arb): {e}")
            return

        last = self.message_cooldowns.get(key)
        if last and (datetime.now(timezone.utc) - last).total_seconds() < MESSAGE_COOLDOWN:
            return

        try:
            msg = await channel.send(embed=embed)
            apm = ActivePostedMessage(msg, key)
            setattr(apm, "_last_arb", matched)
            self.active_messages[key] = apm
            self.message_cooldowns[key] = datetime.now(timezone.utc)
        except discord.HTTPException as e:
            logger.error(f"Failed to send message: {e}")
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
            logger.warning(f"Transient network error sending message (arb): {e}")

    @scan_loop.before_loop
    async def before_scan_loop(self):
        await self.wait_until_ready()

    async def _scan_single(self):
        poly: PolymarketAdapter = self.adapters["polymarket"]
        live_only = bool(getattr(self.state, "polymarket_live_only", False))

        markets = await poly.fetch_markets_for_tag(POLYMARKET_CS2_TAG_ID, live_only=live_only, label="CS2", sport="cs2")
        channel = self.alert_channel
        if not channel:
            return

        seen = await self._post_market_list(channel, markets, sport="cs2")
        await self._expire_missing(seen)

    async def _scan_split(self):
        poly: PolymarketAdapter = self.adapters["polymarket"]
        live_only = bool(getattr(self.state, "polymarket_live_only", False))

        cs2_channel = self.cs2_channel or self.alert_channel
        nba_channel = self.nba_channel or self.alert_channel

        nba_tag = (POLYMARKET_NBA_TAG_ID or "").strip()
        if hasattr(poly, "resolve_tag_id"):
            if not nba_tag:
                nba_tag = await poly.resolve_tag_id("nba") or await poly.resolve_tag_id("basketball") or ""
            else:
                # If configured tag produces no matchup markets, fallback.
                try:
                    probe = await poly.fetch_markets_for_tag(nba_tag, live_only=live_only, label="NBA", sport="nba")
                    if not probe:
                        nba_tag = await poly.resolve_tag_id("basketball") or await poly.resolve_tag_id("nba") or nba_tag
                except Exception:
                    pass

        async def _fetch(tag: str, label: str):
            if not tag:
                return []
            sport = "nba" if label.strip().lower() == "nba" else "cs2"
            return await poly.fetch_markets_for_tag(tag, live_only=live_only, label=label, sport=sport)

        cs2_markets, nba_markets = await asyncio.gather(
            _fetch(POLYMARKET_CS2_TAG_ID, "CS2"),
            _fetch(nba_tag, "NBA"),
        )

        seen_all = set()
        if cs2_channel:
            seen_all |= await self._post_market_list(cs2_channel, cs2_markets, sport="cs2")
        if nba_channel and nba_tag:
            seen_all |= await self._post_market_list(nba_channel, nba_markets, sport="nba")

        await self._expire_missing(seen_all)

    async def _post_market_list(self, channel: discord.TextChannel, markets: list, sport: str) -> set[str]:
        epoch_utc = datetime(1970, 1, 1, tzinfo=timezone.utc)
        now_utc = datetime.now(timezone.utc)
        live_only = bool(getattr(self.state, "polymarket_live_only", False))

        def sort_key(m):
            st = m.start_time or epoch_utc
            is_live = bool(getattr(m, "is_live", False))
            if live_only:
                return (st,)
            # all-markets: show live first, then soonest upcoming
            if is_live:
                bucket = 0
            elif m.start_time and m.start_time.tzinfo and m.start_time >= now_utc:
                bucket = 1
            else:
                bucket = 2
            return (bucket, st)

        markets_sorted = list(markets or [])
        markets_sorted = sorted(markets_sorted, key=sort_key, reverse=live_only)
        markets_sorted = markets_sorted[:MAX_POLYMARKET_LIVE_ALERTS]

        seen: set[str] = set()
        for m in markets_sorted:
            key = self._market_key(m, sport=sport)
            seen.add(key)
            await self._upsert_market_message(channel, key, m)
        return seen

    async def _upsert_market_message(self, channel: discord.TextChannel, key: str, market):
        embed = format_polymarket_live_odds_message(market, datetime.now(timezone.utc))

        if key in self.active_messages:
            active = self.active_messages[key]
            active.last_seen = datetime.now(timezone.utc)
            setattr(active, "_last_market", market)
            if not active.expired:
                try:
                    await active.message.edit(embed=embed)
                    active.last_update = datetime.now(timezone.utc)
                except discord.NotFound:
                    del self.active_messages[key]
                except discord.HTTPException as e:
                    logger.warning(f"Failed to edit message: {e}")
                except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                    logger.warning(f"Transient network error editing message: {e}")
            return

        # cooldown gate
        last = self.message_cooldowns.get(key)
        if last and (datetime.now(timezone.utc) - last).total_seconds() < MESSAGE_COOLDOWN:
            return

        try:
            msg = await channel.send(embed=embed)
            apm = ActivePostedMessage(msg, key)
            setattr(apm, "_last_market", market)
            self.active_messages[key] = apm
            self.message_cooldowns[key] = datetime.now(timezone.utc)
        except discord.HTTPException as e:
            logger.error(f"Failed to send message: {e}")
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
            logger.warning(f"Transient network error sending message: {e}")

    async def _expire_missing(self, seen_keys: set[str]):
        to_remove = []
        for key, active in list(self.active_messages.items()):
            if active.expired:
                continue
            if key not in seen_keys and active.should_expire():
                try:
                    embed = None

                    if key.startswith("arb|"):
                        placeholder = getattr(active, "_last_arb", None)
                        if placeholder is not None:
                            embed = format_arb_expired_embed(placeholder)
                        else:
                            embed = discord.Embed(
                                title="NO LONGER SEEN (ARB)",
                                description="This opportunity is no longer being posted/updated.",
                                color=discord.Color.dark_grey(),
                                timestamp=datetime.now(timezone.utc),
                            )
                    else:
                        placeholder = getattr(active, "_last_market", None)
                        if placeholder is not None:
                            embed = format_polymarket_live_expired_message(placeholder)
                        else:
                            embed = discord.Embed(
                                title=" NO LONGER SEEN (Polymarket)",
                                description="This market is no longer being posted/updated.",
                                color=discord.Color.dark_grey(),
                                timestamp=datetime.now(timezone.utc),
                            )

                    await active.message.edit(embed=embed)
                    active.expired = True
                    to_remove.append(key)
                except discord.HTTPException:
                    to_remove.append(key)

        for key in to_remove:
            self.active_messages.pop(key, None)


def main():
    token = DISCORD_TOKEN or os.getenv("DISCORD_TOKEN")
    if not token:
        logger.error("DISCORD_TOKEN not set")
        sys.exit(1)

    bot = PolymarketScannerBot()
    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        logger.error("Invalid Discord token")
        sys.exit(1)


if __name__ == "__main__":
    main()
