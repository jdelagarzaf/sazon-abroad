from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import app, web_recipe_signature
from recipe_discovery import web_recipe_key
from recipe_workspace import DraftStore
from shopping_cart import CartStore


class SitePreferencesTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.recipes = directory / "recipes.sqlite"
        self.enterContext(patch.dict(app.config, {
            "TESTING": True, "RECIPE_DB": self.recipes, "SEARCH_DB": directory / "search.sqlite",
        }))
        self.client = app.test_client()

    def session_value(self, key):
        with self.client.session_transaction() as session:
            return session[key]

    def save_settings(self, **values):
        self.client.get("/settings")
        return self.client.post("/settings", data={
            "csrf": self.session_value("recipe_csrf"), "language": "en", "origin_country": "Mexico",
            "destination_country": "Italy", "city": "Milano", **values,
        }, follow_redirects=True)

    def test_default_and_language_selector(self):
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn('<html lang="en">', home)
        self.assertIn('href="/settings"', home)
        self.assertIn("My cookbook", home)
        self.assertIn('href="/cookbook"', home)
        form = self.client.get("/settings").get_data(as_text=True)
        for language in ("English", "Español", "Italiano"):
            self.assertIn(language, form)
        italian = self.save_settings(language="it", city="Torino").get_data(as_text=True)
        self.assertIn("Impostazioni salvate", italian)
        self.assertIn('value="Torino"', italian)
        self.assertIn('<html lang="it">', self.client.get("/busqueda").get_data(as_text=True))
        spanish = self.save_settings(language="es")
        self.assertIn("Configuración guardada", spanish.get_data(as_text=True))
        self.assertIn('<html lang="en">', app.test_client().get("/").get_data(as_text=True))
        self.assertEqual(self.save_settings(language="xx").status_code, 400)
        self.assertEqual(self.session_value("preferences")["language"], "es")
        self.assertEqual(self.client.post("/settings", data={"language": "en"}).status_code, 400)

    def test_site_language_and_shopping_language_are_independent(self):
        self.save_settings(language="it", destination_country="Germania", city="Berlin")
        with patch("app.adaptation_service.adapt_web", side_effect=ValueError("test")) as adapt:
            self.client.post("/busqueda", data={"mode": "adapt", "q": "Chile poblano", "destination_country": "Italia"})
        context = adapt.call_args.args[0]
        self.assertEqual((context.ui_language, context.target_language, context.city), ("it", "de", "Berlin"))
        self.assertEqual((context.origin_country, context.destination_country, context.query),
                         ("México", "Alemania", "Chile poblano"))
        page = self.client.get("/busqueda?advanced=1").get_data(as_text=True)
        self.assertIn("Messico → Germania · Berlin", page)
        self.assertNotIn('name="destination_country"', page)

    def test_existing_cart_location_appears_in_settings_on_upgrade(self):
        self.client.get("/mi-carrito")
        identity = self.session_value("recipe_owner")
        carts = CartStore(self.recipes)
        cart = carts.current(identity)
        cart["context"].update(city="Roma", target_language="fr")
        carts.save(identity, cart, cart["revision"])
        page = self.client.get("/settings").get_data(as_text=True)
        self.assertIn('name="city" value="Roma"', page)
        self.assertIn('<option value="fr" lang="fr" selected>', page)

    def test_store_options_are_saved_independently_for_each_shopping_location(self):
        self.save_settings(destination_country="Germany", city="Berlin")
        csrf = self.session_value("recipe_csrf")
        saved = self.client.post("/settings", data={"csrf": csrf, "action": "stores",
                                 "store_location": "DE:berlin", "custom_retailers": "shop.example.de"})
        self.assertEqual(saved.location, "/settings#shopping-stores")
        self.assertIn('value="shop.example.de"', self.client.get("/settings").get_data(as_text=True))
        hamburg = self.save_settings(destination_country="Germany", city="Hamburg").get_data(as_text=True)
        self.assertNotIn("shop.example.de", hamburg)
        self.assertEqual(self.client.post("/settings", data={"csrf": csrf, "action": "stores",
                         "store_location": "DE:berlin", "custom_retailers": "stale.example.de"}).status_code, 400)
        berlin = self.save_settings(destination_country="Germany", city="Berlin").get_data(as_text=True)
        self.assertIn('value="shop.example.de"', berlin)
        cart_page = self.client.get("/mi-carrito").get_data(as_text=True)
        self.assertNotIn('name="custom_retailers"', cart_page)
        self.assertIn('/settings#shopping-stores', cart_page)

    def test_quick_location_preserves_language_and_returns_to_explore(self):
        self.save_settings(language="it", city="Milano")
        response = self.client.post("/location", data={
            "csrf": self.session_value("recipe_csrf"), "location_origin_country": "CN",
            "location_destination_country": "JP", "location_city": "Osaka",
            "return_to": "/busqueda?mode=ingredients&q=Jitomate",
        }, follow_redirects=True)
        self.assertEqual(response.request.args["mode"], "ingredients")
        self.assertIn("Osaka", response.get_data(as_text=True))
        preferences = self.session_value("preferences")
        self.assertEqual((preferences["language"], preferences["destination_country"]), ("it", "Japón"))
        settings = self.client.get("/settings").get_data(as_text=True)
        for field in ("quick-origin-country", "quick-destination-country", "origin-country", "destination-country"):
            select = settings.split(f'<select id="{field}"', 1)[1].split('</select>', 1)[0]
            self.assertEqual(len(set(re.findall(r'<option value="([A-Z]{2})"', select))), 249)
            code = "CN" if "origin" in field else "JP"
            self.assertIn(f'<option value="{code}" selected>', select)

    def test_bookmarked_recipe_and_cart_preserve_source_when_settings_change(self):
        self.save_settings()
        url = "https://example.com/pasta"
        recipe = {"url": url, "domain": "example.com", "key": web_recipe_key(url), "title": "Pasta al pomodoro"}
        with patch("recipe_routes.fetch_verified_recipe", return_value={
            "title": recipe["title"], "language": "it", "ingredients": ["100 g Parmigiano Reggiano"],
            "steps": ["Grattugia il formaggio."],
        }):
            saved = self.client.post("/recetas/guardadas", data={
                "csrf": self.session_value("recipe_csrf"), "action": "save", "key": recipe["key"],
                "token": web_recipe_signature().dumps(recipe),
            })
        self.assertEqual(saved.status_code, 303)
        identity = self.session_value("recipe_owner")
        drafts = DraftStore(self.recipes)
        draft = drafts.get(identity, saved.location.rsplit("/", 1)[-1])
        self.client.post(saved.location + "/carrito", data={
            "csrf": self.session_value("recipe_csrf"), "revision": draft["revision"],
        })
        carts = CartStore(self.recipes)
        cart = carts.current(identity)
        cart.update(stores={"searches": [], "errors": []}, store_assignments={"item": "store"},
                    price_quotes={"item": {"cents": 200}}, store_preferences={"ids": ["coop"]})
        carts.save(identity, cart, cart["revision"])

        self.save_settings(language="es", origin_country="United States", destination_country="Germany", city="Berlin")
        with (
            patch("recipe_routes.jobs.submit", side_effect=lambda job: job()),
            patch("recipe_routes.translate_steps", return_value=["Ralla el queso."]) as translate,
        ):
            page = self.client.get(saved.location).get_data(as_text=True)
        self.assertEqual(translate.call_args.args[:2], (["Grattugia il formaggio."], "es"))
        self.assertIn("Ralla el queso.", page)
        for content in ("Pasta al pomodoro", "Parmigiano Reggiano", "100 g", "Grattugia il formaggio.", "Berlin"):
            self.assertIn(content, page)
        self.assertNotIn('name="destination_country"', page)
        draft = drafts.get(identity, draft["id"])
        self.assertEqual((draft["context"]["source_language"], draft["context"]["target_language"]), ("it", "de"))
        cart_page = self.client.get("/mi-carrito").get_data(as_text=True)
        self.assertIn("Parmigiano Reggiano", cart_page)
        self.assertIn("Berlin", cart_page)
        self.assertNotIn('name="city"', cart_page)
        updated = carts.current(identity)
        self.assertEqual(updated["rows"], cart["rows"])
        self.assertEqual(updated["context"]["target_language"], "de")
        self.assertIsNone(updated["stores"])
        self.assertEqual(updated["store_assignments"], {})
        self.assertNotIn("price_quotes", updated)
        self.assertNotIn("store_preferences", updated)
        response = self.client.post("/settings", data={
            "csrf": self.session_value("recipe_csrf"), "action": "stores",
            "store_location": "DE:berlin", "custom_retailers": "shop.example",
        })
        self.assertEqual(response.status_code, 303)
        with (
            patch("recipe_routes.jobs.submit", side_effect=lambda job: job()),
            patch("recipe_routes.StoreSearchService.search", return_value={
                "results": [], "cached": False, "queried_at": "2026-12-09",
            }) as lookup,
        ):
            self.client.post("/mi-carrito", data={
                "csrf": self.session_value("recipe_csrf"), "revision": updated["revision"], "action": "stores",
            })
        lookup.assert_called_once_with("Parmigiano Reggiano", "Berlin", "Alemania", "de", domains=["shop.example"])
