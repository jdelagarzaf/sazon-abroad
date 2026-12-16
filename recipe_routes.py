"""Recipe workspace routes. Local drafts are scoped to the browser session."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
import hmac
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from adaptation import AdaptationRequest
from ingredient_views import get_catalog, load_photos
from localization import translate
from local_model import ModelError, ModelSettings, OllamaClient
from recipe_discovery import RecipeBookmarks, web_recipe_key
from recipe_steps import StepTranslations, translate_steps
from recipe_workspace import (DraftStore, LocalJobs, MAX_ROWS, MAX_STEPS_LENGTH, adjust_servings, serving_count,
                              extract_recipe, shopping_list, ingredient_notes, translate_draft, propose_draft,
                              repaired_import_amount)
from store_search import StoreSearchError, StoreSearchService, TavilySearch, manual_search, public_url
from store_prices import (alternative_prices, estimates, format_euros, price_sources, price_target,
                          published_package_total, refresh_prices)
from retailers import (SPECIALTY_PRODUCTS, commercial_result, known_product_links, retailer_options,
                       resolve_retailers, shopping_alternatives, shopping_product, specialty_retailers)
from search import normalize
from site_preferences import has_shopping_preferences, interface_language, recipe_context
from shopping_plan import STRATEGIES, product_key, purchase_plan
from shopping_advice import ADVICE_ITEMS, ATTEMPTS_PER_ITEM, suggest_products
from shopping_cart import (MAX_SEARCH_PRODUCTS, CartStore, add_recipe, cart_item_key, cart_items,
                           retailer_preferences, select_store_alternative, store_location)
from web_recipe import MAX_WEB_ROWS, WebRecipeError, dish_title, fetch_verified_recipe, fetch_web_recipe

workspace = Blueprint("workspace", __name__)
jobs = LocalJobs()
def session_key():
    configured = os.environ.get("SAZON_SESSION_SECRET")
    if configured:
        return configured
    path = Path(__file__).resolve().parent / ".runtime" / "session-secret"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="ascii")
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        value = secrets.token_hex(32)
        handle.write(value)
    return value


def owner():
    if "recipe_owner" not in session:
        session["recipe_owner"] = secrets.token_hex(24)
    return session["recipe_owner"]


def csrf_token():
    if "recipe_csrf" not in session:
        session["recipe_csrf"] = secrets.token_hex(24)
    return session["recipe_csrf"]


def check_csrf():
    if not hmac.compare_digest(session.get("recipe_csrf", "!"), request.form.get("csrf", "")):
        abort(400, "El formulario caducó. Recarga la página e intenta otra vez.")


def store():
    return DraftStore(current_app.config.get("RECIPE_DB"))


def ingredient_adapter():
    service = current_app.extensions["adaptation_service"]
    return partial(service.adapt_web, search_path=current_app.config.get("SEARCH_DB"))


def bookmark_store():
    return RecipeBookmarks(current_app.config.get("RECIPE_DB"))


def apply_site_context(draft, database, identity):
    if draft["status"] == "working":
        return draft
    before = draft["context"]
    changes = recipe_context() if has_shopping_preferences() else {"ui_language": interface_language()}
    if source := draft.get("source_web"):
        changes["source_language"] = source.get("language") or before["source_language"]
    context = {**before, **changes}
    store_scope_changed = store_location(before) != store_location(context)
    saved_stores = draft.get("store_preferences")
    configured = database.retailer_settings(identity, context) if draft.get("is_cart") else None
    stores_changed = configured is not None and draft.get("stores") and configured != saved_stores
    if context == before and not stores_changed:
        return draft
    location_changed = any(normalize(before[key]) != normalize(context[key])
                           for key in ("city", "destination_country", "target_language"))
    updated = {**draft, "context": context}
    if location_changed or stores_changed:
        updated.update(stores=None, store_assignments={})
        updated.pop("price_quotes", None)
    if store_scope_changed:
        if draft.get("is_cart") and saved_stores:
            database.save_retailer_settings(identity, before, retailer_preferences(before["destination_country"], saved_stores),
                                            preserve_existing=True)
        updated.pop("store_preferences", None)
    if not draft.get("is_cart") and before["target_language"] != context["target_language"]:
        updated["rows"] = deepcopy(draft["rows"])
        for row in updated["rows"]:
            if not (row.get("manual") or row.get("selected_name")):
                row.pop("translation", None)
                row.pop("adaptation", None)
                row["local_name"] = ""
                if context["source_language"] == context["target_language"] and len(row["name"]) <= 120:
                    row["local_name"] = row["name"]
    try:
        return database.save(identity, updated, draft["revision"])
    except ValueError:
        return database.get(identity, draft["id"]) or draft


def get_draft(draft_id):
    database, identity = store(), owner()
    draft = database.get(identity, draft_id)
    if not draft or (not draft.get("source_web") and (draft.get("featured_recipe") or draft.get("source_recipe"))):
        abort(404)
    if draft["status"] == "working" and draft.get("job_instance") != jobs.instance:
        revision = draft["revision"]
        draft.update(status="editable", error="La tarea se interrumpió al reiniciar. Puedes reintentar; se conserva la receta.")
        draft = database.save(identity, draft, revision)
    if draft.get("source_web"):
        for row in draft["rows"]:
            if fields := repaired_import_amount(row):
                row.update(fields)
    return apply_site_context(draft, database, identity)


def start_job(draft, function, kind="model", database=None):
    database, identity = database or store(), owner()
    revision = draft["revision"]
    draft.update(status="working", error=None, progress="En espera…", progress_work=None,
                 job_instance=jobs.instance, job_kind=kind)
    draft = database.save(identity, draft, revision)
    def run():
        current = draft
        def progress(message, completed=None, total=None):
            current["progress"] = message
            if completed is not None and total:
                current["progress_work"] = {"completed": completed, "total": total}
            saved = database.save(identity, current, current["revision"])
            current["revision"] = saved["revision"]
        try:
            result = function(current, progress)
            # Progress saves advance the revision while result carries the same edits.
            result["revision"] = current["revision"]
            result.update(status="ready", progress="", progress_work=None, error=None)
            database.save(identity, result, current["revision"])
        except Exception as exc:
            current.update(status="editable", progress="", progress_work=None, error=str(exc) if isinstance(exc, (ModelError, ValueError, StoreSearchError)) else
                           "No se pudo completar la tarea. Se conserva la receta para volver a intentar.")
            database.save(identity, current, current["revision"])
    try:
        jobs.submit(run)
    except ValueError as exc:
        draft.update(status="editable", progress="", progress_work=None, error=str(exc))
        database.save(identity, draft, draft["revision"])
        raise


def bounded(value, limit, label, required=False):
    value = value.strip()
    if len(value) > limit or (required and not value):
        message = ("Revisa {label}: obligatorio, máximo {limit} caracteres." if required
                   else "Revisa {label}: máximo {limit} caracteres.")
        raise ValueError(translate(message, label=translate(label), limit=limit))
    return value


def invalidate_row(row):
    for key in ("translation", "adaptation", "selected_name", "selected_amount", "selected_index", "manual",
                "import_note", "import_adjustment", "import_limitation"):
        row.pop(key, None)
    row.update(local_name="", imported=False)


def edit_row(row, form):
    """Save one modal atomically, validating the selected option against its saved proposals."""
    previous = (row["name"], row.get("use", ""), row.get("preparation", ""))
    previous_local = row.get("local_name", "")
    previous_amount = row.get("amount", "")
    for key, limit in (("name", 160), ("amount", 100), ("use", 160), ("preparation", 160)):
        row[key] = bounded(form.get(key, row.get(key, "")), limit, key, key == "name")
    local = bounded(form.get("local_name", previous_local), 120, "término local")
    changed = previous != (row["name"], row["use"], row["preparation"])
    if row["amount"] != previous_amount:
        row.pop("import_note", None)
    if changed:
        invalidate_row(row)
        # Only retain a term explicitly corrected alongside the changed source.
        if local == previous_local:
            local = ""
    if local != row.get("local_name", ""):
        row["translation"] = None
        row["manual"] = bool(local)
    row["local_name"] = local
    choice = form.get("proposal", "original")
    alternatives = row.get("adaptation", {}).get("result", {}).get("alternatives", [])
    for key in ("selected_name", "selected_index", "selected_amount"):
        row.pop(key, None)
    if choice != "original" and not changed:
        allowed = {f"alternative:{i}": i for i in range(len(alternatives))}
        if choice not in allowed:
            raise ValueError("Esa propuesta ya no está disponible. Genera nuevas opciones.")
        selected = allowed[choice]
        row.update(selected_index=selected, selected_name=alternatives[selected]["local_name"],
                   selected_amount=bounded(form.get("sub_amount", "") or alternatives[selected].get("amount", ""), 100, "cantidad del sustituto"))


@workspace.route("/mi-receta/nueva", methods=["GET", "POST"])
def new():
    error, url = None, ""
    if request.method == "POST":
        check_csrf()
        try:
            url = bounded(request.form.get("recipe_url", ""), 2000, "URL", True)
            if not public_url(url):
                raise ValueError("Introduce una URL pública de una receta.")
            identity, key = owner(), web_recipe_key(url)
            recipe = bookmark_store().get(identity, key) or {
                "key": key, "url": url, "domain": urlsplit(url).hostname,
            }
            return import_web_bookmark(recipe, identity)
        except ValueError as exc:
            error = str(exc)
    return render_template("recipe_new.html", error=error, recipe_url=url), 400 if error else 200


@workspace.get("/ayuda/comercios")
def search_help():
    return render_template("store_help.html")


def web_draft_id(identity, recipe_key):
    return sha256(f"web-recipe:{identity}:{recipe_key}".encode()).hexdigest()[:32]


def add_source_steps(draft, steps):
    remaining = MAX_STEPS_LENGTH + 1
    for step in steps:
        remaining -= len(step) + 1
        if remaining < 0:
            draft["source_web"]["steps_partial"] = True
            break
        draft["steps"].append(step)


def step_translation(draft, *, schedule=False, retry=False):
    language = interface_language()
    source_language = (draft.get("source_web") or {}).get("language")
    if not any(step.strip() for step in draft["steps"]) or (
        source_language == language and not draft.get("steps_edited")
    ):
        return {}
    translations = StepTranslations(store(), draft, language)
    if schedule and (draft["status"] != "working" or retry):
        ticket = translations.claim(jobs.instance, retry=retry)
        if ticket:
            log = current_app.logger

            def run():
                try:
                    steps = translate_steps(translations.steps, language, OllamaClient(ModelSettings.from_env()))
                    outcome = {"status": "ready", "steps": steps}
                except ModelError as error:
                    outcome = {"status": "failed", "error": str(error)}
                except Exception:
                    log.exception("Recipe step translation failed")
                    outcome = {"status": "failed", "error": "No se pudieron traducir los pasos."}
                translations.finish(ticket, outcome)

            try:
                jobs.submit(run)
            except ValueError as error:
                translations.finish(ticket, {"status": "failed", "error": str(error)})
    return translations.read(jobs.instance)


def edit_steps(draft, raw):
    steps = bounded(raw, MAX_STEPS_LENGTH, "pasos").splitlines()
    if steps != draft["steps"]:
        draft.update(steps=steps, steps_edited=True)


def recipe_use(title, cuisine):
    return (f"{title} · {cuisine}" if cuisine else title)[:160]


def save_web_draft(database, identity, recipe, source):
    try:
        draft = extract_recipe("Ingredientes\n" + "\n".join(source["ingredients"]), max_rows=MAX_WEB_ROWS)
    except ValueError:
        raise WebRecipeError("La lista de ingredientes tiene un formato que el editor no pudo procesar.", "format") from None
    draft["context"].update(recipe_context())
    draft["title"] = source["title"]
    draft["source_web"] = {"url": recipe["url"], "domain": recipe["domain"], "details_checked": True}
    language, cuisine = source.get("language"), source.get("cuisine", "")
    draft["source_yield"] = source.get("yield", "")
    draft["source_cuisine"] = cuisine
    draft["source_minutes"] = source.get("minutes")
    draft["photo_url"] = source.get("photo_url") or recipe.get("photo_url")
    add_source_steps(draft, source["steps"])
    if language:
        draft["context"]["source_language"] = language
        draft["source_web"]["language"] = language
    context = draft["context"]
    if cuisine and not has_shopping_preferences() and not normalize(cuisine).startswith("mexican"):
        context["origin_country"] = "Sin especificar"
    for row in draft["rows"]:
        row["use"] = recipe_use(draft["title"], cuisine)
        if context["source_language"] == context["target_language"] and len(row["name"]) <= 120:
            row["local_name"] = row["name"]
    draft_id = web_draft_id(identity, recipe["key"])
    draft, created = database.create_once(identity, draft, draft_id)
    save_bookmark(identity, recipe, draft, update=created)
    pending = {row["id"] for row in draft["rows"] if not row.get("local_name")}
    if created and pending:
        adapt = ingredient_adapter()

        def generate(data, progress):
            client = OllamaClient(ModelSettings.from_env())
            return propose_draft(data, adapt, client, progress, pending)

        try:
            start_job(draft, generate, database=database)
        except ValueError:
            # The recipe is already saved. The editor shows any queue error for a manual retry.
            pass
    return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)


def save_bookmark(identity, recipe, draft, *, update=False):
    bookmarks = bookmark_store()
    preview = {"title": draft["title"], "photo_url": draft.get("photo_url"), "cuisine": draft.get("source_cuisine"),
               "minutes": draft.get("source_minutes"), "servings": serving_count(draft.get("source_yield"))}
    if bookmarks.save(identity, recipe["key"], {**recipe, **preview}):
        session["newly_bookmarked_recipe"] = draft["id"]
    if update:
        bookmarks.update_preview(identity, recipe["key"], **preview)
    session.permanent = True


def import_web_bookmark(recipe, identity):
    database = store()
    draft_id = web_draft_id(identity, recipe["key"])
    if draft := database.get(identity, draft_id):
        save_bookmark(identity, recipe, draft)
        return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)
    return save_web_draft(database, identity, recipe, fetch_verified_recipe(recipe["url"]))


def refresh_saved_web_details(draft):
    identity, bookmarks = owner(), bookmark_store()
    url = draft["source_web"]["url"]
    key = web_recipe_key(url)
    bookmark = bookmarks.get(identity, key)

    def refresh(data, progress):
        progress("Importando el nombre y la preparación original…")
        data["source_web"]["details_checked"] = True
        source = fetch_web_recipe(url)
        data.setdefault("photo_url", source.get("photo_url"))
        data.setdefault("source_minutes", source.get("minutes"))
        data.setdefault("source_yield", source.get("yield", ""))
        data.setdefault("source_cuisine", source.get("cuisine", ""))
        if not data["steps"]:
            add_source_steps(data, source.get("steps", []))
            if source.get("language"):
                data["source_web"]["language"] = source["language"]
        if bookmark and data["title"] == bookmark["title"][:120]:
            before = recipe_use(data["title"], data.get("source_cuisine"))
            data["title"] = source["title"] or dish_title(data["title"]) or data["title"]
            for row in data["rows"]:
                if row.get("use") == before:
                    row["use"] = recipe_use(data["title"], data.get("source_cuisine"))
        bookmarks.update_preview(identity, key, title=data["title"], photo_url=data.get("photo_url"),
                                 cuisine=data.get("source_cuisine"), minutes=data.get("source_minutes"),
                                 servings=serving_count(data.get("source_yield")))
        return data

    try:
        start_job(draft, refresh, kind="import")
    except ValueError:
        pass
    return get_draft(draft["id"])


@workspace.route("/mi-receta/web/<recipe_key>", methods=["GET", "POST"])
def web_bookmark(recipe_key):
    if request.method == "POST":
        check_csrf()
    identity = owner()
    recipe = bookmark_store().get(identity, recipe_key)
    if not recipe:
        abort(404)
    if request.method == "GET":
        recent = session.get("recent_recipes", [])
        session["recent_recipes"] = [recipe_key, *(key for key in recent if key != recipe_key)][:3]
    database = store()
    draft_id = web_draft_id(identity, recipe_key)
    if database.get(identity, draft_id):
        return redirect(url_for("workspace.edit", draft_id=draft_id), code=303 if request.method == "POST" else 302)
    if request.method == "POST" and request.form.get("action") != "import":
        abort(400)
    try:
        return import_web_bookmark(recipe, identity)
    except WebRecipeError as error:
        return render_template("recipe_new.html", error=str(error), web_recipe=recipe,
                               alternate_query=dish_title(recipe["title"], site_names=(recipe["domain"],)))


@workspace.route("/mi-receta/<draft_id>", methods=["GET", "POST"])
def edit(draft_id):
    draft, error = get_draft(draft_id), None
    source_web = draft.get("source_web")
    if request.method == "GET" and source_web and not source_web.get("details_checked") and draft["status"] != "working":
        draft = refresh_saved_web_details(draft)
    max_rows = MAX_WEB_ROWS if draft.get("source_web") else MAX_ROWS
    dialog_id = request.args.get("edit", "")
    modal_values = None
    created_row_id = None
    if request.method == "POST":
        check_csrf()
        try:
            if request.form.get("revision") != str(draft["revision"]):
                raise ValueError("La receta cambió. Recarga antes de guardar.")
            if draft["status"] == "working":
                raise ValueError("Espera a que termine la tarea antes de editar.")
            action = request.form.get("action", "save")
            previous_title = draft["title"]
            if action in {"settings", "row_save", "row_add", "row_add_generate", "row_generate", "row_regenerate", "row_remove", "generate", "steps", "servings"}:
                updated = deepcopy(draft)
                row_id = request.form.get("row", "")
                if action == "settings":
                    updated["title"] = bounded(request.form.get("title", ""), 120, "título", True)
                    new_context = asdict(AdaptationRequest.from_mapping({**draft["context"],
                        "restrictions": request.form.get("restrictions", draft["context"]["restrictions"]), "query": "receta"}))
                    new_context["query"] = ""
                    if any(value != draft["context"].get(key) for key, value in new_context.items() if key != "city"):
                        for row in updated["rows"]:
                            invalidate_row(row)
                    updated["context"] = new_context
                elif action == "steps":
                    edit_steps(updated, request.form.get("steps", ""))
                elif action == "servings":
                    adjust_servings(updated, serving_count(request.form.get("servings")))
                elif action in {"row_add", "row_add_generate"}:
                    if len(updated["rows"]) >= max_rows:
                        raise ValueError(f"El máximo es {max_rows} ingredientes.")
                    row = {"id": uuid4().hex[:12], "name": "", "amount": "", "use": "", "preparation": ""}
                    edit_row(row, request.form)
                    updated["rows"].append(row)
                    row_id = row["id"]
                elif action in {"row_save", "row_generate", "row_regenerate", "row_remove"}:
                    row = next((row for row in updated["rows"] if row["id"] == row_id), None)
                    if not row:
                        raise ValueError("Ingrediente desconocido.")
                    if action == "row_remove":
                        if len(updated["rows"]) == 1:
                            raise ValueError("Conserva al menos un ingrediente.")
                        updated["rows"].remove(row)
                    elif action != "row_regenerate":
                        edit_row(row, request.form)
                updated.update(stores=None, error=None, status="editable")
                draft = store().save(owner(), updated, draft["revision"])
                if action == "row_add_generate":
                    created_row_id = row_id
                if action in {"generate", "row_generate", "row_regenerate", "row_add_generate"}:
                    adapt, client = ingredient_adapter(), OllamaClient(ModelSettings.from_env())
                    targets = {row_id} if action != "generate" else None
                    start_job(draft, lambda data, progress: propose_draft(data, adapt, client, progress, targets))
                    if action in {"row_generate", "row_add_generate"}:
                        return redirect(url_for("workspace.edit", draft_id=draft_id, edit=row_id), code=303)
            elif action in {"save", "translate", "add", "remove"}:
                updated = deepcopy(draft)
                updated["title"] = bounded(request.form.get("title", draft["title"]), 120, "título", True)
                editable = ("restrictions",) if has_shopping_preferences() else draft["context"].keys()
                context = AdaptationRequest.from_mapping({**draft["context"],
                    **{key: request.form.get(key, draft["context"][key]) for key in editable}, "query": "receta"})
                new_context = asdict(context)
                new_context["query"] = ""
                context_changed = any(value != draft["context"].get(key) for key, value in new_context.items() if key != "city")
                updated["context"] = new_context
                if "steps" in request.form:
                    edit_steps(updated, request.form["steps"])
                for row in updated["rows"]:
                    before = (row["name"], row["amount"], row.get("use", ""), row.get("preparation", ""))
                    for key, limit in (("name", 160), ("amount", 100), ("use", 160), ("preparation", 160)):
                        row[key] = bounded(request.form.get(f"{key}_{row['id']}", row.get(key, "")), limit, key, key == "name")
                    local = bounded(request.form.get(f"local_{row['id']}", row.get("local_name", "")), 120, "nombre local")
                    changed = before != (row["name"], row["amount"], row["use"], row["preparation"]) or context_changed
                    if changed:
                        for key in ("translation", "adaptation", "selected_name", "selected_amount", "selected_index", "manual", "import_note", "import_adjustment", "import_limitation"):
                            row.pop(key, None)
                        row["imported"] = False
                        row["local_name"] = ""
                    else:
                        if local != row.get("local_name", ""):
                            row["translation"] = None
                            row["manual"] = True
                        row["local_name"] = local
                if action == "add":
                    if len(updated["rows"]) >= max_rows:
                        raise ValueError(f"El máximo es {max_rows} ingredientes.")
                    updated["rows"].append({"id": uuid4().hex[:12], "name": "Nuevo ingrediente", "amount": "", "use": "", "preparation": ""})
                if action == "remove":
                    updated["rows"] = [row for row in updated["rows"] if row["id"] != request.form.get("row")]
                    if not updated["rows"]:
                        raise ValueError("Conserva al menos un ingrediente.")
                updated.update(stores=None, error=None, status="editable")
                draft = store().save(owner(), updated, draft["revision"])
                if action == "translate":
                    adapt = ingredient_adapter()
                    client = OllamaClient(ModelSettings.from_env())
                    start_job(draft, lambda data, progress: translate_draft(data, adapt, client, progress))
            elif action == "alternative":
                row_id = request.form.get("row")
                row = next((row for row in draft["rows"] if row["id"] == row_id), None)
                if not row or not row.get("use"):
                    raise ValueError("Guarda un uso o platillo para este ingrediente antes de pedir alternativas.")
                adapt, client = ingredient_adapter(), OllamaClient(ModelSettings.from_env())
                def generate(data, progress):
                    target = next(row for row in data["rows"] if row["id"] == row_id)
                    progress("Buscando una alternativa para " + target["name"])
                    target["adaptation"] = adapt(AdaptationRequest.from_mapping({**data["context"], "query": target["name"],
                        "culinary_use": target["use"], "preparation": target.get("preparation", "")}), client)
                    return data
                start_job(draft, generate)
            elif action == "choose":
                row = next((row for row in draft["rows"] if row["id"] == request.form.get("row")), None)
                if not row:
                    raise ValueError("Ingrediente desconocido.")
                selected = request.form.get("alternative", "")
                for key in ("selected_name", "selected_amount", "selected_index"):
                    row.pop(key, None)
                if selected:
                    alternatives = row.get("adaptation", {}).get("result", {}).get("alternatives", [])
                    if selected not in {str(number) for number in range(len(alternatives))}:
                        raise ValueError("Alternativa desconocida.")
                    row.update(selected_name=alternatives[int(selected)]["local_name"], selected_index=int(selected),
                               selected_amount=bounded(request.form.get("sub_amount", ""), 100, "cantidad del sustituto"))
                draft["stores"] = None
                draft = store().save(owner(), draft, draft["revision"])
            elif action == "stores":
                start_job(draft, prepare_store_search(draft), kind="search")
            elif action in {"store_plan", "reset_store_plan"}:
                available = configured_retailers(draft)
                stored = draft.get("stores")
                if not stored:
                    raise ValueError("Busca primero los productos para poder distribuir la compra.")
                pins = {name: value for name in stored["requested"] if (value := request.form.get("pin_" + product_key(name), ""))} if action == "store_plan" else {}
                purchase_plan(shopping_list(draft), stored, available, pins, language=draft["context"]["target_language"])
                draft["store_assignments"] = pins
                draft = store().save(owner(), draft, draft["revision"])
            else:
                raise ValueError("Acción desconocida.")
            if source_web and draft["title"] != previous_title:
                bookmark_store().update_preview(owner(), web_recipe_key(source_web["url"]), title=draft["title"])
            return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)
        except (ValueError, ModelError) as exc:
            error = str(exc)
            draft = get_draft(draft_id)
            action = request.form.get("action")
            dialog_id = "settings" if action == "settings" else "new" if action in {"row_add", "row_add_generate"} else "steps" if action == "steps" else request.form.get("row", "") if action in {"row_save", "row_generate"} else ""
            if created_row_id:
                dialog_id = created_row_id
                error = "El ingrediente se guardó, pero no se pudo generar: " + error
            modal_values = request.form if dialog_id else None
    translation = step_translation(draft, schedule=request.method == "GET")
    direct_matches = sum(bool(row.get("local_name") and not row.get("selected_name")) for row in draft["rows"])
    substitutions = sum(bool(row.get("selected_name")) for row in draft["rows"])
    key = web_recipe_key(source_web["url"]) if source_web else None
    bookmarked = bool(key and bookmark_store().get(owner(), key))
    newly_bookmarked = False
    if request.method == "GET" and session.get("newly_bookmarked_recipe") == draft_id:
        session.pop("newly_bookmarked_recipe")
        newly_bookmarked = bookmarked
    if key and request.method == "GET":
        recent = session.get("recent_recipes", [])
        if not recent or recent[0] != key:
            session["recent_recipes"] = [key, *(item for item in recent if item != key)][:3]
    return render_template("recipe_workspace.html", draft=draft, shopping=shopping_list(draft), error=error,
                           ingredient_notes=ingredient_notes, dialog_id=dialog_id, modal_values=modal_values,
                           manual_search=manual_search, step_translation=translation, direct_matches=direct_matches,
                           substitutions=substitutions, photos=load_photos(), bookmarked=bookmarked,
                           newly_bookmarked=newly_bookmarked,
                           servings=draft.get("servings") or serving_count(draft.get("source_yield"))), 400 if error else 200


@workspace.route("/mi-receta/<draft_id>/pasos/traduccion", methods=["GET", "POST"])
def step_translation_status(draft_id):
    if request.method == "POST":
        check_csrf()
        step_translation(get_draft(draft_id), schedule=True, retry=True)
        return redirect(url_for("workspace.edit", draft_id=draft_id, _anchor="steps-heading"), code=303)
    state = step_translation(get_draft(draft_id))
    return {"status": state.get("status", "ready")}, {"Cache-Control": "no-store"}



def prepare_store_search(draft, max_products=8, *, investigate=False):
    products = cart_items(draft) if draft.get("is_cart") else shopping_list(draft)
    chosen = [item["name"] for item in products] if draft.get("is_cart") else request.form.getlist("products")
    names = list(dict.fromkeys(item["name"] for item in products if item["name"] in chosen))
    if not 1 <= len(names) <= max_products:
        raise ValueError(f"Elige entre 1 y {max_products} productos para buscar.")
    if not draft["context"]["city"]:
        raise ValueError("Guarda una ciudad antes de buscar comercios.")
    available = retailer_options(draft["context"]["destination_country"])
    configured = cart_store().retailer_settings(owner(), draft["context"]) if draft.get("is_cart") else None
    saved_preferences = retailer_preferences(draft["context"]["destination_country"],
                                             configured if configured is not None else draft.get("store_preferences"))
    legacy_form = configured is None and "preferences_form" in request.form
    preferred_ids = request.form.getlist("retailers") if legacy_form else saved_preferences["ids"]
    custom = bounded(request.form.get("custom_retailers", "") if legacy_form else saved_preferences["custom"],
                     400, "dominios de comercios")
    preferred = resolve_retailers(draft["context"]["destination_country"], preferred_ids, custom)
    allow_other = request.form.get("allow_other") == "1" if legacy_form else saved_preferences["allow_other"]
    preferred_store_ids = {store["id"] for store in preferred}
    additional = [row for row in available if row["id"] not in preferred_store_ids]
    specialty_stores = specialty_retailers(draft["context"]["destination_country"])
    specialty = [row for row in specialty_stores if row["id"] not in preferred_store_ids]
    preferred_specialty = preferred_store_ids.intersection(row["id"] for row in specialty_stores)
    draft["store_preferences"] = {"ids": preferred_ids, "custom": custom, "allow_other": allow_other}
    draft["store_assignments"] = {}
    draft["stores"] = {"searches": [], "errors": [], "requested": names,
                       "preferred": [row["id"] for row in preferred], "alternatives": {}}
    database_path = current_app.config.get("SEARCH_DB")
    language = draft["context"]["target_language"]
    items = {item["name"]: item for item in products}
    product_terms = {name: shopping_product(items[name], language) for name in names}
    fallback = [*additional, *specialty] if allow_other else []
    scope_all = [*preferred, *fallback]
    options = {name: shopping_alternatives(items[name], product_terms[name], language)
               for name in names} if draft.get("is_cart") else {}

    def search(data, progress):
        context = data["context"]
        stored = data["stores"]
        searches = {}
        search_service = StoreSearchService(database_path)
        completed = 0
        total = len(names) * (1 + bool(fallback)) + sum(map(len, options.values()))
        if investigate:
            total += 1 + min(len(names), ADVICE_ITEMS) * ATTEMPTS_PER_ITEM
        lookup_cache = {}
        reported_errors = set()
        fresh_after = (datetime.now(timezone.utc) - timedelta(days=14)).date().isoformat()

        def lookup(name, product, retailers, message):
            nonlocal completed
            progress(message, completed, total)
            domains = sorted({domain for store in retailers for domain in store["domains"]})
            key = (normalize(product), tuple(domains))
            if retailers and key not in lookup_cache:
                references = [hit for entry in known_product_links(product, language)
                              if (hit := commercial_result(entry, product, retailers, language=language))]
                raw = None
                if not (investigate and any(hit["reference_checked_on"] >= fresh_after
                                            and hit["evidence_type"] == "product_page" for hit in references)):
                    try:
                        raw = search_service.search(product, context["city"], context["destination_country"],
                                                    language, domains=domains)
                    except StoreSearchError as exc:
                        if str(exc) not in reported_errors:
                            stored["errors"].append({"product": name, "message": str(exc)})
                            reported_errors.add(str(exc))
                result = None
                if raw or references:
                    hits = raw["results"] if raw else []
                    accepted = [hit for entry in hits if (hit := commercial_result(entry, product, retailers, language=language))]
                    unique = {hit["url"]: hit for hit in [*accepted, *references]}
                    query = {field: value for field, value in (raw or {}).items() if field != "results"}
                    query.update(term=product, discarded=len(hits) - len(accepted), domains=domains)
                    query.setdefault("cached", False)
                    query.setdefault("queried_at", "")
                    result = {**query, "results": list(unique.values()), "queries": [query]}
                lookup_cache[key] = result
            completed += 1
            progress(message, completed, total)
            result = lookup_cache.get(key)
            return {**result, "product": name} if result is not None else None

        for name in names:
            product = product_terms[name]
            if investigate and allow_other and specialty and not preferred_specialty and normalize(product) in SPECIALTY_PRODUCTS:
                # Default supermarkets are a poor first query for region-specific products.
                completed += 1
                continue
            if result := lookup(name, product, preferred, "Buscando comercios: " + name):
                searches[name] = result
                stored["searches"].append(result)
        if fallback:
            for name in names:
                primary = searches.get(name)
                product = product_terms[name]
                scope = specialty if specialty and normalize(product) in SPECIALTY_PRODUCTS else fallback
                if primary and any(hit["evidence_type"] == "product_page" for hit in primary["results"]):
                    if data.get("is_cart"):
                        primary["results"].extend(hit for entry in known_product_links(product, language)
                                                  if (hit := commercial_result(entry, product, scope, language=language)))
                    completed += 1
                    continue
                result = lookup(name, product, scope, "Buscando comercios: " + name)
                if result and primary is not None:
                    primary.update(results=primary["results"] + result["results"], cached=primary["cached"] and result["cached"],
                                   queried_at=result["queried_at"] or primary["queried_at"],
                                   discarded=primary["discarded"] + result["discarded"],
                                   queries=primary["queries"] + result["queries"])
                elif result:
                    searches[name] = result
                    stored["searches"].append(result)
        def find_alternative(name, term, note):
            result = lookup(name, term, scope_all, "Buscando alternativas: " + name)
            if result:
                product_pages = [hit for hit in result["results"] if hit["evidence_type"] == "product_page"]
                if product_pages:
                    option = {**result, "results": product_pages, "note": note}
                    if product_terms[name] == "cioccolato messicano" and term == "cioccolato fondente":
                        option["same_weight"] = True
                    stored["alternatives"].setdefault(name, []).append(option)
                    return True
            return False

        missing = []
        for name, alternatives in options.items():
            exact = [hit for hit in (searches.get(name) or {}).get("results", []) if hit["evidence_type"] == "product_page"]
            if any(hit["retailer_id"] in preferred_store_ids for hit in exact):
                completed += len(alternatives)
                continue
            for term, note, recommended in alternatives:
                if exact and not recommended:
                    completed += 1
                    continue
                find_alternative(name, term, note)
            if not exact and name not in stored["alternatives"]:
                missing.append(name)
        if (investigate and missing and not any(
                marker in message.lower() for message in reported_errors
                for marker in ("tavily_api_key", "clave", "cuota", "diario"))):
            pending = missing[:ADVICE_ITEMS]
            progress("Revisando ingredientes sin resultados con la IA local…", completed, total)
            try:
                proposals = suggest_products([
                    {"term": product_terms[name], "source": [row["name"] for row in items[name]["origins"][:2]],
                     "dish": [row["title"] for row in items[name]["recipes"][:2]],
                     "attempted": [term for term, _, _ in options[name]]} for name in pending], context)
            except ModelError:
                proposals = {}
            completed += 1
            for index, name in enumerate(pending):
                for term, note in proposals.get(index, ()):
                    term = shopping_product({"name": term}, language)
                    if normalize(term) not in {normalize(product_terms[name]), *(normalize(candidate) for candidate, _, _ in options[name])}:
                        if find_alternative(name, term, note):
                            break
        progress("Búsqueda completada", total, total)
        return data
    return search


def configured_retailers(draft):
    country = draft["context"]["destination_country"]
    available = retailer_options(country)
    custom = draft.get("store_preferences", {}).get("custom", "")
    if custom:
        available = resolve_retailers(country, [row["id"] for row in available], custom)
    return list({row["id"]: row for row in [*available, *specialty_retailers(country)]}.values())


@workspace.get("/mi-receta/<draft_id>/estado")
def status(draft_id):
    draft = get_draft(draft_id)
    return {"status": draft["status"], "progress": translate(draft["progress"]), "revision": draft["revision"]}, {"Cache-Control": "no-store"}


def cart_store():
    return CartStore(current_app.config.get("CART_DB") or current_app.config.get("RECIPE_DB"))


def get_cart():
    database, identity = cart_store(), owner()
    data = database.current(identity)
    if data["status"] == "working" and data.get("job_instance") != jobs.instance:
        revision = data["revision"]
        data.update(status="editable", error="La búsqueda se interrumpió al reiniciar. Se conserva tu carrito; puedes reintentar.")
        data = database.save(identity, data, revision)
    return apply_site_context(data, database, identity)


@workspace.post("/mi-receta/<draft_id>/carrito")
def cart_add(draft_id):
    check_csrf()
    recipe = get_draft(draft_id)
    try:
        if request.form.get("revision") != str(recipe["revision"]):
            raise ValueError("La receta cambió. Recarga antes de añadir al carrito.")
        if recipe["status"] == "working":
            raise ValueError("Espera a que terminen las propuestas antes de añadir al carrito.")
        cart = get_cart()
        updated, added, pending = add_recipe(cart, recipe, request.form.get("row") or None)
        cart_store().save(owner(), updated, cart["revision"])
        message = translate("Carrito actualizado: {added} ingrediente(s) de esta receta. Los que ya estaban se actualizaron sin duplicarse.", added=added)
        if pending:
            message += " " + translate("{pending} pendiente(s) de propuesta no se añadieron.", pending=pending)
        flash(message, "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)


def cart_plan(draft, shopping, strategy=None):
    stored = draft.get("stores")
    strategy = strategy or draft.get("plan_strategy", "fewest")
    quotes = draft.get("price_quotes", {})
    items = {item["name"]: item for item in shopping}
    now = datetime.now(timezone.utc)
    def cost(name, hit):
        return published_package_total(items[name], hit, quotes, now)
    return purchase_plan(shopping, stored, configured_retailers(draft),
                         draft.get("store_assignments", {}) if stored else {},
                         language=draft["context"]["target_language"], ignore_stale_pins=True,
                         strategy=strategy if quotes else "fewest", price_for=cost if quotes else None)


def receipt_totals(pricing):
    return {"subtotal": sum(pricing["stores"].values()),
            "priced": sum("subtotal" in row and not row["reference"] for row in pricing["rows"].values())}


def cart_price_groups(draft):
    shopping = cart_items(draft)
    sources = price_sources(shopping, cart_plan(draft, shopping), configured_retailers(draft),
                            draft.get("store_preferences", {}), draft["context"]["target_language"])
    groups = [tuple(price_target(hit) for hit in hits) for hits in sources.values() if hits]
    for options in (draft.get("stores") or {}).get("alternatives", {}).values():
        for option in options:
            if targets := tuple(dict.fromkeys(url for hit in option["results"] if (url := price_target(hit))))[:3]:
                groups.append(targets)
    return groups


@workspace.route("/mi-carrito", methods=["GET", "POST"])
def cart():
    csrf_token()
    draft, error = get_cart(), None
    inline_edit = (request.method == "POST" and request.headers.get("X-Notepad-Edit") == "1"
                   and request.form.get("action") in {"pantry", "amount"})
    if request.method == "POST":
        check_csrf()
        try:
            if request.form.get("revision") != str(draft["revision"]):
                raise ValueError("El carrito cambió en otra pestaña. Recarga antes de guardar.")
            if draft["status"] == "working":
                raise ValueError("Espera a que termine la búsqueda antes de editar el carrito.")
            action = request.form.get("action")
            database = cart_store()
            destination = {}
            if action in {"discover", "stores"}:
                complete_plan = action == "discover"
                search = prepare_store_search(draft, MAX_SEARCH_PRODUCTS, investigate=complete_plan)
                if complete_plan:
                    def discover(data, progress):
                        data = search(data, lambda text, done, total: progress(text, 70 * done // total, 100))
                        if groups := cart_price_groups(data):
                            targets = {url for group in groups for url in group}
                            refresh_prices(data, targets, progress, groups, report_work=lambda text, done, total:
                                           progress(text, 70 + 30 * done // total, 100))
                        return data
                    start_job(draft, discover, kind="search", database=database)
                    destination = {"mode": "plan", "_anchor": "tiendas"}
                else:
                    start_job(draft, search, kind="search", database=database)
                    destination = {"_anchor": "tiendas"}
            elif action == "prices":
                groups = cart_price_groups(draft)
                if not groups:
                    raise ValueError("Busca fichas de productos en tiendas compatibles antes de consultar precios.")
                targets = {group[0] for group in groups}
                if request.form.get("compare_prices") == "1" or draft.get("plan_strategy") in {"lowest", "balanced"}:
                    targets = {url for group in groups for url in group}
                def check_prices(data, progress):
                    return refresh_prices(data, targets, progress, groups, report_work=progress)
                start_job(draft, check_prices, kind="prices", database=database)
                destination = {"_anchor": "tiendas"}
            elif action == "strategy":
                strategy = request.form.get("strategy")
                if strategy not in STRATEGIES:
                    raise ValueError("Elige una prioridad de compra.")
                draft["plan_strategy"] = strategy
                database.save(owner(), draft, draft["revision"])
                destination = {"_anchor": "tiendas"}
            elif action in {"store_plan", "reset_store_plan"}:
                stored = draft.get("stores")
                if not stored:
                    raise ValueError("Busca primero los productos para distribuir la compra.")
                pins = {name: value for name in stored["requested"] if (value := request.form.get("pin_" + product_key(name), ""))} if action == "store_plan" else {}
                purchase_plan(cart_items(draft), stored, configured_retailers(draft), pins,
                              language=draft["context"]["target_language"])
                draft["store_assignments"] = pins
                database.save(owner(), draft, draft["revision"])
                destination = {"mode": "plan"}
            elif action == "store_substitute":
                select_store_alternative(draft, request.form.get("item"), request.form.get("replacement"))
                database.save(owner(), draft, draft["revision"])
                destination = {"mode": "plan"}
            elif action in {"remove", "clear", "location", "pantry", "amount"}:
                if action in {"remove", "pantry", "amount"}:
                    key = request.form.get("item")
                    item = next((item for item in cart_items(draft, include_pantry=True) if cart_item_key(item) == key), None)
                    if not item:
                        raise ValueError("Ese producto ya no está en el carrito. Recarga la página.")
                    pantry = set(draft.get("pantry_items", ()))
                    amounts = draft.setdefault("amount_overrides", {})
                    if action == "remove":
                        draft["rows"] = [row for row in draft["rows"] if row["id"] not in item["rows"]]
                        pantry.discard(key)
                        amounts.pop(key, None)
                    elif action == "pantry":
                        if request.form.get("owned") == "1":
                            pantry.add(key)
                        else:
                            pantry.discard(key)
                    elif amount := bounded(request.form.get("amount", ""), 100, "cantidad"):
                        amounts[key] = amount
                    else:
                        amounts.pop(key, None)
                    draft["pantry_items"] = sorted(pantry)
                elif action == "clear":
                    draft["rows"] = []
                    draft["checklist_id"] = uuid4().hex
                    draft.pop("price_quotes", None)
                    draft.pop("pantry_items", None)
                    draft.pop("amount_overrides", None)
                else:
                    if has_shopping_preferences():
                        return redirect(url_for("settings", _anchor="shopping-stores"), code=303)
                    city = bounded(request.form.get("city", ""), 160, "ciudad", True)
                    if normalize(city) != normalize(draft["context"]["city"]):
                        if saved := draft.pop("store_preferences", None):
                            database.save_retailer_settings(owner(), draft["context"], retailer_preferences(
                                draft["context"]["destination_country"], saved), preserve_existing=True)
                    draft["context"]["city"] = city
                    draft.pop("price_quotes", None)
                if action != "amount":
                    draft.update(stores=None, store_assignments={})
                draft["error"] = None
                draft = database.save(owner(), draft, draft["revision"])
            else:
                raise ValueError("Acción desconocida.")
            if not inline_edit:
                return redirect(url_for("workspace.cart", **destination), code=303)
        except (ValueError, ModelError) as exc:
            error = str(exc)
            draft = get_cart()
    notepad = cart_items(draft, include_pantry=True)
    shopping = [item for item in notepad if not item["owned"]]
    saved = cart_store().retailer_settings(owner(), draft["context"])
    preferences = retailer_preferences(draft["context"]["destination_country"],
                                        saved if saved is not None else draft.get("store_preferences"))
    plan = cart_plan(draft, shopping)
    price_quotes = draft.get("price_quotes", {})
    retailers = configured_retailers(draft)
    language = draft["context"]["target_language"]
    sources = price_sources(shopping, plan, retailers, preferences, language)
    pricing = estimates(plan, price_quotes, shopping, sources)
    receipt = receipt_totals(pricing)
    active_strategy = draft.get("plan_strategy", "fewest")
    strategy_options = {}
    if plan["covered"] and draft["status"] != "working":
        for strategy in ("lowest", "balanced", "fewest"):
            option = cart_plan(draft, shopping, strategy) if price_quotes and strategy != active_strategy else plan
            totals = receipt
            if option is not plan:
                option_sources = price_sources(shopping, option, retailers, preferences, language)
                totals = receipt_totals(estimates(option, price_quotes, shopping, option_sources))
            strategy_options[strategy] = {"stores": option["store_count"], **totals}
    plan_ready = bool(draft.get("stores")) and draft["status"] != "working"
    mode = request.args.get("mode") if plan_ready and not inline_edit else ""
    sections = list(plan["groups"]) if mode == "plan" else []
    if mode == "plan":
        remaining = [item for item in shopping if item["name"] not in plan["assignments"]]
        if remaining:
            alternatives = draft["stores"].get("alternatives", {})
            sections.append({"store": None, "items": remaining,
                             "has_alternatives": any(item["name"] in alternatives for item in remaining)})
    shop_groups = plan["groups"] if mode == "shop" else []
    shop_index = next((index for index, group in enumerate(shop_groups)
                       if group["store"]["id"] == request.args.get("store")), 0)
    shop_categories, shop_photos = {}, {}
    if shop_groups:
        catalog = {item["id"]: item for item in get_catalog()[0]["ingredients"]}
        for item in shop_groups[shop_index]["items"]:
            entry = catalog.get(item["catalog_id"], {})
            shop_categories.setdefault(entry.get("category") or "Otros productos", []).append(item)
        shop_photos = load_photos()
    template = "shopping_workspace.html" if inline_edit else "shopping_cart.html"
    return render_template(template, draft=draft, notepad=notepad, shopping=shopping, error=error,
        cart_item_key=cart_item_key, cart_sections=sections, shopping_mode=bool(shop_groups), plan_mode=mode == "plan",
        plan_ready=plan_ready, shop_groups=shop_groups, shop_index=shop_index, shop_categories=shop_categories,
        shop_photos=shop_photos,
        allocations={row["name"]: row for row in plan["rows"]},
        pricing=pricing, receipt=receipt, active_strategy=active_strategy, strategy_options=strategy_options, format_euros=format_euros,
        alternative_prices=alternative_prices(draft.get("stores"), price_quotes),
        prices_checked=bool(price_quotes),
        stores_configured=bool(preferences["ids"] or preferences["custom"]), purchase_plan=plan,
        recipe_count=len({recipe["id"] for item in notepad for recipe in item["recipes"]}),
        search_configured=TavilySearch().api_key not in {"", "PEGA_TU_CLAVE_AQUI"}), 400 if error else 200


@workspace.get("/mi-carrito/estado")
def cart_status():
    data = get_cart()
    return {"status": data["status"], "progress": translate(data["progress"]), "revision": data["revision"],
            "work": data.get("progress_work") if data["status"] == "working" else None}, {"Cache-Control": "no-store"}


@workspace.post("/mi-receta/<draft_id>/borrar")
def delete(draft_id):
    check_csrf()
    draft = get_draft(draft_id)
    if draft["status"] == "working":
        abort(409, "Espera a que termine la tarea antes de borrar.")
    with store().connect() as db:
        db.execute("DELETE FROM drafts WHERE id=? AND owner=?", (draft_id, owner()))
    if source := draft.get("source_web"):
        bookmark_store().remove(owner(), web_recipe_key(source["url"]))
    return redirect(url_for("cookbook"), code=303)
