"""Protect essential instructions when explanations become collapsible."""

from html.parser import HTMLParser
import unittest
from unittest.mock import patch

from tests.site_client import spanish_client


class DisclosureText(HTMLParser):
    """Classify text using native details/summary visibility, independent of CSS classes."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.disclosures = []
        self.text = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "details":
            self.disclosures.append({"open": "open" in dict(attrs), "summary": False})
        elif tag == "summary" and self.disclosures:
            self.disclosures[-1]["summary"] = True

    def handle_endtag(self, tag):
        if tag == "details":
            self.disclosures.pop()
        elif tag == "summary" and self.disclosures:
            self.disclosures[-1]["summary"] = False

    def handle_data(self, data):
        self.text.append((data, all(row["open"] or row["summary"] for row in self.disclosures)))

    def contains(self, text, *, visible):
        return any(text in value and exposed == visible for value, exposed in self.text)


class CompactViewTests(unittest.TestCase):
    def setUp(self):
        self.client = spanish_client()

    def test_ai_view_keeps_cautions_visible_and_collapses_explanations(self):
        result = {
            "original_name": "Queso Oaxaca", "local_name": None, "kind": "substitute",
            "culinary_use": "quesadillas", "summary": "Resumen generado de la adaptación.",
            "clarification": None, "warnings": ["Comprueba la presentación del producto."],
            "source_ids": [], "alternatives": [{
                "local_name": "Mozzarella", "reason": "Se derrite con una textura parecida.",
                "adjustment": "Escúrrela bien.", "limitation": "Tiene más humedad.",
                "source_ids": [],
            }],
        }
        response = {"result": result, "sources": {}, "model": "fixture", "elapsed_seconds": 1,
                    "cached": False, "name_only": False}
        with patch("app.adaptation_service.adapt_web", return_value=response):
            page = self.client.post("/busqueda", data={"mode": "adapt", "q": "quesillo para quesadillas"})
        self.assertEqual(page.status_code, 200)
        text = DisclosureText(page.get_data(as_text=True))
        for content in [result["warnings"][0], "Escúrrela bien.", "Tiene más humedad.",
                        "pendiente de verificación culinaria"]:
            self.assertTrue(text.contains(content, visible=True))
        for content in [result["summary"], "Se derrite con una textura parecida."]:
            self.assertTrue(text.contains(content, visible=False))


if __name__ == "__main__":
    unittest.main()
