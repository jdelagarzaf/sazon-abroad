"""Flask routes for Sazón Abroad."""

import json
from pathlib import Path
import re
from time import time

from dotenv import load_dotenv

from flask import Flask, Response, abort, flash, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from adaptation import AdaptationRequest, AdaptationService
from ingredient_views import get_catalog
from local_model import ModelError, ModelSettings, OllamaClient
from localization import translate

from recipe_discovery import search_web_recipes
from retailers import custom_retailers, retailer_options
from search import normalize
from recipe_routes import (bookmark_store, cart_store, check_csrf, csrf_token, import_web_bookmark,
                           owner, session_key, store, web_draft_id, workspace)
from site_preferences import (INGREDIENT_LANGUAGES, SITE_LANGUAGES, country_code, country_flag, country_name,
                              country_options, has_shopping_preferences, interface_language, preferences,
                              read_preferences, recipe_context)
from shopping_cart import cart_items, retailer_preferences, store_location
from store_search import StoreSearchError, StoreSearchService, manual_search, public_url
from web_recipe import WebRecipeError, source_recipe_image

load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=64 * 1024, SECRET_KEY=session_key(),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
adaptation_service = AdaptationService()
app.extensions["adaptation_service"] = adaptation_service
app.register_blueprint(workspace)
app.jinja_env.globals.update(
    csrf_token=csrf_token,
    _=translate,
    interface_language=interface_language,
    preferences=preferences,
    country_code=country_code,
    country_flag=country_flag,
    country_name=country_name,
    country_options=country_options,
)

SEARCH_MODES = {"recipes", "ingredients", "products"}
CUISINES = json.loads((Path(__file__).parent / "data" / "cuisines.json").read_text(encoding="utf-8"))

def recipe_bookmarks():
    identity = session.get("recipe_owner")
    if not identity:
        return {}
    bookmarks = bookmark_store().list(identity)
    if not bookmarks:
        return {}
    context = recipe_context()
    keys = {web_draft_id(identity, key): key for key in bookmarks}
    for draft_id, draft in store().web_drafts(identity).items():
        if (key := keys.get(draft_id)) is None:
            continue
        if all(normalize(draft["context"][field]) == normalize(context[field]) for field in ("destination_country", "target_language")):
            bookmarks[key].update(local_matches=sum(bool(row.get("local_name") and not row.get("selected_name")) for row in draft["rows"]),
                                  total_ingredients=len(draft["rows"]),
                                  substitutions=sum(bool(row.get("selected_name")) for row in draft["rows"]))
    return bookmarks


def web_recipe_signature():
    return URLSafeSerializer(app.secret_key, salt="web-recipe-bookmark")


def recipe_image_signature():
    return URLSafeSerializer(app.secret_key, salt="web-recipe-image")


@app.template_global()
def recipe_thumbnail_url(recipe):
    return url_for("recipe_thumbnail", token=recipe_image_signature().dumps(recipe["url"]))


@app.get("/recetas/foto/<token>")
def recipe_thumbnail(token):
    try:
        url = recipe_image_signature().loads(token)
    except BadSignature:
        abort(404)
    if not public_url(url):
        abort(404)
    image = source_recipe_image(url, int(time()) // 3600)
    response = redirect(image, code=302) if image else Response(status=204)
    response.cache_control.public = True
    response.cache_control.max_age = 3600
    return response


@app.get("/")
def home():
    values = preferences()
    identity = session.get("recipe_owner")
    cart = cart_store().current(identity, create=False) if identity else None
    bookmarks = recipe_bookmarks()
    recent = [bookmarks[key] for key in session.get("recent_recipes", []) if key in bookmarks]
    return render_template("home.html", recipes=list(bookmarks.values())[:3], values=values,
                           recent=recent, shopping_count=len(cart_items(cart)) if cart else 0)


@app.get("/cookbook")
def cookbook():
    return render_template("cookbook.html", recipes=list(recipe_bookmarks().values()))


@app.post("/location")
def change_location():
    check_csrf()
    try:
        values = {**preferences(), **{key: request.form.get("location_" + key, "") for key in ("origin_country", "destination_country", "city")}}
        session["preferences"] = read_preferences(values)
        session.permanent = True
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("settings"), code=303)
    target = request.form.get("return_to", "")
    if not target.startswith("/") or target.startswith("//") or "\\" in target or any(ord(char) < 32 for char in target):
        target = url_for("home")
    return redirect(target, code=303)


@app.route("/settings", methods=["GET", "POST"])
def settings():
    values, error, retailer_error = preferences(), None, None
    identity = session.get("recipe_owner")
    database = cart_store()
    cart = database.current(identity, create=False) if identity else None
    if not has_shopping_preferences() and cart:
        context = cart["context"]
        values.update({key: context[key] for key in ("origin_country", "destination_country", "city")})
        inferred = recipe_context(values)
        for key in ("source_language", "target_language"):
            if context[key] in INGREDIENT_LANGUAGES and context[key] != inferred[key]:
                values[key] = context[key]
    context = recipe_context(values)
    location = store_location(context)
    available = retailer_options(context["destination_country"])
    saved = database.retailer_settings(identity, context) if identity else None
    if saved is None and cart and store_location(cart["context"]) == location:
        saved = cart.get("store_preferences")
    store_preferences = retailer_preferences(context["destination_country"], saved)
    if request.method == "POST":
        check_csrf()
        if request.form.get("action") == "stores":
            store_preferences = {"ids": list(dict.fromkeys(request.form.getlist("retailers"))),
                                 "custom": request.form.get("custom_retailers", "").strip(),
                                 "allow_other": request.form.get("allow_other") == "1"}
            try:
                if request.form.get("store_location") != location:
                    raise ValueError("La ubicación de compra cambió. Revisa las tiendas de la nueva ubicación.")
                if set(store_preferences["ids"]) - {row["id"] for row in available}:
                    raise ValueError("Revisa las tiendas seleccionadas para el país de destino.")
                if len(store_preferences["custom"]) > 400:
                    raise ValueError("Revisa los dominios de comercios.")
                store_preferences["custom"] = ", ".join(row["domains"][0] for row in custom_retailers(store_preferences["custom"]))
                database.save_retailer_settings(owner(), context, store_preferences)
                session.permanent = True
                flash("Tiendas guardadas.", "success")
                return redirect(url_for("settings", _anchor="shopping-stores"), code=303)
            except ValueError as exc:
                retailer_error = str(exc)
        else:
            try:
                session["preferences"] = read_preferences(request.form)
                session.permanent = True
                flash("Configuración guardada.", "success")
                return redirect(url_for("settings"), code=303)
            except ValueError as exc:
                error = str(exc)
                values = {key: request.form.get(key, value) for key, value in values.items()}
    return render_template("settings.html", values=values, error=error, languages=SITE_LANGUAGES,
                           ingredient_languages=INGREDIENT_LANGUAGES, store_context=context, store_location=location,
                           store_preferences=store_preferences, retailers=available,
                           retailer_error=retailer_error), 400 if error or retailer_error else 200


@app.route("/busqueda", methods=["GET", "POST"])
def find():
    if request.method == "POST":
        if request.form.get("mode") == "adapt":
            return adapt_search()
        query = request.form.get("q", "")[:500].strip()
        return redirect(url_for("find", q=query or None), code=303)
    values = recipe_context()
    advanced = request.args.get("advanced") == "1"
    mode = request.args.get("mode", "ingredients" if advanced else "recipes")
    if mode not in SEARCH_MODES:
        mode = "recipes"
    query = request.args.get("q", "")[:500].strip()
    if query and request.args.get("mode") == "auto":
        _, index = get_catalog()
        if any(match.match == "exact" for match in index.search(query, limit=1)):
            mode = "ingredients"
    if mode == "ingredients":
        values["culinary_use"] = request.args.get("dish", "")[:160]
        return render_template("find.html", query=query, values=values, mode=mode, advanced=advanced)
    if mode == "products":
        results, error, fallback = [], None, None
        if query:
            location = (values["city"], values["destination_country"], values["target_language"])
            fallback = manual_search(query, *location)
            try:
                results = [hit for hit in StoreSearchService(app.config.get("SEARCH_DB")).search(query, *location)["results"]
                           if public_url(hit["url"])]
            except StoreSearchError as exc:
                error = str(exc)
        return render_template("find.html", query=query, values=values, mode=mode,
                               products=results, product_error=error, product_fallback=fallback)
    cuisine_key = request.args.get("cuisine", "")
    cuisine = CUISINES.get(cuisine_key)
    dish_query, constraint = split_recipe_query(query, values)
    browsing_box = request.args.get("browse") == "1" and not query
    web_query = f"{dish_query or cuisine['dish']} {cuisine['query']} recipe" if cuisine and not browsing_box else dish_query
    web_requested = bool(web_query)
    web_recipes, web_error, saved_count = [], None, 0
    if web_requested:
        try:
            identity = session.get("recipe_owner")
            bookmarks = bookmark_store().list(identity) if identity else {}
            results = search_web_recipes(web_query, app.config.get("SEARCH_DB"))
            signer = web_recipe_signature()
            for card in results:
                if card["key"] not in bookmarks:
                    web_recipes.append({**card, "token": signer.dumps(card)})
                else:
                    saved_count += 1
        except StoreSearchError as error:
            web_error = str(error)
    return render_template(
        "find.html", query=query, values=values, mode=mode, web_requested=web_requested, cuisine=cuisine,
        cuisine_key=cuisine_key, cuisines=CUISINES, box_cuisine=cuisine_key if cuisine else next(iter(CUISINES)),
        show_recipe_box=not web_requested or bool(cuisine and not query), web_recipes=web_recipes, web_error=web_error,
        saved_count=saved_count, dish_query=dish_query, constraint=constraint,
    )


def split_recipe_query(query, values):
    match = re.fullmatch(
        r"(?:I (?:want|would like) to |quiero |vorrei )?(?:make|cook|prepare|hacer|cocinar|preparar|preparare|cucinare) "
        r"(.+?)(?:,? (?:but I (?:can't|cannot) find|pero no encuentro|ma non trovo|without|sin|senza) (.+))?[.!?]*",
        query, flags=re.IGNORECASE,
    )
    if not match:
        return query, ""
    dish, constraint = match.groups()
    for location in (values["city"], values["destination_country"], country_name(values["destination_country"])):
        dish = re.sub(rf"\s+(?:in|en|a) {re.escape(location)}$", "", dish, flags=re.IGNORECASE)
    return dish, (constraint or "").rstrip(".!?")[:160]


@app.post("/recetas/guardadas")
def update_recipe_bookmark():
    check_csrf()
    key = request.form.get("key", "")
    if not key.startswith("web:"):
        abort(404)
    action = request.form.get("action")
    if action == "remove":
        bookmark_store().remove(owner(), key)
    elif action == "save":
        try:
            web_recipe = web_recipe_signature().loads(request.form.get("token", ""))
        except BadSignature:
            abort(400, "El resultado de búsqueda caducó. Vuelve a buscar la receta.")
        if web_recipe["key"] != key:
            abort(400)
        try:
            return import_web_bookmark(web_recipe, owner())
        except WebRecipeError as error:
            abort(400, str(error))
    else:
        abort(400)

    return_path = request.form.get("return_to", "").partition("?")[0]
    if return_path == url_for("home"):
        return redirect(url_for("home", _anchor="recetas-guardadas"), code=303)
    if return_path == url_for("cookbook") and (page := request.form.get("page", type=int)) and page > 0:
        return redirect(url_for("cookbook", page=page), code=303)
    return redirect(url_for("cookbook"), code=303)


@app.get("/catalogo")
def legacy_catalog():
    query = request.args.get("q") or request.args.get("ingredient", "").replace("_", " ")
    return redirect(url_for("find", q=query[:160] or None, advanced=1 if query else None))


@app.get("/adaptar")
def legacy_adaptation():
    return redirect(url_for("find", q=request.args.get("q", "")[:500], advanced=1, _anchor="advanced-search"))


def adapt_search():
    values = {**recipe_context(), "query": request.form.get("q", "")}
    values.update({key: request.form.get(key, "") for key in ("culinary_use", "preparation", "restrictions")})
    response, error, error_code, status = None, None, None, 200
    try:
        context = AdaptationRequest.from_mapping(values)
        client = OllamaClient(ModelSettings.from_env())
        response = app.extensions["adaptation_service"].adapt_web(context, client, app.config.get("SEARCH_DB"))
    except ValueError as exc:
        error, error_code, status = str(exc), "input", 400
    except ModelError as exc:
        error, error_code = str(exc), exc.code
        status = 504 if exc.code == "timeout" else 502 if exc.code == "invalid_response" else 503
    return render_template(
        "find.html", query=values["query"], values=values, mode="ingredients", advanced=True,
        adaptation=response, adaptation_error=error, adaptation_error_code=error_code,
    ), status


@app.get("/recetas")
def recipes_page():
    query = request.args.get("q", "")[:160].strip()
    if query:
        return redirect(url_for("find", q=query, web=request.args.get("web")))
    return redirect(url_for("cookbook"))


@app.errorhandler(500)
def server_error(error):
    return render_template("error.html"), 500


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(409)
def request_error(error):
    heading = "No se encontró la página" if error.code == 404 else "No se pudo completar la solicitud"
    description = error.description if error.code != 404 and error.description != type(error).description else ""
    return render_template("error.html", heading=heading, description=description), error.code
