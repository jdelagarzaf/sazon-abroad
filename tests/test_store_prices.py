from datetime import date, datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from localized_prices import visible_sale_price
from retailers import commercial_result, retailer_options, specialty_retailers
from shopping_plan import purchase_plan
from store_prices import estimates, item_package_count, pack_quantity, package_count, price_sources, price_target, price_url, read_offer, refresh_prices


CONAD = "https://spesaonline.conad.it/p/conad-olio-di-semi-di-girasole-1-litro--197826"
KATHAY = "https://www.kathay.it/products/herdez-chipotles-intero-in-salsa-adobo"
TODAY = date(2026, 12, 3)


def offer(url=CONAD, **changes):
    return {"@type": "Offer", "url": url, "priceCurrency": "EUR", "price": "1.89", **changes}


def product(offers, name="Conad Olio di Semi di Girasole 1 litro"):
    body = {"@graph": [{"@type": "Product", "name": name, "offers": offers}]}
    return '<script type="application/ld+json">' + json.dumps(body) + '</script>'


class StorePriceTests(unittest.TestCase):
    def test_only_exact_supported_product_paths_are_fetched(self):
        self.assertEqual(price_url(CONAD + "?utm_source=search#details"), CONAD)
        self.assertEqual(price_url(KATHAY.replace("/products/", "/collections/italy/products/")), KATHAY)
        for url in ("http://spesaonline.conad.it/p/olio", "https://spesaonline.conad.it.example.com/p/olio",
                    "https://spesaonline.conad.it/p/%2e%2e", "https://spesaonline.conad.it/c/olio",
                    "https://127.0.0.1/p/olio", KATHAY + "?variant=49563638202717"):
            self.assertIsNone(price_url(url), url)

    def test_read_offer_uses_the_linked_product_and_ignores_unit_and_alternative_prices(self):
        html = product(offer(CONAD, price="1,89", priceSpecification={"price": "0.19"}))
        self.assertEqual(read_offer(html, CONAD, TODAY)["cents"], 189)
        html = product(offer(KATHAY + "?variant=49563638202717", price=3.8))
        self.assertEqual(read_offer(html, KATHAY, TODAY)["cents"], 380)
        localized = "https://www.mexsabores.com/es/product-page/guajillo-secco-xatze-shop"
        html = product(offer(localized.replace("/es/", "/"), price=5.08))
        self.assertEqual(read_offer(html, localized, TODAY)["cents"], 508)
        for changes in ({"url": KATHAY}, {"availability": "https://schema.org/OutOfStock"},
                        {"priceValidUntil": "2026-12-02"}, {"validFrom": "2026-12-04"}, {"price": "0.00"}, {"priceCurrency": "USD"},
                        {"@type": "AggregateOffer", "lowPrice": "1.50"}, {"validForMemberTier": "Card"}):
            with self.subTest(changes=changes):
                self.assertIsNone(read_offer(product({**offer(), **changes}), CONAD, TODAY))
        self.assertIsNone(read_offer(product([offer(), offer(price="3.00")]), CONAD, TODAY))
        self.assertIsNone(read_offer("<p>Altri prodotti 2,00 €</p>", CONAD, TODAY))

    def test_subtotal_rounds_whole_packs_and_leaves_incompatible_quantities_out(self):
        self.assertEqual(pack_quantity("Latte 50 cl x 2"), (1000, "ml"))
        self.assertEqual(pack_quantity("Ceci 2 x 200 g"), (400, "g"))
        self.assertIsNone(pack_quantity("Petto di pollo 500–600 g"))
        self.assertIsNone(pack_quantity("Mais 3 x 200 g (480 g sgocciolato)"))
        now = datetime.now(timezone.utc)
        plan = {"groups": [{"store": {"id": "conad"}, "items": [
            {"name": "olio", "amount": "1250 ml", "hit": {"url": CONAD, "evidence_type": "product_page"}},
            {"name": "latte", "amount": "3 cucharadas", "hit": {"url": CONAD + "-latte", "evidence_type": "product_page"}},
            {"name": "mais", "amount": "350 g", "hit": {"url": CONAD + "-mais", "evidence_type": "product_page"}},
        ]}]}
        quotes = {url: {"checked_at": now.isoformat(), "cents": cents, "product_name": name} for url, cents, name in (
            (CONAD, 189, "Olio di Semi di Girasole 1 litro"),
            (CONAD + "-latte", 150, "Latte 1 L"),
            (CONAD + "-mais", 220, "Mais 2 x 200 g"),
        )}
        result = estimates(plan, quotes)
        self.assertEqual(result["subtotal"], 748)
        self.assertEqual(result["rows"]["olio"]["packages"], 2)
        self.assertEqual(result["rows"]["mais"]["packages"], 1)
        self.assertEqual(result["rows"]["latte"]["packages"], 1)

    def test_recipe_units_use_published_pack_sizes_of_the_same_kind(self):
        self.assertEqual(package_count("3 ¼ lb", "Pollo 450 g"), 4)
        self.assertEqual(package_count("3 ½ oz", "Cioccolato 100 g"), 1)
        self.assertEqual(package_count("4 cups", "Brodo 500 ml"), 2)
        self.assertEqual(package_count("½ tsp", "Aroma 30 ml"), 1)
        self.assertIsNone(package_count("½ tsp", "Anice 35 g"))
        self.assertIsNone(package_count("una pizca", "Sale 500 g"))

    def test_unique_canonical_product_can_publish_an_unlinked_offer(self):
        canonical = f'<link rel="canonical" href="{CONAD}">'
        spec = {"@type": "PriceSpecification", "price": "1.89", "priceCurrency": "EUR"}
        html = product({"@type": "Offer", "priceSpecification": spec})
        self.assertEqual(read_offer(canonical + html, CONAD, TODAY)["cents"], 189)
        self.assertIsNone(read_offer(html, CONAD, TODAY))
        self.assertIsNone(read_offer(canonical + html + product(offer(KATHAY)), CONAD, TODAY))
        html = product({"@type": "Offer", "priceSpecification": {**spec, "unitCode": "KGM"}})
        self.assertIsNone(read_offer(canonical + html, CONAD, TODAY))

    def test_refresh_reuses_fresh_quotes_and_retries_expired_ones(self):
        now = datetime.now(timezone.utc)
        fresh = {"checked_at": now.isoformat(), "cents": 189}
        missing = {"checked_at": (now - timedelta(minutes=6)).isoformat()}
        draft = {"price_quotes": {CONAD: fresh, KATHAY: missing}}
        with patch("store_prices.fetch_price", return_value={"checked_at": now.isoformat()}) as fetch:
            checked = refresh_prices(draft, {CONAD, KATHAY}, lambda _: None)
            fetch.assert_called_once_with(KATHAY)
        self.assertEqual(checked["price_quotes"][CONAD], fresh)

    def test_carton_and_price_progress_use_real_package_sizes_and_completed_pages(self):
        eggs = {"name": "uova fritte", "amount": "7"}
        self.assertEqual(item_package_count(eggs, {"product_name": "Uova Fresche Medie di Gallina x6 Conad online"}), 2)
        self.assertEqual(item_package_count(eggs, {"product_name": "Conad 6 uova fresche"}), 2)
        self.assertIsNone(item_package_count(eggs, {"product_name": "Uova fresche"}))
        now = datetime.now(timezone.utc).isoformat()
        progress = []
        with patch("store_prices.fetch_price", return_value={"checked_at": now}):
            refresh_prices({}, {CONAD, KATHAY}, lambda _: None,
                           report_work=lambda _, done, total: progress.append((done, total)))
        self.assertEqual(progress[:3], [(0, 2), (1, 2), (2, 2)])

    def test_localized_price_is_tried_before_another_retailer(self):
        now = datetime.now(timezone.utc).isoformat()
        esselunga = "https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/353143/esselunga-olio-di-semi-di-girasole-1-litro"
        localized = {"cents": 199, "product_name": "Olio di semi di girasole 1 litro", "area": "Milano 20121"}
        with patch("store_prices.fetch_price", return_value={"checked_at": now}) as fetch, \
             patch("localized_prices.localized_esselunga_offers", return_value=[(esselunga, localized)]) as browser:
            checked = refresh_prices({"context": {"city": "Milano", "destination_country": "Italia"}},
                                     {esselunga}, lambda _: None, [(esselunga, CONAD)])
        fetch.assert_called_once_with(esselunga)
        browser.assert_called_once_with([esselunga])
        self.assertEqual(checked["price_quotes"][esselunga]["area"], "Milano 20121")
        self.assertEqual(visible_sale_price("1,99 €", "1,99 €"), 199)
        self.assertEqual(visible_sale_price("3,99 €\n2,99 €", "Prezzo precedente: 3,99 € Prezzo scontato: 2,99 €"), 299)
        self.assertIsNone(visible_sale_price("1,99 € / kg", "Prezzo scontato: 1,99 € / kg"))

    def test_missing_local_price_preserves_the_reference_quote_on_refresh(self):
        now = datetime.now(timezone.utc).isoformat()
        esselunga = "https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/353143/esselunga-olio-di-semi-di-girasole-1-litro"
        conad = {"checked_at": now, "cents": 189, "product_name": "Olio di semi di girasole 1 litro"}
        with patch("store_prices.fetch_price", side_effect=[{"checked_at": now}, conad]) as fetch, \
             patch("localized_prices.localized_esselunga_offers", return_value=[]) as browser:
            draft = refresh_prices({"context": {"city": "Milano", "destination_country": "Italia"}},
                                   {esselunga}, lambda _: None, [(esselunga, CONAD)])
            draft = refresh_prices(draft, {esselunga}, lambda _: None, [(esselunga, CONAD)])
        self.assertEqual(fetch.call_count, 2)
        browser.assert_called_once_with([esselunga])
        self.assertEqual(draft["price_quotes"][CONAD], conad)

    def test_milan_price_fallback_does_not_run_for_another_city(self):
        now = datetime.now(timezone.utc).isoformat()
        esselunga = "https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/353143/esselunga-olio-di-semi-di-girasole-1-litro"
        draft = {"context": {"city": "Roma", "destination_country": "Italia"},
                 "price_quotes": {esselunga: {"checked_at": now, "cents": 199, "area": "Milano 20121"}}}
        with patch("store_prices.fetch_price", return_value={"checked_at": now}) as fetch, \
             patch("localized_prices.localized_esselunga_offers") as browser:
            checked = refresh_prices(draft, {esselunga}, lambda _: None)
        fetch.assert_called_once_with(esselunga)
        browser.assert_not_called()
        self.assertNotIn("cents", checked["price_quotes"][esselunga])

    def test_old_soup_matches_do_not_become_price_sources(self):
        stores = retailer_options("Italia") + specialty_retailers("Italia")
        wrong = {
            "pomodoro": ("Pomodoro", "/commerce/nav/supermercato/store/menu/600000001047755/pomodoro"),
            "cipolla": ("Esselunga Soffritto sedano, cipolla, carota 150 g", "/commerce/nav/supermercato/store/prodotto/755798/esselunga-soffritto-sedano-cipolla-carota-150-g"),
            "avocado": ("Calvé avocado e lime 255 g", "/commerce/nav/supermercato/store/prodotto/379044/calve-avocado-e-lime-255-g"),
            "tortilla": ("Old El Paso Tortilla Nachips Original", "/commerce/nav/supermercato/store/prodotto/405136/old-el-paso-tortilla-nachips-original-185-g"),
        }
        shopping = [{"name": product, "amount": "1 pieza", "origins": [{"name": "Tortilla de maíz" if product == "tortilla" else product}]}
                    for product in wrong]
        searches = []
        for product, (title, path) in wrong.items():
            candidate = {"title": title, "url": "https://spesaonline.esselunga.it" + path}
            self.assertIsNone(commercial_result(candidate, product, stores))
            searches.append({"product": product, "results": [candidate]})
        stored = {"requested": list(wrong), "preferred": ["esselunga"], "searches": searches}
        plan = purchase_plan(shopping, stored, stores, {"cipolla": "esselunga"}, ignore_stale_pins=True)
        self.assertEqual(plan["covered"], 0)
        sources = price_sources(shopping, plan, stores, {"ids": ["esselunga"], "allow_other": True}, "it")
        self.assertTrue(all(price_target(hits[0]) for hits in sources.values()))
        self.assertEqual(sources["tortilla"][0]["retailer_id"], "kathay")
        restricted = price_sources(shopping, plan, stores, {"ids": ["esselunga"], "allow_other": False}, "it")
        self.assertEqual(restricted["tortilla"], [])
