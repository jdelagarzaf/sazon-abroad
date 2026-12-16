"""Read public offer prices for the exact products assigned in the cart."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from http.client import HTTPException
from math import ceil
import re
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener

from local_model import NoRedirects
from retailers import commercial_result, known_product_links, shopping_product
from recipe_workspace import quantity
from schema_data import StructuredData, schema_nodes, schema_type
from search import normalize
from store_search import public_url


PRODUCT_PATHS = {
    "spesaonline.esselunga.it": r"/commerce/nav/supermercato/store/prodotto/\d+/[^/]+",
    "spesaonline.conad.it": r"/p/[^/]+",
    "www.spesaonline.unes.it": r"/u2/(?:[^/]+/)+p/\d+",
    "www.kathay.it": r"/(?:collections/[^/]+/)?products/[^/]+",
    "bembo.it": r"/products/[^/]+",
    "www.mexsabores.com": r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?product-page/[^/]+",
    "www.coopshop.it": r"/product/[^/]+",
    "www.lidl.it": r"/p/[^/]+/p\d+",
    "www.penny.it": r"/prodotto/[^/]+",
}
MAX_PAGE_BYTES = 4 * 1024 * 1024
PACK_MEASURE = re.compile(
    r"(?<![\w/.,])(?:(\d{1,4})\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*"
    r"(kg|g|gr|ml|cl|l|litri|litro|pz|pezzi|piezas)\b(?:\s*[x×]\s*(\d{1,4})\b)?", re.I,
)
PACKAGE_UNITS = {"gr": "g", "cl": "l", "litro": "l", "litri": "l", "pz": "piezas", "pezzi": "piezas"}
# FDA household measures for recipes. Cups and spoons only convert to a volume package.
HOUSEHOLD_ML = {"taza": 240, "cda": 15, "cdta": 5}
WEIGHT_GRAMS = {"oz": Fraction("28.349523125"), "lb": Fraction("453.59237")}
NON_PACKAGE_PRICES = {"referenceQuantity", "priceType", "validForMemberTier", "eligibleQuantity", "unitCode", "unitText"}


def price_url(value):
    if not public_url(value):
        return None
    url = urlsplit(value)
    pattern = PRODUCT_PATHS.get(url.hostname)
    path = unquote(url.path).rstrip("/")
    if (url.scheme != "https" or url.port not in (None, 443) or not pattern
            or not re.fullmatch(pattern, path, re.I) or "\\" in path
            or any(segment in {".", ".."} for segment in path.split("/"))
            or any(ord(char) < 32 for char in path)):
        return None
    if any(not key.startswith("utm_") and key not in {"gclid", "fbclid"} for key, _ in parse_qsl(url.query, keep_blank_values=True)):
        return None
    # Shopify collections can link to the same exact product through several paths.
    request_path = url.path.rstrip("/")
    if url.hostname == "www.kathay.it":
        request_path = "/products/" + request_path.rsplit("/", 1)[-1]
    return urlunsplit(("https", url.hostname, request_path, "", ""))


def price_target(hit):
    return price_url(hit["url"]) if hit and hit["evidence_type"] == "product_page" else None


def price_sources(shopping, plan, retailers, preferences, language):
    items = {item["name"]: item for item in shopping}
    preferred = set(preferences.get("ids", ()))
    sources = {}
    for row in plan["rows"]:
        name = row["name"]
        product = shopping_product(items[name], language)
        assigned = row["selected"]
        scope = {row["pinned"]} if row["pinned"] else None
        if scope is None and not preferences.get("allow_other", True):
            scope = set(row["candidates"]) | preferred
        references = [hit for candidate in known_product_links(product, language)
                      if (hit := commercial_result(candidate, product, retailers, language=language))]
        references.sort(key=lambda hit: (hit["retailer_id"] != assigned, hit["retailer_id"] not in preferred))
        options = {}
        for candidate in (row["hit"], *row["candidates"].values(), *references, *row.get("listings", ())):
            if not candidate or (scope is not None and candidate["retailer_id"] not in scope):
                continue
            hit = commercial_result(candidate, product, retailers, language=language)
            if url := price_target(hit):
                options.setdefault(url, hit)
        sources[name] = list(options.values())[:3]
    return sources


def alternative_prices(stored, quotes):
    now = datetime.now(timezone.utc)
    prices = {}
    for name, options in (stored or {}).get("alternatives", {}).items():
        for option in options:
            for hit in option["results"]:
                quote = current_quote(quotes.get(price_target(hit)), now)
                if quote and "cents" in quote:
                    prices[(name, option["term"])] = {**quote, "hit": hit}
                    break
    return prices


def product_identity(value, base):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(urljoin(base, value))
    except ValueError:
        return None
    canonical = price_url(urlunsplit((url.scheme, url.netloc, url.path, "", "")))
    if canonical and url.hostname == "www.mexsabores.com":
        canonical = "https://www.mexsabores.com/product-page/" + canonical.rsplit("/", 1)[-1]
    return unquote(canonical) if canonical else None


def offer_amount(offer, today):
    if not schema_type(offer, "Offer") or NON_PACKAGE_PRICES.intersection(offer):
        return None
    availability = str(offer.get("availability", "")).casefold().rstrip("/").rsplit("/", 1)[-1]
    if availability in {"outofstock", "soldout", "discontinued", "preorder", "presale", "backorder"}:
        return None
    try:
        starts = datetime.fromisoformat(offer["validFrom"]).date() if "validFrom" in offer else today
        ends = datetime.fromisoformat(offer["priceValidUntil"]).date() if "priceValidUntil" in offer else today
    except (ValueError, TypeError):
        return None
    if not starts <= today <= ends:
        return None
    value = str(offer.get("price", ""))
    currency = offer.get("priceCurrency")
    if "price" not in offer and isinstance(spec := offer.get("priceSpecification"), dict):
        if schema_type(spec, "PriceSpecification") and not NON_PACKAGE_PRICES.intersection(spec):
            value = str(spec.get("price", ""))
            currency = spec.get("priceCurrency") or currency
    if not re.fullmatch(r"\d{1,6}(?:[.,]\d{1,2})?", value, re.ASCII) or currency != "EUR":
        return None
    cents = int(Decimal(value.replace(",", ".")) * 100)
    return cents if cents else None


def read_offer(html, url, today):
    parser = StructuredData()
    parser.feed(html)
    target = product_identity(url, url)
    products = [node for node in schema_nodes(parser.documents) if schema_type(node, "Product")]
    canonical = {product_identity(value, url) for value in parser.canonical_urls}
    amounts, names = set(), set()
    for product in products:
        offers = product.get("offers")
        if isinstance(offers, dict):
            offers = [offers]
        if not isinstance(offers, list):
            continue
        product_link = product_identity(product.get("url") or product.get("@id"), url)
        if product_link and product_link != target:
            continue
        canonical_match = len(products) == 1 and canonical == {target} and not (product.get("url") or product.get("@id"))
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            identity = product_identity(offer["url"], url) if offer.get("url") else product_link or (target if canonical_match else None)
            if target and identity == target and (cents := offer_amount(offer, today)) is not None:
                amounts.add(cents)
                names.add(product["name"][:240] if len(offers) == 1 and isinstance(product.get("name"), str) else "")
    if len(amounts) == 1:
        return {"cents": amounts.pop(), "product_name": names.pop() if len(names) == 1 else ""}
    return None


def fetch_price(url):
    now = datetime.now(timezone.utc)
    quote = {"checked_at": now.isoformat(timespec="seconds")}
    if not (url := price_url(url)):
        return quote
    opener = build_opener(ProxyHandler({}), NoRedirects())
    request = Request(url, headers={"User-Agent": "SazonAbroad/1.0", "Accept": "text/html"})
    try:
        with opener.open(request, timeout=7) as response:
            if response.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
                return quote
            page = response.read(MAX_PAGE_BYTES + 1)
        if len(page) <= MAX_PAGE_BYTES and (offer := read_offer(page.decode("utf-8", "replace"), url, now.date())):
            quote.update(offer)
    except (OSError, HTTPException, ValueError, RecursionError):
        pass
    return quote


def current_quote(quote, now):
    if quote:
        checked_at = datetime.fromisoformat(quote["checked_at"])
        lifetime = timedelta(hours=1) if "cents" in quote else timedelta(minutes=5)
        if now - checked_at < lifetime:
            return quote
    return None


def fetch_price_batch(urls, quotes, progress):
    pending = set(urls) - quotes.keys()
    if not pending:
        return
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(fetch_price, url): url for url in pending}
        for number, job in enumerate(as_completed(jobs), start=1):
            quotes[jobs[job]] = job.result()
            progress(f"Consultando precios: {number} de {len(pending)}")


def fetch_localized_prices(urls, quotes, progress, now):
    esselunga = sorted(url for url in urls if urlsplit(url).hostname == "spesaonline.esselunga.it"
                       and not {"cents", "location_checked"} & quotes.get(url, {}).keys())
    fetch_price_batch(esselunga, quotes, progress)
    esselunga = [url for url in esselunga if "cents" not in quotes[url]]
    if not esselunga:
        return
    try:
        from localized_prices import BrowserError, ESSELUNGA_AREA, localized_esselunga_offers
    except ImportError:
        return
    progress(f"Consultando precios de referencia en {ESSELUNGA_AREA}")
    checked_at = now.isoformat(timespec="seconds")
    try:
        for url, offer in localized_esselunga_offers(esselunga):
            quotes[url] = {"checked_at": checked_at, **offer}
    except (BrowserError, OSError):
        pass
    for url in esselunga:
        quotes.setdefault(url, {"checked_at": checked_at})["location_checked"] = True


def refresh_prices(draft, targets, progress, alternatives=(), *, report_work=None):
    now = datetime.now(timezone.utc)
    saved = draft.get("price_quotes", {})
    context = draft.get("context", {})
    milan = normalize(context.get("city", "")) in {"milano", "milan"} and normalize(
        context.get("destination_country", "")) in {"italia", "italy", "it"}
    if not milan:
        saved = {url: quote for url, quote in saved.items() if not quote.get("area")}
    targets = set(targets)
    all_urls = targets | {url for group in alternatives for url in group}
    quotes = {url: quote for url in all_urls if (quote := current_quote(saved.get(url), now))}
    localized_done = 0
    total = len(all_urls) + int(milan)

    def report(message):
        if report_work:
            report_work(message, len(quotes) + localized_done, total)
        else:
            progress(message)

    report("Consultando precios…")
    fetch_price_batch(targets, quotes, report)
    unresolved = [group for group in alternatives if not any("cents" in quotes.get(url, {}) for url in group)]
    needed = targets | {url for group in unresolved for url in group}
    if milan:
        fetch_localized_prices(needed, quotes, report, now)
        localized_done = 1
    # Try a second or third exact listing only while the first one has no useful quote.
    for _ in range(2):
        backup = {next((url for url in group if url not in quotes), None) for group in alternatives
                  if not any("cents" in quotes.get(url, {}) for url in group)} - {None}
        if not backup:
            break
        fetch_price_batch(backup, quotes, report)
    draft["price_quotes"] = quotes
    if report_work:
        report_work("Consulta de precios completada", total, total)
    return draft


def pack_quantity(name):
    sizes = list(PACK_MEASURE.finditer(name))
    if len(sizes) != 1 or re.search(r"\b(?:al\s+kg|a\s+peso|sgocciolat\w*)\b|/\s*kg", name, re.I):
        return None
    match = sizes[0]
    leading_count, size, unit, trailing_count = match.groups()
    if (leading_count and trailing_count) or re.search(r"\d\s*[-–—/]\s*$", name[:match.start()]):
        return None
    count = int(leading_count or trailing_count or "1")
    unit = unit.lower()
    pack = quantity(f"{size} {PACKAGE_UNITS.get(unit, unit)}")
    if pack and count:
        return pack[0] * count / (100 if unit == "cl" else 1), pack[1]
    return None


def package_count(amount, product_name):
    requested, pack = quantity(amount), pack_quantity(product_name)
    if not requested or not pack:
        return None
    count, unit = requested
    if pack[1] == "ml" and unit in HOUSEHOLD_ML:
        count, unit = count * HOUSEHOLD_ML[unit], "ml"
    elif pack[1] == "g" and unit in WEIGHT_GRAMS:
        count, unit = count * WEIGHT_GRAMS[unit], "g"
    if unit == pack[1]:
        return ceil(count / pack[0])
    return None


def item_package_count(item, quote, hit=None):
    product_name = quote.get("product_name", "")
    title = normalize(product_name)
    # A counted egg in the recipe can use a carton explicitly advertised as N eggs.
    if re.fullmatch(r"[1-9]\d{0,2}", item["amount"]) and re.match(r"(?:uova|uovo)\b", normalize(shopping_product(item, "it"))):
        carton = re.search(r"\b([1-9]\d?) uova\b|\buova\b.{0,48}\b(?:x\s*|da |pz )([1-9]\d?)\b", title)
        if carton:
            return ceil(int(item["amount"]) / int(carton[1] or carton[2]))
    package_label = product_name
    if not PACK_MEASURE.search(package_label) and hit:
        package_label = hit.get("title", "")
    return package_count(item["amount"], package_label)


def published_package_total(item, hit, quotes, now):
    quote = current_quote(quotes.get(price_target(hit)), now)
    if quote and "cents" in quote and (packages := item_package_count(item, quote, hit)):
        return packages * quote["cents"]
    return None


def estimates(plan, quotes, shopping=None, sources=None):
    now = datetime.now(timezone.utc)
    rows, subtotals = {}, {}
    subtotal = 0
    if shopping is None:
        shopping = [item for group in plan["groups"] for item in group["items"]]
    if sources is None:
        sources = {item["name"]: [item["hit"]] for item in shopping}
    for item in shopping:
        name = item["name"]
        store = plan.get("assignments", {}).get(name)
        for hit in sources.get(name, []):
            quote = current_quote(quotes.get(price_target(hit)), now)
            if quote is None or "cents" not in quote:
                continue
            line = rows[name] = {**quote, "url": hit["url"], "retailer_name": hit.get("retailer_name"),
                                 "reference": hit.get("retailer_id") != store}
            packages = item_package_count(item, quote, hit)
            if packages:
                line.update(packages=packages, subtotal=packages * quote["cents"])
                subtotal += line["subtotal"]
                if store and not line["reference"]:
                    subtotals[store] = subtotals.get(store, 0) + line["subtotal"]
            break
    return {"rows": rows, "stores": subtotals, "subtotal": subtotal,
            "estimated": sum("subtotal" in row for row in rows.values())}


def format_euros(cents):
    return f"{cents // 100},{cents % 100:02d} €"
