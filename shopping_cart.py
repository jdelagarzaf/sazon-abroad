"""One persistent shopping cart per browser owner, with recipe-row snapshots."""
from copy import deepcopy
from collections import Counter
from hashlib import sha256
import json
from uuid import uuid4

from recipe_workspace import DraftStore, extract_recipe, shopping_list
from retailers import DEFAULT_PREFERENCES, retailer_options
from search import normalize
from site_preferences import country_code

MAX_CART_ROWS = 128
MAX_SEARCH_PRODUCTS = MAX_CART_ROWS


class CartStore(DraftStore):
    table = "carts"

    def __init__(self, path=None):
        super().__init__(path)
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS shopping_store_settings (
                owner TEXT NOT NULL, location TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY (owner, location))""")

    def retailer_settings(self, owner, context):
        with self.connect() as db:
            row = db.execute("SELECT data FROM shopping_store_settings WHERE owner=? AND location=?",
                             (owner, store_location(context))).fetchone()
        return json.loads(row[0]) if row else None

    def save_retailer_settings(self, owner, context, settings, *, preserve_existing=False):
        with self.connect() as db:
            if preserve_existing:
                db.execute("INSERT OR IGNORE INTO shopping_store_settings VALUES (?,?,?)",
                           (owner, store_location(context), json.dumps(settings)))
            else:
                db.execute("""INSERT INTO shopping_store_settings VALUES (?,?,?)
                              ON CONFLICT(owner, location) DO UPDATE SET data=excluded.data""",
                           (owner, store_location(context), json.dumps(settings)))

    def current(self, owner, *, create=True):
        # First access from two tabs creates the same cart atomically.
        with self.connect() as db:
            if create:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM carts WHERE owner=?", (owner,)).fetchone()
            if row:
                return json.loads(row[0])
            if not create:
                return None
            cart = extract_recipe("producto")
            cart.update(id=uuid4().hex, revision=0, title="Mi carrito", rows=[], is_cart=True)
            db.execute("INSERT INTO carts VALUES (?,?,?,?)", (cart["id"], owner, 0, json.dumps(cart, ensure_ascii=False)))
            return cart


def store_location(context):
    country = context["destination_country"]
    return f"{country_code(country) or normalize(country)}:{normalize(context['city'])}"


def retailer_preferences(country, saved=None):
    defaults = {"ids": [row["id"] for row in retailer_options(country) if row["id"] in DEFAULT_PREFERENCES],
                "custom": "", "allow_other": True}
    return {**defaults, **(saved or {})}


def cart_items(cart, *, include_pantry=False):
    # One card per product; preparation belongs to the source recipe, not its identity.
    # The existing quantity rules sum compatible units without guessing conversions.
    rows, names, presentations, catalog_ids = [], {}, {}, {}
    for source in cart["rows"]:
        row = dict(source)
        key = "selected_name" if row.get("selected_name") else "local_name"
        value = row.get(key)
        if value:
            row[key] = names.setdefault(normalize(value), value)
            if row.get("preparation"):
                presentations.setdefault(normalize(value), []).append(row["preparation"])
            if not row.get("selected_name") and row.get("catalog_id"):
                catalog_ids.setdefault(normalize(value), row["catalog_id"])
        row["preparation"] = ""
        rows.append(row)
    groups = {}
    for item in shopping_list({"rows": rows}):
        identity = normalize(item["name"])
        if identity not in groups:
            groups[identity] = {**item, "rows": [], "origins": [], "notes": [], "amounts": []}
        group = groups[identity]
        group["rows"].extend(item["rows"])
        group["origins"].extend(item["origins"])
        group["notes"].extend(note for note in item["notes"] if note not in group["notes"])
        group["amounts"].append(item["amount"])
    for identity, item in groups.items():
        parts = []
        for amount, count in Counter(item.pop("amounts")).items():
            if count == 1:
                parts.append(amount)
            elif normalize(amount) in {"por confirmar", "al gusto", "cantidad necesaria"}:
                parts.append(f"{amount} ({count} aportaciones)")
            else:
                parts.append(f"{count} × {amount}")
        item["amount"] = " + ".join(parts)
        if identity in presentations:
            item["notes"].append("Presentación en las recetas: " + " · ".join(dict.fromkeys(presentations[identity])))
        item["recipes"] = list({row["source_recipe_id"]: {"id": row["source_recipe_id"], "title": row["source_recipe_title"],
            "row_id": row["source_row_id"]} for row in cart["rows"] if row["id"] in item["rows"] and row.get("source_recipe_id")}.values())
        key = cart_item_key(item)
        item["owned"] = key in cart.get("pantry_items", ())
        item["catalog_id"] = catalog_ids.get(identity)
        item["amount"] = cart.get("amount_overrides", {}).get(key, item["amount"])
    return [item for item in groups.values() if include_pantry or not item["owned"]]


def cart_item_key(item):
    return sha256(json.dumps(sorted(item["rows"])).encode()).hexdigest()[:16]


def add_recipe(cart, recipe, row_id=None):
    """Upsert snapshots: adding the same source twice never doubles quantities."""
    if cart["status"] == "working":
        raise ValueError("Espera a que termine la búsqueda del carrito antes de añadir productos.")
    source = recipe["rows"]
    if row_id:
        source = [row for row in source if row["id"] == row_id]
        if not source:
            raise ValueError("Ingrediente desconocido.")
    eligible = [row for row in source if row.get("selected_name") or row.get("local_name")]
    if not eligible:
        raise ValueError("Genera o completa las propuestas antes de añadir productos al carrito.")
    if cart["rows"] and any(normalize(cart["context"][key]) != normalize(recipe["context"][key])
                            for key in ("destination_country", "target_language")):
        raise ValueError("El carrito usa otro país o idioma de destino. Termina o vacía esa compra antes de mezclar destinos.")
    updated = deepcopy(cart)
    if not updated["rows"]:
        updated["context"] = deepcopy(recipe["context"])
        updated.pop("store_preferences", None)
    entries = {row["id"]: row for row in updated["rows"]}
    for row in eligible:
        entry = deepcopy(row)
        entry.update(id=f"{recipe['id']}:{row['id']}", source_recipe_id=recipe["id"],
                     source_row_id=row["id"], source_recipe_title=recipe["title"],
                     source_catalog_recipe=recipe.get("source_recipe"))
        entries[entry["id"]] = entry
    if len(entries) > MAX_CART_ROWS:
        raise ValueError(f"El carrito admite hasta {MAX_CART_ROWS} ingredientes de recetas. Quita algunos antes de añadir más.")
    if list(entries.values()) == cart["rows"]:
        return updated, len(eligible), len(source) - len(eligible)
    updated["checklist_id"] = uuid4().hex
    updated.update(rows=list(entries.values()), stores=None, store_assignments={}, status="editable", error=None)
    if updated.get("pantry_items") or updated.get("amount_overrides"):
        keys = {cart_item_key(item) for item in cart_items(updated, include_pantry=True)}
        updated["pantry_items"] = [key for key in updated.get("pantry_items", ()) if key in keys]
        updated["amount_overrides"] = {key: value for key, value in updated.get("amount_overrides", {}).items() if key in keys}
    return updated, len(eligible), len(source) - len(eligible)
