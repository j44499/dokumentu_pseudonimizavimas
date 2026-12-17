"""The masking box's rules (maskcore/boxes/mask/detect.py) with a fake model: no PyTorch needed."""
from maskcore.boxes.mask import detect as d
from maskcore.boxes.mask import main


def masked(t, names=()):
    """As the box does it: dates kept out of addresses and never masked."""
    def ner(text):  # the fake model: marks the given words as persons
        return [(i, i + len(n), "PER") for n in names for i in [text.find(n)] if i >= 0]
    found = main.not_in_dates(t, d.found(t, main.without_dates(d.address), ner))
    return sorted(t[a:b] for a, b in found)


def test_codes_phones_and_mail_are_masked():
    t = "Rašykite jonas@pavyzdys.lt arba skambinkite +370 612 34567, sąskaitos nr. SF-12345."
    got = masked(t)
    assert {"jonas", "pavyzdys", "lt", "370", "612", "34567", "SF", "12345"} <= set(got)
    assert "Rašykite" not in got


def test_address_beside_street_and_company_form():
    got = masked("Biuras: UAB Debesėlis, Gedimino pr. 5-12, Vilnius.")
    assert {"Debesėlis", "Gedimino", "pr", "5", "12"} <= set(got)


def test_safe_words_stay_even_if_the_model_marks_them():
    t = "Laba diena, Tomai, mokėjimas 2025-06-16, 150 EUR."
    got = masked(t, names=("Laba", "Tomai", "EUR"))
    assert "Tomai" in got and "Laba" not in got and "EUR" not in got
    assert not {"2026", "11", "19", "150", "mokėjimas"} & set(got)


def test_retitled_copy_is_read_too():
    seen = []
    d.found("SKAMBINO JONAS", ner=lambda text: seen.append(text) or [])
    assert seen == ["SKAMBINO JONAS", "Skambino Jonas"]
