"""The date rules (maskcore/dates.py): every case each rule was written for stays visible; what is not a date is
left to the masking; birth dates and the user's own masks are still hidden."""
import re

import pytest

from maskcore import dates, mask
from maskcore.boxes.mask import main as box

CASES = {
    "D1": ["2025-06-16", "2026.11.19", "2026/11/19", "2026 -11-19", "2026-11"],
    "D2": ["19.11.2026", "19-11-2026", "19/11/2026"],
    "D3": ["2026 m. kovo 3 d.", "2026 m. kovo mėn. 3 d.", "2026 m. lapkritį", "2026 m. kovo mėn."],
    "D4": ["kovo 3 d.", "kovo 3-iąją"],
    "D5": ["2026 m.", "2026 metais", "2026-ųjų", "2026-aisiais"],
    "D6": ["2026-05-04–05", "2026-05-04–06-07", "2026-11-30 - 2026-12-29"],
    "D7": ["9 val. 30 min.", "13 val.", "8:23 val.", "09:15:30", "[14:02]"],
}


@pytest.mark.parametrize("rule, case", [(r, c) for r, cs in CASES.items() for c in cs])
def test_every_case_is_a_whole_date(rule, case):
    t = f"Įvyko {case} Vilniuje."
    core = case.strip("[]")  # "[14:02]": the time inside the brackets
    start = 6 + case.index(core)
    assert (start, start + len(core)) in dates.spans(t), (rule, dates.spans(t))


@pytest.mark.parametrize("text", [
    "prie Kovo 11-osios g. 37",       # a street named after a date: an address
    "Vasario 16-osios gatvė 5",
    "kodas 123456789",                # codes, phones, accounts, case numbers
    "tel. +370 612 34567",
    "LT12 7300 0101 2345 6789",
    "byla eA-123-456/2025",
    "ABC-DEF_N-123-2026",
    "suma 1 846,20 Eur",
    "o mašiną KBV 4:21 pasiimk",      # a car plate written like a time (regression set c-hard-dev, 2026-12-17)
])
def test_not_dates(text):
    hidden = [text[a:b] for a, b in dates.spans(text)]
    assert not [h for h in hidden if re.search(r"\d", h) and h not in ("2025",)], hidden


def test_found_in_an_official_decision_2026_12_17():
    t = "Data ir registracijos Nr. 2026 m. kovo mėn. 3 d. 9 val. 30 min. darbo sutartis 2026-05-04–05 galiojo"
    every = [(m.start(), m.end(), "KODAS") for m in re.finditer(r"\w+", t)]  # a model that hides every word
    left = {t[a:b] for a, b, _ in dates.outside(t, every)}
    assert not left & {"2026", "m", "kovo", "mėn", "3", "d", "9", "val", "30", "min", "05", "04"}
    assert "Data" in left and "darbo" in left  # the rest is the masking's business


def test_birth_dates_and_the_users_own_masks_are_still_hidden():
    t = "Jonas Petraitis, gim. 1985-01-09, pasirašė 2025-06-16."
    name = (0, 15, "ASMUO")
    segs, _ = mask.apply([t], [[name, (22, 32, "KODAS"), (42, 52, "KODAS")]])
    out = "".join(x if isinstance(x, str) else x[1] for x in segs[0])
    assert "1985-01-09" not in out and "[DATA " in out  # a birth date
    assert "2025-06-16" in out                         # any other date stays
    segs, _ = mask.apply([t], [[name]], forced=[[(42, 52, "KITA")]])
    assert "2025-06-16" not in "".join(x if isinstance(x, str) else x[1] for x in segs[0])  # the user hid it


def test_the_masking_box_knows_the_numeric_dates_too():
    for case in CASES["D1"] + CASES["D2"]:
        assert re.search(box.DATES, f"x {case} y"), case
