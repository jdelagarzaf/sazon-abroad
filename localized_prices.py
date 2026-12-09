"""Read Esselunga prices from the public shopping-area flow."""

from decimal import Decimal
import re

from playwright.sync_api import Error as BrowserError, sync_playwright


ESSELUNGA_POSTCODE = "20121"
ESSELUNGA_STREET = "Piazza della Scala"
ESSELUNGA_AREA = f"Milano {ESSELUNGA_POSTCODE}"
ESSELUNGA_HOME = "https://spesaonline.esselunga.it/commerce/nav/supermercato/store/home"
ESSELUNGA_DELIVERY_LABEL = re.compile(rf"{ESSELUNGA_POSTCODE}\s*[-–]\s*Scala", re.I)
PUBLISHED_PRICE = r"(\d{1,5},\d{2})\s*€"


def visible_sale_price(visible_text, accessible_text):
    promotion = re.search(r"Prezzo scontato\s*:\s*" + PUBLISHED_PRICE + r"(?!\s*/)", accessible_text, re.I)
    amounts = re.findall(r"^\s*" + PUBLISHED_PRICE + r"\s*$", visible_text, re.M)
    value = promotion[1] if promotion else amounts[0] if len(amounts) == 1 else None
    return int(Decimal(value.replace(",", ".")) * 100) if value else None


def select_esselunga_area(page):
    page.goto(ESSELUNGA_HOME, wait_until="commit", timeout=20000)
    address = page.get_by_role("button", name=re.compile("verifica indirizzo", re.I))
    address.wait_for()
    consent = page.locator("#onetrust-reject-all-handler")
    if consent.is_visible():
        consent.click()
    address.click()
    page.locator("#postcode").press_sequentially(ESSELUNGA_POSTCODE, delay=60)
    page.locator("#streetCtrl").press_sequentially(ESSELUNGA_STREET, delay=75)
    page.locator("#streetPanel0").click()
    page.locator("button").filter(has_text=re.compile(r"^\s*cerca\s*$", re.I)).last.click()
    page.get_by_role("button", name=re.compile(r"^Esselunga a casa$", re.I)).click()
    page.get_by_text(ESSELUNGA_DELIVERY_LABEL).first.wait_for(state="visible")


def localized_esselunga_offers(urls):
    if not urls:
        return
    with sync_playwright() as playwright:
        browser = None
        for channel in ("chrome", "msedge", None):
            try:
                browser = playwright.chromium.launch(channel=channel, timeout=8000)
                break
            except BrowserError:
                continue
        if browser is None:
            return
        try:
            page = browser.new_page(locale="it-IT", timezone_id="Europe/Rome")
            page.set_default_timeout(10000)
            select_esselunga_area(page)
            for url in urls:
                try:
                    page.goto(url, wait_until="commit", timeout=12000)
                    title = page.locator("#product-detail-title").inner_text().strip()
                    price = page.locator(".esselunga-product-detail-item-right-action-prezzo")
                    if page.url.rstrip("/") != url:
                        continue
                    page.get_by_text(ESSELUNGA_DELIVERY_LABEL).first.wait_for(state="visible", timeout=4500)
                    price.wait_for(state="visible", timeout=4000)
                    cents = visible_sale_price(price.inner_text(), price.text_content())
                    if cents:
                        yield url, {"cents": cents, "product_name": title[:240], "area": ESSELUNGA_AREA}
                except BrowserError:
                    continue
        except BrowserError:
            return
        finally:
            browser.close()
