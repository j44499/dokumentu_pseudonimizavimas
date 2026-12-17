import io
import stat
import zipfile
from email.message import EmailMessage

import pytest

from maskcore import sandbox
from maskcore.boxes.extract import extract


def eml(mid, subject="Sutartis", body="Labas", refs=(), att=(), date="Mon, 02 Nov 2026 10:00:00 +0200"):
    m = EmailMessage()
    m["From"], m["To"] = "Jonas Žukas <jonas@example.lt>", "info@example.lt"
    m["Subject"], m["Date"], m["Message-ID"] = subject, date, f"<{mid}>"
    if refs:
        m["References"] = " ".join(f"<{r}>" for r in refs)
    m.set_content(body)
    for name, data in att:
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return m.as_bytes()


def make_docx(xml=None, text="Pristatymo terminas"):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xml = xml or f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return b.getvalue()


def make_pdf(text="Invoice 4471"):
    stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode() if text else b""
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (i, o)
    x = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x






































def test_docx_bomb_and_entities(monkeypatch):
    assert extract.file_text(make_docx('<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'), "a.docx")[1] == "failed"
    monkeypatch.setattr(extract, "MAX_XML", 1000)
    assert extract.file_text(make_docx("<x>" + "a" * 100000 + "</x>"), "a.docx")[1] == "failed"




def test_truncation_is_reported(monkeypatch):
    monkeypatch.setattr(extract, "MAX_TEXT", 10)
    assert extract.file_text(b"a" * 50, "a.txt") == ("a" * 10, "truncated")




def test_worker_timeout():
    with pytest.raises(sandbox.ExtractionError):
        sandbox.run("email", eml("a@x"), timeout=0.001)






def test_nested_email_does_not_leak_into_outer_body():
    inner = eml("in@x", body="vidinis tekstas", att=[("i.pdf", make_pdf())])
    d = extract.email(eml("o@x", body="isorinis", att=[("fwd.eml", inner)]))
    assert d["text"] == "isorinis" and d["message_id"] == "o@x"
    assert [a["filename"] for a in d["attachments"]] == ["fwd.eml", "fwd.eml > i.pdf"]
    assert "vidinis tekstas" in d["attachments"][0]["text"]
    assert "isorinis" not in d["attachments"][0]["text"]










# .doc files: whatever Word version wrote them, recognised by content. The files in tests/files hold invented
# text and were made with macOS TextEdit (textutil) and LibreOffice.
FILES = __import__("pathlib").Path(__file__).parent / "files"
LT = "Pareiškėja Eglė Žąsinaitė, gyv. Gedimino pr. 11-19, Vilnius, prašo panaikinti 2025-03-14 nutarimą."


@pytest.mark.parametrize("name", ["textedit.doc", "libreoffice.doc"])
def test_word97_doc(name):
    text, status = extract.file_text((FILES / name).read_bytes(), "a.doc")
    assert status == "ok"
    assert text.splitlines()[:3] == ["Skundas dėl nutarimo", LT, "Ąčęėįšųūž ĄČĘĖĮŠŲŪŽ — „kabutės“ ir 25 % suma 1 234,56 EUR."]
    assert "Data\tSuma\n2025-04-02\t100 EUR\nPlain ASCII line only." in text  # table rows stay rows


def test_word97_parts_fields_and_8bit_text():
    text, _ = extract.file_text((FILES / "notes.doc").read_bytes(), "a.doc")
    assert text.startswith("Pagrindinis tekstas su išnaša, toliau tekstas.\nAntra pastraipa.")
    assert "[footnotes]\nIšnašos tekstas apie Joną." in text and "[headers]\nAntraštė UAB Pavyzdys" in text
    assert extract.file_text((FILES / "field.doc").read_bytes(), "a.doc")[0] == "Žr. teisės aktą ir puslapį.\nAntra pastraipa."
    assert extract.file_text((FILES / "ascii.doc").read_bytes(), "a.doc") == ("ASCII only text. Second sentence.", "ok")


def test_doc_by_content_not_extension():
    docx = (FILES / "textedit.docx").read_bytes()
    rtf = (FILES / "textedit.rtf").read_bytes()
    html = ("<html><body><p>" + LT + "</p></body></html>").encode()
    for data in (docx, rtf, html):
        text, status = extract.file_text(data, "a.doc")
        assert status == "ok" and LT in text, data[:20]
    word = (FILES / "textedit.doc").read_bytes()
    assert LT in extract.file_text(word, "a.docx")[0]   # a .doc renamed .docx
    assert LT in extract.file_text(word, "laiskas", "application/msword")[0]


def test_rtf_code_pages_unicode_and_skipped_parts():
    text, status = extract.file_text((FILES / "baltic.rtf").read_bytes(), "a.rtf")
    assert (text, status) == ("Ąčęėįšųūž sutartis\ncafé Žemaitija nuoroda", "ok")  # author in \info and field code left out


def test_bad_doc_files():
    word = (FILES / "libreoffice.doc").read_bytes()
    assert extract.file_text(word[:3000], "a.doc") == ("", "failed")
    assert extract.file_text(b"\x00" * 3000, "a.doc") == ("", "unsupported")
    assert extract.file_text(b"x" * 3000, "a.doc") == ("", "unsupported")
    assert sandbox.run("file", word, "a.doc")["status"] == "ok"  # read in the worker process



@pytest.mark.parametrize("name", ["empty-cells-textedit.doc", "empty-cells-libreoffice.doc"])
def test_word97_table_rows_with_empty_cells(name):
    # Row ends come from the paragraph formatting (sprmPFTtp), so empty cells never break a row.
    text, _ = extract.file_text((FILES / name).read_bytes(), "a.doc")
    assert text == "Prieš lentelę.\nVardas\t\t\tSuma\n\t\t\t\nJonas\t\t5\t\nPo lentelės."


def test_word97_without_readable_formatting_keeps_all_text(monkeypatch):
    monkeypatch.setattr(extract, "_row_end_runs", lambda *a: (_ for _ in ()).throw(ValueError("x")))
    text, status = extract.file_text((FILES / "empty-cells-libreoffice.doc").read_bytes(), "a.doc")
    assert status == "ok" and all(w in text for w in ("Prieš lentelę.", "Vardas", "Suma", "Jonas", "5", "Po lentelės."))












