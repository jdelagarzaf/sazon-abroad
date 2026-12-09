"""Import the ingredient list published by a public recipe page."""

from contextlib import closing
from html import unescape
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import ipaddress
import re
import socket
import ssl
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

from schema_data import StructuredData, schema_nodes, schema_type
from store_search import public_url

MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_WEB_ROWS = 64


class WebRecipeError(ValueError):
    pass


def public_addresses(host, port):
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = {ipaddress.ip_address(record[4][0]) for record in records}
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise WebRecipeError("El sitio no tiene una dirección pública accesible.")
    return sorted(addresses, key=lambda ip: ip.version)


def fetch_html(url):
    deadline = monotonic() + 10
    for _ in range(4):
        if not public_url(url):
            raise WebRecipeError("El enlace de origen no apunta a una página pública.")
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
                    if response.status == 200 and response.headers.get_content_type() in {"text/html", "application/xhtml+xml"}:
                        page = response.read(MAX_PAGE_BYTES + 1)
                        if len(page) <= MAX_PAGE_BYTES:
                            return page.decode(response.headers.get_content_charset() or "utf-8", "replace")
                    break
        finally:
            connection.close()
    raise WebRecipeError("El sitio no devolvió una página de receta que se pueda leer.")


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


def read_recipe(html):
    parser = StructuredData()
    parser.feed(html)
    for node in schema_nodes(parser.documents):
        if not schema_type(node, "Recipe"):
            continue
        items = node.get("recipeIngredient")
        if isinstance(items, str):
            items = items.splitlines()
        if isinstance(items, dict):
            items = items.get("itemListElement")
        if not isinstance(items, list):
            continue
        ingredients = [line for item in items if (line := recipe_ingredient(item)) and not line.endswith(":")]
        if not ingredients:
            continue
        if len(ingredients) > MAX_WEB_ROWS:
            raise WebRecipeError(f"La receta supera el máximo de {MAX_WEB_ROWS} ingredientes.")
        servings = node.get("recipeYield")
        if isinstance(servings, list):
            servings = next((item for item in reversed(servings) if isinstance(item, str) and item.strip()), "")
        if isinstance(servings, int):
            servings = str(servings)
        language = plain_text(node.get("inLanguage")) or parser.language
        return {
            "title": plain_text(node.get("name"))[:120],
            "ingredients": ingredients,
            "yield": plain_text(servings)[:80],
            "language": language.lower().split("-")[0] if re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", language) else "",
        }
    raise WebRecipeError("La página no publica una lista de ingredientes que se pueda importar.")


def fetch_web_recipe(url):
    try:
        return read_recipe(fetch_html(url))
    except WebRecipeError:
        raise
    except (OSError, HTTPException, ValueError, LookupError, RecursionError):
        raise WebRecipeError("No se pudo leer la receta en el sitio original.") from None
