"""Masking: finds words to hide and replaces them with placeholders. No PyTorch here.

The detection runs as a separate program (boxes/mask/main.py) with the masking environment's Python,
inside its box (maskcore/boxes/mask/box.toml): no network, reads only its own environment, model and code,
writes only to a private temporary folder that is deleted afterwards; no crash dumps.

Test from the repo folder:  .venv/bin/python -m maskcore.mask "Rašo Jonas Petraitis, tel. +370 612 34567"
"""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from maskcore import dates, paths, runner

TIMEOUT = 300
WORD = re.compile(r"\w+")
PLAIN = str.maketrans("ąčęėįšųūž", "aceeisuuz")


# Mail formatting the model misreads as codes: _italics_ and *bold* from plain-text copies of HTML mail,
# and %20 for spaces in links (<+370%20612%2034567>). Replaced by spaces of the same length, so every
# position stays the same; only the model and the rules read this copy, never the AI.
FORMAT = re.compile(r"(?<!\w)[_*]+|[_*]+(?!\w)|%20")


def readable(text):
    return FORMAT.sub(lambda m: " " * len(m[0]), text)


class MaskError(Exception):
    pass


class Masker:
    """Starts the masking box (maskcore/boxes/mask; its rules are in box.toml) for each batch of texts."""

    def __init__(self, model=paths.MASK_MODEL):
        self.model = Path(model).resolve()
        for p in (runner.box("mask").python, self.model):
            if not p.exists():
                raise ValueError(f"masking: {p} not found")

    def spans(self, texts):
        """For each text, the (start, end) spans of the words to mask."""
        tmp = Path(tempfile.mkdtemp(prefix="maskcore-mask-")).resolve()
        try:
            p = runner.run("mask", [str(self.model)], tmp=tmp, timeout=TIMEOUT,
                           read=[self.model],  # also when not the default box.toml names
                           env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin", "TMPDIR": str(tmp), "HOME": str(tmp)},
                           input=json.dumps([readable(t) for t in texts]), capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            raise MaskError("masking timed out") from None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if p.returncode:  # stderr may quote the text: never shown or logged
            raise MaskError(f"masking failed ({p.returncode})")
        try:
            out = json.loads(p.stdout)
        except ValueError:
            raise MaskError("masking returned invalid data") from None
        if len(out) != len(texts):
            raise MaskError("masking returned invalid data")
        return [[tuple(s) for s in o] for o in out]


ENDINGS = sorted(set("as o ui ą u e ai is io iui į iu yje ys ius iaus ių ų us aus a os oje ė ės ei ę ėje "
                     "iai iems ims iuose iuje uje".split()), key=len, reverse=True)


def _key(s):
    """Same placeholder for the same thing: a single word by its stem without the Lithuanian
    ending (Petraitis, Petraičiui), anything else exactly. Jonas and Jonė share one: rare in a thread."""
    s = s.casefold()
    if not s.isalpha():
        return re.sub(r"\s+", "", s)
    for e in ENDINGS:
        if s.endswith(e) and len(s) - len(e) >= 2:
            s = s[:-len(e)]
            break
    s = re.sub(r"dž$", "d", re.sub(r"č$", "t", s))
    return s.translate(PLAIN)


KEEP_FILE = Path(__file__).resolve().parent / "mask-keep.txt"
PUBLIC_FILE = Path(__file__).resolve().parent / "mask-public.txt"  # generated from the register


_cache = {}


ABBREVIATION = re.compile(r"[A-ZĄČĘĖĮŠŲŪŽ]{2,6}")  # kept only where written exactly so, never by its stem


def _keep_list():
    """Single words and phrases (indexed by first word) from mask-keep.txt and mask-public.txt."""
    files = [KEEP_FILE, PUBLIC_FILE]
    stamp = tuple(f.stat().st_mtime if f.exists() else 0 for f in files)
    if _cache.get("stamp") != stamp:
        words, phrases = set(), {}
        for f in files:
            if not f.exists():
                continue
            for line in f.read_text(encoding="utf-8").splitlines():
                entry = line.split("#")[0].strip()
                if ABBREVIATION.fullmatch(entry):  # "VERT" must not keep the company "Vertė" (2026-12-17)
                    words.add("=" + entry)
                    continue
                ks = [_key(w) for w in WORD.findall(entry)]
                if len(ks) == 1:
                    words.add(ks[0])
                elif ks:
                    phrases.setdefault(ks[0], set()).add(tuple(ks))
        _cache.update(stamp=stamp, value=(words, phrases))
    return _cache["value"]


UNITS_FILE = Path(__file__).resolve().parent / "mask-units.txt"
# After a number: the rest of an amount (1 846,20) and an optional written-out number in brackets.
AFTER = re.compile(r"(?:[ .,]\d+)*\s*(?:\([^\W\d]+\)\s*)?(\w+|[^\w\s])")


def _units():
    keys, signs = set(), set()
    for line in UNITS_FILE.read_text(encoding="utf-8").splitlines():
        w = line.split("#")[0].strip()
        if w:
            (keys.add(_key(w)) if WORD.fullmatch(w) else signs.add(w))
    return keys, signs


def _unit_follows(text, b, units):
    m = AFTER.match(text, b)
    return bool(m) and (m[1] in units[1] or (not m[1].isdigit() and _key(m[1]) in units[0]))


PAGE = re.compile(r"^\[page \d+\]$", re.M)  # the extraction box's page marker in PDF text
LEGAL_FORMS = {"uab", "ab", "mb", "vsi", "ii", "kb", "zub"}  # left out when comparing company names
RULES = "6"  # bump when the rules below change: stored masked texts are then redone


def kept(text, spans):
    """Drops the masked words that are never to be hidden: the page markers, the words and
    phrases of mask-keep.txt, names of laws, and short numbers that are clause numbers, decimals or percents."""
    marks = [(m.start(), m.end()) for m in PAGE.finditer(text)]
    spans = [s for s in spans if not any(a < s[1] and s[0] < b for a, b in marks)]
    words, phrases = _keep_list()
    units = _units()
    ws = [(m.start(), m.end(), _key(m[0])) for m in WORD.finditer(text)]
    free = {(a, b) for a, b, k in ws if k in words or "=" + text[a:b] in words}
    keys = [w[2] for w in ws]
    for i, k in enumerate(keys):
        for ph in phrases.get(k, ()):
            if tuple(keys[i:i + len(ph)]) == ph:
                free |= {(a, b) for a, b, _ in ws[i:i + len(ph)]}
    for i, (a, b, k) in enumerate(ws):  # "LR Elektroninių ryšių įstatymo": up to 4 words before it
        if k.startswith(("istatym", "kodeks")):
            for pa, pb, pk in reversed(ws[max(0, i - 4):i]):
                if text[pb:a].strip():  # punctuation or a line break ends the name
                    break
                free.add((pa, pb))
                a = pa
    # Never inside an email or web address or a code: "direktorius@salmas.lt" stays whole (2026-12-17: adding
    # "Direktorius" to the keep list showed the part before @).
    inside = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)
              if "@" in m[0] or "://" in m[0] or m[0].lower().startswith("www.")
              or (re.search(r"\d", m[0]) and re.search(r"[^\W\d_]", m[0]))]
    free = {(a, b) for a, b in free if not any(x <= a and b <= y for x, y in inside)}
    for a, b, _ in ws:
        w = text[a:b]
        if w.isdigit() and len(w) <= 3 and (
                re.match(r"[.,]\d", text[b:b + 2]) and not re.match(r"[.,]\d{4}", text[b:b + 5])  # 1.63, 5.3.
                or re.search(r"\d[.,]$", text[max(0, a - 2):a])                                  # 0,02
                or re.match(r"\s?%", text[b:b + 2])                                              # 21 %
                or re.match(r"\s(str|straipsn|punkt|dal|skyri|p\.)", text[b:b + 10])            # 69 str.
                or _unit_follows(text, b, units)):                                                         # 30 dienų, 30 vnt.
            free.add((a, b))
    return [s for s in spans if (s[0], s[1]) not in free]


SAME_GAP = re.compile(r"[ \t„“”\"']{1,3}")  # between the words of one name: "Debesų tiltas"
ADDR_GAP = re.compile(r"[ \t,.]{1,3}")         # inside an address line: "g. 5, 10101 Vilnius"
POSTCODE = re.compile(r"(LT-?)?\d{5}")
LABEL_CHARS = "bcdfghjkmnpqrstvwxz23456789"     # lowercase: never read as an upload ID (K7QM)
TYPES = ("ASMUO", "ORGANIZACIJA", "VIETA", "ADRESAS", "KODAS", "DATA", "KITA")
NAMES = ("ASMUO", "ORGANIZACIJA")
PLACEHOLDER = re.compile(r"\[(?:" + "|".join(TYPES) + r") [" + LABEL_CHARS + r"]{3}\]")


def _merged_type(a, b):
    return "ADRESAS" if "ADRESAS" in (a, b) else a if a == b else "KODAS" if "KODAS" in (a, b) else a


def phones(text):
    """Phone numbers as Google's libphonenumber finds them (Lithuanian by default, others with
    +code), strict level: only numbers valid for their country. [(start, end, +370...)]"""
    import phonenumbers as pn
    return [(m.start, m.end, pn.format_number(m.number, pn.PhoneNumberFormat.E164))
            for m in pn.PhoneNumberMatcher(text, "LT", leniency=pn.Leniency.VALID)]


def units(text, spans):
    """Joins masked words into units: a phone number found by libphonenumber is always one unit
    (and hidden even if the model missed it); then across punctuation with no space (emails, codes,
    web addresses), across spaces between numbers (IBANs), words of one type standing together
    (a full name), and the parts of an address line. Returns [start, end, type]."""
    tel = phones(text)
    spans = [s for s in spans if not any(a < s[1] and s[0] < b for a, b, _ in tel)]
    ws = sorted({(a - (a > 0 and text[a - 1] == "+" and text[a].isdigit()), b, t)  # +370 ...
                 for a, b, t in spans if b > a} | {(a, b, "TEL") for a, b, _ in tel})
    first = []  # pass 1: codes, emails, phones
    for a, b, t in ws:
        if first and not {"TEL", "DATA"} & {t, first[-1][2]}:
            pa, pb, pt = first[-1]
            gap = text[pb:a]
            tight = gap and not any(c.isspace() for c in gap) and len(gap) <= 3
            digits = text[pb - 1].isdigit() and text[a].isdigit() and gap in (" ", "-", " - ")
            if tight or digits:
                first[-1] = [pa, b, _merged_type(pt, t)]
                continue
        first.append([a, b, t])

    def part(typ, x, y):
        return typ in ("ADRESAS", "VIETA") or (typ == "KODAS" and POSTCODE.fullmatch(text[x:y]))
    out = []  # pass 2: names and address lines
    for a, b, t in first:
        if out:
            pa, pb, pt = out[-1]
            gap = text[pb:a]
            same = t == pt and t not in ("TEL", "DATA") and SAME_GAP.fullmatch(gap)
            addr = "ADRESAS" in (t, pt) and part(t, a, b) and part(pt, pa, pb) and ADDR_GAP.fullmatch(gap)
            if same or addr:
                out[-1] = [pa, b, _merged_type(pt, t)]
                continue
        out.append([a, b, t])
    for u in out:
        if u[2] == "TEL":
            u[2] = "KODAS"
    for u in out:  # a quoted name takes its closing quote too: „Debesų tiltas“
        if "„" in text[u[0]:u[1]] and text[u[1]:u[1] + 1] in "“”\"" and u[1] < len(text):
            u[1] += 1
    return out


# Dates that identify a person (decided 2026-12-03; Lithuanian only). Dates are otherwise visible.
# Only the date is hidden; the word saying what it is stays ("gimęs [DATA k4m]").
MONTHS = ("sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio", "liepos", "rugpjūčio", "rugsėjo",
          "spalio", "lapkričio", "gruodžio")
_NUM = r"(?:19|20)\d{2}\s?[-./ ]\s?\d{1,2}\s?[-./ ]\s?\d{1,2}(?!\d)|(?<!\d)\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?(?:19|20)\d{2}"
_TXT = r"(?:19|20)\d{2}\s*m\.?\s*(?:" + "|".join(MONTHS) + r")\s*\d{1,2}\s*d\.?"
_YEAR = r"(?:19|20)\d{2}(?=\s*m\.?(?!\s*(?:" + "|".join(MONTHS) + r")))"   # "1985 m." with no month after it
DATE_ANY = re.compile(rf"(?<!\d)(?:{_TXT}|{_NUM})", re.I)
_BORN = r"gim\.|gimęs|gimusi\w{0,2}|gimusio|gimė"
BIRTH = [  # (pattern, group holding the date)
    re.compile(rf"(?i)(?<!\w)(?:{_BORN}|gim\.?\s*data)[^\n\d]{{0,12}}?(?<!\d)({_TXT}|{_NUM}|{_YEAR})"),        # 1, 3
    re.compile(r"(?<!\w)g\.\s?((?:19|20)\d{2}\s?[-./]\s?\d{1,2}\s?[-./]\s?\d{1,2}(?!\d))"),                   # g. 1985-01-09
    re.compile(rf"(?i)(?<!\w)(?:gimimo\s+(?:data|metai|d\.)|gim\.\s*data)[^\d]{{0,40}}?(?<!\d)({_TXT}|{_NUM}|{_YEAR})"),  # 2
    re.compile(rf"(?i)(?<!\d)({_TXT}|{_NUM}|(?:19|20)\d{{2}})\s*(?:m\.\s*)?(?:{_BORN})(?!\w)"),                 # 4
]
AFTER_NAME = re.compile(rf"\s*(?:,|\()\s*({_NUM})\)?")                                                           # 5


def _date_key(s):
    """Year-month-day of a date in any of the forms above, or the year alone; None if not a real date."""
    import datetime
    s = s.lower()
    m = re.search(r"((?:19|20)\d{2})\s*m\.?\s*(" + "|".join(MONTHS) + r")\s*(\d{1,2})", s)
    if m:
        y, mo, d = int(m[1]), MONTHS.index(m[2]) + 1, int(m[3])
    else:
        n = [int(x) for x in re.findall(r"\d+", s)]
        if len(n) == 1 and 1900 <= n[0] <= datetime.date.today().year:
            return str(n[0])
        if len(n) != 3:
            return None
        y, mo, d = (n[0], n[1], n[2]) if n[0] >= 1900 else (n[2], n[1], n[0])
    try:
        day = datetime.date(y, mo, d)
    except ValueError:
        return None
    return day.isoformat() if day <= datetime.date.today() else None


def _age_ok(key, low=0, high=110):
    import datetime
    return bool(key) and low <= datetime.date.today().year - int(key[:4]) <= high


def _date_keys(mapping):
    return {e[5:]: label for e, label in (mapping or {}).items() if e.startswith("DATA|") and len(e) > 9}


def with_dates(texts, found, mapping=None):
    """Adds the birth dates (type DATA) to the masked units of each text: after a birth word
    (gim., gimęs, gimusi, gimė, "g." just before a date), near a label (Gimimo data: in the next
    cell or line too), before a birth word, or right after a hidden person's name with a comma or
    bracket when the year gives an age of 14-110. A full birth date found anywhere in the channel
    is hidden wherever it appears, in any format (also one found in an earlier masking run, from
    the mapping). Units overlapping a date give way to it."""
    dates, keys = [], set(_date_keys(mapping))
    for t, us in zip(texts, found):
        ds = []
        for rx in BIRTH:
            for m in rx.finditer(t):
                if rx is BIRTH[2] and t.count("\n", m.start(), m.start(1)) > 2:
                    continue
                k = _date_key(m[1])
                if k and _age_ok(k):
                    ds.append((m.start(1), m.end(1)))
                    if len(k) > 4:
                        keys.add(k)
        for a, b, typ in us:
            if typ == "ASMUO":
                m = AFTER_NAME.match(t, b)
                k = m and _date_key(m[1])
                if k and _age_ok(k, 14, 110):
                    ds.append((m.start(1), m.end(1)))
                    keys.add(k)
        dates.append(ds)
    for t, ds in zip(texts, dates):  # the same birth date elsewhere in the channel
        ds += [(m.start(), m.end()) for m in DATE_ANY.finditer(t) if _date_key(m[0]) in keys]
    out = []
    for us, ds in zip(found, dates):
        ds = sorted(set(ds))
        merged = []
        for a, b in ds:
            if merged and a < merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        keep = [list(u) for u in us if not any(u[0] < b and a < u[1] for a, b in merged)]
        out.append(sorted(keep + [[a, b, "DATA"] for a, b in merged]))
    return out


def fill_dates(segs, mapping):
    """Second pass for dates: a birth date hidden somewhere in the channel is hidden in these
    segments too (uploads masked before the date was found)."""
    keys = _date_keys(mapping)
    if not keys:
        return segs
    out = []
    for x in segs:
        if not isinstance(x, str):
            out.append(x)
            continue
        last = 0
        for m in DATE_ANY.finditer(x):
            label = keys.get(_date_key(m[0]))
            if label:
                out += [x[last:m.start()], [m[0], label]]
                last = m.end()
        out.append(x[last:])
    return [x for x in out if x != ""]


def _new_label(typ, used):
    while True:
        label = f"[{typ} " + "".join(secrets.choice(LABEL_CHARS) for _ in range(3)) + "]"
        if label not in used:
            used.add(label)
            return label


def _entity(text, a, b, typ):
    """What makes two masked units the same thing. A phone number by its full international form
    ((0 5) 211 43 87 = 8 5 2114387), any other code by its characters without spaces, a company
    name without its legal form and punctuation (UAB „Debesų tiltas“ = DEBESŲ TILTAS)."""
    s = text[a:b]
    if typ == "DATA":  # the same date in any format: 1985-01-09 = 1985 m. sausio 9 d.
        return "DATA|" + (_date_key(s) or "".join(WORD.findall(s)))
    if typ == "KODAS":
        tel = phones(s)
        if len(tel) == 1 and not s[:tel[0][0]].strip() and not s[tel[0][1]:].strip():
            return "KODAS|tel" + tel[0][2]
        return "KODAS|" + "".join(_key(w) for w in WORD.findall(s))
    keys = [_key(w) for w in WORD.findall(s)]
    if typ == "ORGANIZACIJA" and len(keys) > 1:
        keys = [k for k in keys if k not in LEGAL_FORMS] or keys
    return typ + "|" + " ".join(keys)


def apply(texts, spans, mapping=None, forced=None):
    """Segments per text (plain strings, and [original, placeholder] for masked units) and the
    mapping {entity: placeholder}, extended with anything new. Placeholders are typed, with a
    short random ID, never sequential: [ASMUO k4m]. Give the stored mapping back next time, so
    a placeholder keeps its meaning. A lone word of a person's or organisation's name gets the
    placeholder of the full name if it fits exactly one. `forced`: per text, (start, end, type)
    spans the user asked to hide; the keep lists do not undo them."""
    mapping = dict(mapping or {})
    used = set(mapping.values())
    originals_, texts = texts, [readable(t) for t in texts]  # same positions, without mail formatting
    forced = forced or [[] for _ in texts]
    found = [units(t, kept(t, dates.outside(t, [s if len(s) == 3 else (s[0], s[1], "KITA") for s in sp]))
                   + [tuple(f) for f in fs])  # dates stay visible (maskcore/dates.py); birth dates: with_dates
             for t, sp, fs in zip(texts, spans, forced)]
    found = with_dates(texts, found, mapping)
    for t, us in zip(texts, found):  # full names first, so lone words can link to them
        for a, b, typ in us:
            e = _entity(t, a, b, typ)
            if " " in e and e not in mapping:
                mapping[e] = _new_label(typ, used)
    index = {}
    for e, label in mapping.items():
        typ, words = e.split("|", 1)
        if " " in words and typ in NAMES:
            for w in words.split():
                index.setdefault((typ, w), set()).add(label)
    out = []
    for t, orig, us in zip(texts, originals_, found):
        segs, last = [], 0
        for a, b, typ in us:
            if a < last:
                continue
            e = _entity(t, a, b, typ)
            if e not in mapping:
                word = e.split("|", 1)[1]
                if typ in NAMES:  # the model may call one name a person here, a company there
                    other = [mapping[f"{x}|{word}"] for x in NAMES if f"{x}|{word}" in mapping]
                    hit = set(other) or index.get((typ, word), set()) | (
                        set() if " " in word else {l for x in NAMES for l in index.get((x, word), ())})
                else:
                    hit = set()
                mapping[e] = next(iter(hit)) if len(hit) == 1 else _new_label(typ, used)
            segs += [orig[last:a], [orig[a:b], mapping[e]]]
            last = b
        segs.append(orig[last:])
        out.append([s for s in segs if s != ""])
    names = _names(mapping)
    return [fill(sg, mapping, names) for sg in out], mapping


def _names(mapping):
    """{first word's key: [(keys of the whole name, placeholder)]} for the hidden people and
    organisations, longest names first."""
    out = {}
    for e, label in mapping.items():
        typ, words = e.split("|", 1)
        ks = tuple(words.split())
        if typ in NAMES and ks and sum(map(len, ks)) >= 3:
            out.setdefault(ks[0], []).append((ks, label))
    for v in out.values():
        v.sort(key=lambda x: -len(x[0]))
    return out


def fill(segs, mapping, names=None):
    """Second pass: a person or organisation hidden somewhere is hidden everywhere. Looks for the whole
    name (inflected forms too: Mėlynos = Mėlyna), written with capital letters, in the visible text and
    across parts already hidden as a name, and makes it one placeholder. The model decides each place
    by its context, so it misses a name where the context says little ("Skelbiama: Mėlyna") or hides
    only part of it ("DEBESŲ" of "DEBESŲ TILTO")."""
    names = _names(mapping) if names is None else names
    if not names:
        return segs
    words, _ = _keep_list()
    pos, hidden = 0, []  # hidden: (start, end, placeholder) of the masked segments
    for x in segs:
        n = len(x if isinstance(x, str) else x[0])
        if not isinstance(x, str):
            hidden.append((pos, pos + n, x[1]))
        pos += n
    orig = "".join(x if isinstance(x, str) else x[0] for x in segs)
    text = readable(orig)
    ws = [(m.start(), m.end(), _key(m[0])) for m in WORD.finditer(text)]
    found, i = [], 0
    while i < len(ws):
        step = 1
        for ks, label in names.get(ws[i][2], ()):
            part = ws[i:i + len(ks)]
            if (tuple(w[2] for w in part) != ks or not all(text[a].isupper() for a, _, _ in part)
                    or not all(SAME_GAP.fullmatch(text[p[1]:q[0]]) for p, q in zip(part, part[1:]))
                    or all(w[2] in words for w in part)):
                continue
            a, b = part[0][0], part[-1][1]
            over = [h for h in hidden if h[0] < b and a < h[1]]
            inside = all(a <= h[0] and h[1] <= b and h[2][1:].split(" ")[0] in NAMES for h in over)
            visible = any(not any(h[0] <= w[0] and w[1] <= h[1] for h in over) for w in part)
            if inside and visible:
                found.append((a, b, label))
                step = len(ks)
                break
        i += step
    if not found:
        return segs
    units_ = sorted([h for h in hidden if not any(a <= h[0] and h[1] <= b for a, b, _ in found)] + found)
    out, last = [], 0
    for a, b, label in units_:
        out += [orig[last:a], [orig[a:b], label]]
        last = b
    out.append(orig[last:])
    return [x for x in out if x != ""]


def lists_stamp(model=""):
    """Changes when a keep list, the units list or the model changes: stored masked texts are
    then redone (with the same mapping, so placeholders keep their meaning)."""
    h = hashlib.sha256(f"{model}|{RULES}".encode())
    for f in (KEEP_FILE, PUBLIC_FILE, UNITS_FILE):
        h.update(f.read_bytes() if f.exists() else b"")
    return h.hexdigest()[:16]


def originals(segments):
    """{entity: original wording} for the masked units in these segments."""
    out = {}
    for segs in segments:
        for x in segs:
            if isinstance(x, list):
                out.setdefault(_entity(readable(x[0]), 0, len(x[0]), x[1][1:].split(" ")[0]), x[0])
    return out


def as_sent(segs):
    return "".join(s if isinstance(s, str) else s[1] for s in segs)


if __name__ == "__main__":
    texts = sys.argv[1:] or ["Laba diena, rašo Jonas Petraitis, tel. +370 612 34567, el. p. jonas@firma.lt. "
                             "Gyvenu Liepų g. 5-1, LT-10101 Vilnius. Petraičiui skambinkite po pietų."]
    try:
        for segs in apply(texts, Masker().spans(texts))[0]:
            print(as_sent(segs))
    except (MaskError, ValueError) as e:
        sys.exit(f"error: {e}")
