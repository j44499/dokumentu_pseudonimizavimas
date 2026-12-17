"""Masked DOCX files and the leak check (maskcore/documents.py, maskcore/boxes/extract/docxmask.py), run through
the real extraction box. Invented document: every name sits in a place a simple text replace would miss."""
import io
import re
import zipfile
from pathlib import Path
from xml.parsers import expat

import pytest

from maskcore import documents
from maskcore.boxes.extract import docxmask, extract

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
R = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
FILES = Path(__file__).parent / "files"
SECRET = ("jonas", "petrait", "rasa", "petrausk", "debesėl", "debesel", "612 345")

PARTS = {
    "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
    '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
    '<Override PartName="/docProps/thumbnail.jpeg" ContentType="image/jpeg"/></Types>',
    "_rels/.rels": f'<Relationships {R}><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/'
    'package/2006/relationships/metadata/thumbnail" Target="docProps/thumbnail.jpeg"/><Relationship Id="rId3" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
    '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" '
    'Target="docProps/app.xml"/></Relationships>',
    "docProps/core.xml": '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"><dc:title>Sutartis su Jonu Petraičiu'
    '</dc:title><dc:creator>Rasa Petrauskienė</dc:creator><cp:lastModifiedBy>Rasa Petrauskienė</cp:lastModifiedBy>'
    '<dcterms:created>2026-12-01T10:00:00Z</dcterms:created></cp:coreProperties>',
    "docProps/app.xml": '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
    '<Company>UAB Debesėlis</Company><Template>Normal.dotm</Template><ScaleCrop>false</ScaleCrop></Properties>',
    "word/document.xml": f'<w:document {W} {A}><w:body>'
    '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
    '<w:r><w:t xml:space="preserve">Sutartį pasirašė </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>Jonas </w:t></w:r>'
    '<w:r><w:t>Petraitis</w:t></w:r><w:r><w:tab/><w:t>ir kiti.</w:t></w:r></w:p>'
    '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Atstovas: Rasa Petrauskienė &amp; kt.</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
    '<w:p><w:ins w:id="1" w:author="Rasa Petrauskienė" w:date="2026-12-01T10:00:00Z"><w:r><w:t>Papildyta.</w:t></w:r></w:ins>'
    '<w:del w:id="2" w:author="Rasa Petrauskienė"><w:r><w:delText>Jonas Petraitis atsisakė.</w:delText></w:r></w:del></w:p>'
    '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> HYPERLINK "mailto:jonas@debeselis.lt" </w:instrText>'
    '</w:r><w:r><w:t>rašykite</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    '<w:p><w:r><w:t>Prieš langelį </w:t></w:r><w:r><w:pict><w:txbxContent><w:p><w:r><w:t>Debesėlis</w:t></w:r></w:p>'
    '</w:txbxContent></w:pict></w:r><w:r><w:t xml:space="preserve"> po langelio</w:t></w:r></w:p>'
    '<w:p><w:r><w:drawing><a:p><a:r><a:t>Jonas Petraitis</a:t></a:r></a:p></w:drawing></w:r></w:p>'
    '<w:sectPr><w:headerReference w:type="default" r:id="rId8" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></w:sectPr>'
    '</w:body></w:document>',
    "word/_rels/document.xml.rels": f'<Relationships {R}><Relationship Id="rId5" Type="http://schemas.openxmlformats.org/'
    'officeDocument/2006/relationships/hyperlink" Target="mailto:jonas@debeselis.lt" TargetMode="External"/>'
    '<Relationship Id="rId6" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate" '
    'Target="file:///C:/Users/jpetraitis/Templates/Laiskas.dotm" TargetMode="External"/><Relationship Id="rId7" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '<Relationship Id="rId8" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" '
    'Target="header1.xml"/><Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/comments" Target="comments.xml"/></Relationships>',
    "word/header1.xml": f'<w:hdr {W}><w:p><w:r><w:t>Tel. +370 612 34567</w:t></w:r></w:p></w:hdr>',
    "word/comments.xml": f'<w:comments {W}><w:comment w:id="0" w:author="Rasa Petrauskienė" w:initials="RP"><w:p><w:r>'
    '<w:t>Paklausti Jono Petraičio</w:t></w:r></w:p></w:comment></w:comments>',
    "word/styles.xml": f'<w:styles {W}><w:style w:styleId="Normal"/></w:styles>',
}


def make(parts=PARTS, extra=()):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in parts.items():
            z.writestr(name, xml)
        z.writestr("docProps/thumbnail.jpeg", b"\xff\xd8 thumbnail \xff\xd9")
        for name, data in extra:
            z.writestr(name, data)
    return b.getvalue()


class Fake:
    """Masks the invented names (any form) and any word with a digit; like the model, word by word."""
    NAME = re.compile(r"(?i)(jon|petrai|rasa|petrausk|debes|jpetrait)\w*")

    def spans(self, texts):
        return [[(*m.span(), "KODAS" if any(c.isdigit() for c in m[0]) else "ASMUO") for m in re.finditer(r"\w+", t)
                 if self.NAME.fullmatch(m[0]) or any(c.isdigit() for c in m[0])] for t in texts]


def unzip(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_masked_docx_keeps_nothing_and_stays_valid():
    r = documents.mask_docx(make(), Fake())
    assert r.hits == []
    out = unzip(r.data)
    for name, raw in out.items():
        low = raw.decode("utf-8", "ignore").lower()
        assert not [s for s in SECRET if s in low], name  # an independent search, not the leak check
        if name.endswith((".xml", ".rels")):
            expat.ParserCreate().Parse(raw, True)  # still well-formed
    doc = out["word/document.xml"].decode()
    assert "Sutartį pasirašė </w:t>" in doc and "[ASMUO " in doc
    assert re.search(r'<w:t xml:space="preserve">\[ASMUO \w+\]</w:t></w:r><w:r><w:t xml:space="preserve"></w:t>', doc)
    assert '<w:tab w:val="left" w:pos="720"/>' in doc and "ir kiti." in doc and " po langelio" in doc
    assert 'w:author=""' in doc and "&amp; kt." in doc
    assert out["word/styles.xml"] == PARTS["word/styles.xml"].encode()  # parts without text: untouched
    assert "docProps/thumbnail.jpeg" not in out and b"thumbnail" not in out["_rels/.rels"]
    assert b"thumbnail" not in out["[Content_Types].xml"]
    assert b"<dcterms:created>2026-12-01T10:00:00Z<" in out["docProps/core.xml"]  # dates kept as they were
    assert b"<Template>Normal.dotm</Template>" in out["docProps/app.xml"]
    rels = out["word/_rels/document.xml.rels"].decode()
    assert "mailto:[KODAS%20" in rels or "mailto:[ASMUO%20" in rels
    assert 'Target=""' in rels  # the template path on the author's disk
    assert {"Rasa Petrauskienė", "UAB Debesėlis", "RP"} <= set(r.removed)
    text, _ = extract.docx(r.data)  # our own reader reads the result
    assert "[ASMUO" in text and "Petraitis" not in text
    assert r.pictures == 0 and r.embedded == 0


def test_same_name_same_placeholder_across_files():
    a = documents.mask_docx(make(), Fake())
    b = documents.mask_docx(make(), Fake(), a.mapping)
    assert unzip(a.data)["word/document.xml"] == unzip(b.data)["word/document.xml"]


def test_leak_check_finds_split_runs_attributes_properties_and_pictures():
    data = make(extra=[("word/media/image1.jpeg", b"\xff\xd8Exif\x00Author\x00Jonas Petraitis\x00\xff\xd9")])
    hits = documents.check(data, ["Jonas Petraitis", "Rasa Petrauskienė", "UAB Debesėlis", "12", "Lt"])
    where = {(h["part"], h["value"]) for h in hits}
    assert ("word/document.xml", "Jonas Petraitis") in where  # in two runs: "Jonas " + "Petraitis"
    assert ("word/comments.xml", "Rasa Petrauskienė") in where  # the comment's author
    assert ("docProps/core.xml", "Rasa Petrauskienė") in where
    assert ("docProps/app.xml", "UAB Debesėlis") in where
    assert ("word/media/image1.jpeg", "Jonas Petraitis") in where  # a picture's metadata
    assert not {v for _, v in where} & {"12", "Lt"}  # too short to search for


def test_masked_file_with_a_picture_is_reported_and_its_text_checked():
    data = make(extra=[("word/media/image1.jpeg", b"\xff\xd8Exif\x00Jonas Petraitis\x00\xff\xd9")])
    r = documents.mask_docx(data, Fake())
    assert r.pictures == 1
    assert {"part": "word/media/image1.jpeg", "value": "Jonas Petraitis"} in r.hits or \
        any(h["part"] == "word/media/image1.jpeg" for h in r.hits)


def test_texts_and_write_agree_and_wrong_segments_are_refused():
    data = make()
    t = docxmask.texts(data)
    assert [x["part"] for x in t["texts"]][0] == "docProps/app.xml"
    whole = [[x["text"]] for x in t["texts"]]
    out, _ = docxmask.write(data, whole)  # nothing masked: only the removals
    assert unzip(out)["word/header1.xml"] == PARTS["word/header1.xml"].encode()
    bad = [list(s) for s in whole]
    bad[-1] = [bad[-1][0] + "x"]
    try:
        docxmask.write(data, bad)
    except ValueError:
        pass
    else:
        raise AssertionError("segments that do not fit were accepted")


def make_pdf(pages):
    """A PDF with one Helvetica line per entry of `pages`: (text, rotation); text "" = a page without text."""
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", None, b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    kids = []
    for text, rot in pages:
        stream = f"BT /F1 14 Tf 60 700 Td ({text}) Tj ET".encode() if text else b""
        objs.append(b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream))
        objs.append(b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Rotate %d/Contents %d 0 R"
                    b"/Resources<</Font<</F1 3 0 R>>>>>>" % (rot, len(objs)))
        kids.append(len(objs))
    objs[1] = b"<</Type/Pages/Kids[%s]/Count %d>>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)


PDF_PAGES = [("Sutarti pasirase Jonas Petraitis, tel. 861234567.", 0), ("Atstove Rasa Petrauskiene.", 90), ("", 0)]


def test_text_pdf_becomes_a_masked_docx():
    r = documents.mask_pdf(make_pdf(PDF_PAGES[:2]), Fake())
    assert r.hits == [] and r.ext == ".docx"
    text, _ = extract.docx(r.data)
    assert "Sutarti pasirase [ASMUO " in text and "[KODAS " in text and not [s for s in SECRET if s in text.lower()]
    assert unzip(r.data)["word/document.xml"].count(b'w:type="page"') == 1  # two pages
    assert not [s for s in SECRET if s in r.text.lower()]


def test_scanned_pages_need_ocr_and_are_never_passed_on():
    with pytest.raises(documents.NeedsOcr):
        documents.mask_pdf(make_pdf(PDF_PAGES), Fake())


def test_pdf_with_a_scanned_page_becomes_a_docx(monkeypatch):
    from maskcore import surya
    monkeypatch.setattr(surya, "available", lambda: True)
    monkeypatch.setattr(surya, "read", lambda data, suffix, pages=None: {3: "Skenuota: Jonas Petraitis pasirašė."})
    r = documents.mask_pdf(make_pdf(PDF_PAGES), Fake())
    assert r.ext == ".docx" and r.hits == []
    text, _ = extract.docx(r.data)
    assert "Skenuota: [ASMUO " in text and not [s for s in SECRET if s in text.lower()]
    assert unzip(r.data)["word/document.xml"].count(b'w:type="page"') == 2  # three pages
    assert r.text.count("\f") == 2


def test_photo_of_a_page_becomes_a_docx(monkeypatch):
    from maskcore import surya
    monkeypatch.setattr(surya, "available", lambda: True)
    monkeypatch.setattr(surya, "read", lambda data, suffix, pages=None: {1: "Rasa Petrauskienė, tel. 861234567"})
    r = documents.mask_file(b"\x89PNG\r\n\x1a\n....", "nuotrauka.png", Fake())
    assert r.ext == ".docx" and r.hits == [] and "[ASMUO " in r.text and "[KODAS " in r.text


def test_leak_check_reads_pdf_text():
    hits = documents.check(make_pdf(PDF_PAGES), ["Jonas Petraitis", "Rasa Petrauskiene"])
    assert {h["value"] for h in hits} == {"Jonas Petraitis", "Rasa Petrauskiene"}


def test_kind_of_reads_the_bytes_not_the_name():
    assert documents.kind_of(make(), "x.pdf") == "docx"
    assert documents.kind_of(make_pdf(PDF_PAGES), "x.docx") == "pdf"
    assert documents.kind_of(b"From: a@b.lt\nSubject: x\n\ntekstas", "laiskas.eml") is None  # emails: not taken
    assert documents.kind_of(b"<html><body>Jonas</body></html>", "puslapis.html") is None  # web pages: not taken
    assert documents.kind_of(b"\x89PNG....", "a.png") is None


class Capitals:
    """Masks every word starting with a capital letter."""
    def spans(self, texts):
        return [[(*m.span(), "ASMUO") for m in re.finditer(r"\w+", t) if m[0][0].isupper()] for t in texts]


@pytest.mark.parametrize("name", ["textedit.doc", "libreoffice.doc", "notes.doc", "baltic.rtf", "textedit.rtf"])
def test_old_word_files_become_masked_docx(name):
    data = (FILES / name).read_bytes()
    before, _ = extract.word_file(data)
    r = documents.mask_file(data, name, Capitals())
    assert r is not None and r.hits == []
    text, _ = extract.docx(r.data)  # a DOCX now, read back by our own reader
    hidden = {w for v in documents.originals(r.segments) for w in re.findall(r"\w+", v) if len(w) > 3}
    assert hidden and not [w for w in hidden if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text)]
    assert "[ASMUO " in text and len(text.split("\n")) >= 2  # paragraphs kept


def test_rewrite_shows_what_the_user_unmasked_and_keeps_the_rest_hidden():
    r = documents.mask_docx(make(), Fake())
    company = next(x[1] for s in r.segments for x in s if isinstance(x, list) and x[0].startswith("Debes"))
    again = documents.rewrite(r, {company})
    assert again.hits == []
    text, _ = extract.docx(again.data)
    assert "Debesėlis" in text and "Jonas" not in text  # shown as real text; the people stay hidden
    plain = documents.mask_text("Rašo Jonas Petraitis iš Debesėlis.".encode(), Fake())
    ph = next(x[1] for x in plain.segments[0] if isinstance(x, list) and x[0].startswith("Debes"))
    assert documents.rewrite(plain, {ph}).data.decode().endswith("iš Debesėlis.")


def test_remask_hides_what_the_user_added_everywhere_even_a_kept_word():
    r = documents.mask_text("Pareiškėja Ona rašė. PAREIŠKĖJA ir Šilo gatvė. Šilo".encode(), Fake())
    assert "Pareiškėja" in r.text  # a role word: kept by the lists
    again, mapping = documents.remask(r, [("Pareiškėja", "ASMUO"), ("Šilo", "VIETA")], r.mapping)
    assert again.hits == [] and "areišk" not in again.text.lower() and "Šilo" not in again.text
    assert again.text.count("[VIETA ") == 2 and mapping != r.mapping
    assert documents.remask(r, [], r.mapping)[0].text == r.text  # nothing added: the same as before


def test_pdf_and_text_get_the_consistency_rounds_too():
    class Once(Fake):  # hides "Jonas Petraitis" in the first sentence only, like a model that misses a repeat
        def spans(self, texts):
            return [[(m.start(), m.end(), "ASMUO") for m in re.finditer(r"Jonas Petraitis", t)][:1] for t in texts]
    r = documents.mask_text("Rašo Jonas Petraitis. Vėliau Jonas Petraitis ir JONAS PETRAITIS sutiko.".encode(), Once())
    assert "Petraitis" not in r.text and "PETRAITIS" not in r.text and r.text.count("[ASMUO ") == 3
    p = documents.mask_pdf(make_pdf([("Rašo Jonas Petraitis. Vėliau Jonas Petraitis.", 0)]), Once())
    assert "Petraitis" not in p.text


def make_adoc(*documents, signer="Kazimieras Parašauskas, a. k. 38001010007", packed=False):
    """An ADOC like the registry's: "mimetype" first (stored, or compressed as some are), the documents,
    signatures and metadata."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.lt.archyvai.adoc-2008",
                   zipfile.ZIP_DEFLATED if packed else zipfile.ZIP_STORED)
        for name, data in documents:
            z.writestr(name, data, zipfile.ZIP_DEFLATED)
        z.writestr("META-INF/signatures0.xml", f"<Signature><Signer>{signer}</Signer></Signature>")
        z.writestr("metadata/signableMetadata.xml", f"<Metadata><Author>{signer}</Author></Metadata>")
    return buf.getvalue()


def test_adoc_is_recognised_by_its_contents():
    assert documents.kind_of(make_adoc(("Nutarimas.pdf", make_pdf(PDF_PAGES[:2]))), "x.zip") == "adoc"
    assert documents.kind_of(make_adoc(("Nutarimas.pdf", b"")), "") == "adoc"
    assert documents.kind_of(make_adoc(("Nutarimas.pdf", b""), packed=True), "") == "adoc"  # compressed "mimetype"
    assert documents.kind_of(make_adoc(("Nutarimas.pdf", b""))[:40], "") is None  # cut short: no crash
    streamed = io.BytesIO()  # written as a stream: sizes after the data (flag bit 3), as some signing tools do
    with zipfile.ZipFile(_Unseekable(streamed), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.lt.archyvai.adoc-2008")
        z.writestr("Nutarimas.pdf", make_pdf(PDF_PAGES[:1]))
    data = streamed.getvalue()
    assert int.from_bytes(data[6:8], "little") & 8 and documents.kind_of(data, "") == "adoc"


class _Unseekable(io.RawIOBase):
    def __init__(self, target):
        self.target = target

    def writable(self):
        return True

    def write(self, b):
        return self.target.write(b)

    def flush(self):
        pass


def test_adoc_becomes_its_pdf_masked_without_the_signatures():
    r = documents.mask_file(make_adoc(("Nutarimas.pdf", make_pdf(PDF_PAGES[:2])), packed=True), "nutarimas.adoc", Fake())
    assert r.ext == ".docx" and r.hits == []
    text, _ = extract.docx(r.data)
    assert "Sutarti pasirase [ASMUO " in text and "[KODAS " in text and not [s for s in SECRET if s in text.lower()]
    assert "Parašausk" not in r.text and "38001010007" not in r.text  # the signatures are never read
    assert not [v for v in r.mapping.values() if "Parašausk" in v]


def test_adoc_with_several_documents_or_no_pdf_is_refused():
    from maskcore import sandbox
    two = make_adoc(("a.pdf", make_pdf(PDF_PAGES[:1])), ("b.pdf", make_pdf(PDF_PAGES[:1])))
    other = make_adoc(("a.docx", b"PK..."))
    for data in (two, other):
        with pytest.raises(sandbox.ExtractionError):
            documents.mask_file(data, "x.adoc", Fake())


def test_adoc_with_a_scan_needs_ocr():
    with pytest.raises(documents.NeedsOcr):
        documents.mask_file(make_adoc(("Nutarimas.pdf", make_pdf(PDF_PAGES))), "x.adoc", Fake(), use_ocr=False)
