"""Detection for the masking box: our trained model plus rules. Runs only inside the box.

Moved here on 2026-12-17 from the development experiments (not published), keeping only what the
setup "rules+model only" uses: the model (first pass, and a second pass on a re-capitalised copy whose labels
only decide the type), the code rules, addresses, company forms and the safe words. The code is copied as it
was, so the result is the same, word for word (checked against the experiments on all invented test sets).
The experiments also ran a dictionary and further model passes whose results this setup dropped: not run here.

    load(model_folder); found(text) -> {(start, end)} whole words to mask; labels(text) -> model labels
"""
import os
import re

os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"

MASK = {"PER", "ORG", "LOC", "IDNUM", "URL"}  # dates, amounts, professions stay visible
RULES = [r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", r"\bLT\d{2}(?: ?\d{4}){4}\b", r"\bLT\d{9}(?:\d{3})?\b",
         r"(?<!\w)\+370[ \d]{8,11}\d|\b8[ -]?\d{3}[ -]?\d{5}\b", r"\b[3-6]\d{10}\b", r"\b\d{7,9}\b",
         r"\b[A-Z]{3} ?\d{3}\b", r"\b[A-Za-z]{0,3}\d?-\d+(?:-\d+)?/\d{2,4}\b"]
W = re.compile(r"\w+")
_tok = _model = _onnx = _labels = None


def load(folder):
    """The model in `folder`: model.onnx with ONNX Runtime if it is there (the Windows build: no PyTorch), else
    the PyTorch weights. Both give the same label for every token (checked 2026-12-17: 257,182 tokens of the
    regression set and the user's documents, none different; largest logit difference 7e-5)."""
    global _tok, _model, _onnx, _labels
    import os
    if os.path.exists(os.path.join(folder, "model.onnx")):
        import json
        import onnxruntime
        from tokenizers import Tokenizer
        _tok = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        _tok.no_truncation()  # tokenizer.json keeps the training cut (256): the PyTorch path never used it
        _tok.no_padding()
        with open(os.path.join(folder, "config.json"), encoding="utf-8") as f:
            _labels = {int(k): v for k, v in json.load(f)["id2label"].items()}
        _onnx = onnxruntime.InferenceSession(os.path.join(folder, "model.onnx"), providers=["CPUExecutionProvider"])
        return
    import torch  # noqa: F401  (imported here so the rules can be tested without PyTorch)
    from transformers import AutoModelForTokenClassification, AutoTokenizer
    _tok = AutoTokenizer.from_pretrained(folder, local_files_only=True)
    _model = AutoModelForTokenClassification.from_pretrained(folder, local_files_only=True).eval()


def ner(text):
    """The model's labels: [(start, end, label)] per token, label without its B-/I- prefix."""
    if _onnx is not None:
        import numpy
        e = _tok.encode(text)
        logits = _onnx.run(["logits"], {"input_ids": numpy.array([e.ids], dtype=numpy.int64),
                                        "attention_mask": numpy.array([e.attention_mask], dtype=numpy.int64)})[0][0]
        return [(a, b, _labels[int(i)][2:]) for (a, b), i in zip(e.offsets, logits.argmax(-1))
                if b > a and _labels[int(i)] != "O"]
    import torch
    e = _tok(text, return_tensors="pt", return_offsets_mapping=True)
    off = e.pop("offset_mapping")[0].tolist()
    e.pop("token_type_ids", None)
    with torch.no_grad():
        ids = _model(**e).logits[0].argmax(-1).tolist()
    return [(a, b, _model.config.id2label[i][2:]) for (a, b), i in zip(off, ids)
            if b > a and _model.config.id2label[i] != "O"]


def words(text, spans):
    """Whole words touched by any span."""
    return {m.span() for m in W.finditer(text) if any(a < m.end() and b > m.start() for a, b, _ in spans)}


def rules(text):
    return words(text, [(m.start(), m.end(), "RULE") for r in RULES for m in re.finditer(r, text)])


def retitle(t):
    """A copy with every word capitalised as a name would be (same length): the model reads CAPS and lowercase
    text better this way."""
    s = list(t)
    for m in W.finditer(t):
        n = m[0][0].upper() + m[0][1:].lower() if len(m[0]) > 1 else m[0]
        if len(n) == len(m[0]):
            s[m.start():m.end()] = n
    return "".join(s)


GREET = set("laba diena dienos geros labas sveiki sveika sveikas pagarbiai gerb gerbiamas gerbiama gerbiamoji dėkoju ačiū linkėjimai "
            "kolegos kliente ponia ponas hi best from to re fwd subject nuo kam tema".split())
CAL = ("sausi", "vasar", "kov", "baland", "gegu", "birž", "liep", "rugp", "rugs", "spal", "lapkr", "gruod", "pirmad", "antrad",
       "trečiad", "ketvirtad", "penktad", "šeštad", "sekmad", "vakar", "rytoj", "šiandien", "savait", "mėnes", "monday", "friday")


def calendar_word(t, w):
    """A month, weekday or time word (the experiments' false_kind(...) == "calendar/time word")."""
    s, low = t[w[0]:w[1]], t[w[0]:w[1]].lower()
    if any(c.isdigit() for c in s) or low in GREET or (len(s) <= 3 and s.isupper()):
        return False
    return low.startswith(CAL)


DATE = re.compile(r"\d{4}[-./]\d{1,2}([-./]\d{1,2})?|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[:.]\d{2}([-–]\d{1,2}[:.]\d{2})?"
                  r"|\d{1,3}([ .,]\d{3})*([.,]\d+)?([%€]|eur|EUR|Eur)?|\d+[-–]?(as|a|ai|o|os|ą|oji|ojo|asis|ies|ų|ių|uoju|ąjį)|\d+[x×]\d+|\d+(val|min|kg|km|m|cm|d|h|vnt)")


# Codes the model may miss, found by their shape. Each pattern lists the cases it was written for and the cases it
# must leave alone; tests/test_mask_codes.py checks all of them. Add the case that made you change a pattern.
CODE_PATTERNS = [
    # Lithuanian phone numbers, any spacing: "+370 612 34567", "8 612 34567", "8 (5) 211 4387".
    r"(?<!\w)(\+?370|8)[ \-()]*\d(?:[ \-()]*\d){6,8}(?!\w)",
    # Foreign phone numbers: "+48 22 123 45 67", "+1 (212) 555-0100".
    r"(?<!\w)\+[\d ()\-]{7,}\d",
    # Bank accounts (IBAN), with or without spaces: "LT12 3456 7890 1234 5678", "LT123456789012345678".
    r"\b[A-Za-zĄČĘĖĮŠŲŪŽ]{2}\d{2}(?: ?\d{3,4}){3,5}\b",
    # Car plates: "ABC 123", "ABC-123".
    r"\b[A-ZĄČĘĖĮŠŲŪŽ]{2,4}[ \-]\d{3}\b",
    # Letters, digits and more parts after a separator: "AB 12 345", "KL 123/456", "LT 123 456 789", "A12-34".
    # The part after the separator must hold a digit (2026-12-17): "sąskaitą ABC0123456 tiek, kiek" took the
    # next word "tiek" into the invoice number, which then got a placeholder of its own.
    r"\b[A-ZĄČĘĖĮŠŲŪŽ]{1,5} ?\d{2,}[ \-/·.]\S*\d\S*\w",
    # A short code after its label: "Nr. 12 34", "bylos nr. e2A 123", "sutarties Nr. AB 12", "sąsk. 77 12".
    # Only its words with a digit, or of two letters at most, are hidden.
    r"(?i)\b(?:nr|bylos|byla|sutart\w+|sut|sąsk\w*|sask\w*|siunt\w+|kod\w+|sf|sk)\.? ?(?:nr\.? ?)?(?=[\w ]*\d)(\w{1,5}(?: \w{1,5}){1,4})(?=\s|$|[.,;])",
]


def codes(t):
    """Whole words that look like codes: a token mixing digits with letters or special signs ("AB-12/3",
    "jonas@pastas.lt", "PS-2026/118"), long digit runs, and the patterns above. Dates and amounts stay."""
    out = set()
    for m in re.finditer(r"\S+", t):
        a, s = m.start(), m[0]
        lead = len(s) - len(s.lstrip("([{<>„“\"'*-–•"))
        s2 = s[lead:].rstrip(")]}>“”\"'.,;:!?*")
        if not s2 or DATE.fullmatch(s2):
            continue
        digit, letter = any(c.isdigit() for c in s2), any(c.isalpha() for c in s2)
        special = any(c in "/_#§·+@:~=|\\&" for c in s2)
        if (digit and letter) or (digit and special) or "@" in s2 or "_" in s2 or re.fullmatch(r"\d{6,}", s2) \
                or re.fullmatch(r"\d+([-–·]\d+){2,}", s2) or re.search(r"\w[.]\w+[.]\w", s2) and digit:
            out |= words(t, [(a + lead, a + lead + len(s2), "")])
    for p in CODE_PATTERNS:
        for m in re.finditer(p, t):
            g = 1 if p.startswith("(?i)") else 0
            out |= {w for w in words(t, [(m.start(g), m.end(g), "")])
                    if g == 0 or any(c.isdigit() for c in t[w[0]:w[1]]) or len(t[w[0]:w[1]]) <= 2}
    return out


ADDR = re.compile(r"\w+(?:\s+(?:g|pr|al|pl|k|kel|skg)\.?)?,?\s+\d+[A-Za-z]?(?:\s*[-–]\s*\d+[A-Za-z]?)?"
                  r"(?:,?\s+(?:butas|but|bt|korpusas|korp)\.?\s*\d+|,?\s+\d+\s+(?:butas|korpusas))?")


def address(t, found):
    """Numbers attached to a place: after a street word, with a flat, or next to a masked place name."""
    out = set()
    for m in ADDR.finditer(t):
        s, first = m[0], W.match(t, m.start())
        tail = t[m.end():m.end() + 8].lower()
        if re.match(r"\s*(d\.|val|eur|€|proc|%|vnt|metai|m\.|kart|min|dien)", tail):
            continue
        word = first[0]
        street = re.search(r"\b(g|pr|al|pl|k|kel|skg)\.?,?\s+\d", s) or re.search(r"butas|but\.|bt\.|korp", s) \
            or re.search(r"\d\s*[-–]\s*\d", s) or (word[0].isupper() and word.endswith("ų"))
        if street or (word[0].isupper() and first.span() in found and not calendar_word(t, first.span())):
            out |= words(t, [(m.start(), m.end(), "")])
    out |= {w for m in re.finditer(r"(?i)\b(?:butas|but\.|bt\.)\s*\d+\w?|\b\d+\s+butas\b", t) for w in words(t, [(m.start(), m.end(), "")])}
    both = out | found  # place abbreviations standing beside a masked word
    ws = [m.span() for m in W.finditer(t)]
    for i, w in enumerate(ws):
        if t[w[0]:w[1]].lower() in ("g", "k", "r", "pr", "al", "kaimas", "kaime", "kaimą", "kaimo", "butas") and i and ws[i - 1] in both:
            out.add(w)
    return out


ORGFORM = re.compile(r"\b(?:UAB|MB|AB|VšĮ|IĮ|TŪB|uab|mb)\s+[„\"“]?(\w+(?:\s+[^\W\d]\w*)?)|[„“\"]([^„“”\"\n]{2,40})[“”\"]")


def orgs(t):
    return {w for m in ORGFORM.finditer(t) for w in words(t, [(m.start(), m.end(), "")])
            if m[1] or (m[2] and m[2][0].isupper())}


SAFE = (set(GREET) - {"re", "ok"}) | set("eur eurų euro pvm val min proc nr tel vnt fwd mėn šiandien vakar rytoj".split())
MON = ("sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio", "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio")


def safe(t, w):
    s = t[w[0]:w[1]].lower()
    return s in SAFE or (s in MON and re.match(r"\s+\d{1,2}\b", t[w[1]:]) is not None)


def found(t, address=address, ner=ner):
    """Whole words to mask: rules, codes and addresses always; the model's names and company forms unless they
    are safe words. `address` and `ner` can be replaced (main.py keeps dates out of addresses and records the
    labels)."""
    model = words(t, [s for s in ner(t) if s[2] in MASK])
    ner(retitle(t))  # the experiments ran it; its labels decide the type of a masked word
    hard = rules(t) | codes(t)
    soft = model | orgs(t)
    hard |= address(t, soft | hard)
    return hard | {w for w in soft if not safe(t, w)}
