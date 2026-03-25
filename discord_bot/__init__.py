"""Discord bot package."""

from .commands import setup_commands
from .formatter import (
    format_polymarket_live_odds_message,
    format_polymarket_live_expired_message,
    format_status_embed,
    format_arb_opportunity_embed,
    format_arb_expired_embed,
    format_hltv_odds_embed,
    format_cs2_arb_embed,
    format_cs2_arb_summary_embed,
)

__all__ = [
    "setup_commands",
    "format_polymarket_live_odds_message",
    "format_polymarket_live_expired_message",
    "format_status_embed",
    "format_arb_opportunity_embed",
    "format_arb_expired_embed",
    "format_hltv_odds_embed",
    "format_cs2_arb_embed",
    "format_cs2_arb_summary_embed",
]
