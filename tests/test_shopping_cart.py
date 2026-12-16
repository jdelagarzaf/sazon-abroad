from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import app
from tests.site_client import spanish_client
from recipe_workspace import DraftStore, extract_recipe
from shopping_cart import CartStore, add_recipe, cart_items, cart_item_key
from shopping_plan import product_key


class CartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.enterContext(patch("recipe_routes.step_translation", return_value={}))
        self.path = str(Path(self.temp.name) / "recipes.sqlite")
        app.config.update(TESTING=True, RECIPE_DB=self.path, SEARCH_DB=str(Path(self.temp.name) / "stores.sqlite"))
        self.client = spanish_client()
        self.client.get('/mi-carrito')
        with self.client.session_transaction() as session:
            self.owner, self.csrf = session['recipe_owner'], session['recipe_csrf']
        self.carts = CartStore(self.path)

    def tearDown(self):
        app.config.pop('RECIPE_DB', None)
        app.config.pop('SEARCH_DB', None)
        self.temp.cleanup()

    def recipe(self, amount='100 g', product='pecorino romano', title='Pasta'):
        data = extract_recipe(f'{title}\nIngredientes\n{amount} de queso\nPreparación\nCocina.')
        data['rows'][0]['local_name'] = product
        return DraftStore(self.path).create(self.owner, data)

    def add(self, recipe, row=None):
        data = {'csrf': self.csrf, 'revision': recipe['revision']}
        if row:
            data['row'] = row
        return self.client.post(f"/mi-receta/{recipe['id']}/carrito", data=data)

    def post(self, *, inline=False, **data):
        headers = {'X-Notepad-Edit': '1'} if inline else {}
        return self.client.post('/mi-carrito', headers=headers,
                                data={'csrf': self.csrf, 'revision': self.carts.current(self.owner)['revision'], **data})

    def test_empty_cart_navigation_and_recipe_does_not_render_store_search(self):
        page = self.client.get('/mi-carrito').get_data(as_text=True)
        self.assertIn('Tu carrito está vacío', page)
        self.assertNotIn('Buscar y organizar mi compra', page)
        recipe = self.recipe()
        page = self.client.get(f"/mi-receta/{recipe['id']}").get_data(as_text=True)
        self.assertIn('Añadir todos al carrito', page)
        self.assertIn('Añadir pecorino romano al carrito', page)
        self.assertNotIn('¿Dónde comprar', page)
        self.assertNotIn('Buscar y organizar mi compra', page)

    def test_cross_recipe_quantities_merge_and_repeat_add_is_idempotent(self):
        one, two = self.recipe(), self.recipe('0.2 kg', 'Pecorino Romano', 'Ensalada')
        self.add(one)
        self.add(one)
        self.add(two)
        cart = self.carts.current(self.owner)
        self.assertEqual(len(cart['rows']), 2)
        self.assertEqual(cart_items(cart)[0]['amount'], '300 g')
        self.assertEqual(len(cart_items(cart)[0]['origins']), 2)
        self.assertEqual(len(DraftStore(self.path).list(self.owner)), 2)  # cart is not a recipe
        page = self.client.get('/mi-carrito').get_data(as_text=True)
        self.assertIn('300 g', page)
        self.assertIn('Ensalada', page)
        self.assertNotIn('Ver recetas', page)
        self.assertNotIn('name="products"', page)

    def test_single_row_and_pending_proposals_are_explicit(self):
        recipe = self.recipe()
        recipe['rows'].append({'id': 'pending', 'name': 'sal', 'amount': 'al gusto', 'use': '', 'preparation': ''})
        recipe = DraftStore(self.path).save(self.owner, recipe, recipe['revision'])
        self.add(recipe, recipe['rows'][0]['id'])
        self.assertEqual(len(self.carts.current(self.owner)['rows']), 1)
        response = self.add(recipe)
        page = self.client.get(response.location).get_data(as_text=True)
        self.assertIn('pendiente(s) de propuesta no se añadieron', page)
        self.add(recipe, 'pending')
        self.assertEqual(len(self.carts.current(self.owner)['rows']), 1)

    def test_adding_edited_source_replaces_its_snapshot_only(self):
        one, two = self.recipe(), self.recipe('50 g', title='Otra receta')
        self.add(one)
        self.add(two)
        one['rows'][0]['amount'] = '200 g'
        one = DraftStore(self.path).save(self.owner, one, one['revision'])
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '150 g')
        self.add(one)
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '250 g')

    def test_incompatible_units_presentations_and_unknown_quantities_are_not_guessed(self):
        one, two = self.recipe('100 g'), self.recipe('1 taza')
        self.add(one)
        self.add(two)
        self.assertEqual(len(cart_items(self.carts.current(self.owner))), 1)
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '100 g + 1 taza')
        alternative = self.recipe('80 g')
        alternative['rows'][0].update(selected_name='mozzarella', selected_amount='')
        alternative = DraftStore(self.path).save(self.owner, alternative, alternative['revision'])
        self.add(alternative)
        self.assertEqual(cart_items(self.carts.current(self.owner))[-1]['amount'], 'Por confirmar')

    def test_search_is_once_per_unique_product_across_recipes_and_units(self):
        self.add(self.recipe())
        self.add(self.recipe('1 taza', 'Pecorino Romano'))
        self.add(self.recipe('2 g', 'sale'))
        def search(product, *_args, **_kwargs):
            return {'product': product, 'query': product, 'cached': False, 'queried_at': '2026-11-25',
                'results': [{'url': 'https://www.esselunga.it/p/' + product.replace(' ', '-') + '/12345678', 'title': product}]}
        with patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), patch('recipe_routes.StoreSearchService.search', side_effect=search) as lookup:
            result = self.post(action='stores')
        self.assertEqual(result.status_code, 303)
        self.assertEqual(lookup.call_count, 2)
        page = self.client.get('/mi-carrito').get_data(as_text=True)
        self.assertIn('2 de 2 productos con evidencia', page)
        self.assertIn('1 tienda', page)
        self.assertNotIn('class="cart-store-heading"', page)
        self.assertIn('<h3>Esselunga</h3>', self.client.get('/mi-carrito?mode=plan').get_data(as_text=True))
        self.assertEqual(self.carts.current(self.owner)['status'], 'ready')
        with patch('recipe_routes.StoreSearchService.search') as lookup:
            self.assertEqual(self.post(action='store_plan', **{'pin_' + product_key('sale'): 'esselunga'}).status_code, 303)
            self.assertEqual(self.post(action='reset_store_plan').status_code, 303)
            lookup.assert_not_called()

    def test_price_check_uses_assigned_pages_and_keeps_partial_totals(self):
        name = 'olio di semi di girasole'
        self.add(self.recipe('1250 ml', name))
        self.add(self.recipe('Al gusto', 'sale'))
        conad = 'https://spesaonline.conad.it/p/conad-olio-di-semi-di-girasole-1-litro--197826'
        esselunga = 'https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/353141/smart-olio-di-semi-di-girasole-1-l'
        salt = 'https://spesaonline.conad.it/p/conad-sale-alimentare-fino-1000-g--10679905'
        cart = self.carts.current(self.owner)
        cart['stores'] = {'requested': [name, 'sale'], 'preferred': ['conad'], 'errors': [], 'searches': [
            {'product': name, 'queried_at': '2026-12-03', 'results': [{'title': name, 'url': url} for url in (conad, esselunga)]},
            {'product': 'sale', 'queried_at': '2026-12-03', 'results': [{'title': 'Sale fino', 'url': salt}]},
        ]}
        self.carts.save(self.owner, cart, cart['revision'])
        self.assertIn('Actualizar tiendas y precios', self.client.get('/mi-carrito').get_data(as_text=True))
        now = datetime.now(timezone.utc).isoformat()
        responses = {conad: {'checked_at': now, 'cents': 189, 'product_name': 'Olio di semi di girasole 1 litro'},
                     salt: {'checked_at': now}}
        with patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), \
             patch('store_prices.fetch_price', side_effect=responses.__getitem__) as fetch, \
             patch('recipe_routes.StoreSearchService.search') as lookup:
            self.assertEqual(self.post(action='prices').status_code, 303)
            self.assertEqual({call.args[0] for call in fetch.call_args_list}, {conad, salt})
            self.assertEqual(self.post(action='prices').status_code, 303)
            self.assertEqual(fetch.call_count, 2)
            lookup.assert_not_called()
        page = self.client.get('/mi-carrito?mode=plan').get_data(as_text=True)
        self.assertIn('1,89 € · precio publicado', page)
        self.assertIn('3,78 €</strong> · 2 envases', page)
        self.assertIn('1 de 2 con precio', page)
        self.assertIn('Precio sin confirmar', page)
        self.assertEqual(self.post(action='store_plan', **{'pin_' + product_key(name): 'esselunga'}).status_code, 303)
        reassigned = self.client.get('/mi-carrito?mode=plan').get_data(as_text=True)
        self.assertNotIn('1,89 € · precio publicado', reassigned)
        self.assertIn('0 de 2 con precio', reassigned)

    def test_existing_cart_keeps_a_culinary_option_and_finds_a_specialty_listing(self):
        draft = extract_recipe('Chilaquiles verdes\nIngredientes\n600 g de Tomatillo')
        draft.update(source_recipe='chilaquiles_verdes', status='ready')
        tomato = draft['rows'][0]
        tomato.update(imported=True, local_name='tomatillo', use=draft['title'])
        adjustment = 'Escurre los tomatillos y licúalos directamente. Ajusta la sal al final.'
        tomato.update(selected_name='Tomatillos interi in scatola', selected_index=0,
                      selected_amount='600 g de tomatillos escurridos',
                      adaptation={'result': {'alternatives': [{'adjustment': adjustment}]}})
        recipe = DraftStore(self.path).create(self.owner, draft)
        cart = self.carts.current(self.owner)
        cart, _, _ = add_recipe(cart, recipe, tomato['id'])
        cart = self.carts.save(self.owner, cart, cart['revision'])
        self.assertIn('Tomatillos interi in scatola', self.client.get('/mi-carrito').get_data(as_text=True))
        self.assertEqual(cart_items(cart)[0]['amount'], '600 g de tomatillos escurridos')
        self.assertIn(adjustment, cart_items(cart)[0]['notes'])
        self.assertEqual(DraftStore(self.path).get(self.owner, recipe['id'])['revision'], recipe['revision'])

        def search(product, _city, _country, _language, domains):
            return {'product': product, 'query': product, 'cached': True, 'queried_at': '2026-12-02', 'results': []}
        with patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), patch('recipe_routes.StoreSearchService.search', side_effect=search) as lookup:
            self.assertEqual(self.post(action='stores', preferences_form='1', retailers=['esselunga']).status_code, 303)
            self.assertEqual(lookup.call_count, 1)
            self.assertIn('0 de 1 productos con evidencia', self.client.get('/mi-carrito').get_data(as_text=True))
            self.assertEqual(self.post(action='stores', preferences_form='1', retailers=['esselunga'], allow_other='1').status_code, 303)
            self.assertEqual(lookup.call_args.kwargs['domains'], ['kathay.it', 'mexsabores.com'])
        checkout = self.client.get('/mi-carrito').get_data(as_text=True)
        self.assertIn('1 de 1 productos con evidencia', checkout)
        self.assertIn('kathay.it/collections/nazionalita/products/tomatillos-interi-in-scatola-carey-380-g', checkout)

    def test_preferred_store_search_covers_staples_before_spending_budget_on_fallback(self):
        self.add(self.recipe(product='epazote', title='Esquites caldosos'))
        self.add(self.recipe(product='sale da cucina', title='Esquites caldosos'))
        self.add(self.recipe(product='sale da cucina', title='Chilaquiles verdes'))
        self.add(self.recipe(product='olio di semi dal gusto neutro', title='Tostadas de tinga de pollo'))
        salt_url = 'https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/371021/smart-sale-marino-alimentare-fino-1000-g'
        oil_url = 'https://spesaonline.esselunga.it/commerce/nav/supermercato/store/prodotto/353141/smart-olio-di-semi-di-girasole-1-l'
        results = {
            'sale fino spesa online': [{'url': salt_url, 'title': 'Smart Sale marino alimentare fino 1000 g'}],
            'olio di semi di girasole spesa online': [{'url': oil_url, 'title': 'Smart Olio di semi di girasole 1 L'}],
        }
        def search(query, domains):
            self.assertEqual(domains, ['esselunga.it', 'lidl.it', 'penny.it'])
            return results.get(query, [])
        with patch.dict('os.environ', {'TAVILY_API_KEY': 'test-only', 'SAZON_SEARCH_DAILY_LIMIT': '3'}), \
             patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), \
             patch('store_search.TavilySearch.search', side_effect=search) as lookup:
            self.assertEqual(self.post(action='stores').status_code, 303)
        self.assertEqual([call.args[0] for call in lookup.call_args_list], [
            'epazote spesa online', 'sale fino spesa online', 'olio di semi di girasole spesa online'])
        cart = self.carts.current(self.owner)
        self.assertEqual(cart['stores']['errors'][0]['product'], 'epazote')
        page = self.client.get('/mi-carrito').get_data(as_text=True)
        self.assertIn('2 de 3 productos con evidencia', page)
        self.assertIn(f'href="{salt_url}"', page)
        self.assertIn(f'href="{oil_url}"', page)

    def test_cart_search_accepts_more_than_eight_products(self):
        names = [f'prodotto{i}' for i in range(9)]
        for name in names:
            self.add(self.recipe(product=name))
        def search(product, *_args, **_kwargs):
            return {'product': product, 'query': product, 'cached': True, 'queried_at': '2026-11-25',
                    'results': [{'url': f'https://www.esselunga.it/p/{product}/12345678', 'title': product}]}
        with patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), patch('recipe_routes.StoreSearchService.search', side_effect=search) as lookup:
            result = self.post(action='stores')
        self.assertEqual(result.status_code, 303)
        self.assertEqual(lookup.call_count, 9)
        self.assertIn('9 de 9 productos con evidencia', self.client.get('/mi-carrito').get_data(as_text=True))

    def test_grouped_checkout_renders_each_product_once_and_manual_change_moves_it(self):
        for name in ['pecorino romano', 'sale', 'riso']:
            self.add(self.recipe(product=name))
        cart = self.carts.current(self.owner)
        cart['stores'] = {'requested': ['pecorino romano', 'sale', 'riso'], 'preferred': ['esselunga', 'penny'], 'errors': [],
            'searches': [{'product': name, 'queried_at': '2026-11-26', 'results': [
                {'url': f'https://www.{store}.it/p/{name.replace(" ", "-")}/12345678', 'title': name} for store in stores]}
                for name, stores in [('pecorino romano', ['esselunga', 'penny']), ('sale', ['esselunga']), ('riso', [])]]}
        self.carts.save(self.owner, cart, cart['revision'])
        page = self.client.get('/mi-carrito?mode=plan').get_data(as_text=True)
        checkout = page.split('<ul class="cart-products">', 1)[1].split('</ul>', 1)[0]
        self.assertEqual(checkout.count('class="cart-product"'), 3)
        self.assertEqual(checkout.count('class="cart-store-heading"'), 2)
        self.assertEqual(checkout.count('data-purchase-check='), 2)
        self.assertIn('Sin tienda asignada', checkout)
        self.assertIn('form="cart-distribution"', checkout)
        self.assertEqual(checkout.count('class="cart-change-store"'), 1)
        self.assertNotIn('Ver producto ↗', checkout)
        self.assertIn('>pecorino romano</a></strong>', checkout)
        self.assertIn('>sale</a></strong>', checkout)
        self.assertIn('<strong>riso</strong>', checkout)
        self.assertNotIn('store-purchase-lists', page)
        self.assertNotIn('store-allocation-table', page)
        in_store = self.client.get('/mi-carrito?mode=shop').get_data(as_text=True)
        self.assertIn('Modo de compra', in_store)
        self.assertEqual(in_store.count('data-purchase-check='), 2)
        self.assertIn('1 producto sigue sin tienda asignada', in_store)
        with patch('recipe_routes.StoreSearchService.search') as lookup:
            self.assertEqual(self.post(action='store_plan', **{'pin_' + product_key('pecorino romano'): 'penny'}).status_code, 303)
            lookup.assert_not_called()
        page = self.client.get('/mi-carrito?mode=plan').get_data(as_text=True)
        checkout = page.split('<ul class="cart-products">', 1)[1].split('</ul>', 1)[0]
        self.assertEqual(checkout.count('class="cart-product"'), 3)
        self.assertEqual(checkout.count('class="cart-store-heading"'), 3)
        penny_group = checkout.split('<h3>PENNY</h3>', 1)[1].split('Sin tienda asignada', 1)[0]
        self.assertIn('>pecorino romano</a></strong>', penny_group)
        self.assertIn('href="https://www.penny.it/p/pecorino-romano/12345678"', penny_group)
        self.assertNotIn('>sale</a></strong>', penny_group)
        penny_checklist = self.client.get('/mi-carrito?mode=shop&store=penny').get_data(as_text=True)
        self.assertIn('Tienda 2 de 2', penny_checklist)
        self.assertEqual(penny_checklist.count('data-purchase-check='), 1)

    def test_notepad_quantities_and_pantry_apply_without_editing_the_recipe(self):
        recipe = self.recipe()
        self.add(recipe)
        key = cart_item_key(cart_items(self.carts.current(self.owner))[0])
        self.assertEqual(self.post(action='amount', item=key, amount='250 g').status_code, 303)
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '250 g')
        self.assertEqual(self.post(action='pantry', item=key, owned='1').status_code, 303)
        self.assertEqual(cart_items(self.carts.current(self.owner)), [])
        self.assertTrue(cart_items(self.carts.current(self.owner), include_pantry=True)[0]['owned'])
        self.assertIn('Todo está en tu despensa.', self.client.get('/mi-carrito').get_data(as_text=True))
        self.assertEqual(self.post(action='pantry', item=key, owned='0').status_code, 303)
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '250 g')
        self.assertEqual(DraftStore(self.path).get(self.owner, recipe['id'])['rows'][0]['amount'], '100 g')

    def test_inline_edits_return_updated_markup_and_keep_cart_revision_checks(self):
        self.add(self.recipe())
        self.add(self.recipe('500 g', 'pomodoro'))
        initial = self.carts.current(self.owner)
        first, second = map(cart_item_key, cart_items(initial))
        checked = self.post(inline=True, action='pantry', item=first, owned='1')
        self.assertEqual(checked.status_code, 200)
        fragment = checked.get_data(as_text=True)
        self.assertNotIn('<html', fragment)
        self.assertIn(f'data-cart-revision="{initial["revision"] + 1}"', fragment)
        self.assertIn('aria-pressed="true"', fragment)
        self.assertIn('1 de 2 en la despensa', fragment)
        stale = self.post(inline=True, action='amount', item=second, amount='900 g', revision=initial['revision'])
        self.assertEqual(stale.status_code, 400)
        self.assertIn('data-cart-error', stale.get_data(as_text=True))
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '500 g')
        saved = self.post(inline=True, action='amount', item=second, amount='900 g')
        self.assertEqual(saved.status_code, 200)
        self.assertIn('data-notepad-amount>900 g<', saved.get_data(as_text=True))
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '900 g')

    def test_different_recipe_presentations_merge_with_visible_unique_origins(self):
        one, two = self.recipe('100 gr.'), self.recipe('0.2 kg', 'Pecorino Romano', 'Ensalada')
        one['rows'][0]['preparation'] = 'rallado'
        two['rows'][0]['preparation'] = 'en bloque'
        one = DraftStore(self.path).save(self.owner, one, one['revision'])
        two = DraftStore(self.path).save(self.owner, two, two['revision'])
        self.add(one)
        self.add(two)
        items = cart_items(self.carts.current(self.owner))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['amount'], '300 g')
        self.assertEqual([recipe['title'] for recipe in items[0]['recipes']], ['Pasta', 'Ensalada'])
        self.assertIn('Presentación en las recetas: rallado · en bloque', items[0]['notes'])
        page = self.client.get('/mi-carrito').get_data(as_text=True)
        subtitle = page.split('<p class="cart-origins">', 1)[1].split('</p>', 1)[0]
        self.assertIn('Pasta', subtitle)
        self.assertIn('Ensalada', subtitle)
        self.assertNotIn('<details', subtitle)

    def test_repeated_unknown_amounts_stay_one_card_without_fabricated_total(self):
        self.add(self.recipe(''))
        self.add(self.recipe('', title='Otra'))
        items = cart_items(self.carts.current(self.owner))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['amount'], 'Por confirmar (2 aportaciones)')
        self.assertEqual(len(items[0]['recipes']), 2)
        self.assertEqual(len(items[0]['rows']), 2)

    def test_cart_search_ignores_old_subset_and_searches_every_product(self):
        self.add(self.recipe())
        self.add(self.recipe('10 g', 'sale'))
        def search(product, *_args, **_kwargs):
            return {'product': product, 'query': product, 'cached': True, 'queried_at': '2026-11-25',
                    'results': [{'url': f'https://www.esselunga.it/p/{product.replace(" ", "-")}/12345678', 'title': product}]}
        with patch('recipe_routes.jobs.submit', side_effect=lambda fn: fn()), patch('recipe_routes.StoreSearchService.search', side_effect=search) as lookup:
            self.assertEqual(self.post(action='stores', products=['sale']).status_code, 303)
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(set(self.carts.current(self.owner)['stores']['requested']), {'pecorino romano', 'sale'})

    def test_cart_size_bound_is_atomic_and_same_rows_can_still_be_updated(self):
        source = self.recipe()
        cart = self.carts.current(self.owner)
        cart['rows'] = [{**source['rows'][0], 'id': f'existing:{i}'} for i in range(128)]
        with self.assertRaises(ValueError):
            add_recipe(cart, source)
        self.assertEqual(len(cart['rows']), 128)
        cart['rows'][0]['id'] = f"{source['id']}:{source['rows'][0]['id']}"
        updated, _, _ = add_recipe(cart, source)
        self.assertEqual(len(updated['rows']), 128)

    def test_remove_group_clear_and_location_invalidate_search(self):
        self.add(self.recipe())
        self.add(self.recipe('50 g', title='Otra'))
        self.add(self.recipe('2 g', 'sale'))
        cart = self.carts.current(self.owner)
        self.post(action='remove', item=cart_item_key(cart_items(cart)[0]))
        self.assertEqual([item['name'] for item in cart_items(self.carts.current(self.owner))], ['sale'])
        self.post(action='location', city='Roma')
        self.assertEqual(self.carts.current(self.owner)['context']['city'], 'Roma')
        self.post(action='clear')
        self.assertEqual(self.carts.current(self.owner)['rows'], [])

    def test_session_isolation_csrf_and_stale_revision(self):
        recipe = self.recipe()
        self.add(recipe)
        old = self.carts.current(self.owner)
        self.post(action='location', city='Roma')
        self.assertEqual(self.client.post('/mi-carrito', data={'csrf': self.csrf, 'revision': old['revision'], 'action': 'clear'}).status_code, 400)
        self.assertEqual(self.client.post('/mi-carrito', data={'action': 'clear'}).status_code, 400)
        self.assertEqual(self.client.post(f"/mi-receta/{recipe['id']}/carrito", data={}).status_code, 400)
        stranger = app.test_client()
        self.assertIn('Your cart is empty', stranger.get('/mi-carrito').get_data(as_text=True))
        with stranger.session_transaction() as session:
            token = session['recipe_csrf']
        self.assertEqual(stranger.post(f"/mi-receta/{recipe['id']}/carrito", data={'csrf': token, 'revision': recipe['revision']}).status_code, 404)

    def test_destination_mismatch_and_working_cart_do_not_mix_or_overwrite(self):
        self.add(self.recipe())
        before = self.carts.current(self.owner)
        other = self.recipe()
        other['context']['destination_country'] = 'Alemania'
        with self.assertRaises(ValueError):
            add_recipe(before, other)
        busy = deepcopy(before)
        busy['status'] = 'working'
        with self.assertRaises(ValueError):
            add_recipe(busy, self.recipe())
        self.assertEqual(self.carts.current(self.owner), before)

    def test_deleted_recipe_does_not_delete_cart_snapshot(self):
        recipe = self.recipe()
        self.add(recipe)
        self.client.post(f"/mi-receta/{recipe['id']}/borrar", data={'csrf': self.csrf})
        self.assertEqual(cart_items(self.carts.current(self.owner))[0]['amount'], '100 g')

    def test_restart_recovers_cart_and_keeps_its_contents(self):
        self.add(self.recipe())
        cart = self.carts.current(self.owner)
        cart.update(status='working', job_instance='old-process')
        self.carts.save(self.owner, cart, cart['revision'])
        result = self.client.get('/mi-carrito/estado')
        self.assertEqual(result.json['status'], 'editable')
        self.assertIn('interrumpió', self.carts.current(self.owner)['error'])
        self.assertTrue(self.carts.current(self.owner)['rows'])

    def test_chilaquiles_search_records_progress_and_keeps_replacements_separate(self):
        source = extract_recipe(
            'Chilaquiles Rojos para el Desayuno\nIngredientes\n'
            '4 huevos fritos\n3 tomatillos verdes\n1 cdta de semilla de comino\n'
            '1/4 cdta de orégano mexicano seco\n1/2 taza de queso fresco desmenuzado'
        )
        for row, name in zip(source['rows'], ('uova fritte', 'tomatillos verdi', 'cumino',
                                              'origano messicano essiccato', 'formaggio fresco messicano')):
            row['local_name'] = name
        recipe = DraftStore(self.path).create(self.owner, source)
        self.add(recipe)
        progress = []

        def find(term, *_args, **_kwargs):
            progress.append(self.client.get('/mi-carrito/estado').json['work'])
            return {'product': term, 'cached': False, 'queried_at': '2026-12-11', 'results': []}

        with patch('recipe_routes.jobs.submit') as submit, patch('recipe_routes.StoreSearchService.search', side_effect=find):
            self.assertEqual(self.post(action='stores').status_code, 303)
            submit.call_args.args[0]()

        total = progress[0]['total']
        self.assertEqual(progress[0]['completed'], 0)
        self.assertTrue(all(step['total'] == total for step in progress))
        self.assertEqual([step['completed'] for step in progress], sorted({step['completed'] for step in progress}))
        self.assertGreater(progress[-1]['completed'], 0)
        self.assertIsNone(self.client.get('/mi-carrito/estado').json['work'])
        cart = self.carts.current(self.owner)
        searches = {row['product']: row for row in cart['stores']['searches']}
        self.assertEqual(searches['uova fritte']['term'], 'uova')
        self.assertTrue(searches['uova fritte']['results'])
        self.assertEqual(searches['cumino']['term'], 'semi di cumino')
        self.assertFalse(searches['tomatillos verdi']['results'])
        options = cart['stores']['alternatives']
        self.assertEqual(options['tomatillos verdi'][0]['term'], 'tomatillos interi in scatola')
        self.assertEqual(options['origano messicano essiccato'][0]['term'], 'origano essiccato')
        self.assertEqual(options['formaggio fresco messicano'][0]['term'], 'primosale di latte vaccino')
        item = next(item for item in cart_items(cart) if item['name'] == 'formaggio fresco messicano')
        key = cart_item_key(item)
        self.assertEqual(self.post(action='store_substitute', item=key, replacement='invented').status_code, 400)
        self.assertEqual(self.post(action='store_substitute', item=key, replacement='primosale di latte vaccino').status_code, 303)
        self.assertEqual(self.post(inline=True, action='amount', item=key, amount='80 g').status_code, 200)
        changed = self.carts.current(self.owner)
        self.assertEqual(next(row['amount'] for row in cart_items(changed) if cart_item_key(row) == key), '80 g')
        self.assertIn('primosale di latte vaccino', changed['stores']['requested'])
        self.assertEqual(DraftStore(self.path).get(self.owner, recipe['id'])['rows'], recipe['rows'])

    def test_existing_mole_cart_repairs_imported_amounts_and_ingredient_names(self):
        source = extract_recipe('Mole Poblano\nIngredientes\npollo\nchocolate\ncomino\npimienta')
        for row, name, amount, local_name in zip(source['rows'],
                ('¼ lb Chicken pieces', '½ oz Mexican chocolate', '⅓ tsp Cumin', 'Allspice berries'),
                ('3', '3', '', '5'),
                ('400g pezzi di pollo', '30g cioccolato messicano', 'mezcla di cumino', 'pepitas di alloro')):
            row.update(name=name, amount=amount, local_name=local_name)
        recipe = DraftStore(self.path).create(self.owner, source)
        self.add(recipe)
        shopping = cart_items(self.carts.current(self.owner))
        self.assertEqual([(item['shopping_name'], item['amount']) for item in shopping], [
            ('pollo a pezzi', '3 ¼ lb'), ('cioccolato messicano', '3 ½ oz'), ('cumino', '1/3 cdta'), ('pimento in grani', '5')])

    def test_discover_retries_suggested_terms_then_checks_the_linked_price(self):
        self.add(self.recipe(product='farina di teff', title='Pan casero'))
        url = 'https://spesaonline.conad.it/p/conad-farina-di-mais--123456'
        terms, work = [], []

        def find(term, *_args, **_kwargs):
            terms.append(term)
            work.append(self.client.get('/mi-carrito/estado').json['work']['completed'])
            results = [{'url': url, 'title': 'Conad Farina di Mais 500 g'}] if term != 'farina di teff' else []
            return {'product': term, 'cached': False, 'queried_at': '2026-12-11', 'results': results}

        def price(target):
            self.assertEqual(target, url)
            work.append(self.client.get('/mi-carrito/estado').json['work']['completed'])
            return {'checked_at': datetime.now(timezone.utc).isoformat(), 'cents': 159, 'product_name': 'Farina di Mais 500 g'}

        proposals = {0: [('farina di riso', 'Usa harina de arroz.'), ('farina di mais', 'Ajusta el agua.')]}
        with patch('recipe_routes.jobs.submit') as submit, \
             patch('recipe_routes.StoreSearchService.search', side_effect=find), \
             patch('recipe_routes.suggest_products', return_value=proposals), \
             patch('store_prices.fetch_price', side_effect=price) as fetch:
            response = self.post(action='discover', preferences_form='1', retailers=['conad'])
            self.assertEqual(response.status_code, 303)
            self.assertIn('mode=plan', response.location)
            submit.call_args.args[0]()
            fetch.assert_called_once_with(url)
        self.assertEqual(terms, ['farina di teff', 'farina di riso', 'farina di mais'])
        self.assertEqual(work, sorted(set(work)))
        self.assertGreaterEqual(work[-1], 70)
        page = self.client.get('/mi-carrito?mode=plan').get_data(as_text=True)
        self.assertIn('Alternativa · farina di mais', page)
        self.assertIn('1,59 €', page)
