"""Read ingredient sections from pages that display a recipe in ordinary HTML."""

from dataclasses import dataclass, field
from html.parser import HTMLParser
import re

from search import normalize

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "li", "dd"}
SKIP = {"head", "script", "style", "noscript", "nav", "aside", "footer", "form", "svg", "template"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
INGREDIENTS = re.compile(r"^(?:ingredientes|ingredients|ingredienti|zutaten|ingredienten)(?:$| (?:de |del |para |per |for |fur |voor |\d))")
PREPARATION = re.compile(
    r"^(?:preparacion|procedimiento|instrucciones|elaboracion|pasos|como hacer|como preparar|modo de preparacion|"
    r"modo de preparo|preparation|instructions|directions|method|preparazione|procedimento|istruzioni|zubereitung|bereiding)(?: |$)"
)
GROUP = re.compile(r"^(?:para (?:el|la|los|las|servir)|for the|pour (?:le|la|les)|per (?:il|la|servire))(?: |$)")
SERVINGS = re.compile(r"\b\d+\s+(?:personas?|porciones?|raciones?|persone|servings?|people)\b", re.I)
AMOUNT_LINE = re.compile(r"^(?!\d+[.)]\s)(?:\d|[¼½¾⅓⅔])|:\s*\d|\b(?:al gusto|to taste|q\.b\.)$", re.I)


@dataclass
class Block:
    tag: str
    explicit: bool
    chunks: list[str] = field(default_factory=list)
    has_link: bool = False


class IngredientMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.frames = []
        self.active = []
        self.blocks = []
        self.marked = []

    def handle_starttag(self, tag, attrs):
        if self.frames and tag in {"li", "p"} and self.frames[-1][0] == tag:
            self.handle_endtag(tag)
        attrs = dict(attrs)
        hidden = ((self.frames and self.frames[-1][1]) or tag in SKIP or "hidden" in attrs
                  or attrs.get("aria-hidden") == "true" or attrs.get("role") in {"navigation", "complementary"})
        explicit = ("recipeIngredient" in (attrs.get("itemprop") or "").split()
                    or (attrs.get("property") or "").rsplit(":", 1)[-1] == "recipeIngredient"
                    or "wprm-recipe-ingredient" in (attrs.get("class") or "").split())
        if tag in VOID:
            if not hidden and explicit and attrs.get("content"):
                self.marked.append(attrs["content"])
            if tag == "br" and not hidden:
                for block in self.active:
                    block.chunks.append("\n")
            return
        if tag == "a" and not hidden:
            for block in self.active:
                block.has_link = True
        block = None
        if not hidden and (explicit or (tag in BLOCKS and not self.active)):
            block = Block(tag, explicit)
            self.active.append(block)
        self.frames.append((tag, hidden, block))

    def handle_endtag(self, tag):
        for index in range(len(self.frames) - 1, -1, -1):
            if self.frames[index][0] == tag:
                for _, _, block in reversed(self.frames[index:]):
                    if block:
                        self.active.pop()
                        text = "".join(block.chunks).strip()
                        if text:
                            if block.explicit:
                                self.marked.extend(text.splitlines())
                            else:
                                self.blocks.append((block.tag, text, block.has_link))
                del self.frames[index:]
                return

    def handle_data(self, data):
        if self.active and not self.frames[-1][1]:
            chunk = re.sub(r"\s+", " ", data)
            for block in self.active:
                block.chunks.append(chunk)


def ingredients_from_markup(html):
    parser = IngredientMarkup()
    parser.feed(html)
    parser.close()
    if parser.marked:
        return parser.marked, ""
    for index, (tag, text, linked) in enumerate(parser.blocks):
        if linked or tag not in HEADINGS | {"p"} or "\n" in text or not INGREDIENTS.match(normalize(text)):
            continue
        ingredients = []
        for item_tag, item_text, _ in parser.blocks[index + 1:]:
            lines = [line.strip() for line in item_text.splitlines() if line.strip()]
            first = normalize(lines[0])
            if PREPARATION.match(first) or INGREDIENTS.match(first):
                break
            if item_tag in HEADINGS and not GROUP.match(first):
                break
            if len(lines) == 1 and (GROUP.match(first) or item_text.rstrip().endswith(":")):
                continue
            if item_tag in {"li", "dd"} or (item_tag == "p" and (len(lines) > 1 or AMOUNT_LINE.search(lines[0]))):
                ingredients.extend(line for line in lines if not line.endswith(":"))
            else:
                break
        if ingredients:
            servings = SERVINGS.search(text)
            return ingredients, servings[0] if servings else ""
    return [], ""
