"""Unmask (maskcore/unmask.py): an AI's text or DOCX with placeholders gets the real values back from the map."""
import io
import zipfile

import pytest

from maskcore import documents, unmask
from maskcore.boxes.extract import extract

from test_documents import Fake, make


def a_map():
    m = unmask.new_map()
    r = documents.mask_text("Jonas Petraitis rašė. Jono Petraičio telefonas 861234567. Jonas Petraitis.".encode(),
                            Fake())
    return unmask.add(m, r), r


def test_text_gets_its_values_back_and_several_forms_are_reported():
    m, r = a_map()
    person = next(x[1] for x in r.segments[0] if isinstance(x, list) and x[1].startswith("[ASMUO"))
    phone = next(x[1] for x in r.segments[0] if isinstance(x, list) and x[1].startswith("[KODAS"))
    answer = f"Sutartį pasirašė {person}, jo telefonas {phone[1:-1]}. Ir {person.lower()}."
    text, rep = unmask.unmask_text(answer, m)
    assert text == "Sutartį pasirašė Jonas Petraitis, jo telefonas 861234567. Ir Jonas Petraitis."
    assert rep.replaced == 3 and rep.unknown == []
    assert rep.forms == {person: ["Jonas Petraitis", "Jono Petraičio"]}  # the most frequent first


def test_unknown_placeholders_are_reported_and_ordinary_words_left_alone():
    m, _ = a_map()
    text, rep = unmask.unmask_text("[ASMUO zzz] ir ASMUO bcd, o ne Asmuo.", m)
    assert text == "[ASMUO zzz] ir ASMUO bcd, o ne Asmuo."
    assert rep.unknown == ["[ASMUO zzz]"] and rep.replaced == 0


def test_map_file_round_trip_and_refuses_other_json():
    m, _ = a_map()
    assert unmask.loads(unmask.dumps(m)) == m
    with pytest.raises(ValueError):
        unmask.loads('{"version": 1, "forms": {"Jonas": {}}}')


def test_masked_docx_comes_back_unmasked():
    m = unmask.new_map()
    r = documents.mask_docx(make(), Fake())
    unmask.add(m, r)
    out, rep = unmask.unmask_docx(r.data, m)
    assert rep.unknown == [] and rep.replaced > 5
    text, _ = extract.docx(out)
    assert "Jonas Petraitis" in text and "[ASMUO" not in text
    with zipfile.ZipFile(io.BytesIO(out)) as z:  # still a DOCX
        assert "word/document.xml" in z.namelist()


def test_each_place_can_get_its_own_form():
    m, r = a_map()
    person = next(x[1] for x in r.segments[0] if isinstance(x, list) and x[1].startswith("[ASMUO"))
    answer = f"Skambino {person}. Laukiame {person} atsakymo."
    text, rep = unmask.unmask_text(answer, m)
    assert [p["text"] for p in rep.places] == ["Jonas Petraitis", "Jonas Petraitis"]
    assert rep.places[1]["forms"] == ["Jonas Petraitis", "Jono Petraičio"]
    text, _ = unmask.unmask_text(answer, m, {1: "Jono Petraičio"})  # the user's pick for the second place
    assert text == "Skambino Jonas Petraitis. Laukiame Jono Petraičio atsakymo."


def test_docx_places_and_choices():
    m = unmask.new_map()
    r = documents.mask_docx(make(), Fake())
    unmask.add(m, r)
    _, rep = unmask.unmask_docx(r.data, m)
    k = next(i for i, p in enumerate(rep.places) if len(p["forms"]) > 1)
    out, _ = unmask.unmask_docx(r.data, m, {k: "Savas tekstas"})
    with zipfile.ZipFile(io.BytesIO(out)) as z:  # the place may be in any part (the title is in docProps)
        assert sum(z.read(n).count("Savas tekstas".encode()) for n in z.namelist()) == 1
