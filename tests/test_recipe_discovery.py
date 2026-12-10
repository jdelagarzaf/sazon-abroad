import json
import re
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from app import app, recipe_image_signature, web_recipe_signature
from tests.site_client import spanish_client
from recipe_discovery import RecipeBookmarks, web_recipe_key
from recipe_routes import web_draft_id
from recipe_workspace import DraftStore, extract_recipe
from store_search import StoreSearchError, StoreSearchService, WebSearchCache
from web_recipe import WebRecipeError, checked_web_recipe, fetch_verified_recipe, public_addresses, read_recipe


def recipe_html(title, *, steps=None, ingredients=None, **fields):
    schema = {"@type": "Recipe", "name": title, "recipeIngredient": ingredients or ["100 g tofu"],
              "recipeInstructions": ["Simmer the tofu until hot."] if steps is None else steps, **fields}
    return '<script type="application/ld+json">' + json.dumps(schema, ensure_ascii=False) + '</script>'


class RecipeDiscoveryTests(unittest.TestCase):
    def setUp(self):
        checked_web_recipe.cache_clear()
        self.enterContext(patch("web_recipe.time", return_value=1800))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.search_db = Path(directory) / "search.sqlite"
        self.enterContext(patch.dict(app.config, {
            "TESTING": True, "RECIPE_DB": Path(directory) / "recipes.sqlite", "SEARCH_DB": self.search_db,
        }))
        self.client = spanish_client()
        self.enterContext(patch("recipe_routes.step_translation", return_value={}))
        self.enterContext(patch("recipe_routes.jobs.submit", side_effect=lambda run: run()))
        self.enterContext(patch.object(app.extensions["adaptation_service"], "adapt_web", side_effect=self.local_match))

    @staticmethod
    def local_match(context, client, search_path=None):
        return {"result": {"kind": "descriptive", "local_name": context.query, "warnings": [], "alternatives": []}, "sources": {}}

    def csrf(self):
        with self.client.session_transaction() as session:
            return session["recipe_csrf"]

    def test_cookbook_contains_only_saved_web_recipes_and_explore_only_shows_cuisines(self):
        url = "https://example.com/recetas/bibimbap"
        key = web_recipe_key(url)
        with self.client.session_transaction() as session:
            session["recipe_owner"] = "bookmark-owner"
        store = RecipeBookmarks(app.config["RECIPE_DB"])
        store.save("bookmark-owner", "local:guacamole", None)
        store.save("bookmark-owner", key, {
            "key": key, "title": "Bibimbap", "url": url, "domain": "example.com", "cuisine": "Coreana",
        })
        home = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("Guacamole con jitomate", home)
        self.assertIn("Bibimbap", home)
        with patch("app.search_web_recipes") as web_search:
            page = self.client.get("/recetas?recipe=guacamole", follow_redirects=True)
            self.assertEqual(page.history[0].location, "/cookbook")
            library = page.get_data(as_text=True)
            explore = self.client.get("/busqueda?mode=recipes").get_data(as_text=True)
            web_search.assert_not_called()
        self.assertIn("Cocinas del mundo", explore)
        self.assertIn('data-cuisine="china"', explore)
        self.assertIn('src="/static/cuisines/mexico.jpg"', explore)
        self.assertIn('cuisine=brazil', explore)
        self.assertNotIn("Bibimbap", explore)
        self.assertNotIn("Recetas guardadas", library)
        self.assertIn(f'/mi-receta/web/{key}', library)
        self.assertIn("Bibimbap", library)
        self.assertNotIn("Guacamole con jitomate", library)
        with patch("app.search_web_recipes", return_value=[store.get("bookmark-owner", key)]) as web_search:
            page = self.client.get("/busqueda?q=bibimbap").get_data(as_text=True)
            self.assertIn("Algunos resultados ya están en tu recetario", page)
            self.assertNotIn(f'/mi-receta/web/{key}', page)
            web_search.assert_called_once_with("bibimbap", self.search_db)
        for return_to, page, location in (
            ("/busqueda?", "3", "/cookbook"),
            ("/recetas?", "", "/cookbook"),
            ("/cookbook?", "3", "/cookbook?page=3"),
        ):
            removed = self.client.post("/recetas/guardadas", data={
                "csrf": self.csrf(), "action": "remove", "key": key, "return_to": return_to, "page": page,
            })
            self.assertEqual(removed.location, location)
        self.assertNotIn("Bibimbap", self.client.get(removed.location).get_data(as_text=True))
        self.assertEqual(self.client.get("/explore/recipes/guacamole").status_code, 404)

    def test_web_results_are_cached_and_bookmarks_survive_provider_failure(self):
        url = "https://example.com/recetas/mole"
        title = "Mole poblano paso a paso"
        source_photo = "https://example.com/photos/mole-original.jpg"
        hits = [
            {"url": url, "domain": "example.com", "title": "Cocina en familia", "snippet": "Ingredientes y preparación."},
            {"url": url + "?utm_source=test", "domain": "example.com", "title": title, "snippet": "Duplicado"},
            {"url": "javascript:alert(1)", "domain": "example.com", "title": "Enlace inválido", "snippet": ""},
        ]
        html = recipe_html(title, ingredients=["200 g de jitomate", "2 o 3 dientes de ajo", "Cebolla, 75 g"],
                           steps=["Tuesta los ingredientes.", "Licúa hasta obtener una salsa."],
                           image=source_photo, inLanguage="es-MX", recipeYield=["4", "4 raciones"])
        fetch = self.enterContext(patch("web_recipe.fetch_html", return_value=html))
        with patch.dict("os.environ", {"TAVILY_API_KEY": "fixture-key", "SAZON_SEARCH_DAILY_LIMIT": "1"}), \
                patch("store_search.TavilySearch.search", return_value=hits) as provider:
            first = self.client.get("/busqueda?q=mole+poblano").get_data(as_text=True)
            self.assertIn(">Mole poblano</h3>", first)
            self.assertIn(f'src="{source_photo}"', first)
            self.assertNotIn("Cocina en familia", first)
            self.assertNotIn("Duplicado", first)
            self.assertNotIn("Enlace inválido", first)
            self.client.get("/busqueda?q=Mole+poblano")
            provider.assert_called_once_with("mole poblano", commercial=False)
            with self.assertRaises(StoreSearchError):
                StoreSearchService(self.search_db).search("mozzarella", "Milano", "Italia", provider=Mock())
        form = {
            "csrf": self.csrf(), "action": "save",
            "key": re.search(r'name="key" value="(web:[a-f0-9]+)"', first)[1],
            "token": re.search(r'name="token" value="([^"]+)"', first)[1],
        }
        response = self.client.post("/recetas/guardadas", data={**form, "token": "invalid"})
        self.assertEqual(response.status_code, 400)
        with patch("recipe_routes.jobs.submit") as submit:
            recipe = self.client.post("/recetas/guardadas", data=form)
            self.assertEqual(recipe.status_code, 303)
            self.assertIn("Expires=", recipe.headers["Set-Cookie"])
            submit.assert_called_once()
            submit.call_args.args[0]()
            page = self.client.get(recipe.location).get_data(as_text=True)
            self.assertIn("200 g", page)
            self.assertIn("2 o 3 dientes", page)
            self.assertIn("75 g", page)
            self.assertIn("4 raciones", page)
            self.assertIn("Tuesta los ingredientes.", page)
            self.assertIn("Ver preparación en example.com", page)
            self.assertIn("Añadir todos al carrito", page)
            self.assertIn("Regenerar propuesta", page)
            draft_id = recipe.location.rsplit("/", 1)[-1]
            with self.client.session_transaction() as session:
                identity = session["recipe_owner"]
            database = DraftStore(app.config["RECIPE_DB"])
            draft = database.get(identity, draft_id)
            self.assertEqual(draft["title"], "Mole poblano")
            self.assertEqual(draft["steps"], ["Tuesta los ingredientes.", "Licúa hasta obtener una salsa."])
            draft["rows"][0]["amount"] = "250 g"
            database.save(identity, draft, draft["revision"])
            self.assertEqual(self.client.post("/recetas/guardadas", data=form).location, recipe.location)
            self.assertIn("250 g", self.client.get(recipe.location).get_data(as_text=True))
            fetch.assert_called_once_with(url, timeout=5)
            submit.assert_called_once()
        with patch("app.search_web_recipes", side_effect=StoreSearchError("Tavily no está disponible.")):
            home = self.client.get("/").get_data(as_text=True)
            self.assertIn(f'src="{source_photo}"', home)
            self.assertIn(f'/mi-receta/web/{form["key"]}', home)
            self.assertEqual(self.client.get(f'/mi-receta/web/{form["key"]}').location, recipe.location)
            self.assertEqual(app.test_client().get(recipe.location).status_code, 404)
            self.assertNotIn(">Mole poblano</h3>", app.test_client().get("/").get_data(as_text=True))
        self.client.post("/recetas/guardadas", data={**form, "action": "remove"})
        self.assertNotIn(">Mole poblano</h3>", self.client.get("/").get_data(as_text=True))

    def test_recipe_discovery_shares_multilingual_results_across_interface_languages(self):
        results = [
            {"url": "https://example.com/enchiladas-verdes", "title": "Enchiladas verdes con pollo",
             "domain": "example.com", "snippet": "Receta mexicana con salsa verde."},
            {"url": "https://example.com/chicken-enchiladas", "title": "Chicken Enchiladas",
             "domain": "example.com", "snippet": "A recipe for chicken enchiladas."},
        ]
        with patch.dict("os.environ", {"TAVILY_API_KEY": "fixture-key", "SAZON_SEARCH_DAILY_LIMIT": "3"}):
            cache = WebSearchCache(self.search_db)
            old_query = "enchiladas ingredients instructions recipe"
            old_provider = Mock()
            old_provider.search.return_value = []
            cache.cached_search("tavily-recipe-v3:en:" + old_query, old_query, old_provider)
            provider = self.enterContext(patch("store_search.TavilySearch.search", side_effect=[[], results]))
            pages = {row["url"]: recipe_html(row["title"]) for row in results}
            self.enterContext(patch("web_recipe.fetch_html", side_effect=lambda url, **_: pages[url]))
            for language in ("en", "es", "it"):
                with self.client.session_transaction() as session:
                    session["preferences"] = {"language": language}
                page = self.client.get("/busqueda?q=enchiladas")
                self.assertEqual(page.status_code, 200)
                html = page.get_data(as_text=True)
                self.assertIn(f'<html lang="{language}">', html)
                for result in results:
                    self.assertIn(result["title"], html)
            self.assertEqual(provider.call_args_list, [
                call("enchiladas", commercial=False),
                call("enchiladas (receta OR recipe OR recette OR Rezept OR ricetta OR receita)", commercial=False),
            ])

    def test_web_search_preserves_the_original_script_and_recipe_terms(self):
        with patch.dict("os.environ", {"TAVILY_API_KEY": "fixture-key"}), patch(
            "store_search.TavilySearch.search", return_value=[
                {"url": "https://example.jp/nikujaga", "title": "肉じゃがの作り方", "domain": "example.jp", "snippet": ""},
            ],
        ) as provider, patch("web_recipe.fetch_html", return_value=recipe_html("肉じゃがの作り方")):
            page = app.test_client().get("/busqueda", query_string={"q": "肉じゃが 作り方"})
        provider.assert_called_once_with("肉じゃが 作り方", commercial=False)
        self.assertIn(">肉じゃが</h3>", page.get_data(as_text=True))

    def test_empty_results_preserve_the_original_query(self):
        with patch("app.search_web_recipes", return_value=[]):
            page = app.test_client().get("/busqueda?q=enchiladas")
        self.assertIn('value="enchiladas"', page.get_data(as_text=True))
        self.assertIn("No recipes with written ingredients and steps", page.get_data(as_text=True))

    def test_existing_web_bookmark_can_be_retried_when_source_is_unavailable(self):
        url = "https://example.com/recetas/tacos"
        key = web_recipe_key(url)
        with self.client.session_transaction() as session:
            session["recipe_owner"] = "bookmark-owner"
        RecipeBookmarks(app.config["RECIPE_DB"]).save("bookmark-owner", key, {
            "key": key, "title": "Tacos de cebolla", "url": url, "domain": "example.com",
        })
        entry = f"/mi-receta/web/{key}"
        with patch("recipe_routes.fetch_verified_recipe", side_effect=WebRecipeError("Sitio inaccesible", "unavailable")) as fetch:
            response = self.client.get(entry, follow_redirects=True)
            fetch.assert_called_once_with(url)
            page = response.get_data(as_text=True)
            self.assertIn("Sitio inaccesible", page)
            self.assertIn("Buscar otra versión", page)
            data = {"action": "import", "csrf": self.csrf()}
            response = self.client.post(entry, data=data, follow_redirects=True)
            self.assertEqual(fetch.call_count, 2)
        self.assertIn("Tacos de cebolla", response.get_data(as_text=True))
        pasted = self.client.post(entry, data={"csrf": self.csrf(), "raw": "300 g de cebolla"})
        self.assertEqual(pasted.status_code, 400)
        self.assertIn("Tacos de cebolla", self.client.get("/cookbook").get_data(as_text=True))

    def test_cuisine_card_searches_only_pages_with_written_recipes(self):
        cookbook_url = "https://example.com/recipes/mapo-tofu"
        article = "https://example.com/what-is-mapo-tofu"
        video_embed = "https://example.com/mapo-tofu-video"
        hits = [{"url": url, "domain": "example.com", "title": "Article title", "snippet": ""}
                for url in ("https://www.youtube.com/watch?v=recipe", "https://es.wikipedia.org/wiki/Mapo_doufu",
                            article, video_embed, cookbook_url)]
        pages = {
            cookbook_url: recipe_html("Mapo tofu — Family Kitchen", totalTime="PT25M"),
            article: "<h1>What is Mapo tofu?</h1><p>A popular dish.</p>",
            video_embed: recipe_html("Mapo tofu video", steps=["Watch the YouTube video for instructions."]),
        }
        with patch.dict("os.environ", {"TAVILY_API_KEY": "fixture-key"}), \
                patch("store_search.TavilySearch.search", return_value=hits) as provider, \
                patch("web_recipe.fetch_html", side_effect=lambda url, **_: pages[url]) as fetch:
            postcard = self.client.get("/busqueda?mode=recipes&cuisine=china&browse=1").get_data(as_text=True)
            provider.assert_not_called()
            self.assertIn('data-cuisine="china"', postcard)
            self.assertIn('q=Jiaozi', postcard)
            self.assertNotIn('id="recetas-web"', postcard)
            page = self.client.get("/busqueda?mode=recipes&cuisine=china").get_data(as_text=True)
        provider.assert_called_once_with("Mapo tofu Chinese recipe", commercial=False)
        self.assertIn(">Mapo tofu</h3>", page)
        self.assertIn("25 min", page)
        self.assertNotIn("Family Kitchen", page)
        self.assertNotIn("Article title", page)
        self.assertEqual({entry.args[0] for entry in fetch.call_args_list}, set(pages))
        self.assertEqual(page.count('name="token"'), 1)

    def test_ai_recovers_dish_name_only_when_page_names_the_blog(self):
        url = "https://example.com/cooking"
        html = '<meta property="og:site_name" content="Family Kitchen">' + recipe_html("Family Kitchen")
        with patch("web_recipe.fetch_html", return_value=html), patch("web_recipe.OllamaClient") as model:
            model.return_value.generate.return_value = {"title": "Braised tofu | Family Kitchen"}
            self.assertEqual(fetch_verified_recipe(url)["title"], "Braised tofu")
        model.return_value.generate.assert_called_once()

    def test_url_import_rejects_unverified_sources_without_saving_them(self):
        self.client.get("/mi-receta/nueva")
        url = "https://example.com/recipes/incomplete"
        html = recipe_html("Pasta", steps=[])
        with patch("web_recipe.fetch_html", return_value=html):
            rejected = self.client.post("/mi-receta/nueva", data={"csrf": self.csrf(), "recipe_url": url})
        self.assertEqual(rejected.status_code, 400)
        with self.client.session_transaction() as session:
            identity = session["recipe_owner"]
        self.assertEqual(RecipeBookmarks(app.config["RECIPE_DB"]).list(identity), {})
        self.assertEqual(self.client.post("/mi-receta/nueva", data={"csrf": self.csrf(), "raw": "100 g sal"}).status_code, 400)
        with patch("web_recipe.fetch_html", return_value=recipe_html("Pasta al pomodoro", ingredients=["100 g pasta"])):
            saved = self.client.post("/mi-receta/nueva", data={"csrf": self.csrf(), "recipe_url": url, "title": "Ignored blog name"})
        self.assertEqual(saved.status_code, 303)
        self.assertIn(">Pasta al pomodoro</h3>", self.client.get("/cookbook").get_data(as_text=True))

    def test_existing_bookmark_imports_ingredients_from_visible_html(self):
        url = "https://example.com/recetas/guiso"
        key = web_recipe_key(url)
        identity = "visible-recipe-owner"
        with self.client.session_transaction() as session:
            session["recipe_owner"] = identity
        RecipeBookmarks(app.config["RECIPE_DB"]).save(identity, key, {
            "key": key, "title": "Guiso de prueba", "url": url, "domain": "example.com",
        })
        html = """
            <h2><a href="#">Ingredientes</a></h2><ul><li><a href="/quesos">Quesos</a></li></ul>
            <article>
              <h1>▷ ¿Qué tiene el guiso? | Cocina</h1>
              <h2>Ingredientes (para 2 personas):</h2>
              <p>Salsa:<br>200 g de <strong>jitomate</strong><br>Sal al gusto</p>
              <p><strong>Para servir</strong></p>
              <ul><li>Huevos: 2</li><li>Cebolla: 75 g</li></ul>
              <h2>Cómo preparlo:</h2>
              <p>1. Mezcla todos los ingredientes en una olla y cocina a fuego lento.</p>
              <p>Recomendaciones del editor.</p>
              <ul><li><a href="/otras">Artículos relacionados</a></li></ul>
            </article>
        """
        with patch("web_recipe.fetch_html", return_value=html), \
                patch("recipe_routes.jobs.submit", side_effect=ValueError("Cola llena.")):
            page = self.client.get(f"/mi-receta/web/{key}", follow_redirects=True)
        page_html = page.get_data(as_text=True)
        self.assertIn('id="ingredients-heading"', page_html)
        self.assertIn("Cola llena.", page_html)
        draft_id = page.request.path.rsplit("/", 1)[-1]
        draft = DraftStore(app.config["RECIPE_DB"]).get(identity, draft_id)
        self.assertEqual(draft["title"], "Guiso")
        self.assertEqual(draft["steps"], ["Mezcla todos los ingredientes en una olla y cocina a fuego lento."])
        self.assertEqual(draft["source_yield"], "2 personas")
        self.assertEqual([(row["name"], row["amount"]) for row in draft["rows"]],
                         [("jitomate", "200 g"), ("Sal", "al gusto"), ("Huevos", "2"), ("Cebolla", "75 g")])

    def test_existing_drafts_load_source_details_once_and_keep_edits(self):
        identity = "legacy-owner"
        database_path = app.config["RECIPE_DB"]
        bookmarks, drafts = RecipeBookmarks(database_path), DraftStore(database_path)
        article_title = "▷ ¿Qué tiene el guiso? | Cocina"
        with self.client.session_transaction() as session:
            session["recipe_owner"] = identity
        for edited in (False, True):
            with self.subTest(edited=edited):
                url = f"https://example.com/recetas/guiso/{int(edited)}"
                key = web_recipe_key(url)
                bookmarks.save(identity, key, {
                    "key": key, "title": article_title, "url": url, "domain": "example.com",
                })
                old = extract_recipe("250 g de cebolla")
                old.update(title="Mi guiso" if edited else article_title, source_web={"url": url, "domain": "example.com"})
                if edited:
                    old["steps"] = ["Mi preparación."]
                draft_id = web_draft_id(identity, key)
                drafts.create_once(identity, old, draft_id)
                source = {"title": "Guiso", "steps": ["Corta la cebolla.", "Cuece la cebolla."]}
                entry = f"/mi-receta/{draft_id}"
                with patch("recipe_routes.fetch_web_recipe", return_value=source) as fetch, \
                        patch("recipe_routes.jobs.submit", side_effect=lambda run: run()):
                    self.assertEqual(self.client.get(entry).status_code, 200)
                    self.client.get(entry)
                    fetch.assert_called_once_with(url)
                draft = drafts.get(identity, draft_id)
                self.assertEqual(draft["title"], old["title"] if edited else source["title"])
                self.assertEqual(draft["steps"], old["steps"] if edited else source["steps"])
                self.assertEqual(bookmarks.get(identity, key)["title"], draft["title"])
                self.assertEqual(draft["rows"][0]["amount"], "250 g")

    def test_import_reads_marked_ingredients_without_json_ld(self):
        source = read_recipe("""
            <html lang="it"><article>
              <ul><li itemprop="recipeIngredient"><span>200 g</span> di pasta</li>
                  <li itemprop="recipeIngredient">2 spicchi d'aglio</li></ul>
            </article></html>
        """)
        self.assertEqual(source["language"], "it")
        self.assertEqual(source["ingredients"], ["200 g di pasta", "2 spicchi d'aglio"])

    def test_bookmark_proposes_pending_ingredients_once_and_preserves_original_amounts(self):
        url = "https://example.com/recetas/salsa"
        key = web_recipe_key(url)
        database_path = app.config["RECIPE_DB"]
        self.client.get("/mi-receta/nueva")
        with self.client.session_transaction() as session:
            identity, csrf = session.setdefault("recipe_owner", "pending-owner"), session["recipe_csrf"]
        token = web_recipe_signature().dumps({
            "key": key, "title": "Salsa", "url": url, "domain": "example.com",
        })
        form = {"csrf": csrf, "key": key, "token": token, "action": "save"}
        source = {
            "title": "Salsa", "ingredients": ["30 g de chile guajillo", "50 g de cebolla"],
            "language": "es", "yield": "", "steps": ["Licúa el chile con la cebolla."],
        }
        proposal = {"model": "Test", "sources": {}, "result": {
            "kind": "substitute", "local_name": "guajillo",
            "alternatives": [{"local_name": "peperoncino secco"}, {"local_name": "peperoncino dolce"}],
        }}
        onion = {"result": {"kind": "same_ingredient", "local_name": "cipolla", "warnings": [], "alternatives": []}, "sources": {}}
        with patch("recipe_routes.fetch_verified_recipe", return_value=source), patch("recipe_routes.jobs.submit") as submit, \
                patch.object(app.extensions["adaptation_service"], "adapt_web", side_effect=[proposal, onion]) as adapt:
            recipe = self.client.post("/recetas/guardadas", data=form)
            self.assertEqual(recipe.status_code, 303)
            self.assertEqual(self.client.get(recipe.location + "/estado").json["status"], "working")
            opened = self.client.get(recipe.location).get_data(as_text=True)
            self.assertIn("job-progress", opened)
            self.assertIn('class="recipe-paper-ribbon recipe-paper-ribbon--unfold"', opened)
            self.assertEqual(self.client.get(f"/mi-receta/web/{key}").location, recipe.location)
            self.assertEqual(self.client.post("/recetas/guardadas", data=form).location, recipe.location)
            reopened = self.client.get(recipe.location).get_data(as_text=True)
            self.assertIn('class="recipe-paper-ribbon"', reopened)
            self.assertNotIn("recipe-paper-ribbon--unfold", reopened)
            submit.assert_called_once()
            adapt.assert_not_called()
            submit.call_args.args[0]()
            self.assertEqual([entry.args[0].query for entry in adapt.call_args_list], ["chile guajillo", "cebolla"])
            self.assertEqual(adapt.call_args_list[0].args[0].culinary_use, "Salsa")
        draft_id = recipe.location.rsplit("/", 1)[-1]
        database = DraftStore(database_path)
        draft = database.get(identity, draft_id)
        row, known = draft["rows"]
        row_id = row["id"]
        self.assertEqual(draft["status"], "ready")
        self.assertEqual((row["amount"], row["selected_amount"]), ("30 g", ""))
        self.assertEqual((known["local_name"], known["amount"]), ("cipolla", "50 g"))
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

    def test_recipe_search_failure_keeps_ingredient_lookup_available(self):
        with patch("app.search_web_recipes", side_effect=StoreSearchError("Tavily no está disponible.")):
            page = self.client.get("/busqueda?q=jitomate").get_data(as_text=True)
        self.assertIn("Tavily no está disponible.", page)
        self.assertNotIn("Guacamole con jitomate", page)
        self.assertIn('href="/busqueda?mode=ingredients', page)

    def test_thumbnail_uses_signed_recipe_url_and_original_image(self):
        url = "https://example.com/recetas/mole"
        token = recipe_image_signature().dumps(url)
        html = '<meta property="og:image" content="/images/mole.jpg">'
        with patch("web_recipe.fetch_html", return_value=html) as fetch:
            self.assertEqual(self.client.get("/recetas/foto/tampered").status_code, 404)
            photo = self.client.get(f"/recetas/foto/{token}")
            self.assertEqual(photo.location, "https://example.com/images/mole.jpg")
            fetch.assert_called_once_with(url, timeout=4)

    def test_import_only_resolves_public_network_addresses(self):
        private = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        with patch("web_recipe.socket.getaddrinfo", return_value=[public, private]):
            with self.assertRaises(WebRecipeError):
                public_addresses("example.com", 443)
