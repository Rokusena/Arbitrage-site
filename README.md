# CS2 & Sports Arbitrage Bot

A Discord bot that scans multiple betting platforms for esports (CS2) and sports (NBA) odds, identifies arbitrage opportunities, and posts real-time alerts to Discord channels.

## Features

- **Multi-platform odds scanning** — Polymarket, Kalshi, The Odds API, CSGO500
- **Arbitrage detection** — Finds profitable discrepancies between platforms with configurable thresholds
- **Real-time Discord alerts** — Posts live odds and arbitrage opportunities to designated channels
- **Multiple bot modes:**
  - `polymarket_live` — Post Polymarket odds for CS2 matches (single channel)
  - `polymarket_live_split` — Post CS2 + NBA odds into separate Discord channels
  - `arb` — Full cross-platform arbitrage scanner
- **Slash commands** — Control scanning, set thresholds, and view status from Discord
- **Stake sizing** — Calculate optimal bet allocation for arbitrage positions

## Project Structure

```
├── bot.py                 # Main entry point — Discord bot runtime
├── config.py              # Configuration & environment variable loading
├── requirements.txt       # Python dependencies
├── run_bot.ps1            # PowerShell launcher script
├── adapters/              # Platform API integrations
│   ├── base.py            #   Base adapter interface
│   ├── polymarket.py      #   Polymarket CLOB API
│   ├── kalshi.py          #   Kalshi trading API
│   └── custom_feed.py     #   Custom odds feed adapter
├── core/                  # Arbitrage engine
│   ├── arb_math.py        #   Arbitrage math (implied probability, profit %)
│   ├── matcher.py         #   Cross-platform market matching
│   └── stake_sizer.py     #   Optimal stake calculations
├── scrapers/              # Web scrapers for odds sources
│   ├── hltv.py            #   HLTV match data scraper
│   ├── csgo500.py         #   CSGO500 odds scraper
│   └── cs2_arb.py         #   CS2 arbitrage aggregator
├── discord_bot/           # Discord bot UI layer
│   ├── commands.py        #   Slash command definitions
│   └── formatter.py       #   Embed/message formatting
├── persistence/           # State persistence (JSON-based)
├── tests/                 # Test & debug scripts
└── data/                  # Runtime data (gitignored)
```

## Setup

### Prerequisites

- Python 3.11+
- A Discord bot token ([Discord Developer Portal](https://discord.com/developers/applications))

### Installation

1. **Clone the repository:**
   ```bash
   git clone <repo-url>
   cd arbitrage-bot
   ```

2. **Create a virtual environment:**
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # Linux/Mac
   .venv\Scripts\activate     # Windows
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Edit .env with your API keys and tokens
   ```

5. **Run the bot:**
   ```bash
   python bot.py
   ```
   Or on Windows PowerShell:
   ```powershell
   .\run_bot.ps1
   ```

## Configuration

All configuration is done through environment variables (see [.env.example](.env.example)):

| Variable | Required | Description |
|---|---|---|
| `DISCORD_TOKEN` | Yes | Discord bot token |
| `ODDS_API_KEY` | No | The Odds API key for sportsbook data |
| `KALSHI_API_KEY` | No | Kalshi API key |
| `POLYMARKET_API_KEY` | No | Polymarket API key |
| `BOT_MODE` | No | Bot operating mode (default: `polymarket_live`) |
| `MIN_ARB_PERCENT` | No | Minimum arbitrage % to alert on (default: `-5`) |

## How It Works

1. **Adapters** fetch odds from each betting platform via their APIs
2. **Matcher** normalizes team names and pairs up the same match across platforms
3. **Arb Math** calculates implied probabilities and identifies when the combined inverse odds sum < 1 (guaranteed profit)
4. **Discord Bot** posts formatted alerts with odds, profit %, and suggested stakes

## License

This project is for personal/educational use.
