"""Turn written text into text meant to be heard.

Markdown is written for the eye: it leans on symbols, ranges, clock times and
abbreviations that a phonemiser either mangles or reads out literally. This
module rewrites those into plain spoken English before anything reaches the
model. It is intentionally conservative -- every rule here exists because a
real render got it wrong.

The entry point is :func:`speakable`.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .book_text import book_rules
from .lexicon import Lexicon

__all__ = ["speakable", "normalise_symbols", "expand_units", "spell_acronym"]

# --- units -------------------------------------------------------------------
# Written form -> (singular, plural). Matched only when preceded by a number.
_UNITS: dict[str, tuple[str, str]] = {
    "mg": ("milligram", "milligrams"),
    "mcg": ("microgram", "micrograms"),
    "kg": ("kilogram", "kilograms"),
    "g": ("gram", "grams"),
    "lb": ("pound", "pounds"),
    "lbs": ("pound", "pounds"),
    "oz": ("ounce", "ounces"),
    "ml": ("millilitre", "millilitres"),
    "l": ("litre", "litres"),
    "km": ("kilometre", "kilometres"),
    "cm": ("centimetre", "centimetres"),
    "mm": ("millimetre", "millimetres"),
    "nm": ("nanometre", "nanometres"),
    "m": ("metre", "metres"),
    "ft": ("foot", "feet"),
    # "in" is deliberately absent: "in 1984 in Paris" is not a length.
    "h": ("hour", "hours"),
    "hr": ("hour", "hours"),
    "hrs": ("hour", "hours"),
    "min": ("minute", "minutes"),
    "mins": ("minute", "minutes"),
    "sec": ("second", "seconds"),
    "secs": ("second", "seconds"),
    "ms": ("millisecond", "milliseconds"),
    "kcal": ("calorie", "calories"),
    "cal": ("calorie", "calories"),
    "hz": ("hertz", "hertz"),
    "khz": ("kilohertz", "kilohertz"),
    "mb": ("megabyte", "megabytes"),
    "gb": ("gigabyte", "gigabytes"),
    "kb": ("kilobyte", "kilobytes"),
    "tb": ("terabyte", "terabytes"),
    "px": ("pixel", "pixels"),
}

_ORDINALS = {
    "1st": "first",
    "2nd": "second",
    "3rd": "third",
    "4th": "fourth",
    "5th": "fifth",
    "6th": "sixth",
    "7th": "seventh",
    "8th": "eighth",
    "9th": "ninth",
    "10th": "tenth",
    "11th": "eleventh",
    "12th": "twelfth",
    "13th": "thirteenth",
    "20th": "twentieth",
    "21st": "twenty-first",
    "30th": "thirtieth",
}

_ABBREVIATIONS: list[tuple[str, str]] = [
    (r"\be\.\s*g\.(?=\s|$|,)", "for example"),
    (r"\bi\.\s*e\.(?=\s|$|,)", "that is"),
    (r"\betc\.(?=\s|$)", "and so on"),
    (r"\bvs\.?(?=\s)", "versus"),
    (r"\bapprox\.(?=\s)", "approximately"),
    (r"\bcf\.(?=\s)", "compare"),
    (r"\bDr\.(?=\s)", "Doctor"),
    (r"\bProf\.(?=\s)", "Professor"),
    (r"\bMr\.(?=\s)", "Mister"),
    (r"\bMrs\.(?=\s)", "Missus"),
    (r"\bSt\.(?=\s)", "Saint"),
    (r"\bFig\.(?=\s)", "Figure"),
    (r"\bno\.(?=\s*\d)", "number"),
    (r"\bw/(?=\s)", "with"),
    (r"\bw/o(?=\s)", "without"),
]

# Titles in front of a name. They need their capital, because "col" and "gen" are also
# words that can end a sentence, and no number after them, as in "Rev. 21:4".
_ABBREVIATIONS += [
    (rf"\b(?-i:{title})\.(?=\s+[^\W\d])", spoken)
    for title, spoken in {
        "Lt": "Lieutenant",
        "Sgt": "Sergeant",
        "Capt": "Captain",
        "Col": "Colonel",
        "Gen": "General",
        "Rev": "Reverend",
        "Mme": "Madame",
        "Mlle": "Mademoiselle",
        "Messrs": "Messieurs",
    }.items()
]

# Symbols that have a spoken equivalent. Order matters: the multi-character
# ones must go first.
_SYMBOLS: list[tuple[str, str]] = [
    ("≥", " at least "),
    ("≤", " at most "),
    ("≈", " about "),
    ("≠", " not equal to "),
    ("±", " plus or minus "),
    ("×", " times "),
    ("÷", " divided by "),
    ("→", " to "),
    ("←", " from "),
    ("…", ". "),
    ("&", " and "),
    ("@", " at "),
    ("°C", " degrees Celsius"),
    ("°F", " degrees Fahrenheit"),
    ("°", " degrees"),
    ("€", " euros"),
    ("£", " pounds"),
    ("¥", " yen"),
    ("½", " a half"),
    ("⅓", " a third"),
    ("⅔", " two thirds"),
    ("⅛", " an eighth"),
    ("⅜", " three eighths"),
    ("⅝", " five eighths"),
    ("⅞", " seven eighths"),
    ("¼", " a quarter"),
    ("¾", " three quarters"),
    ("™", ""),
    ("®", ""),
    ("©", ""),
]

_QUOTES = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        " ": " ",
        " ": " ",
        " ": " ",
        "‑": "-",
    }
)

_SMALL_NUMBERS = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
    13: "thirteen",
    14: "fourteen",
    15: "fifteen",
    16: "sixteen",
    17: "seventeen",
    18: "eighteen",
    19: "nineteen",
    20: "twenty",
    30: "thirty",
    40: "forty",
    50: "fifty",
}

_KNOWN_WORD_ACRONYMS = {
    "REM",
    "NASA",
    "LASER",
    "RADAR",
    "SCUBA",
    "NATO",
    "AIDS",
    "UNICEF",
    "WOOP",
    "PIN",
    "GIF",
    "JPEG",
    "PNG",
    "RAM",
    "ROM",
    "SIM",
    "OPEC",
}


def _spell_number_under_60(value: int) -> str:
    if value in _SMALL_NUMBERS:
        return _SMALL_NUMBERS[value]
    tens, ones = divmod(value, 10)
    return f"{_SMALL_NUMBERS[tens * 10]} {_SMALL_NUMBERS[ones]}"


def spell_acronym(token: str) -> str:
    """Space out an acronym so it is read letter by letter."""
    return " ".join(token)


def normalise_whitespace(text: str) -> str:
    """Collapse runs of whitespace and tidy punctuation spacing."""
    text = text.translate(_QUOTES)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,.;:!?]){2,}", r"\1", text)
    return text


def normalise_symbols(text: str) -> str:
    """Replace symbols and dashes with words, and tidy quotes."""
    # Percent needs the space handled carefully: "50%" -> "50 percent".
    text = re.sub(r"(\d)\s*%", r"\1 percent", text)
    text = text.replace("%", " percent")

    # Only mixed numbers need a conjunction: "5½" but "½ a mile".
    text = re.sub(r"(?<=\d)(?=[½⅓⅔¼¾⅛⅜⅝⅞])", " and", text)
    for symbol, spoken in _SYMBOLS:
        text = text.replace(symbol, spoken)

    # A dash between numbers is a range; anywhere else it is a pause.
    text = re.sub(r"(\d)\s*[–—-]\s*(\d)", r"\1 to \2", text)
    text = re.sub(r"\s*[–—]\s*", ", ", text)

    # "~5" means about five, but "~/path" does not.
    text = re.sub(r"~(?=\d)", "about ", text)

    # Comparison signs only when they sit between spaces or before a digit.
    text = re.sub(r"\s<\s*(?=\d)", " less than ", text)
    text = re.sub(r"\s>\s*(?=\d)", " more than ", text)
    return text


def expand_units(text: str) -> str:
    """Expand unit abbreviations that follow a number."""
    # The unit must not run into another word, and must not be an abbreviation
    # glued to something else ("1 in.5"). A sentence-final period is fine, so
    # "145 mg." still expands.
    pattern = re.compile(
        r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>"
        + "|".join(sorted(_UNITS, key=len, reverse=True))
        + r")(?!\w)(?!\.\w)",
        re.IGNORECASE,
    )

    def replace(match: re.Match[str]) -> str:
        number = match.group("num")
        singular, plural = _UNITS[match.group("unit").lower()]
        try:
            value = float(number.replace(",", ""))
        except ValueError:
            value = 2.0
        word = singular if value == 1 else plural
        return f"{number} {word}"

    return pattern.sub(replace, text)


def expand_times(text: str) -> str:
    """Turn clock times into spoken form.

    ``06:30`` becomes "six thirty", ``14:00`` becomes "two in the afternoon",
    and an explicit ``a.m.``/``p.m.`` is respected.
    """

    def replace(match: re.Match[str]) -> str:
        hour = int(match.group("h"))
        minute = int(match.group("m"))
        meridiem = (match.group("ampm") or "").replace(".", "").lower()

        if meridiem:
            spoken_hour = hour if hour else 12
            part = (
                "in the morning"
                if meridiem.startswith("a")
                else ("in the afternoon" if spoken_hour < 6 else "in the evening")
            )
        else:
            if hour == 0:
                spoken_hour, part = 12, "at night"
            elif hour < 12:
                spoken_hour, part = hour, "in the morning"
            elif hour < 18:
                spoken_hour, part = (hour - 12) or 12, "in the afternoon"
            else:
                spoken_hour, part = hour - 12, "in the evening"

        hour_word = _spell_number_under_60(spoken_hour)
        if minute == 0:
            return f"{hour_word} {part}"
        if minute < 10:
            return f"{hour_word} oh {_spell_number_under_60(minute)} {part}"
        return f"{hour_word} {_spell_number_under_60(minute)} {part}"

    # The whitespace before am/pm sits inside the optional group, so a time
    # that is not followed by a meridiem keeps the space after it.
    return re.sub(
        r"\b(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?:\s*(?P<ampm>[ap]\.?\s?m\.?))?",
        replace,
        text,
        flags=re.IGNORECASE,
    )


def expand_abbreviations(text: str) -> str:
    for pattern, spoken in _ABBREVIATIONS:
        text = re.sub(pattern, spoken, text, flags=re.IGNORECASE)
    for written, spoken in _ORDINALS.items():
        text = re.sub(rf"\b{written}\b", spoken, text, flags=re.IGNORECASE)
    return text


def expand_urls(text: str) -> str:
    """Read bare URLs and domains as words rather than punctuation soup."""

    def replace(match: re.Match[str]) -> str:
        url = match.group(0).rstrip(".,;:)")
        url = re.sub(r"^https?://", "", url)
        url = url.replace("www.", "")
        url = url.replace("/", " slash ").replace(".", " dot ")
        url = url.replace("-", " hyphen ").replace("_", " underscore ")
        return re.sub(r"\s+", " ", url).strip()

    pattern = r"\b(?:https?://\S+|(?:www\.)?[\w-]+\.(?:com|org|net|io|ai|co|edu|gov)\b\S*)"
    return re.sub(pattern, replace, text)


def spell_acronyms(text: str, *, extra_known: frozenset[str] = frozenset()) -> str:
    """Space out all-caps tokens so they are read letter by letter.

    Tokens that are ordinary words when spoken -- ``REM``, ``NASA`` -- are left
    alone, as are tokens already containing separators.
    """
    known = _KNOWN_WORD_ACRONYMS | {w.upper() for w in extra_known}

    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.upper() in known:
            return token
        return spell_acronym(token)

    return re.sub(r"\b[A-Z]{2,5}\b(?!\.)", replace, text)


# Emoji and other little pictures, which the voice would name.
_PICTURES = re.compile("[\U0001F000-\U0001FAFF\u2600-\u266c\u2670-\u27bf\ufe0f]")


def speakable(
    text: str,
    *,
    lexicon: Lexicon | None = None,
    acronyms: bool = False,
    extra_rules: tuple[Callable[[str], str], ...] = (),
) -> str:
    """Rewrite ``text`` into something worth sending to a TTS model.

    Args:
        text: A single block of prose, already stripped of Markdown syntax.
        lexicon: Pronunciation overrides, applied last so they always win.
        acronyms: Space out unknown all-caps tokens.
        extra_rules: Additional callables applied after the built-in rules.

    Returns:
        Normalised text. Empty input yields an empty string.
    """
    if not text or not text.strip():
        return ""

    text = _PICTURES.sub("", text).translate(_QUOTES)
    text = expand_urls(text)
    text = book_rules(text)
    text = normalise_symbols(text)
    text = expand_units(text)
    text = expand_abbreviations(text)
    if acronyms:
        text = spell_acronyms(text)
    for rule in extra_rules:
        text = rule(text)
    if lexicon is not None:
        text = lexicon.apply(text)
    return normalise_whitespace(text)
