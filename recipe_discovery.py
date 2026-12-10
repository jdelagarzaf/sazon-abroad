"""Web recipe search and browser-scoped recipe bookmarks."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from recipe_workspace import serving_count
from store_search import TavilySearch, WebSearchCache
from web_recipe import WebRecipeError, fetch_verified_recipe, recipe_page_url


def web_recipe_key(url):
    parts = urlsplit(url)
    parameters = [(name, value) for name, value in parse_qsl(parts.query, keep_blank_values=True)
                  if not name.lower().startswith("utm_") and name.lower() not in {"fbclid", "gclid"}]
    canonical = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", urlencode(parameters), ""))
    return "web:" + sha256(canonical.encode()).hexdigest()


def search_web_recipes(query, path=None):
    query = " ".join(query.split())
    cache, provider = WebSearchCache(path), TavilySearch()
    # Give the search engine the original text first, including its script and recipe terms.
    fallback = f"{query} (receta OR recipe OR recette OR Rezept OR ricetta OR receita)"
    checked = set()
    for provider_query in (query, fallback):
        response = cache.cached_search(f"tavily-recipe-v5:{provider_query.casefold()}",
                                       provider_query, provider, commercial=False)
        candidates = {}
        for hit in response["results"]:
            url = hit["url"]
            if not recipe_page_url(url):
                continue
            key = web_recipe_key(url)
            if key not in checked:
                candidates.setdefault(key, hit)
        if not candidates:
            continue
        checked.update(candidates)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(verified_card, candidates.items()))
        if cards := [card for card in results if card]:
            return cards
    return []


def verified_card(candidate):
    key, hit = candidate
    try:
        recipe = fetch_verified_recipe(hit["url"])
    except WebRecipeError:
        return None
    return {
        "key": key, "url": hit["url"], "domain": hit["domain"], "title": recipe["title"],
        "description": " ".join(hit["snippet"].split())[:360],
        "photo_url": recipe.get("photo_url"), "cuisine": recipe.get("cuisine"),
        "minutes": recipe.get("minutes"), "servings": serving_count(recipe.get("yield")), "verified": True,
    }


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
            inserted = db.execute("INSERT OR IGNORE INTO recipe_bookmarks VALUES (?, ?, ?)",
                                  (owner, key, json.dumps(web_recipe, ensure_ascii=False)))
            return inserted.rowcount == 1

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
