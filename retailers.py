"""Retailer configuration and conservative commercial-result relevance filters."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from search import normalize

RETAILERS = [
    {"id": "esselunga", "name": "Esselunga", "domains": ["esselunga.it"], "logo": "stores/esselunga.svg", "url": "https://www.esselunga.it/"},
    {"id": "penny", "name": "PENNY", "domains": ["penny.it"], "logo": "stores/penny.svg", "url": "https://www.penny.it/"},
    {"id": "lidl", "name": "Lidl", "domains": ["lidl.it"], "logo": "stores/lidl.svg", "url": "https://www.lidl.it/"},
    {"id": "conad", "name": "Conad", "domains": ["conad.it"], "logo": "stores/conad.svg", "url": "https://www.conad.it/"},
    {"id": "coop", "name": "Coop", "domains": ["coop.it", "coopshop.it"], "logo": "stores/coop.svg", "url": "https://www.coopshop.it/"},
    {"id": "unes", "name": "Unes", "domains": ["unes.it"], "logo": None, "url": "https://www.spesaonline.unes.it/"},
]
DEFAULT_PREFERENCES = ["esselunga", "penny", "lidl"]
ITALIAN_SPECIALTY_RETAILERS = [
    {"id": "kathay", "name": "Kathay", "domains": ["kathay.it"], "logo": None, "url": "https://www.kathay.it/"},
    {"id": "mexsabores", "name": "MexSabores", "domains": ["mexsabores.com"], "logo": None, "url": "https://www.mexsabores.com/"},
]
BLOCKED_DOMAINS = {"reddit.com", "redd.it", "instagram.com", "facebook.com", "fb.com", "tiktok.com",
                   "youtube.com", "youtu.be", "pinterest.com", "twitter.com", "x.com", "linkedin.com", "wikipedia.org"}
STOP_WORDS = {"di", "da", "de", "del", "della", "e", "a", "il", "lo", "la", "le", "i", "gli", "per", "in", "con", "un", "una"}
EXCLUDED_PATHS = re.compile(r"/(?:ricett\w*|recipes?|blog|news|magazine|faq|privacy|lavora\w*|carriere|negozi|punti-vendita|ricerca-negozio|aree-coperte|page)(?:/|[.\-]|$)")
INGREDIENT_CONNECTORS = {"con", "al", "alla", "alle", "ai", "allo", "agli", "all", "a", "e", "ed", "in",
                         "di", "d", "del", "della", "dell", "nell", "nel", "nella", "senza", "ripieno", "ripiena"}

# The first name is the shelf label used to search. The others also count as
# evidence when a retailer uses a different name for the same ingredient.
TABLE_SALT = ("sale fino", "sale alimentare fino", "sale marino fino", "sale marino alimentare fino", "sale iodato fino",
              "sale alimentare iodato fino", "sale marino iodato fino", "sale da cucina", "sale da tavola")
NEUTRAL_OIL = ("olio di semi di girasole", "olio di girasole", "olio di semi di mais", "olio di mais",
               "olio di semi dal gusto neutro", "olio vegetale neutro", "olio di semi neutro")
FRESH_TOMATILLO = ("tomatillo fresco", "tomatillos freschi", "tomatillos frescos")
FRESH_EPAZOTE = ("epazote fresco", "epazote fresco a foglie", "epazote fresh")
CHIPOTLE_ADOBO = ("chipotles adobo", "chipotle in adobo", "chipotles en adobo", "chipotle in salsa adobo",
                  "chipotles intero in salsa adobo", "chipotles enteros en adobo", "chiles chipotles picados en adobo",
                  "peperoncini chipotle in salsa adobo", "chipotle peppers in adobo sauce")
TOSTADAS = ("tostadas de maíz", "tostada de maíz", "tostadas di mais", "tostada di mais",
            "tostada messicana", "tostadas messicane")
FRESH_CORN = ("pannocchie di mais fresche", "pannocchia di mais fresca", "mais dolce fresco", "mais da granella fresco")
ITALIAN_RETAIL_NAMES = {
    "sale da cucina": TABLE_SALT,
    "sale da tavola": TABLE_SALT,
    "olio di semi dal gusto neutro": NEUTRAL_OIL,
    "olio di semi neutro": NEUTRAL_OIL,
    "olio vegetale neutro": NEUTRAL_OIL,
    "limetta": ("lime", "limetta", "limette"),
    "physalis philadelphica": FRESH_TOMATILLO,
    "tomatillo fresco": FRESH_TOMATILLO,
    "dysphania ambrosioides": FRESH_EPAZOTE,
    "epazote fresco": FRESH_EPAZOTE,
    "peperoncini chipotle in salsa adobo": CHIPOTLE_ADOBO,
    "chipotle in salsa adobo": CHIPOTLE_ADOBO,
    "tortilla di mais croccante tostada messicana": TOSTADAS,
    "tostadas di mais": TOSTADAS,
    "mais da granella fresco raccolto allo stadio latteo": FRESH_CORN,
    "chicchi di mais tenero fresco": FRESH_CORN,
    "mais dolce": ("mais dolce cotto a vapore", "mais dolce surgelato", "mais dolce fresco", "chicchi di mais dolce surgelati",
                   "pannocchie di mais dolce cotte a vapore", "pannocchie di mais fresche"),
    "epazote essiccato": ("epazote fiocchi", "fiocchi di epazote", "epazote en hojuelas", "epazote secco", "epazote essiccato", "epazote terana flakes"),
    "tomatillos interi in scatola": ("tomatillos interi in scatola", "tomatillo intero in scatola", "tomatillos enteros en lata"),
    "peperoncino guajillo": ("chile guajillo", "guajillo secco", "peperoncino guajillo", "chile guajillo secco"),
    "guajillo": ("chile guajillo", "guajillo secco", "peperoncino guajillo", "chile guajillo secco"),
    "peperoncino secco": ("peperoncino secco", "peperoncino essiccato", "peperoncino macinato",
                          "delizie di calabria peperoncino calabrese intero piccante secco"),
    "peperoncini piccanti freschi": ("peperoncini piccanti freschi", "peperoncini piccanti", "peperoncini rossi piccanti",
                                    "peperoncini verdi piccanti", "peperoncino piccante fresco"),
    "primosale di latte vaccino": ("primosale", "primo sale di latte vaccino", "nonno nanni il primosale",
                                  "formaggio fresco primosale", "fattorie osella il formaggio fresco primosale"),
    "panna acida": ("panna acida", "sour cream", "creme fraiche"),
    "pollo cotto sfilacciato": ("pollo cotto sfilacciato", "pollo sfilacciato", "pollo arrosto intero", "pollo allo spiedo"),
    "petto di pollo": ("petto di pollo", "fettine di petto di pollo", "fettine sottili di petto di pollo", "filetto di pollo", "filetti di pollo"),
    "pomodoro": ("pomodoro ramato", "pomodori ramati", "pomodori grappolo", "pomodoro", "pomodori"),
    "cipolla": ("cipolle dorate", "cipolle bionde", "cipolla", "cipolle"),
    "aglio": ("aglio bianco", "aglio fresco", "aglio"),
    "avocado": ("avocado hass", "avocado"),
    "brodo di pollo": ("brodo di pollo", "gran brodo pollo", "brodo pollo"),
    "tortilla di mais": ("tortillas di mais", "tortilla di mais", "tortillas de maíz"),
    "peperoncino pasilla essiccato": ("chile pasilla seco", "peperoncino pasilla essiccato", "pasilla secco", "dried pasilla"),
}
SPECIALTY_PRODUCTS = {"tomatillo fresco", "physalis philadelphica", "tomatillos interi in scatola", "epazote fresco",
                      "dysphania ambrosioides", "epazote essiccato", "peperoncino guajillo", "guajillo", "peperoncino serrano",
                      "tostadas di mais", "tortilla di mais croccante tostada messicana", "chipotle in salsa adobo",
                      "peperoncini chipotle in salsa adobo", "tortilla di mais", "peperoncino pasilla essiccato"}
FORM_EXCLUSIONS = {
    "peperoncini piccanti freschi": {"secco", "secchi", "essiccato", "essiccati", "macinato", "macinati", "sottolio", "sottaceto", "farciti", "conserva"},
    "primosale di latte vaccino": {"capra", "pecora", "caprino", "ovino"},
    "petto di pollo": {"arrosto", "cotto", "affettato", "salume", "fesa", "brace", "prosciutto", "farcito", "ripieno", "marinato"},
    "panna acida": {"chips", "patatine", "snack", "rolls", "gusto", "onion", "cipolla", "pringles"},
    "peperoncino serrano": {"conserva", "escabeche", "scatola", "lata", "sottaceto", "secco"},
    "tomatillo fresco": {"conserva", "scatola", "enlatado", "lata", "pure", "salsa", "semi", "semillas", "seeds"},
    "epazote fresco": {"secco", "essiccato", "hojuelas", "fiocchi", "dried", "semi", "semillas", "seeds"},
    "chile guajillo": {"salsa", "condimento", "seasoning", "pasta"},
    "pannocchie di mais fresche": {"precotto", "precotte", "cotte", "scatola", "conserva"},
    "pomodoro ramato": {"salsa", "sugo", "passata", "polpa", "pelati", "pesto", "essiccati", "secco"},
    "cipolle dorate": {"soffritto", "surgelata", "surgelate", "patatine", "sottaceto", "gusto"},
    "aglio bianco": {"soffritto", "surgelato", "surgelati", "granulare", "macinato", "polvere", "pesto", "nero", "cubetti"},
    "avocado hass": {"calve", "guacamole", "salsa", "maionese", "lime", "olio", "condimento"},
    "brodo di pollo": {"dado", "dadi", "granulare", "concentrato", "mellin"},
    "tortilla": {"chips", "nachips", "nachos", "croccante"},
    "tortillas di mais": {"chips", "nachips", "nachos", "frumento", "crocante", "croccante", "horeca"},
}


def retail_names(product, language):
    return ITALIAN_RETAIL_NAMES.get(normalize(product), ()) if language.casefold() == "it" else ()


def shopping_product(item, language):
    name = item["name"]
    origins = item.get("origins", [])
    if language.casefold() == "it" and normalize(name) == "tortilla" and origins and all(
            normalize(origin["name"]) == "tortilla de maiz" for origin in origins):
        return "tortilla di mais"
    return name


def known_product_links(product, language):
    names = retail_names(product, language)
    if not names:
        return []
    catalog = store_product_catalog()
    return [{"reference_checked_on": catalog["checked_on"], **hit} for hit in catalog["products"].get(names[0], [])]


@lru_cache(maxsize=1)
def store_product_catalog():
    path = Path(__file__).resolve().parent / "data" / "store_products.json"
    return json.loads(path.read_text(encoding="utf-8"))


def domain_matches(host, domain):
    return host == domain or host.endswith("." + domain)


def blocked_domain(host):
    return any(domain_matches(host, domain) for domain in BLOCKED_DOMAINS)


def retailer_options(country):
    return RETAILERS if normalize(country) in {"italia", "italy", "it"} else []


def specialty_retailers(country):
    return ITALIAN_SPECIALTY_RETAILERS if retailer_options(country) else []


def custom_retailers(text):
    domains = [part.strip().lower().removeprefix("www.") for part in re.split(r"[,\s]+", text.strip()) if part.strip()]
    domains = list(dict.fromkeys(domains))
    if len(domains) > 3:
        raise ValueError("Añade como máximo tres dominios de comercios.")
    result = []
    for domain in domains:
        if (len(domain) > 120 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", domain)
                or blocked_domain(domain) or domain.endswith((".local", ".internal", ".localhost"))):
            raise ValueError("Usa dominios públicos de comercios, por ejemplo tienda.it, sin rutas ni redes sociales.")
        result.append({"id": "custom-" + sha256(domain.encode()).hexdigest()[:12], "name": domain,
                       "domains": [domain], "logo": None, "url": "https://" + domain})
    return result


def resolve_retailers(country, ids, custom_text=""):
    available = retailer_options(country)
    known = {row["id"]: row for row in available}
    ids = list(dict.fromkeys(ids))
    if any(value not in known for value in ids):
        raise ValueError("Revisa las tiendas seleccionadas para el país de destino.")
    selected = [known[value] for value in ids]
    custom = custom_retailers(custom_text)
    for row in custom:
        canonical = next((store for store in [*available, *specialty_retailers(country)]
                          if any(domain_matches(row["domains"][0], domain) for domain in store["domains"])), None)
        if canonical:
            if canonical["id"] not in {store["id"] for store in selected}:
                selected.append(canonical)
            continue
        if not any(domain_matches(row["domains"][0], domain) for store in selected for domain in store["domains"]):
            selected.append(row)
    if not selected:
        raise ValueError("Selecciona al menos una tienda o añade un dominio de comercio.")
    return selected


def matches_retail_name(text, names, brand_words, max_prefix):
    words = normalize(text).split()
    while words and words[0] in brand_words:
        words.pop(0)
    for start in range(min(max_prefix + 1, len(words))):
        if INGREDIENT_CONNECTORS.intersection(words[:start]):
            break
        if any(words[start:start + len(name)] == name for name in names):
            return True
    return False


def commercial_result(hit, product, retailers, *, language="it"):
    """Require a matching retailer AND a relevant product/catalog page, never stock."""
    from store_search import public_url
    if not isinstance(hit, dict) or not public_url(hit.get("url")):
        return None
    url = urlsplit(hit["url"])
    host = url.hostname.lower()
    if blocked_domain(host) or host.startswith(("ricette.", "corporate.", "lavoro.", "jobs.", "assistenza-")):
        return None
    retailer = next((store for store in retailers if any(domain_matches(host, domain) for domain in store["domains"])), None)
    path = unquote(url.path).lower()
    if not retailer or EXCLUDED_PATHS.search(path) or path.endswith((".pdf", ".jpg", ".png")):
        return None
    strong = bool(re.search(r"/(?:p|product|products|prodotto|pd)/", path) or re.search(r"(?:\d{8,}|/p\d{5,})", path)
                  or (domain_matches(host, "mexsabores.com") and re.search(r"/product-page/[^/]+/?$", path))
                  or (retailer["id"] == "coop" and re.match(r"/il-prodotto-coop/[^/]+/[^/]+/[^/]+/[^/]+/[^/]+/?$", path)))
    if retailer["id"] == "esselunga" and "/store/menu/" in path:
        return None
    catalog = bool(re.search(r"/(?:prodotti|catalogo|spesa-online)/.+", path))
    if not strong and not catalog:
        return None
    title = str(hit.get("title", ""))
    aliases = retail_names(product, language)
    exclusion_key = aliases[0] if aliases else normalize(product)
    exclusions = FORM_EXCLUSIONS.get(exclusion_key, FORM_EXCLUSIONS.get(normalize(product), set()))
    if exclusions.intersection(normalize(title + " " + path).split()):
        return None
    if aliases:
        title = title.split("|", 1)[0]
        segments = path.strip("/").split("/")
        slug = segments[-1]
        if len(segments) > 1 and re.fullmatch(r"p?\d+", slug):
            slug = segments[-2]
        names = [normalize(name).split() for name in (*aliases, product)]
        brand_words = set(normalize(retailer["name"]).split())
        max_prefix = 3
        if aliases[0] == "lime":
            # A bare "lime" after a brand or flavor can be a soda or cosmetic.
            max_prefix = 0
            if "unghie" in normalize(title + " " + slug).split():
                return None
        # A mention in the snippet or an earlier category is not a product match.
        if not any(matches_retail_name(text, names, brand_words, max_prefix) for text in (title, slug)):
            return None
    elif not matches_product(title, path, product, retailer):
        return None
    return {**hit, "domain": host.removeprefix("www."), "retailer_id": retailer["id"],
            "retailer_name": retailer["name"], "evidence_type": "product_page" if strong else "catalog_listing",
            "evidence": "Ficha de producto" if strong else "Catálogo · producto por confirmar",
            "stock": "Desconocido", "location": "Sucursal o envío por comprobar"}


def matches_product(title, path, product, retailer):
    words = set(normalize(title + " " + path).split())
    tokens = [word for word in normalize(product).split() if word not in STOP_WORDS]
    def match(token):
        return token in words or (len(token) >= 5 and any(len(word) >= 5 and token[:-1] == word[:-1] for word in words))
    if not tokens or not all(match(token) for token in tokens):
        return False
    title_words = normalize(title).split()
    brand_words = set(normalize(retailer["name"]).split())
    while title_words and title_words[0] in brand_words:
        title_words.pop(0)
    main_title = bool(title_words and title_words[0] in tokens)
    # Brands can precede the ingredient (e.g. CAO Formaggi Pecorino Romano).
    # Do not accept a food merely containing it: "cioccolato al latte" or
    # "sofficini pomodoro e mozzarella" are different products.
    product_words = normalize(product).split()
    for start in range(1, min(4, len(title_words))):
        if (title_words[start:start + len(product_words)] == product_words
                and not set(title_words[:start]) & {"con", "al", "alla", "alle", "ai", "allo", "agli", "e", "ripieno", "ripiena"}):
            main_title = True
            break
    main_slug = any((parts := normalize(segment).split()) and parts[0] in tokens for segment in path.split("/"))
    return main_title or main_slug
