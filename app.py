"""Flask routes for Sazón Abroad."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode
import json

from dotenv import load_dotenv

from flask import Flask, abort, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from adaptation import AdaptationRequest, AdaptationService
from local_model import ModelError, ModelSettings, OllamaClient

from evaluation import DEVELOPMENT_PATH, FINAL_PATH, GROUPS, SNAPSHOT_PATH, evaluate, evaluate_final, load_cases
from ingredient_views import (
    CATALOG_PATH, EVIDENCE_LABELS, PROPERTY_LABELS, REFERENCE_LABELS, VERIFICATION_LABELS,
    get_catalog, group_relation_cards, load_photos,
)
from recipe_discovery import local_recipe_card, local_recipe_matches, search_web_recipes
from recipe_plans import load_recipes, make_plan, resolve_ingredients
from search import METHODS, normalize
from recipe_routes import bookmark_store, check_csrf, csrf_token, import_web_bookmark, owner, session_key, workspace
from store_search import StoreSearchError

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


def available_recipes():
    try:
        return load_recipes()
    except (OSError, ValueError):
        app.logger.exception("No se pudieron cargar las recetas precargadas")
        return []


def recipe_bookmarks():
    identity = session.get("recipe_owner")
    return bookmark_store().list(identity) if identity else {}


def web_recipe_signature():
    return URLSafeSerializer(app.secret_key, salt="web-recipe-bookmark")


@app.get("/")
def home():
    bookmarks = recipe_bookmarks()
    local = {card["key"]: card for card in map(local_recipe_card, available_recipes())} if bookmarks else {}
    cards = [data if data is not None else local.get(key) for key, data in bookmarks.items()]
    return render_template("home.html", recipes=[card for card in cards if card])


@app.get("/busqueda")
def find():
    query = request.args.get("q", "")[:160].strip()
    if not query:
        return render_template("find.html", query=query)
    bookmarks = recipe_bookmarks()
    local_recipes = [local_recipe_card(recipe) for recipe in local_recipe_matches(available_recipes(), query)]
    web_requested = request.args.get("web") == "1"
    web_recipes, web_error, google_url = [], None, None
    if web_requested:
        google_url = "https://www.google.com/search?" + urlencode({"q": f"{query} receta"})
        try:
            results = search_web_recipes(query, app.config.get("SEARCH_DB"))
            signer = web_recipe_signature()
            web_recipes = [{**card, "token": signer.dumps(card)} for card in results]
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
        "find.html", query=query, lookup=lookup, matches=matches, selected=selected,
        context=context, sources=catalog["sources"], photos=load_photos(),
        local_recipes=local_recipes, bookmarks=bookmarks, web_requested=web_requested,
        web_recipes=web_recipes, web_error=web_error, google_url=google_url,
        substitutes=[cards for cards in groups if cards[0]["type"] == "culinary_substitute"],
        warnings=[cards for cards in groups if cards[0]["type"] == "not_equivalent"],
        gaps=gaps,
    )


@app.post("/recetas/guardadas")
def update_recipe_bookmark():
    check_csrf()
    key = request.form.get("key", "")
    action = request.form.get("action")
    if action == "remove":
        bookmark_store().remove(owner(), key)
    elif action == "save":
        web_recipe = None
        if key.startswith("web:"):
            try:
                web_recipe = web_recipe_signature().loads(request.form.get("token", ""))
            except BadSignature:
                abort(400, "El resultado de búsqueda caducó. Vuelve a buscar la receta.")
            if web_recipe["key"] != key:
                abort(400)
        elif not any(f'local:{recipe["id"]}' == key for recipe in available_recipes()):
            abort(404)
        identity = owner()
        bookmark_store().save(identity, key, web_recipe)
        session.permanent = True
        if web_recipe:
            return import_web_bookmark(web_recipe, identity)
    else:
        abort(400)

    home_url = url_for("home")
    path, _, parameters = request.form.get("return_to", "").partition("?")
    if path == url_for("find"):
        return redirect(f"{path}?{parameters}#receta-{quote(key, safe=':')}", code=303)
    if path == url_for("recipes_page"):
        return redirect(f"{path}?{parameters}#receta-actual", code=303)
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


@app.route("/adaptar", methods=["GET", "POST"])
def adapt_ingredient():
    values = {**AdaptationRequest(query=request.args.get("q", "")[:500]).__dict__}
    response, error, error_code, status = None, None, None, 200
    if request.method == "POST":
        values.update({key: request.form.get(key, default) for key, default in values.items()})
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
        "adapt.html", values=values, adaptation=response, error=error, error_code=error_code,
    ), status


@app.get("/recetas")
def recipes_page():
    recipes = {recipe["id"]: recipe for recipe in load_recipes()}
    title_query = request.args.get("q", "")[:160].strip()
    if title_query:
        recipes = {key: recipe for key, recipe in recipes.items() if normalize(title_query) in normalize(recipe["title"])}
    recipe = recipes.get(request.args.get("recipe"), next(iter(recipes.values()), None))
    if recipe is None:
        return render_template("recipes.html", recipes=recipes, recipe=None, title_query=title_query)
    catalog, index = get_catalog()
    rows = resolve_ingredients(recipe, catalog, index)
    italy = request.args.get("version") != "original"
    selection = {}
    if italy:
        for row in rows:
            target = request.args.get(f"choice_{row['id']}", row.get("recommended"))
            if target in row["choices"]:
                selection[row["id"]] = target
    shopping, steps = make_plan(recipe, rows, selection)
    omitted = sorted({row["name"] for row in rows} - {entry["original"] for entry in shopping})
    return render_template(
        "recipes.html", recipes=recipes, recipe=recipe, italy=italy, rows=rows,
        selection=selection, shopping=shopping, steps=steps, omitted=omitted, sources=catalog["sources"],
        title_query=title_query, bookmark_key=f'local:{recipe["id"]}', bookmarks=recipe_bookmarks(),
    )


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
