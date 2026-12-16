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
    {"id": "bembo", "name": "Bembo", "domains": ["bembo.it"], "logo": None, "url": "https://bembo.it/"},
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
    "semi di anice": ("semi di anice", "anice semi", "anice verde in semi", "anice verde", "anice in semi"),
    "cannella in stecche": ("cannella in stecche", "cannella stecche", "stecche di cannella", "cannella intera"),
    "chiodi di garofano": ("chiodi di garofano", "garofano chiodi"),
    "pimento in grani": ("pimento in grani", "pepe della giamaica in grani", "pepe di giamaica pimento", "allspice berries"),
    "cumino": ("cumino", "semi di cumino", "cumino macinato"),
    "bolillo": ("bolillo", "pan bolillo", "panino bolillo"),
    "baguette": ("baguette", "pane baguette", "mini baguette"),
    "platano maturo": ("platano maturo", "platano giallo", "platano maduro", "ripe plantain"),
    "pollo a pezzi": ("pollo a pezzi", "pollo in parti", "pollo in pezzi", "fusi di pollo", "cosce di pollo",
                     "sovracosce di pollo", "fusi e sovracosce di pollo"),
    "cioccolato messicano": ("cioccolato messicano", "cioccolata messicana", "cioccolata calda messicana",
                            "chocolate mexicano", "mexican chocolate"),
    "cioccolato fondente": ("cioccolato fondente", "tavoletta cioccolato fondente", "cioccolato extra fondente"),
    "peperoncino ancho essiccato": ("chile ancho", "ancho secco", "peperoncino ancho essiccato", "dried ancho"),
    "peperoncino mulato essiccato": ("chile mulato", "mulato secco", "peperoncino mulato essiccato", "dried mulato"),
    "peperoncino chipotle secco": ("chipotle secco", "chile chipotle seco", "peperoncino chipotle secco",
                                  "chipotle morita", "chile morita seco", "morita secco", "dried chipotle"),
    "strutto": ("strutto", "strutto di suino"),
    "uova": ("uova fresche", "uova di gallina", "uova medie", "uova grandi", "uova biologiche", "uova bio", "uova"),
    "semi di cumino": ("semi di cumino", "cumino in semi", "cumino semi", "cumino intero"),
    "origano essiccato": ("origano foglie", "origano essiccato", "origano secco", "origano"),
    "origano messicano": ("origano messicano", "oregano mexicano", "mexican oregano"),
    "coriandolo fresco": ("coriandolo fresco", "coriandolo", "cilantro fresco"),
    "queso fresco messicano": ("queso fresco mexicano", "queso fresco messicano", "queso fresco"),
    "peperoncino de arbol essiccato": ("chile de árbol secco", "arbol secco", "chiles de arbol secos",
                                      "peperoncino de arbol essiccato", "dried arbol"),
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
    "peperoncino piccante secco intero": ("peperoncino piccante secco intero", "peperoncino calabrese intero piccante secco",
                                        "peperoncino intero secco", "peperoncino intero essiccato",
                                        "delizie di calabria peperoncino calabrese intero piccante secco"),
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
    "cipolla bianca": ("cipolla bianca", "cipolle bianche"),
    "aglio": ("aglio bianco", "aglio fresco", "aglio"),
    "avocado": ("avocado hass", "avocado"),
    "brodo di pollo": ("brodo di pollo", "gran brodo pollo", "brodo pollo"),
    "tortilla di mais": ("tortillas di mais", "tortilla di mais", "tortillas de maíz"),
    "peperoncino pasilla essiccato": ("chile pasilla seco", "peperoncino pasilla essiccato", "pasilla secco", "dried pasilla"),
}
SPECIALTY_PRODUCTS = {"tomatillo fresco", "physalis philadelphica", "tomatillos interi in scatola", "epazote fresco",
                      "dysphania ambrosioides", "epazote essiccato", "peperoncino guajillo", "guajillo", "peperoncino serrano",
                      "tostadas di mais", "tortilla di mais croccante tostada messicana", "chipotle in salsa adobo",
                      "peperoncini chipotle in salsa adobo", "tortilla di mais", "peperoncino pasilla essiccato",
                      "peperoncino de arbol essiccato", "origano messicano", "queso fresco messicano",
                      "peperoncino ancho essiccato", "peperoncino mulato essiccato", "peperoncino chipotle secco",
                      "platano maturo", "cioccolato messicano", "bolillo"}
FORM_EXCLUSIONS = {
    "semi di anice": {"stellato", "finocchio", "polvere", "macinato", "liquore"},
    "cannella in stecche": {"polvere", "macinata", "macinato", "olio"},
    "chiodi di garofano": {"polvere", "macinati", "olio"},
    "pimento in grani": {"macinato", "polvere", "salsa"},
    "cumino": {"nero", "nigella", "mix", "miscela", "carvi", "curry"},
    "baguette": {"ripiena", "aglio", "sesamo", "surimi", "pizza", "farcita", "integrale"},
    "platano maturo": {"verde", "chips", "fritto", "essiccato", "farina", "secco"},
    "pollo a pezzi": {"arrosto", "cotto", "affettato", "brodo", "impanato", "marinato", "nuggets", "salsiccia"},
    "cioccolato fondente": {"bianco", "latte", "merendine", "biscotti", "ripieno", "nocciole", "crema", "preparato"},
    "chile ancho": {"condimento", "salsa", "macinato", "polvere", "pasta"},
    "chile mulato": {"condimento", "salsa", "macinato", "polvere", "pasta"},
    "chipotle secco": {"adobo", "condimento", "salsa", "macinato", "polvere", "pasta"},
    "uova fresche": {"liquide", "liquido", "sode", "sodo", "strapazzate", "fritte", "fritto", "albume", "tuorlo",
                    "pasta", "biscotti", "cioccolato", "quaglia", "cioccolata", "pasqua"},
    "semi di cumino": {"nero", "macinato", "polvere", "nigella", "carvi"},
    "origano foglie": {"fresco", "messicano", "mexicano", "mexican", "olio", "mix"},
    "coriandolo fresco": {"semi", "macinato", "polvere", "secco", "essiccato", "molinillo"},
    "peperoncini piccanti freschi": {"secco", "secchi", "essiccato", "essiccati", "macinato", "macinati", "sottolio", "sottaceto", "farciti", "conserva"},
    "primosale di latte vaccino": {"capra", "pecora", "caprino", "ovino"},
    "peperoncino piccante secco intero": {"macinato", "polvere", "frantumato", "crema", "sottolio"},
    "petto di pollo": {"arrosto", "cotto", "affettato", "salume", "fesa", "brace", "prosciutto", "farcito", "ripieno", "marinato"},
    "panna acida": {"chips", "patatine", "snack", "rolls", "gusto", "onion", "cipolla", "pringles"},
    "peperoncino serrano": {"conserva", "escabeche", "scatola", "lata", "sottaceto", "secco"},
    "tomatillo fresco": {"conserva", "scatola", "enlatado", "lata", "pure", "salsa", "semi", "semillas", "seeds"},
    "epazote fresco": {"secco", "essiccato", "hojuelas", "fiocchi", "dried", "semi", "semillas", "seeds"},
    "chile guajillo": {"salsa", "condimento", "seasoning", "pasta"},
    "pannocchie di mais fresche": {"precotto", "precotte", "cotte", "scatola", "conserva"},
    "pomodoro ramato": {"salsa", "sugo", "passata", "polpa", "pelati", "pesto", "essiccati", "secco"},
    "cipolle dorate": {"soffritto", "surgelata", "surgelate", "patatine", "sottaceto", "gusto"},
    "cipolla bianca": {"soffritto", "surgelata", "surgelate", "patatine", "sottaceto", "gusto"},
    "aglio bianco": {"soffritto", "surgelato", "surgelati", "granulare", "macinato", "polvere", "pesto", "nero", "cubetti"},
    "avocado hass": {"calve", "guacamole", "salsa", "maionese", "lime", "olio", "condimento"},
    "brodo di pollo": {"dado", "dadi", "granulare", "concentrato", "mellin"},
    "tortilla": {"chips", "nachips", "nachos", "croccante"},
    "tortillas di mais": {"chips", "nachips", "nachos", "frumento", "crocante", "croccante", "horeca"},
}

ITALIAN_SHOPPING_SUBSTITUTES = {
    "bolillo": ("baguette", "Usa baguette sencilla del día anterior y tuéstala para espesar el mole."),
    "cioccolato messicano": ("cioccolato fondente", "Usa chocolate negro en tableta. Prueba el mole antes de ajustar el azúcar y la canela."),
    "peperoncino mulato essiccato": ("peperoncino ancho essiccato", "El ancho también aporta cuerpo al mole. Tiene un sabor menos tostado que el mulato."),
    "peperoncino ancho essiccato": ("peperoncino pasilla essiccato", "El pasilla puede dar cuerpo al mole. Espera un sabor más oscuro y ajusta al gusto."),
    "peperoncino chipotle secco": ("peperoncino piccante secco intero", "Usa poco chile seco al principio. El picor puede ser mayor y el mole perderá parte del ahumado."),
    "peperoncino guajillo": ("peperoncino pasilla essiccato", "El pasilla también se hidrata para la salsa, pero cambia el sabor, el color y el picor."),
    "peperoncino de arbol essiccato": ("peperoncino piccante secco intero", "Usa un chile picante seco y ajusta la cantidad al probar la salsa."),
    "tomatillo fresco": ("tomatillos interi in scatola", "Escurre los tomatillos en conserva y ajusta la sal antes de licuar."),
    "origano messicano": ("origano essiccato", "El orégano mediterráneo es una alternativa de aroma distinto. Empieza con poco."),
    "queso fresco messicano": ("primosale di latte vaccino", "Desmorona el primosale sobre el plato. Es más compacto que el queso fresco mexicano."),
}

# Preparation instructions describe what to do at home, not what the shop sells.
ITALIAN_SHELF_NAMES = (
    (r"(?:anise seeds?|semi di anice|anice semi|semillas? de anis)", "semi di anice"),
    (r"(?:cinnamon sticks?|bastoncini? di cannella|cannella (?:in )?stecche|ramas? de canela|canela en rama)", "cannella in stecche"),
    (r"(?:cloves?|chiodi di garofano|clavos? de olor)", "chiodi di garofano"),
    (r"(?:allspice berries|pimento in grani|pepe (?:della|di) giamaica|pimienta (?:de jamaica|gorda))", "pimento in grani"),
    (r"(?:stale bread roll bolillo|bolillo|pan bolillo)", "bolillo"),
    (r"(?:ripe plantain|platano (?:madur[oa]|giallo))", "platano maturo"),
    (r"(?:chicken pieces|pezzi di pollo|pollo (?:a pezzi|in parti|en piezas))", "pollo a pezzi"),
    (r"(?:mexican chocolate|cioccolato messicano|chocolate mexicano)", "cioccolato messicano"),
    (r"(?:ancho chile|chile ancho|peperoncino ancho essiccato)", "peperoncino ancho essiccato"),
    (r"(?:mulato chile|chile mulato|peperoncino mulato essiccato)", "peperoncino mulato essiccato"),
    (r"(?:dried chipotle chile|peperoncino chipotle secco|chile chipotle seco)", "peperoncino chipotle secco"),
    (r"(?:pasilla chile|chile pasilla|pasilla|peperoncino pasilla essiccato)", "peperoncino pasilla essiccato"),
    (r"(?:cumin|comino|cumino)", "cumino"),
    (r"(?:white onion|cipolla bianca|cebolla blanca)", "cipolla bianca"),
    (r"(?:lard|strutto|manteca de cerdo)", "strutto"),
    (r"(?:uov[oa]|huevos?) (?:fritt[eo]|fritos?|sod[eo]|strapazzate|sbattute)", "uova"),
    (r"(?:chiles?(?: de)? guajillos?|peperoncin[oi](?: di)? guajillo|guajillo)(?: (?:secc[oi]|sec[oa]s?|essiccat[oi]|dessemillat[oi]|senza semi|sin semillas))*", "peperoncino guajillo"),
    (r"(?:chiles?(?: de)? arbol|peperoncin[oi](?: de)? arbol)(?: (?:secc[oi]|sec[oa]s?|essiccat[oi]|dessemillat[oi]|senza semi|sin semillas))*", "peperoncino de árbol essiccato"),
    (r"tomatillos?(?: (?:verd[ei]s?|fresc[ois]|frescos))?", "tomatillo fresco"),
    (r"(?:origano|oregano) (?:messicano|mexicano)(?: (?:essiccato|secco|seco))?", "origano messicano"),
    (r"(?:formaggio fresco messicano|queso fresco(?: (?:mexicano|messicano))?)(?: (?:sbriciolato|desmenuzado))?", "queso fresco messicano"),
    (r"(?:coriandolo|cilantro)(?: fresco)?(?: (?:picadito|picado|tritato))?", "coriandolo fresco"),
    (r"(?:semi di cumino|semillas? de comino|cumino in semi)", "semi di cumino"),
    (r"(?:brodo di pollo|caldo de pollo)(?: divis[oa]| dividid[oa]s?)?", "brodo di pollo"),
    (r"(?:olio vegetale|aceite vegetal)", "olio vegetale neutro"),
    (r"(?:tortillas? (?:di|de) mai[sz])(?: blanc[oa]| bianc[oa])?(?: guerrero)?(?: cortadas en \d+ a \d+ triangulos)?", "tortilla di mais"),
    (r"(?:panna acida|crema acida|crema agria)", "panna acida"),
    (r"(?:avocado (?:a fettucce|a fette)|aguacate deshuesado y cortado en rebanadas)", "avocado"),
    (r"(?:cipolla bianca tagliata a cubetti|cebolla blanca cortada en cuadritos)", "cipolla bianca"),
)

def retail_names(product, language):
    return ITALIAN_RETAIL_NAMES.get(normalize(product), ()) if language.casefold() == "it" else ()


def shopping_product(item, language):
    name = item["name"]
    origins = item.get("origins", [])
    if language.casefold() != "it" or item.get("shopping_substitution"):
        return name
    names = [normalize(re.sub(r"^\d+(?:[.,]\d+)?\s*(?:kg|g|ml|l)\s+", "", name, flags=re.I))]
    if not item.get("ingredient_selected") and origins and len({normalize(row["name"]) for row in origins}) == 1:
        names.append(normalize(origins[0]["name"]))
    if names[0] == "tortilla" and len(names) == 2 and names[1] in {"tortilla de maiz", "corn tortilla"}:
        return "tortilla di mais"
    if names[0] in {"cumino", "comino"} and any(re.search(r"(?:semi|semill[ae]s?) (?:di|de) (?:comino|cumino)", value) for value in names[1:]):
        return "semi di cumino"
    for candidate in names:
        if (re.search(r"\b(?:coriandolo|cilantro)\b", candidate) and "epazote" in candidate.split()
                and re.search(r"\b(?:o|oppure)\b", candidate)):
            return "coriandolo fresco"
        for pattern, term in ITALIAN_SHELF_NAMES:
            if re.fullmatch(pattern, candidate):
                return term
    return name


def shopping_alternatives(item, product, language):
    documented = ITALIAN_SHOPPING_SUBSTITUTES.get(normalize(product)) if language.casefold() == "it" else None
    options = [(*documented, True)] if documented else []
    seen = {normalize(product), *(normalize(term) for term, _, _ in options)}
    for option in item.get("ingredient_alternatives", ()):
        term = shopping_product({"name": option["local_name"]}, language)
        if normalize(term) not in seen:
            options.append((term, option.get("adjustment") or option.get("reason"), False))
            seen.add(normalize(term))
        if len(options) == 2:
            break
    return options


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
