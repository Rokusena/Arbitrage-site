"""Quick test to debug what HLTV returns."""
import undetected_chromedriver as uc
from bs4 import BeautifulSoup
import re, time

opts = uc.ChromeOptions()
opts.add_argument("--start-maximized")
driver = uc.Chrome(options=opts, version_main=144)
try:
    url = "https://www.hltv.org/events/8047/matches"
    driver.get(url)
    time.sleep(8)
    soup = BeautifulSoup(driver.page_source, "html.parser")

    title = soup.title.text if soup.title else "NO TITLE"
    print(f"Page title: {title}")
    print(f"Page length: {len(driver.page_source)} chars")

    all_match_links = soup.select('a[href*="/matches/"]')
    print(f"Links with /matches/: {len(all_match_links)}")
    
    # Separate by pattern
    numeric = []
    encoded = []
    for a in all_match_links:
        href = a.get("href", "")
        if re.search(r"/matches/\d+/", href):
            numeric.append(href)
        else:
            encoded.append(href)
    
    print(f"\nNumeric /matches/DIGITS/: {len(numeric)}")
    for x in set(numeric):
        print(f"  {x}")
    
    print(f"\nEncoded links: {len(encoded)}")
    for x in list(set(encoded))[:5]:
        print(f"  {x[:120]}...")

    all_links = soup.find_all("a")
    print(f"Total links on page: {len(all_links)}")

    if "Just a moment" in driver.page_source or "Cloudflare" in driver.page_source:
        print("BLOCKED BY CLOUDFLARE")
    if "403" in title or "Forbidden" in title:
        print("403 FORBIDDEN")
    if "Access denied" in driver.page_source:
        print("ACCESS DENIED")

    body = soup.find("body")
    if body:
        text = body.get_text(separator=" ", strip=True)[:800]
        print(f"\nBody text:\n{text}")
finally:
    driver.quit()
