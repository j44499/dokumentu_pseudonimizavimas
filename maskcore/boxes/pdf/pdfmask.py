"""Reading a PDF's text with pdfium, page by page. Runs only inside the PDF box (the file is untrusted).

pdfium, not pypdf: on PDFs written by LibreOffice pypdf turns some digits into control characters (found
2026-12-17: "5-12" read as "\\x16-1\\x19"), which breaks masking of codes, addresses and dates.

    texts(data) -> {"pages": [text of each page]}   ("" for a page without text: a scan)
"""
import io
import zipfile

import pypdfium2 as pdfium

MAX_PAGES = 2000


ADOC = b"application/vnd.lt.archyvai.adoc"  # its "mimetype" entry (adoc-2008 ...)
ADOC_MAX = 200 * 2**20                     # largest document unpacked from it
ADOC_SKIP = ("META-INF/", "metadata/")     # signatures, their certificates and the archive's metadata: never read


def adoc_texts(data):
    """An ADOC (the Lithuanian signed-document container, a ZIP): the text of its one document, a PDF. The
    signatures and metadata are not read; a container with more documents, or another kind, is refused."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        kind = z.getinfo("mimetype")
        if kind.file_size > 200 or not z.read(kind).startswith(ADOC):
            raise ValueError("not an ADOC")
        docs = [i for i in z.infolist() if not i.is_dir() and i.filename != "mimetype"
                and not i.filename.startswith(ADOC_SKIP)]
        if len(docs) != 1 or not docs[0].filename.lower().endswith(".pdf"):
            raise ValueError(f"ADOC: {len(docs)} documents, only one PDF is supported")
        if docs[0].file_size > ADOC_MAX:
            raise ValueError("ADOC: the document is too large")
        return texts(z.read(docs[0]))


def texts(data):
    pdf = pdfium.PdfDocument(data)
    if len(pdf) > MAX_PAGES:
        raise ValueError("too many pages")
    pages = []
    for i in range(len(pdf)):
        tp = pdf[i].get_textpage()
        n = tp.count_chars()
        pages.append(tp.get_text_range(0, n).replace("\r\n", "\n") if n else "")
    return {"pages": pages}
