import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import app
from local_model import ModelSettings
from recipe_workspace import DraftStore, extract_recipe


class RecipeStepTranslationTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        path = directory / "recipes.sqlite"
        self.enterContext(patch.dict(app.config, {"TESTING": True, "RECIPE_DB": path}))
        self.client = app.test_client()
        self.client.get("/mi-receta/nueva")
        with self.client.session_transaction() as session:
            self.owner = session.setdefault("recipe_owner", "translation-owner")
            self.csrf = session["recipe_csrf"]
        draft = extract_recipe("Ingredientes\n75 g chile guajillo\nPreparación\nCuece el chile guajillo durante 10 minutos.")
        draft["context"]["ui_language"] = "en"
        draft["source_web"] = {"language": "es", "details_checked": True, "url": "https://example.com/receta", "domain": "example.com"}
        self.store = DraftStore(path)
        self.draft = self.store.create(self.owner, draft)
        self.url = f"/mi-receta/{self.draft['id']}"
        self.status = self.url + "/pasos/traduccion"
        self.ollama = self.enterContext(patch("recipe_routes.OllamaClient")).return_value
        self.ollama.settings = ModelSettings()
        self.english = "Cook the chile guajillo for 10 minutes."
        self.ollama.generate.return_value = {"steps": [self.english]}

    def set_language(self, language):
        with self.client.session_transaction() as session:
            session["preferences"] = {"language": language}

    def test_translation_keeps_original_steps_and_caches_by_interface_language(self):
        with patch("recipe_routes.jobs.submit") as submit:
            first = self.client.get(self.url).get_data(as_text=True)
            self.assertIn("Translating the steps", first)
            self.assertIn(self.draft["steps"][0], first)
            self.client.get(self.url)
            submit.assert_called_once()
            self.assertEqual(self.client.get(self.status).json["status"], "working")
            self.assertEqual(self.store.get(self.owner, self.draft["id"]), self.draft)
            submit.call_args.args[0]()
        page = self.client.get(self.url).get_data(as_text=True)
        self.assertIn(f"<li>{self.english}</li>", page)
        self.assertIn("View original steps", page)
        self.assertIn(self.draft["steps"][0], page)
        messages, _ = self.ollama.generate.call_args.args
        self.assertIn("into English", messages[0]["content"])
        self.assertEqual(json.loads(messages[1]["content"])["steps"], self.draft["steps"])
        self.assertEqual(self.store.get(self.owner, self.draft["id"])["rows"], self.draft["rows"])
        self.set_language("es")
        self.assertNotIn(self.english, self.client.get(self.url).get_data(as_text=True))
        self.ollama.generate.assert_called_once()
        self.set_language("it")
        self.ollama.generate.return_value = {"steps": ["Cuoci il chile guajillo per 10 minuti."]}
        with patch("recipe_routes.jobs.submit", side_effect=lambda run: run()):
            self.assertIn("Cuoci il chile guajillo", self.client.get(self.url).get_data(as_text=True))
        self.set_language("en")
        self.assertIn(self.english, self.client.get(self.url).get_data(as_text=True))
        self.assertEqual(self.ollama.generate.call_count, 2)

    def test_editing_steps_invalidates_a_pending_translation(self):
        with patch("recipe_routes.jobs.submit") as pending:
            self.client.get(self.url)
        saved = self.client.post(self.url, data={"csrf": self.csrf, "revision": self.draft["revision"],
                                               "action": "steps", "steps": "Cuece el chile guajillo durante 15 minutos."})
        self.assertEqual(saved.status_code, 303)
        updated = "Cook the chile guajillo for 15 minutes."
        self.ollama.generate.return_value = {"steps": [updated]}
        with patch("recipe_routes.jobs.submit", side_effect=lambda run: run()):
            self.assertIn(updated, self.client.get(self.url).get_data(as_text=True))
        self.ollama.generate.return_value = {"steps": [self.english]}
        pending.call_args.args[0]()
        page = self.client.get(self.url).get_data(as_text=True)
        self.assertIn(updated, page)
        self.assertNotIn(self.english, page)

    def test_failed_translation_preserves_original_and_allows_explicit_retry(self):
        self.ollama.generate.return_value = {"steps": []}
        with patch("recipe_routes.jobs.submit", side_effect=lambda run: run()) as submit:
            self.client.get(self.url)
            failed = self.client.get(self.url).get_data(as_text=True)
            self.assertIn(self.draft["steps"][0], failed)
            self.assertIn("Retry translation", failed)
            submit.assert_called_once()
            self.assertEqual(app.test_client().get(self.status).status_code, 404)
            self.ollama.generate.return_value = {"steps": [self.english]}
            retried = self.client.post(self.status, data={"csrf": self.csrf}, follow_redirects=True)
            self.assertIn(self.english, retried.get_data(as_text=True))
            self.assertEqual(submit.call_count, 2)
