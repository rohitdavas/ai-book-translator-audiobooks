"""Rules that prose needs and short scripts do not.

Applied by :func:`narrate.speech_text.speakable` before everything else:
money, clock times and roman numerals, each of which the general rules or
espeak read wrongly ("$5.50" -> "dollar five. fifty", "Chapter IV" ->
"chapter roman four").
"""

from __future__ import annotations

import re

_CURRENCY = {"$": ("dollar", "cent"), "£": ("pound", "penny"), "€": ("euro", "cent"),
             "₹": ("rupee", "paisa")}
_MINOR_PLURAL = {"cent": "cents", "penny": "pence", "paisa": "paise"}
_MONEY = re.compile(
    r"([$£€₹])\s?(\d[\d,]*)(?:\.(\d+))?(?:\s*(hundred|thousand|million|billion|trillion|"
    r"lakh|crore|bn|[mk])\b)?", re.IGNORECASE)
_SCALE = {"m": "million", "bn": "billion", "k": "thousand"}


def money(text: str) -> str:
    def replace(m: re.Match[str]) -> str:
        major, minor = _CURRENCY[m[1]]
        whole, frac, scale = m[2].rstrip(","), m[3], m[4]
        tail = "," if m[2].endswith(",") else ""
        if scale:
            scale = _SCALE.get(scale.lower(), scale)
            return f"{whole}{'.' + frac if frac else ''} {scale} {major}s"
        if frac and len(frac) != 2:
            return f"{whole}.{frac} {major}s"
        said = f"{whole} {major if whole == '1' else major + 's'}"
        if frac and int(frac):
            said += f" and {int(frac)} {minor if int(frac) == 1 else _MINOR_PLURAL[minor]}"
        return said + tail

    return _MONEY.sub(replace, text)


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty".split()


def _say(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else "")


_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)(?![:\d])(?:\s*([ap])\.?\s?m\b(\.(?=\s+(?-i:[a-z])))?)?",
                   re.IGNORECASE)


def times(text: str) -> str:
    """"7:30" -> "seven thirty"; "7:30 p.m." -> "seven thirty PM".

    Never guesses morning or evening: "John 3:16" is not a time of day.
    """
    def replace(m: re.Match[str]) -> str:
        hour, minute, half = int(m[1]), int(m[2]), m[3]
        said = _say(hour)
        if minute:
            said += f" {'oh ' if minute < 10 else ''}{_say(minute)}"
        elif not half:
            said += " o'clock" if 1 <= hour <= 12 else " hundred"
        return said + (f" {half.upper()}M" if half else "")

    return _TIME.sub(replace, text)


_ROMAN = r"(?=[IVXLC])(?:C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
_NUMBERED = re.compile(
    rf"\b((?:chapter|part|book|volume|vol\.|act|scene|section|canto|appendix|war))\s+({_ROMAN})\b",
    re.IGNORECASE)
_REIGN = re.compile(
    r"\b(Henry|Louis|George|Edward|Richard|Charles|James|William|Elizabeth|Philip|"
    rf"Frederick|Napoleon|Nicholas|Alexander|Catherine|Pius|Benedict|Leo|John Paul|John|Ramses)\s+(?![VX]\.\s+[A-Z])({_ROMAN})\b")
_REIGN_ORDINALS = ("_ First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth Eleventh "
                   "Twelfth Thirteenth Fourteenth Fifteenth Sixteenth Seventeenth "
                   "Eighteenth Nineteenth Twentieth Twenty-first Twenty-second Twenty-third").split()


def roman_value(numeral: str) -> int:
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    digits = [values[c] for c in numeral.upper()]
    return sum(-v if v < max(digits[i:]) else v for i, v in enumerate(digits))


def roman(text: str) -> str:
    def numbered(m: re.Match[str]) -> str:
        # "part i" in running text is more likely a word than a numeral.
        return f"{m[1]} {roman_value(m[2])}" if m[2].isupper() else m[0]

    def reign(m: re.Match[str]) -> str:
        value = roman_value(m[2])
        # "I" is also the pronoun ("with Henry I went"), so it is left alone.
        if value == 1 or value >= len(_REIGN_ORDINALS):
            return m[0]
        return f"{m[1]} the {_REIGN_ORDINALS[value]}"

    return _REIGN.sub(reign, _NUMBERED.sub(numbered, text))


def book_rules(text: str) -> str:
    text = re.sub(r"\b([A-Z][a-z]+) St\.(?=\s+[a-z]|\s*$|,)", r"\1 Street", text)
    return times(roman(money(text)))
