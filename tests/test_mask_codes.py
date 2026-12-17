"""The code patterns of the masking box (maskcore/boxes/mask/detect.py, CODE_PATTERNS): the cases each was written
for, and the cases it must leave alone. Add the case that made you change a pattern, with its date."""
import pytest

from maskcore.boxes.mask import detect as d


def hidden(t):
    return sorted(t[a:b] for a, b in d.codes(t))


@pytest.mark.parametrize("text, words", [
    # phones
    ("tel. +370 612 34567.", ["34567", "370", "612"]),
    ("skambinkite 8 612 34567", ["34567", "612", "8"]),
    ("tel. +48 22 123 45 67", ["123", "22", "45", "48", "67"]),
    # bank accounts
    ("sąskaita LT12 7300 0101 2345 6789", ["0101", "2345", "6789", "7300", "LT12"]),
    # car plates
    ("automobilis ABC 123 stovėjo", ["123", "ABC"]),
    # letters, digits and more parts after a separator
    ("Nr. AB 12 345", ["12", "345", "AB"]),
    ("kodas KL 123/456 yra", ["123", "456", "KL"]),
    ("AB 12-345 ir", ["12", "345", "AB"]),
    # a short code after its label
    ("Nr. SF 0012 išrašyta", ["0012", "SF"]),
    ("bylos nr. e2A-123-456/2026", ["123", "2026", "456", "e2A"]),
    # tokens that mix digits with letters or signs
    ("užsakymas B012345 ir INFO-B012345", ["B012345", "B012345", "INFO"]),
    ("rašykite jonas@pastas.lt", ["jonas", "lt", "pastas"]),
])
def test_codes_are_found(text, words):
    assert hidden(text) == words


@pytest.mark.parametrize("text, kept", [
    # 2026-12-17, a claim letter: "tiek" was taken into the invoice number (a placeholder of its own)
    ("įskaitant sąskaitą\nABC0123456 tiek, kiek ji apima", "tiek"),
    # the same pattern took the next word after "UAB 12"
    ("UAB 12 darbuotojų", "darbuotojų"),
    # dates and amounts stay
    ("2026-10-30 sumokėta 30,25 EUR", "2026-10-30"),
    ("sumokėta 1 846,20 Eur", "846,20"),
])
def test_ordinary_words_dates_and_amounts_stay(text, kept):
    assert kept not in hidden(text)
