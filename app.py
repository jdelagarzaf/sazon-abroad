"""Flask routes for Sazón Abroad."""

from functools import lru_cache
from pathlib import Path
from time import time
from urllib.parse import quote, urlencode
import json

from dotenv import load_dotenv

from flask import Flask, Response, abort, flash, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from adaptation import AdaptationRequest, AdaptationService
from local_model import ModelError, ModelSettings, OllamaClient
from localization import translate

from evaluation import DEVELOPMENT_PATH, FINAL_PATH, GROUPS, SNAPSHOT_PATH, evaluate, evaluate_final, load_cases
from ingredient_views import (
    CATALOG_PATH, EVIDENCE_LABELS, PROPERTY_LABELS, REFERENCE_LABELS, VERIFICATION_LABELS,
    get_catalog, group_relation_cards, load_photos,
)
from recipe_discovery import saved_recipe_matches, search_web_recipes
from search import METHODS, normalize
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
    verification_labels=VERIFICATION_LABELS,
    reference_labels=REFERENCE_LABELS,
    evidence_labels=EVIDENCE_LABELS,
    property_labels=PROPERTY_LABELS,
    csrf_token=csrf_token,
    _=translate,
    interface_language=interface_language,
)

METRICS = {
    "top1": "Top-1 Accuracy",
    "recall_at_3": "Recall@3",
    "no_result": "Abstención correcta",
    "context": "Acierto contextual",
}
KINDS = {
    "exacta": "Nombre exacto",
    "alias": "Alias",
    "prefijo": "Prefijo",
    "errata": "Errata",
    "palabras": "Palabras reordenadas u omitidas",
    "contexto": "Uso culinario",
    "sin resultado": "Fuera del catálogo",
}
FINAL_METRICS = {
    **METRICS,
    "no_substitute": "Abstención contextual correcta",
    "adjustment_coverage": "Cobertura de ajustes",
}
FINAL_KINDS = {
    "identidad": "Identidad",
    "contexto": "Sustitución por uso",
    "ajuste": "Sustitución con ajustes",
    "sin sustituto": "Sin sustituto apropiado",
    "sin resultado": "Fuera del catálogo",
}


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
    if request.args.get("advanced") == "1":
        return render_template("find.html", query=request.args.get("q", "")[:500], values=values, advanced=True)
    query = request.args.get("q", "")[:160].strip()
    if not query:
        return render_template("find.html", query=query, values=values)
    bookmarks = recipe_bookmarks()
    saved_recipes = saved_recipe_matches(bookmarks.values(), query)
    web_requested = not saved_recipes or request.args.get("web") == "1"
    web_recipes, web_error, google_url = [], None, None
    if web_requested:
        language = interface_language()
        recipe_word = {"en": "recipe", "es": "receta", "it": "ricetta"}[language]
        google_url = "https://www.google.com/search?" + urlencode({"q": f"{query} {recipe_word}"})
        try:
            results = search_web_recipes(query, app.config.get("SEARCH_DB"), language=language)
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
    catalog, index = get_catalog()
    lookup = index.lookup(query)
    matches = {hit.ingredient["id"]: hit.ingredient for hit in lookup.hits}
    selected = request.args.get("ingredient")
    if selected not in matches:
        selected = next(iter(matches), None)
    groups = group_relation_cards(index.relations_for(selected, lookup.use)) if selected and (not lookup.context or lookup.use) else []
    context = catalog["uses"][lookup.use]["label"] if lookup.use else lookup.context
    gaps = matches.get(selected, {}).get("substitution_gaps", {})
    gaps = [
        (catalog["uses"][use]["label"], gap) for use, gap in gaps.items()
        if not lookup.context or lookup.use == use
    ]
    return render_template(
        "find.html", query=query, values=values, lookup=lookup, matches=matches, selected=selected,
        context=context, sources=catalog["sources"], photos=load_photos(),
        saved_recipes=saved_recipes, web_requested=web_requested,
        web_recipes=web_recipes, web_error=web_error, google_url=google_url,
        substitutes=[cards for cards in groups if cards[0]["type"] == "culinary_substitute"],
        warnings=[cards for cards in groups if cards[0]["type"] == "not_equivalent"],
        gaps=gaps,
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

    home_url = url_for("home")
    path, _, parameters = request.form.get("return_to", "").partition("?")
    if path == url_for("find"):
        return redirect(f"{path}?{parameters}#receta-{quote(key, safe=':')}", code=303)
    if path == url_for("recipes_page"):
        return redirect(path, code=303)
    return redirect(home_url + "#recetas-guardadas", code=303)


@app.get("/catalogo")
def catalog_page():
    catalog, index = get_catalog()
    ingredients = [item for item in catalog["ingredients"] if item["scope"] == "México"]
    categories = sorted({item["category"] for item in ingredients})
    statuses = [status for status in VERIFICATION_LABELS if any(item["verification"] == status for item in ingredients)]
    category = request.args.get("category", "")
    status = request.args.get("status", "")
    options = sorted(
        (item for item in ingredients
         if (not category or item["category"] == category) and (not status or item["verification"] == status)),
        key=lambda item: normalize(item["name_es"]),
    )
    selected = next((item for item in options if item["id"] == request.args.get("ingredient")), None)
    groups = group_relation_cards(index.relations_for(selected["id"])) if selected else []
    return render_template(
        "catalog.html", options=options, selected=selected, categories=categories, statuses=statuses,
        category=category, status=status, total=len(ingredients), sources=catalog["sources"],
        uses=catalog["uses"],
        substitutes=[cards for cards in groups if cards[0]["type"] == "culinary_substitute"],
        warnings=[cards for cards in groups if cards[0]["type"] == "not_equivalent"],
    )


@app.get("/adaptar")
def legacy_adaptation():
    return redirect(url_for("find", q=request.args.get("q", "")[:500], advanced=1, _anchor="advanced-search"))


def adapt_search():
    values = {**recipe_context(), "query": request.form.get("q", "")}
    values.update({key: request.form.get(key, "") for key in ("culinary_use", "preparation", "restrictions")})
    response, error, error_code, status = None, None, None, 200
    try:
        context = AdaptationRequest.from_mapping(values)
        catalog, index = get_catalog()
        client = OllamaClient(ModelSettings.from_env())
        response = adaptation_service.adapt(context, catalog, index, client)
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
        return redirect(url_for("find", q=query))
    return render_template("recipes.html", recipes=list(recipe_bookmarks().values()))


@lru_cache(maxsize=1)
def benchmark(catalog_revision, cases_revision):
    catalog, index = get_catalog()
    return evaluate(catalog, load_cases(), engine=index)


@lru_cache(maxsize=len(GROUPS) + 1)
def final_benchmark(snapshot_revision, cases_revision, development_revision, group):
    return evaluate_final(group)


@app.get("/evaluacion")
def evaluation_page():
    final = request.args.get("dataset") != "desarrollo"
    group = request.args.get("group", "")
    if not final or group not in GROUPS:
        group = ""
    development_revision = DEVELOPMENT_PATH.stat().st_mtime_ns
    if final:
        result = final_benchmark(
            SNAPSHOT_PATH.stat().st_mtime_ns, FINAL_PATH.stat().st_mtime_ns, development_revision, group,
        )
        metrics, kinds = FINAL_METRICS, FINAL_KINDS
        methods = [row["method"] for row in result["summary"]]
        names, sources = result["names"], result["sources"]
    else:
        catalog, _ = get_catalog()
        result = benchmark(CATALOG_PATH.stat().st_mtime_ns, development_revision)
        metrics, kinds = METRICS, KINDS
        methods = list(METHODS.values())
        names = {item["id"]: item["name_es"] for item in catalog["ingredients"]}
        sources = {}
    metric = request.args.get("metric", "top1")
    if metric not in metrics:
        metric = "top1"
    method = request.args.get("method")
    if method not in methods:
        method = methods[-1]
    kind = request.args.get("kind", "")
    if kind not in kinds:
        kind = ""
    errors = request.args.get("errors") == "1"
    rows = [
        row for row in result["details"]
        if row["method"] == method and (not kind or row["kind"] == kind)
        and (not errors or not row["correct"])
    ]
    counts = {
        "top1": result["answerable"], "recall_at_3": result["answerable"],
        "no_result": result["count"] - result["answerable"], "context": result["contextual"],
        "no_substitute": result["contextual_abstentions"],
        "adjustment_coverage": result["required_adjustments"],
    }
    return render_template(
        "evaluation.html", result=result, rows=rows, names=names, sources=sources, counts=counts,
        metrics=metrics, metric=metric, methods=methods, method=method, kinds=kinds, kind=kind,
        errors=errors, final=final, groups=GROUPS, group=group,
    )


@app.get("/evaluacion/ia-local")
def local_evaluation_page():
    path = Path(__file__).resolve().parent / "docs" / "local-ai-results.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = None
    return render_template("local_evaluation.html", report=report)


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
