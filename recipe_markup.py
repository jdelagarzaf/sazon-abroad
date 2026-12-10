"""Read ingredient and preparation sections from recipes published in HTML."""

from dataclasses import dataclass, field
from html.parser import HTMLParser
import re

from search import normalize

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "li", "dd"}
SKIP = {"head", "script", "style", "noscript", "nav", "aside", "footer", "form", "svg", "template"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
INGREDIENTS = re.compile(r"^(?:ingredientes|ingredients|ingredienti|zutaten|ingredienten|材料|食材|用料|재료)(?:$| (?:de |del |para |per |for |fur |voor |\d))")
PREPARATION = re.compile(
    r"^(?:preparacion|procedimiento|instrucciones|elaboracion|pasos|como hacer|como hacerlo|como preparar|como preparlo|"
    r"como prepararlo|modo de preparacion|"
    r"modo de preparo|preparation|instructions|directions|method|preparazione|procedimento|istruzioni|zubereitung|bereiding|"
    r"作り方|做法|步骤|步驟|만드는 법|조리법)(?: |$)"
)
AFTER_PREPARATION = re.compile(
    r"^(?:notas|consejos|recomendaciones|nutricion|informacion nutricional|temas|comentarios|"
    r"otras recetas|recetas relacionadas|articulos relacionados|notes|tips|nutrition|related recipes)(?: |$)"
)
GROUP = re.compile(r"^(?:para (?:el|la|los|las|servir)|for the|pour (?:le|la|les)|per (?:il|la|servire))(?: |$)")
SERVINGS = re.compile(r"\b\d+\s+(?:personas?|porciones?|raciones?|persone|servings?|people)\b", re.I)
AMOUNT_LINE = re.compile(r"^(?!\d+[.)]\s)(?:\d|[¼½¾⅓⅔])|:\s*\d|\b(?:al gusto|to taste|q\.b\.)$", re.I)
NUMBERED_STEP = re.compile(r"^(?:(?:paso|step)\s+)?\d+[.)]\s", re.I)


@dataclass
class Block:
    tag: str
    explicit: str
    chunks: list[str] = field(default_factory=list)
    has_link: bool = False
    has_plain_text: bool = False


class RecipeMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.frames = []
        self.active = []
        self.blocks = []
        self.marked = {"ingredients": [], "steps": []}

    def handle_starttag(self, tag, attrs):
        if self.frames and tag in {"li", "p"} and self.frames[-1][0] == tag:
            self.handle_endtag(tag)
        attrs = dict(attrs)
        hidden = ((self.frames and self.frames[-1][1]) or tag in SKIP or "hidden" in attrs
                  or attrs.get("aria-hidden") == "true" or attrs.get("role") in {"navigation", "complementary"})
        properties = (attrs.get("itemprop") or "").split() + [
            (attrs.get("property") or "").rsplit(":", 1)[-1],
        ]
        classes = (attrs.get("class") or "").split()
        explicit = ""
        if "recipeIngredient" in properties or "wprm-recipe-ingredient" in classes:
            explicit = "ingredients"
        elif "recipeInstructions" in properties or "wprm-recipe-instruction" in classes:
            explicit = "steps"
        if tag in VOID:
            if not hidden and explicit and attrs.get("content"):
                self.marked[explicit].append(attrs["content"])
            if tag == "br" and not hidden:
                for block in self.active:
                    block.chunks.append("\n")
            return
        if tag == "a" and not hidden:
            for block in self.active:
                block.has_link = True
        if not hidden and tag in {"p", "li"}:
            for block in self.active:
                if block.explicit:
                    block.chunks.append("\n")
        if any(block.explicit == explicit for block in self.active):
            explicit = ""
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
                                self.marked[block.explicit].extend(text.splitlines())
                            else:
                                self.blocks.append((block.tag, text, block.has_link and not block.has_plain_text))
                del self.frames[index:]
                return

    def handle_data(self, data):
        if self.active and not self.frames[-1][1]:
            chunk = re.sub(r"\s+", " ", data)
            plain = bool(chunk.strip()) and not any(tag == "a" for tag, _, _ in self.frames)
            for block in self.active:
                block.chunks.append(chunk)
                block.has_plain_text |= plain


def read_markup(html):
    parser = RecipeMarkup()
    parser.feed(html)
    parser.close()
    return parser


def ingredients_from_markup(markup):
    if markup.marked["ingredients"]:
        return markup.marked["ingredients"], "", 0
    for index, (tag, text, linked) in enumerate(markup.blocks):
        if linked or tag not in HEADINGS | {"p"} or "\n" in text or not INGREDIENTS.match(normalize(text)):
            continue
        ingredients = []
        for item_tag, item_text, _ in markup.blocks[index + 1:]:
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
            return ingredients, servings[0] if servings else "", index + 1
    return [], "", 0


def steps_from_markup(markup, start=0):
    if markup.marked["steps"]:
        return markup.marked["steps"]
    steps, paragraphs, listed = [], [], []
    in_preparation = False
    for tag, text, linked in markup.blocks[start:]:
        label = normalize(text)
        heading = tag in HEADINGS - {"h1"} or (tag == "p" and len(text) <= 120 and "\n" not in text)
        begins_preparation = heading and not linked and PREPARATION.match(label)
        subsection = in_preparation and heading and (
            label in {"emplatado", "montaje"} or (GROUP.match(label) and (tag in HEADINGS or text.endswith(":")))
        )
        if begins_preparation or subsection:
            steps.extend(listed or paragraphs)
            paragraphs, listed, in_preparation = [], [], True
            continue
        if not in_preparation:
            continue
        if AFTER_PREPARATION.match(label) or INGREDIENTS.match(label):
            break
        if tag in HEADINGS or (linked and (listed or paragraphs or steps)):
            break
        if tag in {"p", "li", "dd"}:
            for line in text.splitlines():
                line = line.strip()
                if line and not line.endswith(":") and not linked:
                    target = listed if tag == "li" or NUMBERED_STEP.match(line) else paragraphs
                    target.append(line)
    steps.extend(listed or paragraphs)
    return steps
