"""Dates in Lithuanian documents: the rules (decided 2026-12-17, user: "a clear rule set specific for dates").

Dates stay visible: they say when things happened, which an AI needs, and they do not say who. A date the rules
below find is never hidden, even where the model marks it (it sometimes calls a year an IDNUM, or "2026 m" a code).

Exceptions, in this order:
- Birth dates are hidden (type DATA): they identify a person (decided 2026-12-03; maskcore.mask.with_dates).
- What the user hides in the review (select and M) is hidden: the user decides.

Every rule lists the cases it was written for; tests/test_dates.py checks all of them. Add the case that made you
change a rule, with its date.

    D1  year first      2025-06-16 · 2026.11.19 · 2026/11/19 · 2026 -11-19 · 2026-11
    D2  day first       19.11.2026 · 19-11-2026 · 19/11/2026
    D3  written out     2026 m. kovo 3 d. · 2026 m. kovo mėn. 3 d. · 2026 m. lapkritį · 2026 m. kovo mėn.
    D4  month and day   kovo 3 d. · kovo 3-iąją   (not a street: "Kovo 11-osios g. 37" stays an address)
    D5  year            2026 m. · 2026 metais · 2026-ųjų · 2026-aisiais
    D6  ranges          2026-05-04–05 · 2026-05-04–06-07 · 2026-11-30 - 2026-12-29 (a date, a dash, the end)
    D7  times           9 val. 30 min. · 13 val. · 8:23 val. · 09:15:30 · [14:02]
                        (not after a code: "mašiną KBV 4:21" is a car plate, regression set c-hard-dev, 2026-12-17)

Found on 2026-12-17 in an official decision: a written-out date like "2026 m. kovo mėn. 3 d." had "2026 m" hidden as a
code, and a range like "2026-05-04–05" had its end hidden; neither was covered (only D1 and D2 were).

The masking box keeps its own copy of D1 and D2 (boxes/mask/main.py, DATES: it cannot import this module); a test
checks that every D1 and D2 example is found there too.
"""
import re

# Months by their stem: every case (lapkričio, lapkritį, lapkritis, lapkrityje ...).
MONTH = r"(?:sausi|sausį|saus|vasari|vasar|kov|baland|geguž|biržel|liep|rugpjū|rugsėj|spal|lapkri|gruod)\w*"
_SEP = r"\s?[-–./]\s?"
_Y = r"(?:19|20)\d{2}"
_M = r"(?:0?[1-9]|1[0-2])"
_D = r"(?:0?[1-9]|[12]\d|3[01])"
_YMD = rf"{_Y}{_SEP}{_M}(?:{_SEP}{_D})?"
_DMY = rf"{_D}{_SEP}{_M}{_SEP}{_Y}"

RULES = {
    "D1": rf"(?<![\w-]){_YMD}(?!\d)",
    "D2": rf"(?<![\w-]){_DMY}(?!\d)",
    "D3": rf"(?<!\d){_Y}\s*m\.?\s*{MONTH}(?:\s*mėn\.?)?(?:\s*{_D}\s*(?:d\.|-?[ąoi]\w*)?)?",
    "D4": rf"(?<!\w){MONTH}\s*(?:mėn\.?\s*)?{_D}\s*(?:d\.|-?[ąoi]\w*(?!\w))(?!\s*(?:g\.|gatv|al\.|alėj|pr\.|prospekt|aikšt))",
    "D5": rf"(?<!\d){_Y}\s*(?:m\.|metų|metais|metus|metai|-?(?:ųjų|aisiais|ieji|uosius|ais))(?!\w)",
    "D6": rf"(?<![\w-]){_YMD}\s?[-–]\s?(?:{_YMD}|{_M}{_SEP}{_D}|{_D})(?!\d)",
    "D7": r"(?<!\d)(?:[01]?\d|2[0-3])\s*val\.(?:\s*[0-5]\d\s*min\.?)?"
          r"|(?<![\d:])(?<!(?-i:[A-ZĄČĘĖĮŠŲŪŽ]{2}) )(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*val\.?)?(?![\d:])",
}
FOUND = re.compile("|".join(f"(?:{p})" for p in RULES.values()), re.I)


def spans(text):
    """(start, end) of every date and time the rules find, overlapping ones merged."""
    out = []
    for a, b in sorted((m.start(), m.end()) for p in RULES.values() for m in re.finditer(p, text, re.I)):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def outside(text, masked):
    """The masked spans with every word that lies in a date left out (a span may lose part of itself:
    "09:15:30 GMT" keeps "GMT")."""
    ds = spans(text)
    if not ds:
        return list(masked)
    out = []
    for s in masked:
        a, b = s[0], s[1]
        if not any(x < b and a < y for x, y in ds):
            out.append(s)
            continue
        for m in re.finditer(r"\w+", text[a:b]):
            wa, wb = a + m.start(), a + m.end()
            if not any(x <= wa and wb <= y for x, y in ds):
                out.append((wa, wb, *s[2:]))
    return out
