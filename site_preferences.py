"""Browser-wide interface and shopping settings."""

from flask import has_request_context, session

from search import normalize

SITE_LANGUAGES = {"en": "English", "es": "Español", "it": "Italiano"}
INGREDIENT_LANGUAGES = {
    **SITE_LANGUAGES, "de": "Deutsch", "fr": "Français", "pt": "Português",
}
COUNTRY_LANGUAGES = {
    "mexico": "es", "espana": "es", "spain": "es", "spagna": "es",
    "italia": "it", "italy": "it", "alemania": "de", "germany": "de", "germania": "de", "deutschland": "de",
    "francia": "fr", "france": "fr", "portugal": "pt", "brasil": "pt", "brazil": "pt",
    "argentina": "es", "colombia": "es", "chile": "es", "peru": "es", "ecuador": "es",
    "austria": "de", "reino unido": "en", "united kingdom": "en", "regno unito": "en", "uk": "en",
    "estados unidos": "en", "united states": "en", "stati uniti": "en", "usa": "en",
}
COUNTRY_SUGGESTIONS = ("México", "Italia", "España", "Alemania", "Francia", "Portugal",
                       "Reino Unido", "Estados Unidos", "Argentina", "Colombia", "Brasil")
COUNTRY_ALIASES = {
    **{normalize(country): country for country in COUNTRY_SUGGESTIONS},
    "italy": "Italia", "it": "Italia", "spain": "España", "spagna": "España",
    "germany": "Alemania", "germania": "Alemania", "deutschland": "Alemania", "france": "Francia",
    "united kingdom": "Reino Unido", "regno unito": "Reino Unido", "uk": "Reino Unido",
    "united states": "Estados Unidos", "stati uniti": "Estados Unidos", "usa": "Estados Unidos",
    "brazil": "Brasil", "brasile": "Brasil", "portogallo": "Portugal",
}
DEFAULTS = {
    "language": "en", "origin_country": "México", "destination_country": "Italia",
    "city": "Milano", "source_language": "", "target_language": "",
}


def preferences():
    saved = session.get("preferences", {}) if has_request_context() else {}
    return {**DEFAULTS, **saved}


def interface_language():
    return preferences()["language"]


def has_shopping_preferences():
    return "destination_country" in session.get("preferences", {})


def recipe_context(values=None):
    values = preferences() if values is None else values
    return {
        "origin_country": values["origin_country"], "destination_country": values["destination_country"],
        "city": values["city"], "ui_language": values["language"],
        "source_language": values["source_language"] or COUNTRY_LANGUAGES.get(normalize(values["origin_country"]), "en"),
        "target_language": values["target_language"] or COUNTRY_LANGUAGES.get(normalize(values["destination_country"]), "en"),
    }


def read_preferences(form):
    values = {key: form.get(key, default).strip() for key, default in DEFAULTS.items()}
    if values["language"] not in SITE_LANGUAGES or any(
        values[key] and values[key] not in INGREDIENT_LANGUAGES for key in ("source_language", "target_language")
    ):
        raise ValueError("Selecciona un idioma de la lista.")
    if any(not 1 <= len(values[key]) <= 160 for key in ("origin_country", "destination_country", "city")):
        raise ValueError("Completa los dos países y la ciudad, con un máximo de 160 caracteres por campo.")
    for key in ("origin_country", "destination_country"):
        values[key] = COUNTRY_ALIASES.get(normalize(values[key]), values[key])
    return values
