"""Interface translations. Spanish message keys also serve the Spanish locale."""

from functools import lru_cache
import json
from pathlib import Path
import re
from string import Formatter

from site_preferences import interface_language


@lru_cache(maxsize=3)
def catalog(language):
    if language == "es":
        return {}
    return json.loads((Path(__file__).parent / "locales" / f"{language}.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=3)
def message_patterns(language):
    patterns = []
    for source, translation in catalog(language).items():
        if "{" not in source:
            continue
        pattern = ""
        fields = set()
        for literal, name, _, _ in Formatter().parse(source):
            pattern += re.escape(literal)
            if name is not None:
                pattern += f"(?P<{name}>.+?)" if name not in fields else f"(?P={name})"
                fields.add(name)
        patterns.append((re.compile(pattern, re.DOTALL), translation))
    return patterns


def translate(message, **values):
    if message is None:
        return ""
    if not isinstance(message, str):
        return message
    language = interface_language()
    messages = catalog(language)
    if values:
        return messages.get(message, message).format(**values)
    if message in messages:
        return messages[message]
    for pattern, translation in message_patterns(language):
        if match := pattern.fullmatch(message):
            return translation.format(**match.groupdict())
    return message
