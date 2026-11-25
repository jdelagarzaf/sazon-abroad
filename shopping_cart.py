"""One persistent shopping cart per browser owner, with recipe-row snapshots."""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

from recipe_workspace import DraftStore, extract_recipe, shopping_list
from search import normalize

MAX_CART_ROWS = 128
MAX_SEARCH_PRODUCTS = 64


class CartStore(DraftStore):
    table = "carts"

    def current(self, owner):
        # First access from two tabs creates the same cart atomically.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM carts WHERE owner=?", (owner,)).fetchone()
            if row:
                return json.loads(row[0])
            cart = extract_recipe("producto")
            cart.update(id=uuid4().hex, revision=0, title="Mi carrito", rows=[], is_cart=True)
            db.execute("INSERT INTO carts VALUES (?,?,?,?)", (cart["id"], owner, 0, json.dumps(cart, ensure_ascii=False)))
            return cart


def cart_items(cart):
    # Use one display spelling across units/presentations so searches are unique.
    rows, names = [], {}
    for source in cart["rows"]:
        row = dict(source)
        key = "selected_name" if row.get("selected_name") else "local_name"
        value = row.get(key)
        if value:
            row[key] = names.setdefault(normalize(value), value)
        rows.append(row)
    return shopping_list({"rows": rows})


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
                     source_row_id=row["id"], source_recipe_title=recipe["title"])
        entries[entry["id"]] = entry
    if len(entries) > MAX_CART_ROWS:
        raise ValueError(f"El carrito admite hasta {MAX_CART_ROWS} ingredientes de recetas. Quita algunos antes de añadir más.")
    if list(entries.values()) == cart["rows"]:
        return updated, len(eligible), len(source) - len(eligible)
    updated["checklist_id"] = uuid4().hex
    updated.update(rows=list(entries.values()), stores=None, store_assignments={}, status="editable", error=None)
    return updated, len(eligible), len(source) - len(eligible)
