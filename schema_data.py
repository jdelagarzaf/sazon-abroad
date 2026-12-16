"""Read embedded schema.org JSON-LD without running page scripts."""

from html.parser import HTMLParser
import json


class StructuredData(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.documents = []
        self.language = ""
        self.site_name = ""
        self.social_images = {}
        self.canonical_urls = set()
        self.script = None

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            attrs = dict(attrs)
            if "canonical" in (attrs.get("rel") or "").lower().split() and attrs.get("href"):
                self.canonical_urls.add(attrs["href"])
        if tag == "html":
            self.language = dict(attrs).get("lang") or ""
        if tag == "meta":
            attrs = dict(attrs)
            name = attrs.get("property") or attrs.get("name")
            if name in {"og:image:secure_url", "og:image", "twitter:image"} and attrs.get("content"):
                self.social_images.setdefault(name, attrs["content"])
            elif name == "og:site_name" and not self.site_name:
                self.site_name = attrs.get("content") or ""
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.script = []

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            try:
                self.documents.append(json.loads("".join(self.script)))
            except (ValueError, RecursionError):
                pass
            self.script = None


def schema_nodes(data):
    if isinstance(data, list):
        for node in data:
            yield from schema_nodes(node)
    elif isinstance(data, dict):
        yield data
        for key in ("@graph", "mainEntity"):
            if key in data:
                yield from schema_nodes(data[key])


def schema_type(node, kind):
    types = node.get("@type", [])
    return any(value in {kind, f"https://schema.org/{kind}", f"http://schema.org/{kind}"}
               for value in (types if isinstance(types, list) else [types]) if isinstance(value, str))
