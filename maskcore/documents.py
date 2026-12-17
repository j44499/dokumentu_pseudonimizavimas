"""Masked documents: the user's file in, the same file out with placeholders, the map, and a leak check.

    mask_docx(data, masker, mapping=None) -> Result   the same DOCX, text replaced in place
    mask_pdf(data, masker, mapping=None) -> Result    the masked text as a plain DOCX (text read with pdfium;
                                                      scanned pages: Surya)
    mask_text(data, masker, mapping=None)             plain text
    mask_old_word(data, masker, mapping=None)         .doc and .rtf: the masked text as a new, plain DOCX
    mask_image(data, masker, mapping=None)            scans (PNG, JPEG, TIFF): Surya's text, masked, as a plain DOCX
    mask_file(data, filename, masker, mapping=None)   any of these, by what the file is (None: not supported)
    rewrite(result, shown)                            the same file again with some placeholders shown as real
                                                      text (the user's review), without running the model again
    remask(result, added, mapping)                    the same file with phrases the user marked hidden too
                                                      (wherever written the same way or in capitals)
Result.ext says what the masked file is (".docx" for a PDF, a scan or an old Word file).

The file is read and written only inside the extraction box (maskcore/boxes/extract/docxmask.py); this process
handles text and placeholders only. The leak check runs on every result: `hits` lists every original value still
found in the masked file (text, attributes, properties, files inside it). A program must not save a result with
hits, and must show where they are.
"""
import base64
import dataclasses
import json
import re
from dataclasses import dataclass, field

from maskcore import mask, sandbox, surya


ROUNDS = 4  # consistency rounds: hiding more can join words into new hidden units with visible copies


@dataclass
class Result:
    data: bytes                      # the masked file
    mapping: dict                    # {entity: placeholder}, extended; give it back for the next file of the batch
    segments: list                   # per text: plain strings and [original, placeholder]
    hits: list                       # [{"part", "value"}]: original values still in the file; empty = passed
    removed: list = field(default_factory=list)  # values removed outright (authors, company, file paths)
    pictures: int = 0                # pictures in the file: not read, may show text
    embedded: int = 0                # files embedded in it (spreadsheets of charts ...): searched, not masked
    text: str = ""                   # the masked text (pages separated by a form feed)
    ext: str = ""                    # what the masked file is: ".docx" or ".txt"
    source: bytes = b""              # the user's file (DOCX: rewrite() edits it again)
    route: str = ""                  # how it was written: "docx" (in place), "plain" (new DOCX), "text"
    parts: list = field(default_factory=list)  # per text: where it is ("word/document.xml", "page 2" ...)
    spans: list = field(default_factory=list)  # per text: what the model (and consistency) found: remask() reuses it


class NeedsOcr(Exception):
    """A scan, and Surya is not installed: it cannot be masked (it is never passed on as it is)."""


def _box(kind, payload, run):
    out = run(kind, payload)
    if not isinstance(out, dict):
        raise sandbox.ExtractionError("extraction worker returned invalid data")
    return out


def _b64(data):
    return base64.b64encode(data).decode()


def originals(segments, removed=()):
    """Every original value hidden in these segments, plus the removed ones: what the leak check looks for."""
    return sorted({x[0] for segs in segments for x in segs if isinstance(x, list)} | set(removed))


def mask_docx(data, masker, mapping=None, run=sandbox.run):
    """Masks a DOCX. `masker` gives spans (maskcore.mask.Masker, or a fake in tests); `run` starts the box."""
    t = _box("docx-texts", data, run)
    texts = [x["text"] for x in t["texts"]]
    if not all(isinstance(x, str) for x in texts):
        raise sandbox.ExtractionError("extraction worker returned invalid data")
    spans = masker.spans(texts) if texts else []
    start = dict(mapping or {})
    for attempt in range(1, ROUNDS + 1):
        segs, mapping = mask.apply(texts, spans, start)
        for text, s in zip(texts, segs):
            if "".join(x if isinstance(x, str) else x[0] for x in s) != text:
                raise ValueError("masking changed the text")
        w = _box("docx-write", json.dumps({"file": _b64(data), "segments": segs}).encode(), run)
        out, removed = base64.b64decode(w["file"]), list(w["removed"])
        hits = check(out, originals(segs, removed), run)
        more = everywhere(texts, segs, {h["value"] for h in hits})
        if attempt == ROUNDS or not any(more):
            break
        spans = [list(a) + b for a, b in zip(spans, more)]  # next round: hidden wherever it occurs
    return Result(out, mapping, segs, hits, removed, int(t["pictures"]), int(t["embedded"]), ext=".docx",
                  source=data, route="docx", parts=[x["part"] for x in t["texts"]], spans=spans)


def everywhere(texts, segments, values):
    """Consistency: spans for every place in the texts where a value hidden elsewhere is still visible, written
    the same way or in capitals, typed as it was hidden. A name the model hid in one sentence and missed in the
    next is a leak. Other spellings ("darbo" where "Darbo" was hidden in a name) are left to the user: the leak
    check still reports them, and hiding them all would hide ordinary words."""
    typed = {}
    for segs in segments:
        for x in segs:
            if isinstance(x, list) and x[0] in values and re.search(r"[A-ZĄČĘĖĮŠŲŪŽ\d]", x[0]):
                typed.setdefault(x[0], x[1][1:].split(" ")[0])
    pats = [(re.compile(r"(?<!\w)(?:" + "|".join(r"\s+".join(map(re.escape, w.split())) for w in {v, v.upper()})
                         + r")(?!\w)"), typ) for v, typ in typed.items()]
    return [[(m.start(), m.end(), typ) for pat, typ in pats for m in pat.finditer(text)] for text in texts]


def mask_pdf(data, masker, mapping=None, run=sandbox.run, box=None, use_ocr=True, command="texts"):
    """A PDF: the text of each page read with pdfium in the PDF box, pages without text (scans) and poor text
    layers read by Surya, all masked and saved as a plain DOCX, a page break between pages. Without Surya, a page
    without text raises NeedsOcr (a poor text layer is then kept as it is). command="adoc": `data` is an ADOC, the
    PDF in it is read (OCR, if needed, then reads the container: not supported, NeedsOcr instead)."""
    from maskcore.shared import ocr
    box = box or (lambda args, payload: sandbox.run_box("pdf", args, payload))
    pages = box([command], data).get("pages")
    if not (isinstance(pages, list) and all(isinstance(p, str) for p in pages)):
        raise sandbox.ExtractionError("PDF worker returned invalid data")
    empty = [i + 1 for i, p in enumerate(pages) if not p.strip()]
    poor = [i + 1 for i, p in enumerate(pages) if p.strip() and ocr.needs_ocr(p)]
    if use_ocr and command == "texts" and surya.available() and (empty or poor):
        read = surya.read(data, ".pdf", (empty + poor)[:ocr.MAX_PAGES])
        pages = [read[i + 1] if isinstance(read.get(i + 1), str) and read[i + 1].strip() else p
                 for i, p in enumerate(pages)]
    elif empty:
        raise NeedsOcr("skenuotiems puslapiams reikia OCR (Surya)")
    return _as_docx(pages or [""], masker, mapping, run)


def _as_docx(pages, masker, mapping, run, pictures=0):
    """Page texts masked together and saved as a plain DOCX, a page break between pages."""
    segs, mapping, spans = _texts(pages, masker, mapping)
    text = "\f".join(_masked(s) for s in segs)
    out = plain_docx(text)
    return Result(out, mapping, segs, check(out, originals(segs), run), pictures=pictures, text=text, ext=".docx",
                  route="plain", parts=[f"page {i + 1}" for i in range(len(pages))], spans=spans)


def mask_image(data, masker, mapping=None, run=sandbox.run, suffix=".png", use_ocr=True):
    """A scan or photo of a page: Surya reads it (about 90 s a page), the text is masked and saved as a DOCX."""
    if not (use_ocr and surya.available()):
        raise NeedsOcr("skenuotiems dokumentams reikia OCR (Surya)")
    read = surya.read(data, suffix)
    return _as_docx([read[n] for n in sorted(read)] or [""], masker, mapping, run, pictures=1)


def rewrite(result, shown, run=sandbox.run, leak_check=True):
    """The result again, with the placeholders in `shown` put back as their original text (false masks the user
    removed in the review); the leak check runs again on what is still hidden (unless leak_check=False)."""
    shown = set(shown)
    return _written(result, [[x[0] if isinstance(x, list) and x[1] in shown else x for x in s] for s in result.segments],
                    run, leak_check)


def remask(result, added, mapping, run=sandbox.run):
    """The result with the user's phrases hidden too: `added` is [(phrase, type)], each hidden wherever it is written
    the same way or in capitals, even if a keep list would keep it. Returns (result, mapping)."""
    texts = ["".join(x if isinstance(x, str) else x[0] for x in s) for s in result.segments]
    pats = [(re.compile(r"(?<!\w)(?:" + "|".join(r"\s+".join(map(re.escape, w.split())) for w in {p, p.upper()})
                        + r")(?!\w)"), typ) for p, typ in added if p.strip()]
    forced = [[(m.start(), m.end(), typ) for pat, typ in pats for m in pat.finditer(t)] for t in texts]
    segs, mapping = mask.apply(texts, result.spans or [[] for _ in texts], mapping, forced)
    return dataclasses.replace(_written(result, segs, run), mapping=mapping), mapping


def _written(result, segs, run, leak_check=True):
    """The result's file written again from these segments (by its route), and the leak check on it."""
    removed = []
    if result.route == "docx":
        w = _box("docx-write", json.dumps({"file": _b64(result.source), "segments": segs}).encode(), run)
        out, removed = base64.b64decode(w["file"]), list(w["removed"])
    elif result.route == "plain":
        out = plain_docx("\f".join(_masked(x) for x in segs))
    elif result.route == "text":
        out = _masked(segs[0]).encode("utf-8")
    else:
        raise ValueError("unknown route")
    text = "\f".join(_masked(x) for x in segs)
    return dataclasses.replace(result, data=out, segments=segs,
                               hits=check(out, originals(segs, removed), run) if leak_check else [],
                               removed=removed or result.removed, text=text)


def check(data, values, run=sandbox.run):
    """The leak check alone: [{"part", "value"}] for each value still found in the file."""
    job = {"file": _b64(data), "values": list(values)}
    return list(_box("leaks", json.dumps(job).encode(), run)["hits"])


def _masked(segs):
    return "".join(x if isinstance(x, str) else x[1] for x in segs)


def _visible(texts, segments):
    """Spans where a value hidden somewhere is still visible (written the same way or in capitals)."""
    out = []
    for text, segs, more in zip(texts, segments, everywhere(texts, segments, set(originals(segments)))):
        hidden, pos = [], 0
        for x in segs:
            n = len(x if isinstance(x, str) else x[0])
            if not isinstance(x, str):
                hidden.append((pos, pos + n))
            pos += n
        out.append([m for m in more if not any(a <= m[0] and m[1] <= b for a, b in hidden)])
    return out


def _consistent(texts, spans, mapping):
    """mask.apply, then the consistency rounds from the texts themselves (as mask_docx does from its file): a value
    hidden once is hidden wherever it is written the same way or in capitals (2026-12-17: PDFs, DOC/RTF and text
    files had no rounds; "Įmonės" was hidden on one line and visible two lines below)."""
    spans = [list(s) for s in spans]
    for _ in range(ROUNDS):
        segs, new_mapping = mask.apply(texts, spans, mapping)
        more = _visible(texts, segs)
        if not any(more):
            break
        spans = [a + b for a, b in zip(spans, more)]
    return segs, new_mapping, spans


def _texts(texts, masker, mapping):
    spans = masker.spans(texts) if texts else []
    segs, mapping, spans = _consistent(texts, spans, mapping)
    for text, s in zip(texts, segs):
        if "".join(x if isinstance(x, str) else x[0] for x in s) != text:
            raise ValueError("masking changed the text")
    return segs, mapping, spans


def mask_text(data, masker, mapping=None, run=sandbox.run):
    """Plain text (UTF-8, else Windows-1257), saved as UTF-8."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1257", "replace")
    segs, mapping, spans = _texts([text], masker, mapping)
    out = _masked(segs[0]).encode("utf-8")
    return Result(out, mapping, segs, check(out, originals(segs), run), text=_masked(segs[0]), ext=".txt",
                  route="text", parts=["text"], spans=spans)


def plain_docx(text):
    """A plain DOCX of a text: one paragraph per line, a page break for each form feed, Word's defaults. Built
    here from our own text only."""
    import io
    import zipfile
    from xml.sax.saxutils import escape
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    brk = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    text = re.sub("[\x00-\x08\x0b\x0e-\x1f\ufffe\uffff]", " ", text)  # not allowed in XML (PDF readers emit some)
    paras = brk.join("".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>' if line else "<w:p/>"
                             for line in page.split("\n")) for page in text.replace("\r\n", "\n").split("\f"))
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.'
        'openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-'
        'package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/'
        'document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.'
        'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{w}"><w:body>'
        f'{paras}</w:body></w:document>'}
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in parts.items():
            z.writestr(name, xml)
    return b.getvalue()


def mask_old_word(data, masker, mapping=None, run=sandbox.run, kind="doc"):
    """A Word 97-2003 (.doc) or RTF file: its text (hidden text included) is read in the extraction box, masked,
    and saved as a new plain DOCX: paragraphs kept, fonts and layout not."""
    t = run("file", data, "dokumentas." + kind)
    if not isinstance(t, dict) or not isinstance(t.get("text"), str) or t.get("status") not in ("ok", "truncated"):
        return None
    segs, mapping, spans = _texts([t["text"]], masker, mapping)
    out = plain_docx(_masked(segs[0]))
    return Result(out, mapping, segs, check(out, originals(segs), run), text=_masked(segs[0]), ext=".docx",
                  route="plain", parts=["text"], spans=spans)


def _first_entry(data, name, limit=200):
    """The content of a ZIP's first entry if it is `name` (at most `limit` bytes), else b"". An ADOC's "mimetype"
    entry is meant to be stored uncompressed, but some are compressed: unpacked here, capped."""
    import zlib
    n, extra = int.from_bytes(data[26:28], "little"), int.from_bytes(data[28:30], "little")
    if data[30:30 + n] != name:
        return b""
    method, size = int.from_bytes(data[8:10], "little"), int.from_bytes(data[18:22], "little")
    if not size or int.from_bytes(data[6:8], "little") & 8:  # sizes written after the data: a capped slice
        size = 4096
    body = data[30 + n + extra:30 + n + extra + min(size, 4096)]
    if method == 0:
        return body[:limit]
    if method == 8:
        try:
            return zlib.decompressobj(-15).decompress(body, limit)
        except zlib.error:
            return b""
    return b""


def kind_of(data, filename=""):
    """What a file is, by its first bytes (its name only where the bytes say little). Emails and web pages are
    not supported by the masking app (user, 2026-12-17)."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    head = data[:2048].lstrip()
    if data[:4] == b"PK\x03\x04" and _first_entry(data, b"mimetype").startswith(b"application/vnd.lt.archyvai.adoc"):
        return "adoc"
    if data[:4] == b"PK\x03\x04":
        return "docx" if b"word/" in data[:65536] or ext == "docx" else None
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":  # Word 97-2003 (also Excel and Outlook files: by name)
        return "doc" if ext in ("doc", "dot") else None
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tif"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if ext in ("txt", "csv", "md") and b"\x00" not in data[:4096]:
        return "text"
    return None


def mask_file(data, filename, masker, mapping=None, run=sandbox.run, use_ocr=True):
    """The masked file, or None for a kind the masking app does not take (emails, web pages, spreadsheets ...).
    use_ocr=False: scans are never read (NeedsOcr), even with Surya installed (the free app has no OCR)."""
    kind = kind_of(data, filename)
    if kind == "docx":
        return mask_docx(data, masker, mapping, run)
    if kind == "pdf":
        return mask_pdf(data, masker, mapping, run, use_ocr=use_ocr)
    if kind == "adoc":  # a signed document: its PDF, opened in the PDF box; the signatures are left out
        return mask_pdf(data, masker, mapping, run, use_ocr=use_ocr, command="adoc")
    if kind == "text":
        return mask_text(data, masker, mapping, run)
    if kind in ("doc", "rtf"):
        return mask_old_word(data, masker, mapping, run, kind)
    if kind in ("png", "jpg", "tif"):
        return mask_image(data, masker, mapping, run, "." + kind, use_ocr=use_ocr)
    return None
