"""Scoring of PDF text layers: decides which scanned pages go to the OCR worker (Surya, maskcore/surya.py)
and whether its text is better than the scanner's own. A page needs OCR when its text layer is thin, full
of misreadings, or Lithuanian with too few real words (checked with the Lithuanian dictionary).
Apple Vision was dropped on 2026-12-03: Surya is the OCR engine; there is no fallback.
"""
import re
from pathlib import Path

from maskcore import paths

DICT = paths.LT_DICT / "lt"
MAX_PAGES = 60          # pages queued per document
MIN_WORDS = 30          # a page with fewer words in its text layer gets OCR
GOOD = 0.90             # ... and so does one with fewer real words than this
WORDS = re.compile(r"[^\W\d_]+")
_dictionary = []


def _dict():
    if not _dictionary:
        try:
            from spylls.hunspell import Dictionary
            _dictionary.append(Dictionary.from_files(str(DICT)))
        except Exception:  # no dictionary: no correction, OCR only for empty pages
            _dictionary.append(None)
    return _dictionary[0]


_known = {}


def _is_word(w):
    if w not in _known:
        d = _dict()
        _known[w] = bool(d and (d.lookup(w) or d.lookup(w.lower()) or d.lookup(w.capitalize())))
    return _known[w]


def known_words(text):
    """(words of 3+ letters, how many of them the dictionary knows)."""
    ws = [w for w in WORDS.findall(text) if len(w) >= 3]
    return len(ws), (sum(map(_is_word, ws)) if _dict() else len(ws))


JUNK = re.compile(r"[^\W\d_][\d$|{}\\]+[^\W\d_]|[$|{}\\]")  # "s41ygt1", "pa$iaugq": typical misreadings


def needs_ocr(text):
    """A thin text layer, one full of misreadings, or Lithuanian text with too few real words.
    Text in another language is left alone (the dictionary is Lithuanian)."""
    n, k = known_words(text)
    if n < MIN_WORDS:
        return True
    tokens = text.split()
    if sum(bool(JUNK.search(t)) for t in tokens) > 0.03 * len(tokens):
        return True
    return _dict() is not None and 0.3 * n <= k < GOOD * n


def better(new, old):
    """Keep the OCR text if it has more real words than the text layer."""
    return known_words(new)[1] > known_words(old)[1]
