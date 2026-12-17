
import pytest

from maskcore import surya
from maskcore.boxes.extract import extract
from maskcore.shared import ocr
from test_core import make_pdf

@pytest.fixture(autouse=True)
def ocr_on(monkeypatch):
    monkeypatch.delenv("MASKCORE_OCR", raising=False)


needs_dict = pytest.mark.skipif(ocr._dict() is None, reason="no Lithuanian dictionary in .models/lt-dict")
TEXT = ("PASLAUGŲ TEIKIMO SUTARTIES BENDROSIOS SĄLYGOS\n"
        "Užsakovas įsipareigoja sumokėti už suteiktas paslaugas per penkias darbo dienas. "
        "Vykdytojas turi teisę nepriimti užsakymų, jeigu dėl techninių priežasčių jų neįmanoma įvykdyti. "
        "Šalys susitaria, kad nežymūs trūkumai nesuteikia teisės reikalauti sumažinti mokestį. "
        "Ginčai sprendžiami derybomis, o nepavykus susitarti, kompetentingame teisme pagal būtinybę.")


@needs_dict
def test_scoring_and_when_to_read():
    assert ocr.known_words("užsakovas sumokėti xq9z s41ygt1") == (3, 2)
    assert ocr.needs_ocr("Trumpas tekstas")  # too few words
    assert not ocr.needs_ocr(TEXT * 2)
    assert ocr.needs_ocr("Uisakovas pa$iaugq teiktno sutartis s4lygas " * 10)
    assert ocr.better(TEXT, "Uisakovas pa$iaugq") and not ocr.better("", TEXT)


def test_good_or_foreign_text_layer_is_not_read_again(monkeypatch):
    monkeypatch.setattr(extract, "ocr_ready", lambda: True)  # a page needing OCR would be queued
    english = ("The supplier shall deliver the goods within thirty days after the order is confirmed in writing "
               "by both parties, and the buyer shall pay the invoice within fourteen days after delivery. ") * 2
    text, status = extract.pdf(make_pdf(english))
    assert status == "ok" and "supplier" in text
    assert not ocr.needs_ocr(TEXT * 2)  # good Lithuanian


def test_without_surya_scans_and_images_stay_without_text(monkeypatch):
    monkeypatch.setattr(extract, "ocr_ready", lambda: False)  # no fallback engine (Apple Vision dropped)
    assert extract.file_info(make_pdf(""), "skenas.pdf") == {"text": "", "status": "needs_ocr"}
    assert extract.file_info(png(2000, 1500), "foto.png") == {"text": "", "status": "needs_ocr"}


# -- the queue and the separate OCR worker ---------------------------------
def queued(monkeypatch, attachment=False):
    """Extraction as it is with Surya installed: the scanned page is queued, not read."""
    import base64
    from maskcore import sandbox
    scan = make_pdf("Uisakovas pa$iaugq")
    page = {"text": "[page 1]\nUisakovas pa$iaugq", "status": "ocr_pending", "ocr_pages": [1]}
    real = sandbox.run

    def run(kind, data, filename="", timeout=None):
        info = real(kind, data, filename)
        if not attachment:
            return info | page
        info["attachments"] = [{"filename": "skenas.pdf", "mime": "application/pdf", "size": len(scan),
                                "sha256": __import__("hashlib").sha256(scan).hexdigest(),
                                "data": base64.b64encode(scan).decode()} | page]
        return info
    monkeypatch.setattr(sandbox, "run", run)
    return scan










# -- small images, manual OCR, the worker's heartbeat and why Send waits ------
def png(w, h):
    import struct
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00" + b"\x00" * 40


def jpeg(w, h):
    import struct
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9 + \
        b"\xff\xc0" + struct.pack(">HBHH", 17, 8, h, w) + b"\x00" * 20


def test_image_size_from_its_header():
    assert extract.image_pixels(png(120, 40)) == 4800
    assert extract.image_pixels(jpeg(2000, 1500)) == 3_000_000
    assert extract.image_pixels(b"GIF89a" + bytes([16, 0, 16, 0]) + b"\x00" * 10) == 256
    assert extract.image_pixels(b"not an image") is None




def test_large_image_is_queued(monkeypatch):
    monkeypatch.setattr(extract, "ocr_ready", lambda: True)
    assert extract.file_info(jpeg(2000, 1500), "foto.jpg", "image/jpeg") == {"text": "", "status": "ocr_pending", "ocr_pages": [1]}
