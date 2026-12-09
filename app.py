"""Flask routes for Sazón Abroad."""

from pathlib import Path
from time import time
from urllib.parse import urlencode

from dotenv import load_dotenv

from flask import Flask, Response, abort, flash, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from adaptation import AdaptationRequest, AdaptationService
from local_model import ModelError, ModelSettings, OllamaClient
from localization import translate

from recipe_discovery import saved_recipe_matches, search_web_recipes
from recipe_routes import bookmark_store, cart_store, check_csrf, csrf_token, import_web_bookmark, owner, session_key, workspace
from site_preferences import (COUNTRY_SUGGESTIONS, INGREDIENT_LANGUAGES, SITE_LANGUAGES, has_shopping_preferences,
                              interface_language, preferences, read_preferences, recipe_context)
from store_search import StoreSearchError, public_url
from web_recipe import source_recipe_image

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
)

def recipe_bookmarks():
    identity = session.get("recipe_owner")
    return bookmark_store().list(identity) if identity else {}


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
    return render_template("home.html", recipes=list(recipe_bookmarks().values()))


@app.route("/settings", methods=["GET", "POST"])
def settings():
    values, error = preferences(), None
    identity = session.get("recipe_owner")
    if not has_shopping_preferences() and identity and (cart := cart_store().current(identity, create=False)):
        context = cart["context"]
        values.update({key: context[key] for key in ("origin_country", "destination_country", "city")})
        inferred = recipe_context(values)
        for key in ("source_language", "target_language"):
            if context[key] in INGREDIENT_LANGUAGES and context[key] != inferred[key]:
                values[key] = context[key]
    if request.method == "POST":
        check_csrf()
        try:
            session["preferences"] = read_preferences(request.form)
            session.permanent = True
            flash("Configuración guardada.", "success")
            return redirect(url_for("settings"), code=303)
        except ValueError as exc:
            error = str(exc)
            values = {key: request.form.get(key, value) for key, value in values.items()}
    return render_template("settings.html", values=values, error=error, languages=SITE_LANGUAGES,
                           ingredient_languages=INGREDIENT_LANGUAGES, countries=COUNTRY_SUGGESTIONS), 400 if error else 200


@app.route("/busqueda", methods=["GET", "POST"])
def find():
    if request.method == "POST":
        if request.form.get("mode") == "adapt":
            return adapt_search()
        query = request.form.get("q", "")[:160].strip()
        return redirect(url_for("find", q=query or None), code=303)
    values = recipe_context()
    advanced = request.args.get("advanced") == "1"
    query = request.args.get("q", "")[:500 if advanced else 160].strip()
    if not query:
        return render_template("find.html", query=query, values=values, advanced=advanced, show_library=True,
                               saved_recipes=list(recipe_bookmarks().values()))
    if advanced:
        return render_template("find.html", query=query, values=values, advanced=True)
    bookmarks = recipe_bookmarks()
    saved_recipes = saved_recipe_matches(bookmarks.values(), query)
    web_requested = not saved_recipes or request.args.get("web") == "1"
    web_recipes, web_error, google_url = [], None, None
    if web_requested:
        google_url = "https://www.google.com/search?" + urlencode({"q": query})
        try:
            results = search_web_recipes(query, app.config.get("SEARCH_DB"))
            signer = web_recipe_signature()
            matched = {card["key"] for card in saved_recipes}
            for card in results:
                key = card["key"]
                if key not in bookmarks:
                    web_recipes.append({**card, "token": signer.dumps(card)})
                elif key not in matched:
                    saved_recipes.append(bookmarks[key])
        except StoreSearchError as error:
            web_error = str(error)
    return render_template(
        "find.html", query=query, values=values, saved_recipes=saved_recipes, web_requested=web_requested,
        web_recipes=web_recipes, web_error=web_error, google_url=google_url,
    )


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
        identity = owner()
        bookmark_store().save(identity, key, web_recipe)
        session.permanent = True
        return import_web_bookmark(web_recipe, identity)
    else:
        abort(400)

    path, _, parameters = request.form.get("return_to", "").partition("?")
    if path == url_for("find"):
        target = f"{path}?{parameters}" if parameters else url_for("find", _anchor="recetas-guardadas")
        return redirect(target, code=303)
    if path == url_for("recipes_page"):
        return redirect(url_for("find", _anchor="recetas-guardadas"), code=303)
    return redirect(url_for("home", _anchor="recetas-guardadas"), code=303)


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
        "find.html", query=values["query"], values=values, advanced=True,
        adaptation=response, adaptation_error=error, adaptation_error_code=error_code,
    ), status


@app.get("/recetas")
def recipes_page():
    query = request.args.get("q", "")[:160].strip()
    if query:
        return redirect(url_for("find", q=query, web=request.args.get("web")))
    return redirect(url_for("find", _anchor="recetas-guardadas"))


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
