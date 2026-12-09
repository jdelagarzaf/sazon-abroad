import re
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import app
from recipe_discovery import RecipeBookmarks, web_recipe_key
from recipe_workspace import DraftStore
from store_search import StoreSearchError, StoreSearchService
from web_recipe import WebRecipeError, public_addresses, read_recipe


class RecipeDiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.search_db = Path(directory) / "search.sqlite"
        self.enterContext(patch.dict(app.config, {
            "TESTING": True, "RECIPE_DB": Path(directory) / "recipes.sqlite", "SEARCH_DB": self.search_db,
        }))
        self.client = app.test_client()

    def csrf(self):
        with self.client.session_transaction() as session:
            return session["recipe_csrf"]

    def test_local_search_and_bookmarks(self):
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn("Recetas guardadas", home)
        self.assertNotIn("Guacamole con jitomate", home)
        with patch("app.search_web_recipes") as web_search:
            page = self.client.get("/busqueda?q=jitomate").get_data(as_text=True)
            self.assertIn("Guacamole con jitomate", page)
            self.assertIn("Ingredientes para", page)
            partial = self.client.get("/busqueda?q=Receta+de+quesadilla").get_data(as_text=True)
            self.assertIn("Quesadillas de quesillo", partial)
            web_search.assert_not_called()
        save = self.client.post("/recetas/guardadas", data={
            "csrf": self.csrf(), "action": "save", "key": "local:guacamole",
            "return_to": "/busqueda?q=jitomate",
        })
        self.assertEqual(save.status_code, 303)
        self.assertIn("/busqueda?q=jitomate", save.location)
        self.assertIn("Expires=", save.headers["Set-Cookie"])
        self.assertIn("Guacamole con jitomate", self.client.get("/").get_data(as_text=True))
        recipe = self.client.get("/recetas?recipe=guacamole").get_data(as_text=True)
        self.assertIn("Quitar de guardadas", recipe)

    def test_web_results_are_cached_and_bookmarks_survive_provider_failure(self):
        url = "https://example.com/recetas/mole"
        title = "Mole poblano paso a paso"
        hits = [
            {"url": url, "domain": "example.com", "title": title, "snippet": "Ingredientes y preparación."},
            {"url": url + "?utm_source=test", "domain": "example.com", "title": title, "snippet": "Duplicado"},
            {"url": "javascript:alert(1)", "domain": "example.com", "title": "Enlace inválido", "snippet": ""},
        ]
        with patch.dict("os.environ", {"TAVILY_API_KEY": "fixture-key", "SAZON_SEARCH_DAILY_LIMIT": "1"}), \
                patch("store_search.TavilySearch.search", return_value=hits) as provider:
            first = self.client.get("/busqueda?q=mole+poblano&web=1").get_data(as_text=True)
            self.assertIn(title, first)
            self.assertNotIn("Duplicado", first)
            self.assertNotIn("Enlace inválido", first)
            self.client.get("/busqueda?q=Mole+poblano&web=1")
            provider.assert_called_once_with("mole poblano ingredientes preparación receta", commercial=False)
            with self.assertRaises(StoreSearchError):
                StoreSearchService(self.search_db).search("mozzarella", "Milano", "Italia", provider=Mock())
        form = {
            "csrf": self.csrf(), "action": "save",
            "key": re.search(r'name="key" value="(web:[a-f0-9]+)"', first)[1],
            "token": re.search(r'name="token" value="([^"]+)"', first)[1],
        }
        response = self.client.post("/recetas/guardadas", data={**form, "token": "invalid"})
        self.assertEqual(response.status_code, 400)
        document = read_recipe('''<html lang="es-MX"><script type="application/ld+json">
            {"@graph": [{"@type": "Recipe", "name": "Mole poblano paso a paso",
             "recipeYield": ["4", "4 raciones"], "recipeIngredient": ["200 g de jitomate", "2 o 3 dientes de ajo", "Cebolla, 75 g"]}]}
            </script></html>''')
        with patch("recipe_routes.fetch_web_recipe", return_value=document) as fetch:
            recipe = self.client.post("/recetas/guardadas", data=form)
            self.assertEqual(recipe.status_code, 303)
            page = self.client.get(recipe.location).get_data(as_text=True)
            self.assertIn("200 g", page)
            self.assertIn("2 o 3 dientes", page)
            self.assertIn("75 g", page)
            self.assertIn("4 raciones", page)
            self.assertIn("Ver preparación en example.com", page)
            self.assertIn("Añadir todos al carrito", page)
            self.assertIn("Regenerar propuesta", page)
            draft_id = recipe.location.rsplit("/", 1)[-1]
            with self.client.session_transaction() as session:
                identity = session["recipe_owner"]
            database = DraftStore(app.config["RECIPE_DB"])
            draft = database.get(identity, draft_id)
            draft["rows"][0]["amount"] = "250 g"
            database.save(identity, draft, draft["revision"])
            self.assertEqual(self.client.post("/recetas/guardadas", data=form).location, recipe.location)
            self.assertIn("250 g", self.client.get(recipe.location).get_data(as_text=True))
            fetch.assert_called_once_with(url)
        with patch("app.search_web_recipes", side_effect=StoreSearchError("Tavily no está disponible.")):
            home = self.client.get("/").get_data(as_text=True)
            self.assertIn(f'href="{url}"', home)
            self.assertIn(f'/mi-receta/web/{form["key"]}', home)
            self.assertEqual(self.client.get(f'/mi-receta/web/{form["key"]}').location, recipe.location)
            self.assertEqual(app.test_client().get(recipe.location).status_code, 404)
            self.assertNotIn(title, app.test_client().get("/").get_data(as_text=True))
        self.client.post("/recetas/guardadas", data={**form, "action": "remove"})
        self.assertNotIn(title, self.client.get("/").get_data(as_text=True))

    def test_existing_web_bookmark_can_be_imported_or_pasted_when_source_is_unavailable(self):
        url = "https://example.com/recetas/tacos"
        key = web_recipe_key(url)
        with self.client.session_transaction() as session:
            session["recipe_owner"] = "bookmark-owner"
        RecipeBookmarks(app.config["RECIPE_DB"]).save("bookmark-owner", key, {
            "key": key, "title": "Tacos de cebolla", "url": url, "domain": "example.com",
        })
        entry = f"/mi-receta/web/{key}"
        self.assertIn("Importar ingredientes del sitio", self.client.get(entry).get_data(as_text=True))
        with patch("recipe_routes.fetch_web_recipe", side_effect=WebRecipeError("Sitio sin ingredientes")):
            data = {"action": "import", "csrf": self.csrf()}
            response = self.client.post(entry, data=data, follow_redirects=True)
        self.assertIn("La receta se guardó", response.get_data(as_text=True))
        saved = self.client.post(entry, data={"csrf": self.csrf(), "raw": "300 g de cebolla"}, follow_redirects=True)
        self.assertIn("300 g", saved.get_data(as_text=True))
        self.assertIn("Tacos de cebolla", saved.get_data(as_text=True))

    def test_imported_recipe_can_use_a_substitute_with_its_own_amount(self):
        url = "https://example.com/recetas/salsa"
        key = web_recipe_key(url)
        database_path = app.config["RECIPE_DB"]
        identity = "web-recipe-owner"
        with self.client.session_transaction() as session:
            session["recipe_owner"] = identity
        RecipeBookmarks(database_path).save(identity, key, {
            "key": key, "title": "Salsa", "url": url, "domain": "example.com",
        })
        entry = f"/mi-receta/web/{key}"
        self.client.get(entry)
        csrf = self.csrf()
        recipe = self.client.post(entry, data={"csrf": csrf, "raw": "30 g de chile guajillo"})
        draft_id = recipe.location.rsplit("/", 1)[-1]
        database = DraftStore(database_path)
        draft = database.get(identity, draft_id)
        row_id = draft["rows"][0]["id"]
        proposal = {"model": "Test", "sources": {}, "result": {
            "kind": "substitute", "local_name": "guajillo",
            "alternatives": [{"local_name": "peperoncino secco"}, {"local_name": "peperoncino dolce"}],
        }}
        with patch("recipe_routes.jobs.submit", side_effect=lambda run: run()), \
                patch.object(app.extensions["adaptation_service"], "adapt", return_value=proposal):
            generated = self.client.post(recipe.location, data={
                "csrf": csrf, "action": "row_regenerate", "row": row_id, "revision": draft["revision"],
            })
        self.assertEqual(generated.status_code, 303)
        draft = database.get(identity, draft_id)
        selected = self.client.post(recipe.location, data={
            "csrf": csrf, "action": "row_save", "row": row_id, "revision": draft["revision"],
            "proposal": "alternative:1", "sub_amount": "20 g",
        }, follow_redirects=True)
        self.assertIn("Original · 30 g", selected.get_data(as_text=True))
        draft = database.get(identity, draft_id)
        self.client.post(recipe.location + "/carrito", data={"csrf": csrf, "revision": draft["revision"], "row": row_id})
        cart = self.client.get("/mi-carrito").get_data(as_text=True)
        self.assertIn("peperoncino dolce", cart)
        self.assertIn("20 g", cart)

    def test_web_failure_keeps_local_results_available(self):
        with patch("app.search_web_recipes", side_effect=StoreSearchError("Tavily no está disponible.")):
            page = self.client.get("/busqueda?q=jitomate&web=1").get_data(as_text=True)
        self.assertIn("Tavily no está disponible.", page)
        self.assertIn("Guacamole con jitomate", page)
        self.assertIn("Ingredientes para", page)
        self.assertIn("Buscar recetas en Google", page)

    def test_import_only_resolves_public_network_addresses(self):
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("web_recipe.socket.getaddrinfo", return_value=[public, private]):
            with self.assertRaises(WebRecipeError):
                public_addresses("example.com", 443)
