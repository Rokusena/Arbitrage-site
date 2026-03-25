"""
CSGO500 scraper — returns a simple list of match odds.
Used by hltv.py to merge CSGO500 as a provider alongside HLTV bookmakers.
"""

import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import time


def scrape_csgo500_odds(url: str) -> list:
    """
    Scrape betting odds from a CSGO500 tournament page.
    Returns a list of dicts:
        [{"team1": "...", "team2": "...", "odds1": 1.56, "odds2": 2.32}, ...]
    """
    if "csgo500.com" not in url:
        raise ValueError("Not a valid CSGO500 URL.")

    options = uc.ChromeOptions()
    options.add_argument("--start-maximized")

    driver = uc.Chrome(options=options, version_main=144)
    try:
        print("[CSGO500] Opening page... (don't close Chrome!)")
        driver.get(url)

        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        WebDriverWait(driver, 30).until(EC.presence_of_element_located((By.ID, "betby")))
        time.sleep(8)

        # Dismiss popups
        try:
            driver.execute_script("""
                document.querySelectorAll('button').forEach(b => {
                    if (b.textContent.includes('Block') || b.textContent.includes('Accept All'))
                        b.click();
                });
            """)
            time.sleep(1)
        except Exception:
            pass

        # Click "Matches" tab in shadow DOM
        print("[CSGO500] Clicking 'Matches' tab...")
        driver.execute_script("""
            const betby = document.getElementById('betby');
            if (!betby) return;
            const child = betby.firstElementChild;
            if (!child || !child.shadowRoot) return;
            const shadow = child.shadowRoot;
            for (const el of shadow.querySelectorAll('*')) {
                const text = el.textContent.trim();
                if (text === 'Matches' || (el.childNodes.length <= 3 && text.startsWith('Matches'))) {
                    if (el.offsetParent !== null || el.offsetHeight > 0) {
                        el.click();
                        return;
                    }
                }
            }
        """)

        print("[CSGO500] Waiting for match cards...")
        time.sleep(12)

        # Extract match data from shadow DOM
        raw = driver.execute_script("""
            const betby = document.getElementById('betby');
            if (!betby) return [];
            const child = betby.firstElementChild;
            if (!child || !child.shadowRoot) return [];
            const shadow = child.shadowRoot;

            const cards = shadow.querySelectorAll('[data-editor-id="eventCard"]');
            const results = [];
            cards.forEach(card => {
                const nameDivs = card.querySelectorAll('div[style*="line-height: 24px"]');
                if (nameDivs.length < 2) return;
                const team1 = nameDivs[0].textContent.trim();
                const team2 = nameDivs[1].textContent.trim();
                if (!team1 || !team2) return;

                const plates = card.querySelectorAll('[data-editor-id="outcomePlate"]');
                if (plates.length < 2) return;
                const extractOdds = (plate) => {
                    const spans = plate.querySelectorAll('span');
                    for (let i = spans.length - 1; i >= 0; i--) {
                        const text = spans[i].textContent.trim();
                        const val = parseFloat(text);
                        if (!isNaN(val) && val >= 1.01 && val <= 100 && text.includes('.')) return val;
                    }
                    return null;
                };
                const odds1 = extractOdds(plates[0]);
                const odds2 = extractOdds(plates[1]);
                if (!odds1 || !odds2) return;

                results.push({team1, team2, odds1, odds2});
            });
            return results;
        """)

        print(f"[CSGO500] Found {len(raw)} matches")
        return raw or []

    finally:
        driver.quit()


if __name__ == "__main__":
    import json, sys
    test_url = (
        sys.argv[1] if len(sys.argv) > 1
        else "https://csgo500.com/sports?bt-path=%2Fcounter-strike%2Fcounter-strike-2%2Fs--pgl-cluj-napoca-2026-2631219308293918731"
    )
    data = scrape_csgo500_odds(test_url)
    print(json.dumps(data, indent=2))
