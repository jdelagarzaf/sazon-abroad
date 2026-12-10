"""Browser-wide interface and shopping settings."""

import json
from pathlib import Path

from flask import has_request_context, session

from search import normalize

SITE_LANGUAGES = {"en": "English", "es": "Español", "it": "Italiano"}
INGREDIENT_LANGUAGES = {
    **SITE_LANGUAGES, "de": "Deutsch", "fr": "Français", "pt": "Português",
    "zh": "中文", "ja": "日本語", "ko": "한국어",
}
COUNTRIES = json.loads((Path(__file__).parent / "data" / "countries.json").read_text(encoding="utf-8"))
COUNTRY_ALIASES = {
    **{normalize(name): code for code, labels in COUNTRIES.items() for name in labels.values()},
    "deutschland": "DE", "uk": "GB", "usa": "US", "turkey": "TR", "czech republic": "CZ",
}
COUNTRY_LANGUAGES = {
    code: language for language, codes in {
        "es": "AR BO CL CO CR CU DO EC ES GQ GT HN MX NI PA PE PR PY SV UY VE",
        "fr": "BF BJ CD CG CI FR GA GF GP MC ML MQ NC NE PF RE SN TD TG WF YT",
        "pt": "AO BR CV GW MZ PT ST TL", "it": "IT SM VA", "de": "AT CH DE LI",
        "zh": "CN HK MO TW", "ja": "JP", "ko": "KP KR",
    }.items() for code in codes.split()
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


def country_code(value):
    code = value.upper()
    return code if code in COUNTRIES else COUNTRY_ALIASES.get(normalize(value))


def country_name(value):
    labels = COUNTRIES.get(country_code(value))
    return labels[interface_language()] if labels else value


def country_flag(value):
    code = country_code(value)
    return "".join(chr(ord(letter) + 127397) for letter in code) if code else ""


def country_options():
    language = interface_language()
    return sorted(((code, names[language]) for code, names in COUNTRIES.items()),
                  key=lambda option: normalize(option[1]))


def has_shopping_preferences():
    return "destination_country" in session.get("preferences", {})


def recipe_context(values=None):
    values = preferences() if values is None else values
    return {
        "origin_country": values["origin_country"], "destination_country": values["destination_country"],
        "city": values["city"], "ui_language": values["language"],
        "source_language": values["source_language"] or COUNTRY_LANGUAGES.get(country_code(values["origin_country"]), "en"),
        "target_language": values["target_language"] or COUNTRY_LANGUAGES.get(country_code(values["destination_country"]), "en"),
    }


def read_preferences(form):
    values = {key: form.get(key, default).strip() for key, default in DEFAULTS.items()}
    if values["language"] not in SITE_LANGUAGES or any(
        values[key] and values[key] not in INGREDIENT_LANGUAGES for key in ("source_language", "target_language")
    ):
        raise ValueError("Selecciona un idioma de la lista.")
    if not 1 <= len(values["city"]) <= 160:
        raise ValueError("Indica una ciudad de compra de hasta 160 caracteres.")
    for key in ("origin_country", "destination_country"):
        code = country_code(values[key])
        if not code:
            raise ValueError("Selecciona los dos países de la lista.")
        values[key] = COUNTRIES[code]["es"]
    return values
