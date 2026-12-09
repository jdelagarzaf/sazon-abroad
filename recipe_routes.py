"""Recipe workspace routes. Local drafts are scoped to the browser session."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import hmac
import os
from pathlib import Path
import secrets
from uuid import uuid4

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from adaptation import AdaptationRequest
from ingredient_views import get_catalog
from localization import translate
from local_model import ModelError, ModelSettings, OllamaClient
from recipe_discovery import RecipeBookmarks, web_recipe_key
from recipe_steps import StepTranslations, translate_steps
from recipe_workspace import (DraftStore, LocalJobs, MAX_ROWS, MAX_STEPS_LENGTH, apply_catalog_option, catalog_recommendations,
                              extract_recipe, shopping_list, ingredient_notes, translate_draft, propose_draft)
from store_search import StoreSearchError, StoreSearchService, TavilySearch, manual_search
from store_prices import estimates, format_euros, price_sources, price_target, refresh_prices
from retailers import (DEFAULT_PREFERENCES, SPECIALTY_PRODUCTS, commercial_result, known_product_links, retailer_options,
                       resolve_retailers, shopping_product, specialty_retailers)
from search import normalize
from site_preferences import has_shopping_preferences, interface_language, recipe_context
from shopping_plan import product_key, purchase_plan
from shopping_cart import CartStore, add_recipe, cart_items, cart_item_key, MAX_SEARCH_PRODUCTS
from web_recipe import MAX_WEB_ROWS, WebRecipeError, dish_title, fetch_web_recipe

workspace = Blueprint("workspace", __name__)
jobs = LocalJobs()
WEB_IMPORT_ERRORS = {
    "unavailable": "El sitio de origen no respondió.",
    "blocked": "El sitio de origen restringe el acceso a la página.",
    "ingredients": "La página no contiene una lista de ingredientes que se pueda leer.",
    "format": "La lista de ingredientes tiene un formato que el editor no pudo procesar.",
}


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
    if context == before:
        return draft
    location_changed = any(normalize(before[key]) != normalize(context[key])
                           for key in ("city", "destination_country", "target_language"))
    updated = {**draft, "context": context}
    if location_changed:
        updated.update(stores=None, store_assignments={})
        updated.pop("price_quotes", None)
        if normalize(before["destination_country"]) != normalize(context["destination_country"]):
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
    if not draft:
        abort(404)
    if draft["status"] == "working" and draft.get("job_instance") != jobs.instance:
        revision = draft["revision"]
        draft.update(status="editable", error="La tarea se interrumpió al reiniciar. Puedes reintentar; se conserva la receta.")
        draft = database.save(identity, draft, revision)
    return apply_site_context(draft, database, identity)


def start_job(draft, function, kind="model", database=None):
    database, identity = database or store(), owner()
    revision = draft["revision"]
    draft.update(status="working", error=None, progress="En espera…", job_instance=jobs.instance, job_kind=kind)
    draft = database.save(identity, draft, revision)
    def run():
        current = draft
        def progress(message):
            current["progress"] = message
            saved = database.save(identity, current, current["revision"])
            current["revision"] = saved["revision"]
        try:
            result = function(current, progress)
            # Progress saves advance the revision while result carries the same edits.
            result["revision"] = current["revision"]
            result.update(status="ready", progress="", error=None)
            database.save(identity, result, current["revision"])
        except Exception as exc:
            current.update(status="editable", progress="", error=str(exc) if isinstance(exc, (ModelError, ValueError, StoreSearchError)) else
                           "No se pudo completar la tarea. Se conserva la receta para volver a intentar.")
            database.save(identity, current, current["revision"])
    try:
        jobs.submit(run)
    except ValueError as exc:
        draft.update(status="editable", progress="", error=str(exc))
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
                   selected_amount=bounded(form.get("sub_amount", ""), 100, "cantidad del sustituto"))


@workspace.route("/mi-receta/nueva", methods=["GET", "POST"])
def new():
    error, raw = None, ""
    if request.method == "POST":
        check_csrf()
        raw = request.form.get("raw", "")
        try:
            draft = extract_recipe(raw)
            draft["context"].update(recipe_context())
            draft["title"] = bounded(request.form.get("title", "") or draft["title"], 120, "título", True)
            if draft["title"] != "Mi receta":
                for row in draft["rows"]:
                    row["use"] = draft["title"][:160]
            draft = store().create(owner(), draft)
            return redirect(url_for("workspace.edit", draft_id=draft["id"]), code=303)
        except ValueError as exc:
            error = str(exc)
    return render_template("recipe_new.html", error=error, raw=raw, drafts=store().list(owner())), 400 if error else 200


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


def save_web_draft(database, identity, recipe, raw, title, *, source=None):
    draft = extract_recipe(raw, max_rows=MAX_WEB_ROWS)
    draft["context"].update(recipe_context())
    draft["title"] = bounded(title or draft["title"], 120, "título", True)
    source = source or {}
    draft["source_web"] = {"url": recipe["url"], "domain": recipe["domain"], "details_checked": True}
    language, cuisine = source.get("language"), source.get("cuisine", "")
    draft["source_yield"] = source.get("yield", "")
    draft["source_cuisine"] = cuisine
    if not draft["steps"]:
        add_source_steps(draft, source.get("steps", []))
    if language:
        draft["context"]["source_language"] = language
        draft["source_web"]["language"] = language
    context = draft["context"]
    if cuisine and not has_shopping_preferences() and not normalize(cuisine).startswith("mexican"):
        context["origin_country"] = "Sin especificar"
    catalog, index = get_catalog()
    for row in draft["rows"]:
        row["use"] = recipe_use(draft["title"], cuisine)
        if context["source_language"] == context["target_language"] and len(row["name"]) <= 120:
            row["local_name"] = row["name"]
        elif context["source_language"] == "es" and context["target_language"] == "it":
            lookup = index.lookup(row["name"], limit=2, method="exact")
            if len(lookup.hits) == 1:
                row["local_name"] = lookup.hits[0].ingredient.get("name_it") or ""
    draft_id = web_draft_id(identity, recipe["key"])
    draft, created = database.create_once(identity, draft, draft_id)
    if created:
        bookmark_store().update_preview(identity, recipe["key"], title=draft["title"],
                                        photo_url=source.get("photo_url"), cuisine=cuisine)
    pending = {row["id"] for row in draft["rows"] if not row.get("local_name")}
    if created and pending:
        service = current_app.extensions["adaptation_service"]

        def generate(data, progress):
            client = OllamaClient(ModelSettings.from_env())
            return propose_draft(data, service, catalog, index, client, progress, pending)

        try:
            start_job(draft, generate, database=database)
        except ValueError:
            # The recipe is already saved. The editor shows any queue error for a manual retry.
            pass
    return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)


def import_web_bookmark(recipe, identity):
    database = store()
    draft_id = web_draft_id(identity, recipe["key"])
    if database.get(identity, draft_id):
        return redirect(url_for("workspace.edit", draft_id=draft_id), code=303)
    try:
        source = fetch_web_recipe(recipe["url"])
        raw = "Ingredientes\n" + "\n".join(source["ingredients"])
        title = source["title"] or dish_title(recipe["title"])
        return save_web_draft(database, identity, recipe, raw, title, source=source)
    except WebRecipeError as error:
        reason = error.reason
    except ValueError:
        reason = "format"
    return redirect(url_for("workspace.web_bookmark", recipe_key=recipe["key"], manual=1, reason=reason), code=303)


def refresh_saved_web_details(draft):
    identity, bookmarks = owner(), bookmark_store()
    url = draft["source_web"]["url"]
    key = web_recipe_key(url)
    bookmark = bookmarks.get(identity, key)

    def refresh(data, progress):
        progress("Importando el nombre y la preparación original…")
        data["source_web"]["details_checked"] = True
        source = fetch_web_recipe(url)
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
        bookmarks.update_preview(identity, key, title=data["title"], photo_url=source.get("photo_url"))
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
    database = store()
    draft_id = web_draft_id(identity, recipe_key)
    if database.get(identity, draft_id):
        return redirect(url_for("workspace.edit", draft_id=draft_id), code=303 if request.method == "POST" else 302)
    if request.method == "GET" and request.args.get("manual") != "1":
        return import_web_bookmark(recipe, identity)
    raw, error = "", None
    if request.method == "POST":
        if request.form.get("action") == "import":
            return import_web_bookmark(recipe, identity)
        raw = request.form.get("raw", "")
        try:
            return save_web_draft(database, identity, recipe, raw, request.form.get("title", recipe["title"][:120]))
        except ValueError as exc:
            error = str(exc)
    failure = None
    if request.args.get("manual") == "1":
        failure = WEB_IMPORT_ERRORS.get(request.args.get("reason"), WEB_IMPORT_ERRORS["ingredients"])
    alternate_query = recipe["title"].split(":", 1)[0].split(" | ", 1)[0][:160]
    return render_template("recipe_new.html", raw=raw, error=error, web_recipe=recipe,
                           import_failure=failure, alternate_query=alternate_query), 400 if error else 200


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
            if action in {"settings", "row_save", "row_add", "row_add_generate", "row_generate", "row_regenerate", "row_remove", "generate", "steps"}:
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
                    catalog, index = get_catalog()
                    service, client = current_app.extensions["adaptation_service"], OllamaClient(ModelSettings.from_env())
                    targets = {row_id} if action != "generate" else None
                    start_job(draft, lambda data, progress: propose_draft(data, service, catalog, index, client, progress, targets))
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
                    catalog, index = get_catalog()
                    service = current_app.extensions["adaptation_service"]
                    client = OllamaClient(ModelSettings.from_env())
                    start_job(draft, lambda data, progress: translate_draft(data, service, catalog, index, client, progress))
            elif action == "alternative":
                row_id = request.form.get("row")
                row = next((row for row in draft["rows"] if row["id"] == row_id), None)
                if not row or not row.get("use"):
                    raise ValueError("Guarda un uso o platillo para este ingrediente antes de pedir alternativas.")
                catalog, index = get_catalog()
                service, client = current_app.extensions["adaptation_service"], OllamaClient(ModelSettings.from_env())
                def generate(data, progress):
                    target = next(row for row in data["rows"] if row["id"] == row_id)
                    progress("Buscando una alternativa para " + target["name"])
                    target["adaptation"] = service.adapt(AdaptationRequest.from_mapping({**data["context"], "query": target["name"],
                        "culinary_use": target["use"], "preparation": target.get("preparation", "")}), catalog, index, client)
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
            elif action == "catalog_option":
                catalog, index = get_catalog()
                row_id = request.form.get("row")
                option = catalog_recommendations(draft, catalog, index).get(row_id)
                if not option:
                    raise ValueError("Esta alternativa de la receta ya no está disponible.")
                row = next(row for row in draft["rows"] if row["id"] == row_id)
                apply_catalog_option(row, option, catalog)
                draft.update(stores=None, error=None, status="ready")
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
    catalog, index = get_catalog()
    translation = step_translation(draft, schedule=request.method == "GET")
    return render_template("recipe_workspace.html", draft=draft, shopping=shopping_list(draft), error=error,
                           ingredient_notes=ingredient_notes, dialog_id=dialog_id, modal_values=modal_values,
                           catalog_options=catalog_recommendations(draft, catalog, index),
                           manual_search=manual_search, step_translation=translation), 400 if error else 200


@workspace.route("/mi-receta/<draft_id>/pasos/traduccion", methods=["GET", "POST"])
def step_translation_status(draft_id):
    if request.method == "POST":
        check_csrf()
        step_translation(get_draft(draft_id), schedule=True, retry=True)
        return redirect(url_for("workspace.edit", draft_id=draft_id, _anchor="steps-heading"), code=303)
    state = step_translation(get_draft(draft_id))
    return {"status": state.get("status", "ready")}, {"Cache-Control": "no-store"}



def prepare_store_search(draft, max_products=8):
    products = cart_items(draft) if draft.get("is_cart") else shopping_list(draft)
    chosen = [item["name"] for item in products] if draft.get("is_cart") else request.form.getlist("products")
    names = list(dict.fromkeys(item["name"] for item in products if item["name"] in chosen))
    if not 1 <= len(names) <= max_products:
        raise ValueError(f"Elige entre 1 y {max_products} productos para buscar.")
    if not draft["context"]["city"]:
        raise ValueError("Guarda una ciudad antes de buscar comercios.")
    available = retailer_options(draft["context"]["destination_country"])
    saved_preferences = draft.get("store_preferences", {})
    preferred_ids = request.form.getlist("retailers") if "preferences_form" in request.form else saved_preferences.get("ids", [row["id"] for row in available if row["id"] in DEFAULT_PREFERENCES])
    custom = bounded(request.form.get("custom_retailers", saved_preferences.get("custom", "")), 400, "dominios de comercios")
    preferred = resolve_retailers(draft["context"]["destination_country"], preferred_ids, custom)
    allow_other = request.form.get("allow_other") == "1" if "preferences_form" in request.form else saved_preferences.get("allow_other", True)
    preferred_store_ids = {store["id"] for store in preferred}
    additional = [row for row in available if row["id"] not in preferred_store_ids]
    specialty = [row for row in specialty_retailers(draft["context"]["destination_country"]) if row["id"] not in preferred_store_ids]
    draft["store_preferences"] = {"ids": preferred_ids, "custom": custom, "allow_other": allow_other}
    draft["store_assignments"] = {}
    draft["stores"] = {"searches": [], "errors": [], "requested": names, "preferred": [row["id"] for row in preferred]}
    database_path = current_app.config.get("SEARCH_DB")
    language = draft["context"]["target_language"]
    product_terms = {item["name"]: shopping_product(item, language) for item in products}

    def search(data, progress):
        context = data["context"]
        stored = data["stores"]
        primary_results = {}
        search_service = StoreSearchService(database_path)
        for fallback in (False, True) if allow_other and (additional or specialty) else (False,):
            for name in names:
                primary = primary_results.get(name)
                if fallback and (primary is None or primary["results"]):
                    continue
                product = product_terms[name]
                retailers = preferred
                if fallback:
                    retailers = specialty if specialty and normalize(product) in SPECIALTY_PRODUCTS else additional
                    if not retailers:
                        continue
                domains = sorted({domain for store in retailers for domain in store["domains"]})
                progress("Buscando comercios: " + name)
                references = [hit for candidate in known_product_links(product, language) if (hit := commercial_result(
                    candidate, product, retailers, language=language))]
                try:
                    raw = search_service.search(product, context["city"], context["destination_country"],
                                                language, domains=domains)
                except StoreSearchError as exc:
                    message = str(exc)
                    stored["errors"].append({"product": name, "message": message})
                    if any(term in message.lower() for term in ("tavily_api_key", "clave", "cuota", "diario")):
                        return data
                    continue
                accepted = [hit for candidate in raw["results"] if (hit := commercial_result(candidate, product, retailers, language=language))]
                discarded = len(raw["results"]) - len(accepted)
                by_url = {hit["url"]: hit for hit in references}
                for hit in accepted:
                    by_url.setdefault(hit["url"], hit)
                accepted = list(by_url.values())
                query = {key: value for key, value in raw.items() if key != "results"}
                query.update(product=name, discarded=discarded, domains=domains)
                if primary is None:
                    primary = {**query, "results": accepted, "queries": [query]}
                    primary_results[name] = primary
                    stored["searches"].append(primary)
                else:
                    primary.update(results=accepted, cached=primary["cached"] and raw["cached"],
                                   queried_at=raw["queried_at"], discarded=primary["discarded"] + discarded)
                    primary["queries"].append(query)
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


def cart_catalog_options(shopping, options):
    return {cart_item_key(item): options[item["rows"][0]] for item in shopping
            if all(row_id in options for row_id in item["rows"])
            and len({options[row_id]["to"] for row_id in item["rows"]}) == 1}


def cart_plan(draft, shopping):
    stored = draft.get("stores")
    return purchase_plan(shopping, stored, configured_retailers(draft),
                         draft.get("store_assignments", {}) if stored else {},
                         language=draft["context"]["target_language"], ignore_stale_pins=True)


@workspace.route("/mi-carrito", methods=["GET", "POST"])
def cart():
    csrf_token()
    draft, error = get_cart(), None
    if request.method == "POST":
        check_csrf()
        try:
            if request.form.get("revision") != str(draft["revision"]):
                raise ValueError("El carrito cambió en otra pestaña. Recarga antes de guardar.")
            if draft["status"] == "working":
                raise ValueError("Espera a que termine la búsqueda antes de editar el carrito.")
            action = request.form.get("action")
            database = cart_store()
            if action == "stores":
                search = prepare_store_search(draft, MAX_SEARCH_PRODUCTS)
                start_job(draft, search, kind="search", database=database)
            elif action == "prices":
                shopping = cart_items(draft)
                sources = price_sources(shopping, cart_plan(draft, shopping), configured_retailers(draft),
                                        draft.get("store_preferences", {}), draft["context"]["target_language"])
                groups = [tuple(price_target(hit) for hit in hits) for hits in sources.values() if hits]
                if not groups:
                    raise ValueError("Busca fichas de productos en tiendas compatibles antes de consultar precios.")
                targets = {group[0] for group in groups}
                def check_prices(data, progress):
                    return refresh_prices(data, targets, progress, groups)
                start_job(draft, check_prices, kind="prices", database=database)
            elif action in {"store_plan", "reset_store_plan"}:
                stored = draft.get("stores")
                if not stored:
                    raise ValueError("Busca primero los productos para distribuir la compra.")
                pins = {name: value for name in stored["requested"] if (value := request.form.get("pin_" + product_key(name), ""))} if action == "store_plan" else {}
                purchase_plan(cart_items(draft), stored, configured_retailers(draft), pins,
                              language=draft["context"]["target_language"])
                draft["store_assignments"] = pins
                database.save(owner(), draft, draft["revision"])
            elif action in {"remove", "clear", "location", "catalog_option"}:
                if action in {"remove", "catalog_option"}:
                    item = next((item for item in cart_items(draft) if cart_item_key(item) == request.form.get("item")), None)
                    if not item:
                        raise ValueError("Ese producto ya no está en el carrito. Recarga la página.")
                    if action == "remove":
                        draft["rows"] = [row for row in draft["rows"] if row["id"] not in item["rows"]]
                    else:
                        catalog, index = get_catalog()
                        options = catalog_recommendations(draft, catalog, index)
                        if cart_item_key(item) not in cart_catalog_options([item], options):
                            raise ValueError("Esta alternativa de la receta ya no está disponible.")
                        for row in draft["rows"]:
                            if row["id"] in item["rows"]:
                                apply_catalog_option(row, options[row["id"]], catalog)
                elif action == "clear":
                    draft["rows"] = []
                    draft["checklist_id"] = uuid4().hex
                    draft.pop("price_quotes", None)
                else:
                    if has_shopping_preferences():
                        return redirect(url_for("settings"), code=303)
                    draft["context"]["city"] = bounded(request.form.get("city", ""), 160, "ciudad", True)
                    draft.pop("price_quotes", None)
                draft.update(stores=None, store_assignments={}, error=None)
                database.save(owner(), draft, draft["revision"])
            else:
                raise ValueError("Acción desconocida.")
            return redirect(url_for("workspace.cart"), code=303)
        except (ValueError, ModelError) as exc:
            error = str(exc)
            draft = get_cart()
    shopping = cart_items(draft)
    catalog, index = get_catalog()
    preferences = draft.get("store_preferences", {"ids": [row["id"] for row in retailer_options(draft["context"]["destination_country"]) if row["id"] in DEFAULT_PREFERENCES], "custom": "", "allow_other": True})
    if error and request.form.get("action") == "stores" and "preferences_form" in request.form:
        preferences = {"ids": request.form.getlist("retailers"), "custom": request.form.get("custom_retailers", ""), "allow_other": request.form.get("allow_other") == "1"}
    plan = cart_plan(draft, shopping)
    price_quotes = draft.get("price_quotes", {})
    sources = price_sources(shopping, plan, configured_retailers(draft), preferences, draft["context"]["target_language"])
    grouped = bool(draft.get("stores")) and draft["status"] != "working"
    sections = list(plan["groups"]) if grouped else [{"store": None, "items": shopping}]
    if grouped:
        remaining = [item for item in shopping if item["name"] not in plan["assignments"]]
        if remaining:
            sections.append({"store": None, "items": remaining})
    return render_template("shopping_cart.html", draft=draft, shopping=shopping, error=error,
        cart_item_key=cart_item_key, cart_sections=sections, cart_grouped=grouped,
        catalog_options=cart_catalog_options(shopping, catalog_recommendations(draft, catalog, index)),
        allocations={row["name"]: row for row in plan["rows"]},
        pricing=estimates(plan, price_quotes, shopping, sources), format_euros=format_euros,
        prices_checked=bool(price_quotes), prices_available=any(sources.values()),
        retailer_options=retailer_options(draft["context"]["destination_country"]), store_preferences=preferences,
        search_products=list(dict.fromkeys(item["name"] for item in shopping)),
        purchase_plan=plan,
        search_configured=TavilySearch().api_key not in {"", "PEGA_TU_CLAVE_AQUI"}), 400 if error else 200


@workspace.get("/mi-carrito/estado")
def cart_status():
    data = get_cart()
    return {"status": data["status"], "progress": translate(data["progress"]), "revision": data["revision"]}, {"Cache-Control": "no-store"}


@workspace.post("/mi-receta/<draft_id>/borrar")
def delete(draft_id):
    check_csrf()
    draft = get_draft(draft_id)
    if draft["status"] == "working":
        abort(409, "Espera a que termine la tarea antes de borrar.")
    with store().connect() as db:
        db.execute("DELETE FROM drafts WHERE id=? AND owner=?", (draft_id, owner()))
    return redirect(url_for("workspace.new"), code=303)
