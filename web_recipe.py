"""Import the ingredient list published by a public recipe page."""

from contextlib import closing
from functools import lru_cache
from html import unescape
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import ipaddress
import re
import socket
import ssl
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

from recipe_markup import ingredients_from_markup
from schema_data import StructuredData, schema_nodes, schema_type
from store_search import public_url

MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_WEB_ROWS = 64


class WebRecipeError(ValueError):
    def __init__(self, message, reason="ingredients"):
        super().__init__(message)
        self.reason = reason


def public_addresses(host, port):
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = {ipaddress.ip_address(record[4][0]) for record in records}
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise WebRecipeError("El sitio no tiene una dirección pública accesible.", "unavailable")
    return sorted(addresses, key=lambda ip: ip.version)


def fetch_html(url, *, timeout=10):
    deadline = monotonic() + timeout
    for _ in range(4):
        if not public_url(url):
            raise WebRecipeError("El enlace de origen no apunta a una página pública.", "unavailable")
        address = urlsplit(url)
        secure = address.scheme == "https"
        host = address.hostname.encode("idna").decode("ascii")
        port = address.port or (443 if secure else 80)
        ips = public_addresses(host, port)
        timeout = deadline - monotonic()
        if timeout <= 0:
            raise TimeoutError
        context = ssl.create_default_context() if secure else None
        connection = HTTPSConnection(host, port, timeout=timeout, context=context) if secure else HTTPConnection(host, port, timeout=timeout)
        target = quote(address.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if address.query:
            target += "?" + quote(address.query, safe="/%:@!$&'()*+,;=-._~?[]")
        try:
            # Connect to the checked address, while TLS verifies the original hostname.
            with closing(socket.create_connection((str(ips[0]), port), timeout=timeout)) as raw:
                connection.sock = context.wrap_socket(raw, server_hostname=host) if secure else raw
                connection.request("GET", target, headers={
                    "User-Agent": "SazonAbroad/1.0", "Accept": "text/html, application/xhtml+xml",
                })
                with connection.getresponse() as response:
                    if response.status in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                        url = urljoin(url, response.headers["Location"])
                        continue
                    if response.status in {401, 403, 429}:
                        raise WebRecipeError("El sitio restringe el acceso a la página.", "blocked")
                    if response.status == 200 and response.headers.get_content_type() in {"text/html", "application/xhtml+xml"}:
                        page = response.read(MAX_PAGE_BYTES + 1)
                        if len(page) <= MAX_PAGE_BYTES:
                            return page.decode(response.headers.get_content_charset() or "utf-8", "replace")
                    break
        finally:
            connection.close()
    raise WebRecipeError("El sitio no devolvió una página de receta que se pueda leer.", "unavailable")


def plain_text(value):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"</?[a-zA-Z][^>]*>", " ", unescape(value))
    return " ".join(text.split())


def recipe_ingredient(item):
    if isinstance(item, dict):
        if schema_type(item, "ListItem"):
            return recipe_ingredient(item.get("item") or item.get("name"))
        name = plain_text(item.get("name"))
        value = item.get("value")
        amount = plain_text(str(value)) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""
        unit = plain_text(item.get("unitText"))
        return " ".join(part for part in (amount, unit, name) if part) if name else ""
    return plain_text(item)


def recipe_image(value, base_url=""):
    if isinstance(value, dict):
        for field in ("contentUrl", "url", "thumbnailUrl"):
            if image := recipe_image(value.get(field), base_url):
                return image
    elif isinstance(value, list):
        for item in value:
            if image := recipe_image(item, base_url):
                return image
    elif isinstance(value, str) and value.strip():
        try:
            url = urljoin(base_url, value.strip())
            if public_url(url) and urlsplit(url).scheme == "https":
                path = urlsplit(url).path.lower()
                if not re.search(r"(?:^|[/_.-])(?:logo|favicon|avatar|placeholder)(?:[/_.-]|$)|\.svg$", path):
                    return url
        except ValueError:
            pass
    return ""


def social_image(parser, base_url):
    return next((image for key in ("og:image:secure_url", "og:image", "twitter:image")
                 if (image := recipe_image(parser.social_images.get(key), base_url))), "")


def read_recipe(html, url=""):
    parser = StructuredData()
    parser.feed(html)
    recipe = {}
    ingredients = []
    for node in schema_nodes(parser.documents):
        if not schema_type(node, "Recipe"):
            continue
        recipe = recipe or node
        items = node.get("recipeIngredient")
        if isinstance(items, str):
            items = items.splitlines()
        if isinstance(items, dict):
            items = items.get("itemListElement")
        if not isinstance(items, list):
            continue
        ingredients = [line for item in items if (line := recipe_ingredient(item)) and not line.endswith(":")]
        if ingredients:
            recipe = node
            break
    fallback_yield = ""
    if not ingredients:
        rows, fallback_yield = ingredients_from_markup(html)
        ingredients = [line for row in rows if (line := plain_text(row)) and not line.endswith(":")]
    if not ingredients:
        raise WebRecipeError("La página no publica una lista de ingredientes que se pueda importar.")
    if len(ingredients) > MAX_WEB_ROWS:
        raise WebRecipeError(f"La receta supera el máximo de {MAX_WEB_ROWS} ingredientes.", "format")
    servings = recipe.get("recipeYield")
    if isinstance(servings, list):
        servings = next((item for item in reversed(servings) if isinstance(item, str) and item.strip()), "")
    if isinstance(servings, int):
        servings = str(servings)
    language = plain_text(recipe.get("inLanguage")) or parser.language.strip()
    cuisine = recipe.get("recipeCuisine")
    if isinstance(cuisine, list):
        cuisine = ", ".join(value for item in cuisine if (value := plain_text(item)))
    return {
        "title": plain_text(recipe.get("name"))[:120],
        "ingredients": ingredients,
        "yield": (plain_text(servings) or fallback_yield)[:80],
        "language": language.lower().split("-")[0] if re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", language) else "",
        "photo_url": recipe_image(recipe.get("image"), url) or social_image(parser, url),
        "cuisine": plain_text(cuisine)[:64],
    }


def fetch_web_recipe(url):
    try:
        return read_recipe(fetch_html(url), url)
    except WebRecipeError:
        raise
    except (OSError, HTTPException):
        raise WebRecipeError("No se pudo conectar con el sitio original.", "unavailable") from None
    except (ValueError, LookupError, RecursionError):
        raise WebRecipeError("No se pudo leer la receta en el sitio original.", "format") from None


@lru_cache(maxsize=512)
def source_recipe_image(url, _hour):
    try:
        parser = StructuredData()
        parser.feed(fetch_html(url, timeout=4))
        for node in schema_nodes(parser.documents):
            if schema_type(node, "Recipe") and (image := recipe_image(node.get("image"), url)):
                return image
        return social_image(parser, url)
    except (OSError, HTTPException, ValueError, LookupError, RecursionError):
        return ""
