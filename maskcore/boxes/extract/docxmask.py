"""Masking a DOCX in place, and the leak check. Runs only inside the extraction box (the file is untrusted).

The file is never rebuilt: every XML part is edited where the text is, byte for byte, so layout, styles and
everything we do not know stay as they were. Three steps, each a separate run of the box:

    texts(data)              -> the text of each part, as masking reads it
    write(data, segments)    -> the masked file: the same texts, with masked words replaced by placeholders
    leaks(data, values)      -> where any of the original values still occur in a file

`texts` and `write` find the same text in the same order (same code, same file), so the segments the masking
returns for `texts` fit `write`. Text is read from: paragraphs (body, tables, text boxes, headers, footers,
footnotes, endnotes, comments, glossary), deleted text of tracked changes, field codes, drawing and chart text,
formulas, links to outside the file, file properties and custom XML. Authors of comments and tracked changes,
the file's author and company are removed (their values are checked by the leak check); the page thumbnail is
removed (a picture of page 1). Pictures are not read: their number is reported.
"""
import bisect
import html
import io
import re
import zipfile
from urllib.parse import quote
from xml.parsers import expat

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
W15 = "http://schemas.microsoft.com/office/word/2012/wordml"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
PARA = {(W, "p"), (A, "p")}
IN_PARA = {(W, "t"), (W, "delText"), (A, "t")}  # text that belongs to the paragraph around it
OWN_LINE = {(W, "instrText"), (W, "delInstrText"), (M, "t"), (C, "v")}  # field codes, formulas, chart values
SEP = {(W, "tab"): "\t", (W, "br"): "\n", (W, "cr"): "\n", (A, "br"): "\n"}
PRESERVE = {(W, "t"), (W, "delText"), (W, "instrText"), (W, "delInstrText")}  # need xml:space to keep spaces
BLANK_ATTR = {(W, "author"), (W, "initials"), (W15, "author"), (W15, "userId"), (W15, "providerId")}
BLANK_TEXT = {"docProps/core.xml": {"creator", "lastModifiedBy"}, "docProps/app.xml": {"Company", "Manager"}}
LEAF = {"docProps/core.xml": {"title", "subject", "description", "keywords", "category", "contentStatus", "identifier"},
        "docProps/app.xml": {"Template", "HyperlinkBase", "TitlesOfParts"}, "docProps/custom.xml": {"lpwstr", "lpstr", "bstr"}}
CUSTOM_XML = re.compile(r"customXml/item\d+\.xml")  # data of content controls: every text with a letter
NOT_TEXT = re.compile(r"(?i)\d{4}-\d\d-\d\d(T[\d:.]+Z?)?|true|false|[0-9a-f-]{32,36}|\{[0-9a-f-]{36}\}")
MAX_XML = 50_000_000  # all XML parts together, unpacked
PICTURE = re.compile(r".+\.(png|jpe?g|gif|bmp|tiff?|emf|wmf|svg|webp)", re.I)


def _xml(raw):
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw or b"\x00" in raw:  # Word never writes these
        raise ValueError("DOCX contains a forbidden XML construct")
    return raw


def _tag_end(raw, i):
    """Index of the '>' closing the tag that starts at i (quotes skipped)."""
    q = None
    while i < len(raw):
        c = raw[i]
        if q:
            if c == q:
                q = None
        elif c in (34, 39):
            q = c
        elif c == 62:
            return i
        i += 1
    raise ValueError("broken XML")


ATTR = re.compile(rb"""([\w.:-]+)\s*=\s*("[^"]*"|'[^']*')""")


def _attr_span(raw, start, end, local, value):
    """Byte span of an attribute's value inside the tag raw[start:end], found by its local name and value."""
    for m in ATTR.finditer(raw, start, end):
        name = m[1].decode().rsplit(":", 1)[-1]
        if name == local and html.unescape(m[2][1:-1].decode()) == value:
            return m.start(2) + 1, m.end(2) - 1
    return None


class Part:
    """One XML part: its units (paragraphs or single lines of text) in order, each a list of nodes
    [offset in the unit, text, (start, end) of the text in the raw bytes, tag start, needs xml:space]."""

    def __init__(self, name, raw):
        self.name, self.raw = name, _xml(raw)
        self.units, self.blank, self.drop = [], [], []  # blank: (start, end, value) spans to empty
        leaf, any_leaf = LEAF.get(name, set()), CUSTOM_XML.fullmatch(name) is not None
        blank_text = BLANK_TEXT.get(name, set())
        stack, paras = [], []
        p = expat.ParserCreate(namespace_separator=" ")

        def start(tag, attrs):
            i = p.CurrentByteIndex
            end = _tag_end(raw, i)
            key = tuple(tag.split(" ", 1)) if " " in tag else ("", tag)
            stack.append([key, i, end, 0])  # 0: child elements seen
            if len(stack) > 1:
                stack[-2][3] += 1
            if key in PARA:
                unit = []
                self.units.append(unit)
                paras.append(unit)
            elif key in SEP and paras and len(stack) > 1 and stack[-2][0] in ((W, "r"), (A, "p")):  # not tab stops
                paras[-1].append([None, SEP[key], None, None, False])
            for k, v in attrs.items():
                ak = tuple(k.split(" ", 1)) if " " in k else ("", k)
                if ak in BLANK_ATTR and v:
                    sp = _attr_span(raw, i, end, ak[1], v)
                    if sp:
                        self.blank.append((*sp, v))
                elif key == (REL, "Relationship") and k == "Target" and attrs.get("TargetMode") == "External":
                    sp = _attr_span(raw, i, end, "Target", v)
                    if sp and re.match(r"(?i)(https?|mailto):", v):
                        self.units.append([[0, v, sp, None, False]])
                    elif sp and v:
                        self.blank.append((*sp, v))  # file paths (a template on the author's disk ...)
            if key == (REL, "Relationship") and attrs.get("Type", "").endswith("/thumbnail"):
                self.drop.append((i, end + 1, attrs.get("Target", "")))

        def stop(tag):
            key, i, end, kids = stack.pop()
            j = p.CurrentByteIndex
            if raw[end - 1] == 47 or j <= end:  # <x/>: no text
                if key in PARA:
                    paras.pop()
                return
            if key in PARA:
                paras.pop()
                return
            if kids or j <= end + 1:
                return
            text = html.unescape(raw[end + 1:j].decode("utf-8"))
            node = [0, text, (end + 1, j), i, key in PRESERVE]
            if key in IN_PARA and paras:
                paras[-1].append(node)
            elif key in IN_PARA or key in OWN_LINE:
                self.units.append([node])
            elif key[1] in blank_text and name in BLANK_TEXT:
                self.blank.append((end + 1, j, text))
            elif (key[1] in leaf or any_leaf or any(x[0][1] in leaf for x in stack)) and re.search(r"[^\W\d_]", text) and not NOT_TEXT.fullmatch(text.strip()):
                self.units.append([node])
        p.StartElementHandler, p.EndElementHandler = start, stop
        p.Parse(raw, True)
        self.text = "\n".join(self._place(u) for u in self.units)

    @staticmethod
    def _place(unit):
        pos = 0
        for n in unit:
            n[0] = pos
            pos += len(n[1])
        return "".join(n[1] for n in unit)

    def nodes(self):
        """Every node with its offset in self.text."""
        base = 0
        for u in self.units:
            for n in u:
                if n[2] is not None:
                    yield base + n[0], n
            base += sum(len(n[1]) for n in u) + 1

    def masked(self, segs):
        """The part's bytes with the masked segments replaced, and the blanks emptied."""
        if "".join(s if isinstance(s, str) else s[0] for s in segs) != self.text:
            raise ValueError(f"masking does not fit {self.name}")
        cuts, pos = [], 0  # (start, end, placeholder) in self.text
        for s in segs:
            n = len(s if isinstance(s, str) else s[0])
            if not isinstance(s, str):
                cuts.append((pos, pos + n, s[1]))
            pos += n
        nodes = list(self.nodes())
        ends = [off + len(n[1]) for off, n in nodes]
        per = {}  # node index -> [(start, end, replacement)] in the node's text
        for x, y, ph in cuts:
            k = bisect.bisect_right(ends, x)  # first node ending after x: it gets the placeholder
            first = True
            while k < len(nodes) and nodes[k][0] < y:
                off, n = nodes[k]
                a, b = max(x, off) - off, min(y, off + len(n[1])) - off
                if b > a:
                    per.setdefault(k, []).append((a, b, ph if first else ""))
                    first = False
                k += 1
        edits = []  # (start, end, bytes) in raw
        for k, cut in per.items():
            n = nodes[k][1]
            text, attr = n[1], n[3] is None
            for a, b, ph in sorted(cut, reverse=True):
                text = text[:a] + (quote(ph, safe="[]") if attr else ph) + text[b:]
            edits.append((*n[2], html.escape(text, quote=attr).encode("utf-8")))
            if n[4] and not re.search(rb"xml:space\s*=", self.raw[n[3]:n[2][0]]):
                name_end = re.match(rb"<[\w.:-]+", self.raw[n[3]:]).end()
                edits.append((n[3] + name_end, n[3] + name_end, b' xml:space="preserve"'))
        edits += [(a, b, b"") for a, b, _ in self.blank] + [(a, b, b"") for a, b, _ in self.drop]
        out = self.raw
        for a, b, new in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
            out = out[:a] + new + out[b:]
        return out


def _parts(z):
    names, budget = [], MAX_XML
    for info in z.infolist():
        if info.filename.endswith((".xml", ".rels")) and not info.filename.startswith("customXml/itemProps"):
            budget -= info.file_size
            if budget < 0:
                raise ValueError("DOCX expands beyond the size limit")
            names.append(info.filename)
    if "word/document.xml" not in names:
        raise ValueError("not a DOCX file")
    for name in sorted(names):
        with z.open(name) as f:
            raw = f.read(MAX_XML + 1)
        yield Part(name, raw)


def texts(data):
    """The text of each part that has any, in a fixed order, and what the file holds that is not read."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = [{"part": p.name, "text": p.text} for p in _parts(z) if p.text]
        pictures = sum(1 for n in z.namelist() if PICTURE.fullmatch(n) and not n.startswith("docProps/"))
        embedded = sum(1 for n in z.namelist() if n.startswith("word/embeddings/"))
    return {"texts": parts, "pictures": pictures, "embedded": embedded}


def write(data, segments):
    """The masked DOCX; `segments` per text, in the order texts() gave them. Also the removed values."""
    out, removed = io.BytesIO(), []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = {p.name: p for p in _parts(z) if p.text or p.blank or p.drop or p.name == "[Content_Types].xml"}
        with_text = [n for n in sorted(parts) if parts[n].text]
        if len(segments) != len(with_text):
            raise ValueError("masking does not fit the file")
        segs = dict(zip(with_text, segments))
        thumbs = {t.lstrip("/") for p in parts.values() for _, _, t in p.drop}
        with zipfile.ZipFile(out, "w") as o:
            for info in z.infolist():
                if info.filename in thumbs:
                    continue
                p = parts.get(info.filename)
                if p is None:
                    o.writestr(info, z.read(info.filename))
                    continue
                if p.name == "[Content_Types].xml" and thumbs:
                    raw = p.masked([p.text] if p.text else [])
                    for t in thumbs:
                        raw = re.sub(rb'<Override[^>]*PartName="/' + re.escape(t.encode()) + rb'"[^>]*/>', b"", raw)
                    o.writestr(info, raw)
                    continue
                o.writestr(info, p.masked(segs.get(p.name, [p.text] if p.text else [])))
                removed += [v for _, _, v in p.blank]
    return out.getvalue(), removed


def _pattern(value):
    words = value.split()
    return re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)", re.I)


def checked(values):
    """The values worth searching for: short numbers and words would match ordinary text."""
    out = set()
    for v in values:
        v = " ".join(v.split())
        if (len(v) >= 4 and re.search(r"[^\W\d_]", v)) or len(re.sub(r"\D", "", v)) >= 5:
            out.add(v)
    return sorted(out)


def _values(raw):
    """Every attribute value and every element's own text of an XML part (schema addresses left out)."""
    out, buf = [], []
    p = expat.ParserCreate(namespace_separator=" ")

    def start(tag, attrs):
        out.extend(v for v in attrs.values() if not v.startswith("http://schemas."))
        if buf:
            out.append("".join(buf))
            buf.clear()

    def end(tag):
        if buf:
            out.append("".join(buf))
            buf.clear()
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, buf.append
    p.Parse(_xml(raw), True)
    return out


def leaks_any(data, values):
    """leaks() for any file: a package (DOCX, ...) part by part; a PDF by its text as pypdf reads it (not the
    library that wrote it) and its bytes; anything else by its bytes."""
    if data[:4] == b"PK\x03\x04":
        return leaks(data, values)
    texts_ = [data.decode(enc, "ignore") for enc in ("utf-8", "utf-16-le", "latin-1")]
    if data[:1024].lstrip().startswith(b"%PDF-"):
        from maskcore.boxes.extract import extract
        texts_.append(extract.pdf(data)[0])
    pats = [(v, _pattern(v)) for v in checked(values)]
    return [{"part": "", "value": v} for v, pat in pats if any(pat.search(t) for t in texts_)]


def leaks(data, values, depth=0):
    """[{"part", "value"}] for every value that still occurs: in the raw XML (attributes, properties), in the
    text of each part with its runs joined, in file names, and in other files of the package (UTF-8 and
    UTF-16), packages inside the package included."""
    pats, hits = [(v, _pattern(v)) for v in checked(values)], []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            raw = z.read(info.filename)
            found = {v for v, pat in pats if pat.search(info.filename)}
            if info.filename.endswith((".xml", ".rels")):
                texts_ = _values(raw) + [Part(info.filename, raw).text]
                found |= {v for v, pat in pats if any(pat.search(t) for t in texts_)}
            elif raw[:4] == b"PK\x03\x04" and depth < 2:
                try:
                    found |= {h["value"] for h in leaks(raw, values, depth + 1)}
                except (zipfile.BadZipFile, ValueError):
                    pass
            if not info.filename.endswith((".xml", ".rels")):
                for enc in ("utf-8", "utf-16-le"):
                    text = raw.decode(enc, "ignore")
                    found |= {v for v, pat in pats if pat.search(text)}
            hits += [{"part": info.filename, "value": v} for v in sorted(found)]
    return hits
