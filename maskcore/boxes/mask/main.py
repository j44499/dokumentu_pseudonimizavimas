"""Masking worker. Started by maskcore.mask with the masking environment's Python, inside the macOS
sandbox (no network, no writing). Never imported by the program that starts it (that has no PyTorch).

    python -I main.py MODEL_FOLDER  < JSON list of texts
    -> JSON list, one per text, of [start, end, type] for each word to mask; type is one of
       ASMUO, ORGANIZACIJA, VIETA, ADRESAS, KODAS, KITA (DATA is added by maskcore.mask)

Detection is in detect.py: the setup "rules+model only" of the development experiments (2026-12-02: on
the user's real emails it masked as much as the full setup with fewer false masks), moved here on 2026-12-17.
"""
import json
import os
import sys

CHUNK = 3000  # characters per model call, cut at line ends: the model has a length limit


def chunks(t):
    out, start = [], 0
    while start < len(t):
        end = min(start + CHUNK, len(t))
        if end < len(t):
            cut = t.rfind("\n", start + CHUNK // 2, end)
            end = cut + 1 if cut > 0 else end
        if t[start:end].strip():
            out.append((start, t[start:end]))
        start = end
    return out


# Dates, year first or day first, also with spaces around the dash ("2026 -11-19"). The address rule
# takes "word 2026-11" for "street 11-19" (house and flat), so it never sees them.
DATES = r"(?<!\d)(?:(?:19|20)\d{2}\s*[-–./]\s*(?:0?[1-9]|1[0-2])(?:\s*[-–./]\s*(?:0?[1-9]|[12]\d|3[01]))?" \
        r"|(?:0?[1-9]|[12]\d|3[01])\s*[-–./]\s*(?:0?[1-9]|1[0-2])\s*[-–./]\s*(?:19|20)\d{2})(?!\d)"


def without_dates(address):
    import re
    dates = re.compile(DATES)

    def rule(t, found):  # same length, so every position stays the same
        return address(dates.sub(lambda m: re.sub(r"\d", "x", m[0]), t), found)
    return rule


def not_in_dates(t, words):
    """Dates stay visible (the code rule skips them too); the model sometimes calls a date's year an IDNUM."""
    import re
    ds = [m.span() for m in re.finditer(DATES, t)]
    return {w for w in words if not any(a <= w[0] and w[1] <= b for a, b in ds)}


NER_TYPE = {"PER": "ASMUO", "ORG": "ORGANIZACIJA", "LOC": "VIETA", "IDNUM": "KODAS", "URL": "KODAS"}


def types(d, address, piece, words, labels):
    """Type of each masked word: codes and rules first, then addresses, then the model's own
    label (recorded while it ran, so the model is not run twice), else by its look."""
    codes = d.codes(piece) | d.rules(piece)
    addr = address(piece, words)
    ner = {}
    for text in (piece, d.retitle(piece)):  # the second pass reads a re-capitalised copy
        for a, b, lab in labels.get(text, ()):
            if lab in NER_TYPE:
                for w in d.words(piece, [(a, b, "")]):
                    ner.setdefault(w, NER_TYPE[lab])
    out = []
    for w in sorted(words):
        t = ("KODAS" if w in codes else "ADRESAS" if w in addr else ner.get(w)
             or ("KODAS" if any(c.isdigit() for c in piece[w[0]:w[1]]) else "KITA"))
        out.append([w[0], w[1], t])
    return out


def main():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import detect as d
    d.load(sys.argv[1])
    address, labels = without_dates(d.address), {}  # used by detection and by types()

    def ner(text):  # records the model's labels; detection itself is unchanged
        labels[text] = d.ner(text)
        return labels[text]
    texts = json.load(sys.stdin)
    if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
        sys.exit(2)
    out = []
    for t in texts:
        pieces = chunks(t)
        found = [d.found(p, address, ner) for _, p in pieces]
        out.append([[o + a, o + b, typ] for (o, p), f in zip(pieces, found)
                    for a, b, typ in types(d, address, p, not_in_dates(p, f), labels)])
        labels.clear()
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
