"""
HLTV event scraper — scrapes ALL matches from a tournament page,
opens each match to read the bookmaker odds table, then merges
CSGO500 odds as an additional provider.

Output: one JSON file per match — {Team1}vs{Team2}odds.json
"""

import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from bs4 import BeautifulSoup
import json
import os
import re
import time
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

CSGO500_URL = (
    "https://csgo500.com/sports?bt-path=%2Fcounter-strike%2Fcounter-strike-2"
    "%2Fs--pgl-cluj-napoca-2026-2631219308293918731"
)


# ── helpers ──────────────────────────────────────────────────────────

def _normalize(name: str) -> str:
    """Lowercase, strip whitespace, remove common suffixes for fuzzy matching."""
    return re.sub(r"\s+", " ", name).strip().lower()


def _match_teams(t1a: str, t2a: str, t1b: str, t2b: str) -> bool:
    """Return True if two team pairs refer to the same match (order-insensitive)."""
    a = {_normalize(t1a), _normalize(t2a)}
    b = {_normalize(t1b), _normalize(t2b)}
    return a == b


def _make_driver():
    """Create an undetected Chrome driver (HLTV uses Cloudflare)."""
    opts = uc.ChromeOptions()
    opts.add_argument("--start-maximized")
    return uc.Chrome(options=opts, version_main=144)


# ── single match scraper ─────────────────────────────────────────────

def scrape_hltv_match_odds(driver, url: str) -> dict:
    """
    Given an already-open driver, navigate to a single HLTV match page
    and return {"team1", "team2", "url", "odds": [...]}.
    """
    driver.get(url)
    try:
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.CLASS_NAME, "provider"))
        )
    except Exception:
        # Page loaded but no betting table — return empty odds
        pass

    soup = BeautifulSoup(driver.page_source, "html.parser")

    team1_elem = soup.select_one(".team1-gradient .teamName")
    team2_elem = soup.select_one(".team2-gradient .teamName")
    team1 = team1_elem.text.strip() if team1_elem else "Team1"
    team2 = team2_elem.text.strip() if team2_elem else "Team2"

    odds_list = []
    for p in soup.find_all("tr", class_="provider"):
        provider_name = ""
        img_elem = p.select_one("td img")
        if img_elem and img_elem.get("alt"):
            provider_name = img_elem["alt"].replace("Logo for ", "").replace(" Row", "").strip()
        if not provider_name:
            link_elem = p.select_one("td a")
            if link_elem:
                provider_name = link_elem.get("title") or link_elem.text.strip()
        if not provider_name:
            continue

        odds_cells = p.select("td.odds-cell")
        if len(odds_cells) < 2:
            continue
        # Extract bookmaker link (clicking odds on HLTV opens the bookie)
        bet_url = ""
        link_elem = p.select_one("td a[href]")
        if link_elem:
            href = link_elem.get("href", "")
            if href.startswith("http"):
                bet_url = href
            elif href.startswith("/"):
                bet_url = f"https://www.hltv.org{href}"

        try:
            o1 = float(odds_cells[0].text.strip())
            o2 = float(odds_cells[1].text.strip())
            if 1.0 <= o1 <= 100 and 1.0 <= o2 <= 100:
                odds_list.append({
                    "provider": provider_name,
                    f"{team1}_odds": o1,
                    f"{team2}_odds": o2,
                    "url": bet_url,
                })
        except ValueError:
            continue

    return {"team1": team1, "team2": team2, "url": url, "odds": odds_list}


# ── event page scraper ───────────────────────────────────────────────

def _scrape_hltv_matches(event_url: str) -> list:
    """
    Scrape HLTV event page for match links and odds (HLTV bookmakers only).
    Returns a list of result dicts.
    """

    # Extract event name slug from URL to filter match links
    # e.g. "https://www.hltv.org/events/8047/matches" → need event name
    # We'll get it from the page itself, or from match links that share a common suffix
    event_id = None
    event_id_match = re.search(r"/events/(\d+)/", event_url)
    if event_id_match:
        event_id = event_id_match.group(1)

    # ── step 1: get match links from event page ──
    print("[HLTV] Opening event page...")
    driver = _make_driver()
    try:
        driver.get(event_url)
        # Wait for the page to load match links
        try:
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a[href*='/matches/']"))
            )
        except Exception:
            time.sleep(8)
        soup = BeautifulSoup(driver.page_source, "html.parser")

        # Detect event name slug from the page:
        # 1. Try the <title> tag (e.g. "PGL Cluj-Napoca 2026 Matches | HLTV.org")
        # 2. Or find the most common suffix among -vs- match links
        event_suffix = None

        # Method 1: page title
        title_tag = soup.find("title")
        if title_tag:
            title_text = title_tag.text.strip()
            # "PGL Cluj-Napoca 2026 Matches | HLTV.org" → "pgl-cluj-napoca-2026"
            if "Matches" in title_text:
                raw_name = title_text.split("Matches")[0].strip()
                if raw_name and "Counter-Strike" not in raw_name:
                    event_suffix = raw_name.lower().replace(" ", "-")
                    print(f"[HLTV] Event name from title: {event_suffix}")

        # Method 2: fallback — find most common suffix among match URLs
        if not event_suffix:
            vs_links = []
            for a in soup.select("a[href*='/matches/']"):
                href = a.get("href", "")
                if "-vs-" in href and re.search(r"/matches/\d+/", href):
                    slug = href.rstrip("/").split("/")[-1]
                    vs_idx = slug.rfind("-vs-")
                    if vs_idx >= 0:
                        # after "-vs-" is "teamB-event-name"
                        # We can't easily split team from event, so collect all suffixes
                        vs_links.append(slug)

            if vs_links:
                # Find the longest common suffix among all slugs
                from collections import Counter
                # Extract last N tokens from each slug and find what's common
                suffix_counts = Counter()
                for slug in vs_links:
                    parts = slug.split("-")
                    # Try suffixes of length 3,4,5... tokens
                    for length in range(3, min(len(parts), 8)):
                        candidate = "-".join(parts[-length:])
                        suffix_counts[candidate] += 1
                # The event slug should appear in most/all links
                threshold = max(2, len(vs_links) * 0.4)
                best = None
                for suffix, count in suffix_counts.most_common():
                    if count >= threshold and len(suffix.split("-")) >= 3:
                        best = suffix
                        break
                if best:
                    event_suffix = best
                    print(f"[HLTV] Event name from links: {event_suffix}")

        match_links = set()
        for a in soup.select("a[href*='/matches/']"):
            href = a.get("href", "")
            if not re.search(r"/matches/\d+/", href):
                continue
            if "-vs-" not in href:
                continue
            # Filter to this tournament only
            if event_suffix and event_suffix not in href.lower():
                continue
            full = href if href.startswith("http") else f"https://www.hltv.org{href}"
            match_links.add(full)

        match_links = sorted(match_links)
        print(f"[HLTV] Found {len(match_links)} match links")

        # ── step 2: scrape each match ──
        all_results = []
        for i, link in enumerate(match_links, 1):
            print(f"[HLTV] Scraping match {i}/{len(match_links)}: {link}")
            try:
                result = scrape_hltv_match_odds(driver, link)
                all_results.append(result)
                print(f"  {result['team1']} vs {result['team2']} — {len(result['odds'])} providers")
            except Exception as e:
                print(f"  FAILED: {e}")
            time.sleep(1)  # be polite
    finally:
        driver.quit()

    return all_results


def _scrape_csgo500(csgo500_url: str) -> list:
    """Scrape CSGO500 in a separate function for parallel execution."""
    try:
        from scrapers.csgo500 import scrape_csgo500_odds
        return scrape_csgo500_odds(csgo500_url)
    except Exception as e:
        print(f"[CSGO500] Scraping failed: {e}")
        return []


def scrape_hltv_event(event_url: str, csgo500_url: str | None = CSGO500_URL) -> list:
    """
    Scrape HLTV + CSGO500 in parallel, merge results, save JSON files.
    Returns a list of result dicts.
    """
    # Run HLTV and CSGO500 in parallel using threads.
    # CSGO500 starts first (it takes longer due to Cloudflare wait).
    # HLTV starts after a 5s delay to avoid chromedriver patching race condition.
    with ThreadPoolExecutor(max_workers=2) as pool:
        csgo500_future = pool.submit(_scrape_csgo500, csgo500_url) if csgo500_url else None
        time.sleep(5)  # let CSGO500 finish patching chromedriver first
        hltv_future = pool.submit(_scrape_hltv_matches, event_url)

        all_results = hltv_future.result()
        csgo500_odds = csgo500_future.result() if csgo500_future else []

    # Merge CSGO500 into each match and save
    for result in all_results:
        t1, t2 = result["team1"], result["team2"]

        # Find matching CSGO500 entry
        for c5 in csgo500_odds:
            if _match_teams(t1, t2, c5["team1"], c5["team2"]):
                # Determine correct order
                if _normalize(t1) == _normalize(c5["team1"]):
                    o1, o2 = c5["odds1"], c5["odds2"]
                else:
                    o1, o2 = c5["odds2"], c5["odds1"]
                result["odds"].append({
                    "provider": "CSGO500",
                    f"{t1}_odds": o1,
                    f"{t2}_odds": o2,
                    "url": csgo500_url or CSGO500_URL,
                })
                break

        # Build final JSON
        match_data = {
            "game": f"{t1} vs {t2}",
            "team1": t1,
            "team2": t2,
            "hltv_url": result["url"],
            "odds": result["odds"],
        }

        # Sanitize filename — remove characters invalid on Windows
        safe_t1 = re.sub(r'[<>:"/\\|?*]', '', t1)
        safe_t2 = re.sub(r'[<>:"/\\|?*]', '', t2)
        filename = f"{safe_t1}vs{safe_t2}odds.json".replace(" ", "")
        filepath = os.path.join("data", filename)
        os.makedirs("data", exist_ok=True)

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(match_data, f, indent=2, ensure_ascii=False)
        print(f"  Saved {filepath} ({len(result['odds'])} providers)")

    return all_results


# ── single-match function (kept for Discord /hltvscan command) ───────

def scrape_hltv_odds(url: str) -> dict:
    """Scrape a single HLTV match page (used by the /hltvscan Discord command)."""
    if "hltv.org/matches/" not in url:
        raise ValueError("Not a valid HLTV match URL.")
    driver = _make_driver()
    try:
        return scrape_hltv_match_odds(driver, url)
    finally:
        driver.quit()


async def scrape_hltv_odds_async(url: str) -> dict:
    """Async wrapper for the Discord bot."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, scrape_hltv_odds, url)


# ── CLI ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    event_url = (
        sys.argv[1] if len(sys.argv) > 1
        else "https://www.hltv.org/events/8047/matches"
    )
    c5_url = sys.argv[2] if len(sys.argv) > 2 else CSGO500_URL

    results = scrape_hltv_event(event_url, csgo500_url=c5_url)
    print(f"\n{'='*60}")
    print(f"Done! Scraped {len(results)} matches total.")
    for r in results:
        providers = [o["provider"] for o in r["odds"]]
        print(f"  {r['team1']} vs {r['team2']}  —  {', '.join(providers)}")
