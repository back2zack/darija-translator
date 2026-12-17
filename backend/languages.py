"""The one list of languages the app supports (the single source of truth).

Darija is always one side of a conversation. The user picks the other side
from OTHER_LANGUAGES. Everything else reads this list: the route checks in
main.py, the prompts (English name), and the page's picker (GET /api/languages).

Adding a language = adding one Language(...) line below, plus that language's
UI texts in frontend/index.html (UI_TEXT). Missing UI texts fall back to German.
"""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Language:
    code: str  # ISO 639 code: "de", "fr"... ("ary" = Moroccan Arabic, ISO 639-3)
    english_name: str  # used in the prompts sent to the AI, e.g. "French"
    native_name: str  # shown on the page, e.g. "Français"
    flag: str  # emoji flag shown on the buttons
    direction: str = "ltr"  # text direction: "ltr" (left to right) or "rtl"


# The fixed side. Shown in Arabic script (right to left) + Latin letters.
DARIJA = Language("ary", "Moroccan Darija", "Darija", "🇲🇦", "rtl")

# The languages the user can pick for the other side, in the order of the picker.
OTHER_LANGUAGES = {
    language.code: language
    for language in [
        Language("de", "German", "Deutsch", "🇩🇪"),
        Language("fr", "French", "Français", "🇫🇷"),
        Language("en", "English", "English", "🇬🇧"),
        Language("es", "Spanish", "Español", "🇪🇸"),
        Language("it", "Italian", "Italiano", "🇮🇹"),
        Language("nl", "Dutch", "Nederlands", "🇳🇱"),
    ]
}

ALL_LANGUAGES = {DARIJA.code: DARIJA, **OTHER_LANGUAGES}


def is_supported(code: str) -> bool:
    """True for Darija and every language in OTHER_LANGUAGES."""
    return code in ALL_LANGUAGES


def is_valid_pair(source: str, target: str) -> bool:
    """A valid pair is Darija + one listed language, in either direction."""
    return (
        is_supported(source)
        and is_supported(target)
        and source != target
        and DARIJA.code in (source, target)
    )


def english_name(code: str) -> str:
    """The name used in prompts, e.g. "fr" -> "French"."""
    return ALL_LANGUAGES[code].english_name


def partner_of_darija(source: str, target: str) -> str:
    """The code of the non-Darija side of a valid pair, e.g. ("ary", "fr") -> "fr"."""
    return target if source == DARIJA.code else source


def as_json() -> dict:
    """The list as plain data for GET /api/languages."""
    return {
        "darija": asdict(DARIJA),
        "languages": [asdict(language) for language in OTHER_LANGUAGES.values()],
    }
