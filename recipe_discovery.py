"""Web recipe search and browser-scoped recipe bookmarks."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from search import document_tokens, normalize
from store_search import TavilySearch, WebSearchCache, public_url
from web_recipe import recipe_image


def saved_recipe_matches(recipes, query):
    terms = document_tokens(normalize(query)) - {"receta", "recetas", "recipe", "recipes"}
    if not terms:
        return []
    matches = []
    for recipe in recipes:
        words = document_tokens(normalize(f'{recipe["title"]} {recipe.get("cuisine", "")}'))
        if all(term in words or (len(term) >= 3 and any(word.startswith(term) for word in words)) for term in terms):
            matches.append(recipe)
    return matches


def web_recipe_key(url):
    parts = urlsplit(url)
    parameters = [(name, value) for name, value in parse_qsl(parts.query, keep_blank_values=True)
                  if not name.lower().startswith("utm_") and name.lower() not in {"fbclid", "gclid"}]
    canonical = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", urlencode(parameters), ""))
    return "web:" + sha256(canonical.encode()).hexdigest()


def search_web_recipes(query, path=None, *, language="es"):
    query = " ".join(query.split())
    terms = {"en": "ingredients instructions recipe", "es": "ingredientes preparación receta",
             "it": "ingredienti preparazione ricetta"}[language]
    provider_query = f"{query} {terms}"
    cache_key = f"tavily-recipe-v2:{query.casefold()}" if language == "es" else f"tavily-recipe-v3:{language}:{query.casefold()}"
    response = WebSearchCache(path).cached_search(cache_key, provider_query, TavilySearch(), commercial=False)
    results = {}
    for hit in response["results"]:
        url = hit["url"]
        if not public_url(url):
            continue
        title = " ".join(hit["title"].split())
        key = web_recipe_key(url)
        results.setdefault(key, {
            "key": key, "url": url, "domain": hit["domain"], "title": title or hit["domain"],
            "description": " ".join(hit["snippet"].split())[:360],
            "photo_url": recipe_image(hit.get("images")),
        })
    return list(results.values())


class RecipeBookmarks:
    def __init__(self, path=None):
        self.path = Path(path or Path(__file__).resolve().parent / ".runtime" / "recipes.sqlite")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS recipe_bookmarks (
                    owner TEXT NOT NULL, key TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (owner, key)
                )
            """)

    def list(self, owner):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            rows = db.execute(
                "SELECT key, data FROM recipe_bookmarks WHERE owner=? AND key LIKE 'web:%' ORDER BY rowid DESC",
                (owner,),
            ).fetchall()
        return {key: json.loads(data) for key, data in rows}

    def get(self, owner, key):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            row = db.execute("SELECT data FROM recipe_bookmarks WHERE owner=? AND key=?", (owner, key)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, owner, key, web_recipe):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("INSERT OR IGNORE INTO recipe_bookmarks VALUES (?, ?, ?)",
                       (owner, key, json.dumps(web_recipe, ensure_ascii=False)))

    def update_preview(self, owner, key, **preview):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM recipe_bookmarks WHERE owner=? AND key=?", (owner, key)).fetchone()
            if row:
                data = json.loads(row[0])
                data.update({field: value for field, value in preview.items() if value})
                db.execute("UPDATE recipe_bookmarks SET data=? WHERE owner=? AND key=?",
                           (json.dumps(data, ensure_ascii=False), owner, key))

    def remove(self, owner, key):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("DELETE FROM recipe_bookmarks WHERE owner=? AND key=?", (owner, key))
