"""Web references for local ingredient names and substitutions."""

from urllib.parse import urlsplit

from retailers import blocked_domain
from store_search import StoreSearchError, TavilySearch, WebSearchCache, public_url


SEARCH_TERMS = {
    "en": ("ingredient name", "ingredient culinary substitute"),
    "es": ("nombre ingrediente", "ingrediente sustituto culinario"),
    "it": ("nome ingrediente", "ingrediente sostituto in cucina"),
    "fr": ("nom ingrédient", "ingrédient substitut cuisine"),
    "de": ("Name Zutat", "Zutat Ersatz Kochen"),
    "pt": ("nome ingrediente", "ingrediente substituto culinário"),
}


def web_ingredient_evidence(context, path=None, *, identity_only=False):
    language = context.target_language.casefold()
    identity_terms, substitution_terms = SEARCH_TERMS.get(language, SEARCH_TERMS["en"])
    query = " ".join(" ".join((
        context.query[:140], context.preparation[:40], context.culinary_use[:85],
        context.destination_country[:55], identity_terms if identity_only else substitution_terms,
    )).split())
    origin = " ".join(context.origin_country.casefold().split())
    scope = f"tavily-ingredient-v1:{origin}:{context.source_language.casefold()}:{language}:{query.casefold()}"
    evidence = {"ingredients": [], "sources": {}, "web_snippets": {}}
    try:
        response = WebSearchCache(path).cached_search(scope, query, TavilySearch(), commercial=False)
    except StoreSearchError as error:
        evidence["web_error"] = str(error)
        return evidence

    seen = set()
    for hit in response["results"]:
        url = hit.get("url")
        snippet = " ".join(hit.get("snippet", "").split())[:360]
        if not public_url(url) or url in seen or not snippet:
            continue
        host = urlsplit(url).hostname
        if blocked_domain(host):
            continue
        seen.add(url)
        source_id = f"web-{len(seen)}"
        label = " ".join(hit.get("title", "").split())[:140] or host
        evidence["sources"][source_id] = {"url": url, "label": label}
        evidence["web_snippets"][source_id] = snippet
        if len(seen) == 4:
            break
    return evidence
