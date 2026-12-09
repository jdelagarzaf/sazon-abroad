"""Editable recipe drafts, exact quantities and a bounded local job queue.

Drafts are user documents, never additions to the food reference catalog.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import re
import sqlite3
from threading import BoundedSemaphore
from uuid import uuid4

from adaptation import AdaptationRequest, catalog_adaptation
from recipe_plans import load_recipes, resolve_ingredients
from search import normalize

ROOT = Path(__file__).resolve().parent
MAX_ROWS = 16
MAX_STEPS_LENGTH = 6000
UNITS = {"g": ("g", 1), "gr": ("g", 1), "gramo": ("g", 1), "gramos": ("g", 1),
         "grammi": ("g", 1), "grammo": ("g", 1), "grams": ("g", 1), "kg": ("g", 1000),
         "ml": ("ml", 1), "l": ("ml", 1000), "litro": ("ml", 1000), "litros": ("ml", 1000),
         "taza": ("taza", 1), "tazas": ("taza", 1),
         "cucharada": ("cda", 1), "cucharadas": ("cda", 1), "cda": ("cda", 1),
         "cucharadita": ("cdta", 1), "cucharaditas": ("cdta", 1), "cdta": ("cdta", 1),
         "pieza": ("pieza", 1), "piezas": ("pieza", 1)}
NUMBER = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:[.,]\d+)?|[½¼¾])"
AMOUNT = rf"{NUMBER}(?:\s*(?:[–-]|\b(?:a|o|to|or)\b)\s*{NUMBER})?"
LINE = re.compile(rf"^({AMOUNT})(?:\s+([^\s]+))?\s+(.+)$", re.I)
LINE_END = re.compile(rf"^(.+?)[\s,:]+({AMOUNT})\s*([^\s]+)$", re.I)
NAMED_COUNT = re.compile(rf"^([^:]+):\s*({AMOUNT})$", re.I)
INGREDIENT_UNITS = UNITS.keys() | {
    "diente", "dientes", "rodaja", "rodajas", "pizca", "pizcas", "manojo", "manojos",
    "lata", "latas", "hoja", "hojas", "grano", "granos", "rama", "ramas",
    "cup", "cups", "tbsp", "tsp", "tablespoon", "tablespoons", "teaspoon", "teaspoons",
    "oz", "lb", "lbs", "clove", "cloves", "cucchiaio", "cucchiai", "cucchiaino", "cucchiaini",
}


def split_line(line):
    """Only extract explicit leading amounts; ambiguous text remains editable."""
    line = re.sub(r"^\s*[-•*]\s*", "", line).strip()
    qualifier = re.fullmatch(r"(.+?)\s+(al gusto|cantidad necesaria|to taste|as needed|a piacere|q\.?\s*b\.?)", line, flags=re.I)
    if qualifier:
        return {"name": qualifier[1], "amount": qualifier[2]}
    line = re.sub(r"^(\d+(?:[.,]\d+)?)(?=(?:kg|g|ml|l)\s)", r"\1 ", line, flags=re.I)
    match = LINE.match(line)
    if not match:
        named_count = NAMED_COUNT.fullmatch(line)
        if named_count:
            return {"name": named_count[1].strip(), "amount": named_count[2]}
        suffix = LINE_END.match(line)
        if suffix and normalize(suffix[3]) in INGREDIENT_UNITS:
            return {"name": suffix[1], "amount": f"{suffix[2]} {suffix[3]}"}
        return {"name": line, "amount": ""}
    number, unit, rest = match.groups()
    if normalize(unit or "") in INGREDIENT_UNITS:
        return {"name": re.sub(r"^(?:de|of|di)\s+", "", rest, flags=re.I), "amount": f"{number} {unit}"}
    return {"name": f"{unit or ''} {rest}".strip(), "amount": number}


def extract_recipe(raw, *, max_rows=MAX_ROWS):
    """Parse a pasted ingredients block. No quantities or steps are generated."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 6000:
        raise ValueError("Pega una receta de entre 1 y 6000 caracteres.")
    ingredients, steps, mode, title = [], [], "ingredients", "Mi receta"
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    ingredient_headers = {"ingredientes", "ingredients", "ingredienti"}
    step_headers = {"preparacion", "instrucciones", "pasos", "elaboracion", "instructions", "preparation", "steps",
                    "preparazione", "istruzioni", "procedimento", "passaggi"}
    has_header = any(normalize(line.rstrip(":")) in ingredient_headers for line in lines)
    if has_header:
        mode = "title"
    for line in lines:
        heading = normalize(line.rstrip(":"))
        if heading in ingredient_headers:
            mode = "ingredients"
        elif heading in step_headers:
            mode = "steps"
        elif mode == "title":
            title = line[:120]
        elif mode == "steps":
            steps.append(line)
        else:
            ingredients.append({"id": uuid4().hex[:12], **split_line(line), "use": "", "preparation": ""})
    if not 1 <= len(ingredients) <= max_rows or any(len(row["name"]) > 160 or len(row["amount"]) > 100 for row in ingredients):
        raise ValueError(f"Usa una línea por ingrediente (máximo {max_rows}). Separa los pasos con el título Preparación.")
    return {"title": title, "raw": raw, "rows": ingredients, "steps": steps,
            "context": AdaptationRequest(query="", city="Milano").__dict__,
            "status": "editable", "progress": "", "error": None, "stores": None}


def quantity(amount):
    match = re.fullmatch(rf"({NUMBER})\s*([\w]+\.?)?", amount.strip())
    if not match:
        return None
    number, unit = match.groups()
    try:
        number = {"½": "1/2", "¼": "1/4", "¾": "3/4"}.get(number, number)
        value = sum((Fraction(part.replace(",", ".")) for part in number.split()), Fraction())
        canonical, factor = UNITS.get(normalize(unit or ""), (None, None))
        # Unlabelled counts are not assumed to be compatible.
        if canonical is None or value <= 0:
            return None
        return value * factor, canonical
    except (ValueError, ZeroDivisionError):
        return None


def ingredient_notes(row):
    """Essential notes shared by the ingredient tooltip and consolidated purchases."""
    notes = []
    if row.get("selected_name"):
        alternatives = (row.get("adaptation") or {}).get("result", {}).get("alternatives", [])
        selected = row.get("selected_index")
        if isinstance(selected, int) and 0 <= selected < len(alternatives):
            option = alternatives[selected]
            notes.extend([option.get("adjustment"), option.get("limitation")])
    notes.extend([row.get("import_adjustment"), row.get("import_limitation")])
    response = row.get("adaptation") or row.get("translation")
    if response:
        notes.extend(response["result"].get("warnings", []))
        notes.append(response["result"].get("clarification"))
    return list(dict.fromkeys(note for note in notes if note))


def shopping_list(draft):
    groups = {}
    for position, row in enumerate(draft["rows"], 1):
        name = row.get("selected_name") or row.get("local_name")
        if not name:
            continue
        amount = row.get("selected_amount", "") if row.get("selected_name") else row["amount"]
        parsed = quantity(amount)
        key = (normalize(name), normalize(row.get("preparation", "")), parsed[1] if parsed else row["id"])
        if key not in groups:
            groups[key] = {"name": name, "amount": amount or "Por confirmar", "rows": [], "origins": [], "notes": [], "quantity": None,
                           "preparation": row.get("preparation", "")}
        item = groups[key]
        item["rows"].append(row["id"])
        item["origins"].append({"id": row["id"], "name": row["name"], "position": position, "amount": row["amount"]})
        for note in ingredient_notes(row):
            if note and note not in item["notes"]:
                item["notes"].append(note)
        if parsed:
            item["quantity"] = (item["quantity"] or Fraction()) + parsed[0]
            unit = parsed[1]
            if unit == "pieza" and item["quantity"] != 1:
                unit = "piezas"
            elif unit == "taza" and item["quantity"] > 1:
                unit = "tazas"
            item["amount"] = f"{item['quantity']} {unit}"
    return [{key: value for key, value in row.items() if key != "quantity"} for row in groups.values()]


class DraftStore:
    table = "drafts"
    def __init__(self, path=None):
        self.path = Path(path or ROOT / ".runtime" / "recipes.sqlite")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(f"CREATE TABLE IF NOT EXISTS {self.table} (id TEXT PRIMARY KEY, owner TEXT, revision INTEGER, data TEXT)")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def create(self, owner, draft):
        draft, _ = self.create_once(owner, draft, uuid4().hex)
        return draft

    def create_once(self, owner, draft, draft_id):
        draft = deepcopy(draft)
        draft.update(id=draft_id, revision=0)
        with self.connect() as db:
            inserted = db.execute(f"INSERT INTO {self.table} VALUES (?,?,?,?) ON CONFLICT(id) DO NOTHING",
                                  (draft["id"], owner, 0, json.dumps(draft, ensure_ascii=False))).rowcount
            if inserted:
                return draft, True
            row = db.execute(f"SELECT data FROM {self.table} WHERE id=? AND owner=?", (draft["id"], owner)).fetchone()
        if not row:
            raise ValueError("No se pudo guardar el borrador de receta.")
        return json.loads(row[0]), False

    def get(self, owner, draft_id):
        with self.connect() as db:
            row = db.execute(f"SELECT data FROM {self.table} WHERE id=? AND owner=?", (draft_id, owner)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, owner):
        with self.connect() as db:
            rows = db.execute(f"SELECT data FROM {self.table} WHERE owner=? ORDER BY rowid DESC LIMIT 30", (owner,)).fetchall()
        return [{"id": data["id"], "title": data["title"]} for (raw,) in rows if (data := json.loads(raw))]

    def save(self, owner, draft, revision):
        draft = deepcopy(draft)
        draft["revision"] = revision + 1
        with self.connect() as db:
            changed = db.execute(f"UPDATE {self.table} SET revision=?,data=? WHERE id=? AND owner=? AND revision=?",
                                 (revision + 1, json.dumps(draft, ensure_ascii=False), draft["id"], owner, revision)).rowcount
        if not changed:
            raise ValueError("La receta cambió en otra pestaña. Recarga para conservar la versión más reciente.")
        return draft


class LocalJobs:
    """One CPU inference job and at most two queued jobs per application process."""
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recipe-local")
        self.slots = BoundedSemaphore(3)
        self.instance = uuid4().hex

    def submit(self, function):
        if not self.slots.acquire(blocking=False):
            raise ValueError("Hay varias recetas en espera. Vuelve a intentar en unos minutos.")
        def run():
            try:
                function()
            finally:
                self.slots.release()
        try:
            self.pool.submit(run)
        except RuntimeError:
            self.slots.release()
            raise ValueError("El servicio se está cerrando. Reinicia e intenta otra vez.")


def translate_draft(draft, service, catalog, index, client, progress=lambda *_: None):
    """Translate original identities only. Substitution is a separate user action."""
    for number, row in enumerate(draft["rows"], 1):
        if row.get("local_name"):
            continue
        progress(f"Traduciendo {number} de {len(draft['rows'])}: {row['name']}")
        context = AdaptationRequest.from_mapping({**draft["context"], "query": row["name"],
                                                 "culinary_use": "", "preparation": row.get("preparation", "")})
        response = service.adapt(context, catalog, index, client)
        row.pop("manual", None)
        row["translation"] = response
        row["local_name"] = response["result"]["local_name"] or ""
    return draft


def catalog_recommendations(draft, catalog, index):
    context = draft["context"]
    if (context.get("restrictions") or context["target_language"].casefold() != "it"
            or normalize(context["destination_country"]) not in {"italia", "italy", "it"}):
        return {}
    recipes = {recipe["id"]: recipe for recipe in load_recipes()}
    # Older cart snapshots have the source title but no catalog recipe ID.
    by_title = {normalize(recipe["title"]): recipe["id"] for recipe in recipes.values()}
    options_by_recipe = {}
    recommendations = {}
    for row in draft["rows"]:
        if not row.get("imported") or row.get("manual") or row.get("selected_name") or row.get("import_origin"):
            continue
        recipe_id = (draft.get("source_recipe") or row.get("source_catalog_recipe")
                     or by_title.get(normalize(row.get("source_recipe_title", ""))))
        recipe = recipes.get(recipe_id)
        if not recipe or normalize(row.get("use", "")) != normalize(recipe["title"]) or row.get("preparation"):
            continue
        if recipe_id not in options_by_recipe:
            options_by_recipe[recipe_id] = {normalize(source["name"]): source for source in resolve_ingredients(recipe, catalog, index)
                                            if source.get("recommended")}
        source = options_by_recipe[recipe_id].get(normalize(row["name"]))
        if source:
            option = source["choices"][source["recommended"]]
            recommendations[row["id"]] = {**option, "original_local": source["italian"],
                                           "amount": option["amount"] if row["amount"] == source["amount"] else ""}
    return recommendations


def apply_catalog_option(row, option, catalog):
    target = option["target_name_it"]
    response = catalog_adaptation(row["name"], option["original_local"], option, catalog["sources"])
    row.update(local_name=option["original_local"], translation=response, adaptation=response,
               selected_name=target, selected_index=0, selected_amount=option["amount"])


def propose_draft(draft, service, catalog, index, client, progress=lambda *_: None, row_ids=None):
    """Generate ranked proposals; an actual substitute never inherits original quantity."""
    targets = [row for row in draft["rows"] if row_ids is None or row["id"] in row_ids]
    recommended = catalog_recommendations(draft, catalog, index)
    for number, row in enumerate(targets, 1):
        progress(f"Generando {number} de {len(targets)}: {row['name']}")
        if option := recommended.get(row["id"]):
            apply_catalog_option(row, option, catalog)
            continue
        context = AdaptationRequest.from_mapping({**draft["context"], "query": row["name"],
            "culinary_use": row.get("use", ""), "preparation": row.get("preparation", "")})
        response = service.adapt(context, catalog, index, client)
        result = response["result"]
        old_name, old_amount = row.get("selected_name"), row.get("selected_amount", "")
        row["adaptation"] = response
        row["translation"] = response
        if not row.get("manual"):
            row["local_name"] = result["local_name"] or ""
        for key in ("selected_name", "selected_index", "selected_amount"):
            row.pop(key, None)
        if result["kind"] == "substitute" and result["alternatives"]:
            best = result["alternatives"][0]["local_name"]
            row.update(selected_name=best, selected_index=0, selected_amount=old_amount if best == old_name else "")
    return draft
