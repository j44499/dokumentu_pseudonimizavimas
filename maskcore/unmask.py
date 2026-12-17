"""The map, and putting real values back into text an AI wrote with placeholders.

    new_map() / add(map, result)          the map of a batch: every placeholder with the original forms seen
    dumps(map) / loads(text)              the map file (JSON). It holds every real value: it stays on the user's PC
    unmask_text(text, map, choices=None) -> (text, Report)
    unmask_docx(data, map, choices=None) -> (bytes, Report)   read and written only in the extraction box

A placeholder gets its most frequent original form. Lithuanian needs the case the sentence asks for ("su
[ASMUO k4m]" -> "su Jonu Petraičiu"), which a program cannot always choose: Report.places lists every place with
its form and the other forms seen, so a program can show them and let the user pick; run again with
`choices` {place number: text} to put the user's picks (or own words) in. AIs sometimes drop the brackets or change the
spacing: "ASMUO k4m" and "[asmuo k4m]" are also recognised, but only for codes the map knows.
"""
import json
import re
from collections import Counter
from dataclasses import dataclass, field

from maskcore import mask

VERSION = 1
LOOSE = re.compile(r"(?:\[\s*|(?<!\w))(" + "|".join(mask.TYPES) + r")[ _-]+([" + mask.LABEL_CHARS + r"]{3})(?!\w)"
                   r"(?:\s*\])?", re.IGNORECASE)


@dataclass
class Report:
    replaced: int = 0
    unknown: list = field(default_factory=list)   # placeholders in the text that the map does not know
    forms: dict = field(default_factory=dict)     # placeholder -> its forms, where there were several
    places: list = field(default_factory=list)    # per place, in order: {"placeholder", "text", "forms"}
    segments: list = field(default_factory=list)  # unmask_text: plain strings and [as written, real text]


def new_map():
    return {"version": VERSION, "mapping": {}, "forms": {}}


def add(m, result):
    """Adds a masked file's placeholders and original forms (a maskcore.documents.Result) to the map."""
    m["mapping"] = dict(result.mapping)
    for segs in result.segments:
        for x in segs:
            if isinstance(x, list):
                c = m["forms"].setdefault(x[1], {})
                c[x[0]] = c.get(x[0], 0) + 1
    return m


def dumps(m):
    return json.dumps(m, ensure_ascii=False, indent=1, sort_keys=True)


def loads(text):
    m = json.loads(text)
    if not (isinstance(m, dict) and m.get("version") == VERSION and isinstance(m.get("forms"), dict)
            and all(mask.PLACEHOLDER.fullmatch(k) and isinstance(v, dict) for k, v in m["forms"].items())):
        raise ValueError("not a masking map")
    m.setdefault("mapping", {})
    return m


def _chosen(m):
    """placeholder -> the form to put back: the most frequent, the first seen on a tie."""
    return {ph: Counter(forms).most_common(1)[0][0] for ph, forms in m["forms"].items() if forms}


def _known(m):
    return {ph[1:-1].split(" ")[1]: ph for ph in m["forms"]}


def _spans(text, m, report):
    """[(start, end, placeholder)] of every placeholder in the text, strict or loose."""
    known, out = _known(m), []
    for x in LOOSE.finditer(text):
        ph = known.get(x[2].lower())
        strict = mask.PLACEHOLDER.fullmatch(x[0]) is not None
        if ph and ph[1:].split(" ")[0] == x[1].upper():
            out.append((x.start(), x.end(), ph))
        elif strict and x[0] not in report.unknown:
            report.unknown.append(x[0])
    return out


def _fill(text, m, report, chosen, choices, count):
    """Segments of `text`: plain strings and [placeholder as written, real text]. `count`: places before."""
    segs, last = [], 0
    for a, b, ph in _spans(text, m, report):
        forms = sorted(m["forms"][ph], key=lambda f: -m["forms"][ph][f])
        n = count + len(report.places)
        value = choices.get(n, chosen[ph])
        report.places.append({"placeholder": ph, "text": value, "forms": forms})
        if len(forms) > 1:
            report.forms[ph] = forms
        segs += [text[last:a], [text[a:b], value]]
        last = b
        report.replaced += 1
    segs.append(text[last:])
    return [x for x in segs if x != ""]


def unmask_text(text, m, choices=None):
    report = Report()
    segs = _fill(text, m, report, _chosen(m), dict(choices or {}), 0)
    report.segments = segs
    return "".join(x if isinstance(x, str) else x[1] for x in segs), report


def unmask_docx(data, m, choices=None, run=None):
    """The DOCX with placeholders replaced in place (body, tables, headers, comments ...), as masking edits it."""
    import base64
    from maskcore import documents, sandbox
    run = run or sandbox.run
    t = documents._box("docx-texts", data, run)
    report, chosen, choices = Report(), _chosen(m), dict(choices or {})
    segments = [_fill(item["text"], m, report, chosen, choices, 0) for item in t["texts"]]
    w = documents._box("docx-write", json.dumps({"file": documents._b64(data), "segments": segments}).encode(), run)
    return base64.b64decode(w["file"]), report
