"""Turn untrusted bytes into text. Runs only inside the worker process."""
import base64
import hashlib
import io
import os
import re
import zipfile
from datetime import timezone
from email import message_from_bytes, policy
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from xml.etree import ElementTree

MAX_TEXT = 2_000_000
MAX_PDF_PAGES = 2000
MAX_XML = 50_000_000
MAX_ATTACHMENTS = 100
MAX_DEPTH = 5
MSGID = re.compile(r"<([^<>\s]+)>")
BLOCKS = {"p", "div", "br", "tr", "li", "table", "blockquote",
          "h1", "h2", "h3", "h4", "h5", "h6"}


def ocr_ready():
    """Whether the OCR worker (Surya) is installed: the main program says so when it starts this box, so
    the box never imports main-program code."""
    return os.environ.get("MASKCORE_OCR_READY") == "1"


def clean(s):
    s = str(s).encode("utf-8", "replace").decode("utf-8")
    return s.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")


def bounded(text, status="ok"):
    text = clean(text).strip()
    if len(text) > MAX_TEXT:
        return text[:MAX_TEXT], "truncated"
    return text, status


def bounded_spans(text, spans, status="ok"):
    """bounded() for a text whose hidden spans must follow it (clean() keeps positions here: the
    HTML reader already left out NUL and carriage returns)."""
    lead = len(text) - len(text.lstrip())
    out, status = bounded(text, status)
    return out, status, [(max(0, a - lead), min(len(out), b - lead), w) for a, b, w in spans if min(len(out), b - lead) > max(0, a - lead)]


def _without(text, spans):
    out, pos = [], 0
    for a, b, _ in sorted(spans):
        out.append(text[pos:a])
        pos = max(pos, b)
    return "".join(out) + text[pos:]


URLISH = re.compile(r"\S+@\S+|\b(?:https?://|www\.)\S+|<[^>]*>|\[[^\]]*\]")


def plain_only(text, html_visible):
    """Lines of an email's plain-text part that its HTML part (what the reader sees) does not show:
    [(start, end, why)]. A line counts when it has 4+ words and 70%+ of them are missing from the visible
    HTML (web and email addresses left out: the HTML shows link text instead)."""
    seen = {w for w in re.findall(r"\w+", html_visible.lower()) if not w.isdigit()}
    out, pos = [], 0
    for line in text.split("\n"):
        words = [w for w in re.findall(r"\w+", URLISH.sub(" ", line).lower()) if not w.isdigit()]
        if len(words) >= 4 and sum(w not in seen for w in words) >= 0.7 * len(words):
            a, b = pos + len(line) - len(line.lstrip()), pos + len(line.rstrip())
            if out and not text[out[-1][1]:a].strip():
                out[-1] = (out[-1][0], b, out[-1][2])
            else:
                out.append((a, b, "tik tekstinėje dalyje"))
        pos += len(line) + 1
    return out


def decode(data, charset=None):
    for cs in (charset, "utf-8", "cp1257"):
        try:
            return data.decode(cs)
        except (LookupError, UnicodeError, TypeError):
            pass
    return data.decode("utf-8", "replace")


VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
NOT_SHOWN = {"script", "style", "head", "title", "template"}
NAMED = {"white": (255, 255, 255), "black": (0, 0, 0), "transparent": None}


def _color(v):
    """(r, g, b), None for transparent, or "?" when it cannot be read."""
    v = (v or "").strip().lower()
    if v in NAMED:
        return NAMED[v]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        h = m[1] if len(m[1]) == 6 else "".join(c * 2 for c in m[1])
        return tuple(int(h[k:k + 2], 16) for k in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(\s*(\d+)%?\s*[, ]\s*(\d+)%?\s*[, ]\s*(\d+)%?\s*(?:[,/]\s*([\d.]+)(%?))?\s*\)", v)
    if m:
        if m[4] is not None and float(m[4]) / (100 if m[5] else 1) <= 0.05:
            return None
        return tuple(min(255, int(m[k])) for k in (1, 2, 3))
    return "?"


def _px(v):
    """A length in pixels (0 for 0), or None."""
    m = re.fullmatch(r"\s*(-?[\d.]+)\s*(px|pt|em|rem|%|)\s*", v or "")
    if not m:
        return None
    n = float(m[1])
    return n * {"px": 1, "": 1, "pt": 4 / 3, "em": 16, "rem": 16, "%": 0.16}[m[2]]


def _decls(style):
    out = {}
    for part in (style or "").split(";"):
        k, _, v = part.partition(":")
        if v:
            out[k.strip().lower()] = v.replace("!important", "").strip().lower()
    return out


def _css_rules(css):
    """Simple rules of a <style> block: [(tag, classes, id, declarations)]. Rules inside @media and the
    like apply only on some screens, so they are left out; selectors other than tag, .class and #id too."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    flat, depth, i = [], 0, 0
    while i < len(css):  # drop @-blocks with their nested braces
        if css[i] == "@" and depth == 0:
            j = css.find("{", i)
            k = css.find(";", i)
            if j < 0 or (0 <= k < j):
                i = (k + 1) if k >= 0 else len(css)
                continue
            d, j = 1, j + 1
            while j < len(css) and d:
                d += {"{": 1, "}": -1}.get(css[j], 0)
                j += 1
            i = j
            continue
        flat.append(css[i])
        i += 1
    rules = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", "".join(flat)):
        decls = _decls(body)
        for one in sel.split(","):
            m = re.fullmatch(r"\s*([a-z][a-z0-9]*)?((?:\.[\w-]+)*)(#[\w-]+)?((?:\.[\w-]+)*)\s*", one.strip().lower())
            if m and (m[1] or m[2] or m[3] or m[4]):
                rules.append((m[1], set(c for c in (m[2] + m[4]).split(".") if c), (m[3] or "")[1:], decls))
    return rules


def _hidden_by(d, attrs, bg):
    """Why an element's text is not visible to the reader, or None."""
    if "hidden" in attrs:
        return "hidden"
    if d.get("display") == "none":
        return "display:none"
    if d.get("visibility") in ("hidden", "collapse"):
        return "visibility:hidden"
    if d.get("mso-hide") == "all":
        return "mso-hide:all"
    try:
        if "opacity" in d and float(d["opacity"].rstrip("%")) / (100 if d["opacity"].endswith("%") else 1) <= 0.05:
            return "opacity:0"
    except ValueError:
        pass
    size = _px(d.get("font-size"))
    if size is not None and size <= 2:
        return "mažas šriftas"
    clipped = d.get("overflow") == "hidden" or d.get("overflow-y") == "hidden" or d.get("overflow-x") == "hidden"
    for k in ("max-height", "height", "max-width", "width"):
        if clipped and _px(d.get(k)) == 0:
            return k + ":0"
    if d.get("position") in ("absolute", "fixed") and any((_px(d.get(k)) or 0) <= -500 for k in ("left", "top", "right")):
        return "už ekrano ribų"
    if (_px(d.get("text-indent")) or 0) <= -500:
        return "už ekrano ribų"
    if re.fullmatch(r"rect\(\s*0(px)?[\s,]+0(px)?[\s,]+0(px)?[\s,]+0(px)?\s*\)", d.get("clip", "")) or \
            re.search(r"inset\(\s*50%|circle\(\s*0", d.get("clip-path", "")):
        return "clip"
    if re.search(r"scale\(\s*0(\.0*)?\s*[,)]", d.get("transform", "")):
        return "transform:scale(0)"
    color = _color(d.get("color", attrs.get("color", "")))  # attrs: <font color=…>
    if color is None and ("color" in d or "color" in attrs):
        return "permatoma spalva"
    if isinstance(color, tuple):
        if bg is None and min(color) >= 245:
            return "balta ant balto"
        if isinstance(bg, tuple) and sum((a - b) ** 2 for a, b in zip(color, bg)) < 400:
            return "teksto spalva kaip fono"
        if (bg is None and min(color) >= 230) or (isinstance(bg, tuple) and sum((a - b) ** 2 for a, b in zip(color, bg)) < 2100):
            return PALE
    return None


class _Html(HTMLParser):
    """HTML as text, keeping track of text the reader cannot see (styling that hides it): pieces of
    (text, why hidden or None)."""
    def __init__(self):
        super().__init__()
        self.out, self.stack, self.rules, self.css = [], [], [], None

    def _state(self):
        return self.stack[-1][1:] if self.stack else (None, None, 0)

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        why, bg, skip = self._state()
        if tag == "style":
            self.css = []
        d = {}
        classes, ident = set(a.get("class", "").lower().split()), a.get("id", "").lower()
        for rtag, rcls, rid, decls in self.rules:
            if (not rtag or rtag == tag) and rcls <= classes and (not rid or rid == ident):
                d.update(decls)
        d.update(_decls(a.get("style")))
        own_bg = _color(d.get("background-color") or (d.get("background", "").split() or [""])[0] or a.get("bgcolor", ""))
        if own_bg != "?" and (d.get("background-color") or d.get("background") or a.get("bgcolor")):
            bg = own_bg
        own = _hidden_by(d, a, bg)
        if why == PALE and (own or "color" in d or "color" in a):  # pale text inside: its own colour or a real hiding wins
            why = own
        else:
            why = why or own
        skip = skip + (tag in NOT_SHOWN)
        if tag not in VOID:
            self.stack.append((tag, why, bg, skip))
        if tag in BLOCKS:
            self.out.append(("\n", None))
        elif tag in ("td", "th"):
            self.out.append(("\t", None))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag == "style" and self.css is not None:
            self.rules += _css_rules("".join(self.css))
            self.css = None
        for k in range(len(self.stack) - 1, -1, -1):  # close up to the matching tag, if open
            if self.stack[k][0] == tag:
                del self.stack[k:]
                break
        if tag in BLOCKS:
            self.out.append(("\n", None))

    def handle_data(self, data):
        if self.css is not None:
            self.css.append(data)
            return
        why, _, skip = self._state()
        if not skip:
            self.out.append((re.sub(r"\s+", " ", data.replace("\x00", "")), why))


def html_parts(s):
    """(text, hidden): the text as html_text gives it, and [(start, end, why)] of the text the reader
    cannot see because styling hides it."""
    p = _Html()
    p.feed(s)
    p.close()
    text, spans = "", []
    for piece, why in p.out:
        if why and piece.strip():
            if spans and spans[-1][2] == why and not text[spans[-1][1]:].strip():
                spans[-1] = (spans[-1][0], len(text) + len(piece), why)  # one hidden run
            else:
                spans.append((len(text), len(text) + len(piece), why))
        text += piece
    # blank lines collapsed and the ends trimmed, as before, with every position carried along
    keep, new, pos = [], [], 0
    for m in re.finditer(r"\n\s*\n+", text):
        keep.append((pos, m.start(), None))
        keep.append((m.start(), m.end(), "\n\n"))
        pos = m.end()
    keep.append((pos, len(text), None))
    where = [0] * (len(text) + 1)
    out = []
    for a, b, rep in keep:
        base = sum(map(len, out))
        if rep is None:
            for k in range(a, b + 1):
                where[k] = base + (k - a)
            out.append(text[a:b])
        else:
            for k in range(a, b + 1):
                where[k] = base if k < b else base + len(rep)
            out.append(rep)
    text = "".join(out)
    lead = len(text) - len(text.lstrip())
    final = text.strip()
    hidden = []
    for a, b, why in spans:
        a, b = max(0, where[a] - lead), min(len(final), where[b] - lead)
        while a < b and final[a].isspace():
            a += 1
        while b > a and final[b - 1].isspace():
            b -= 1
        if a < b:
            hidden.append((a, b, why))
    return final, hidden


def html_text(s):
    return html_parts(s)[0]


def pdf(data):
    text, status, _, _ = pdf_info(data)
    return text, status


PDF_SHOW = (b"Tj", b"TJ", b"'", b'"')
PDF_FILL = (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*")
PDF_PAINT = PDF_FILL + (b"n", b"S", b"s")
PALE = "blyškus tekstas"  # visible but easy to miss: wrapped, not removed (all formats)


def _pdf_layers_off(reader):
    """Object numbers of the optional content groups (layers) a PDF hides by default."""
    try:
        props = reader.trailer["/Root"]["/OCProperties"]
        cfg = props["/D"]
        ids = lambda key, d: {x.idnum for x in d.get(key, []) if hasattr(x, "idnum")}
        off = ids("/OFF", cfg)
        if cfg.get("/BaseState") == "/OFF":
            off |= ids("/OCGs", props) - ids("/ON", cfg)
        return off
    except Exception:
        return set()


def _font_widths(font):
    """(bytes per code, {code: width}) of a font's width table, or None when it has none."""
    try:
        font = font.get_object()
        if font.get("/Subtype") == "/Type0":
            desc = font["/DescendantFonts"][0].get_object()
            w, out, k = desc.get("/W", []), {}, 0
            while k + 1 < len(w):
                first = int(w[k])
                if isinstance(w[k + 1], list):
                    for n, v in enumerate(w[k + 1][:MAX_PIECES]):
                        out[first + n] = float(v)
                    k += 2
                else:
                    last, v = int(w[k + 1]), float(w[k + 2])
                    for c in range(first, min(last, first + MAX_PIECES) + 1):
                        out[c] = v
                    k += 3
            return 2, out
        if "/Widths" not in font:
            return None
        first = int(font.get("/FirstChar", 0))
        return 1, {first + n: float(v) for n, v in enumerate(font["/Widths"])}
    except Exception:
        return None


PDF_DIAGNOSE = None  # a function(records, drawn, page box), for diagnosing findings with numbers only (no text)


def _pdf_page(page, layers_off=frozenset()):
    """(text, hidden) of one page: the text pypdf extracts, and [(start, end, why)] of the parts the reader
    cannot see or may easily miss (PALE). A piece of extracted text takes the reasons of the text it came
    from; a line where only part is hidden is "pdf-mixed:" (pypdf cannot say which part). A page that is
    mostly invisible or picture-covered text over a large picture is a scan's searchable text layer: that
    text is not counted (comparing it with the page image needs OCR)."""
    state = {"fill": (0.0, 0.0, 0.0), "tr": 0, "size": 0.0, "clip": None, "alpha": 1.0, "opaque": True, "font": None,
             "tz": 100.0}
    stack, layers, drawn, shows, pieces = [], [], [], [], []
    path = {"rects": [], "pts": [], "curved": False}
    try:
        box = [float(x) for x in page.mediabox]
    except Exception:
        box = [0.0, 0.0, 612.0, 792.0]
    res = page.get("/Resources") or {}

    def lookup(kind, name):
        try:
            return res[kind].raw_get(name)
        except Exception:
            return None

    def at(cm, x, y):
        return x * cm[0] + y * cm[2] + cm[4], x * cm[1] + y * cm[3] + cm[5]

    def bbox(pts):
        return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

    def inside(b, pt, pad=0.0):
        return b[0] - pad <= pt[0] <= b[2] + pad and b[1] - pad <= pt[1] <= b[3] + pad

    def nums(args):
        out = []
        for a in args:
            try:
                out.append(float(a))
            except (TypeError, ValueError):
                pass
        return out

    def layer_hidden(args):
        if len(args) < 2 or args[0] != "/OC":
            return False
        ref = lookup("/Properties", args[1]) if not hasattr(args[1], "keys") else args[1]
        if ref is None:
            return False
        if hasattr(ref, "idnum") and ref.idnum in layers_off:
            return True
        obj = ref.get_object() if hasattr(ref, "get_object") else ref
        if obj.get("/Type") == "/OCMD":  # a set of layers: shown when any is on
            groups = obj.raw_get("/OCGs") if "/OCGs" in obj else None
            groups = list(groups.get_object()) if hasattr(groups, "get_object") and isinstance(groups.get_object(), list) \
                else ([groups] if groups is not None else [])
            ids = [g.idnum for g in groups if hasattr(g, "idnum")]
            return bool(ids) and all(i in layers_off for i in ids)
        return False

    def zero_width(args):
        """(characters drawn, of which take no space) for a text show, from the font's width table."""
        font = state["font"]
        if not font:
            return 0, 0
        step, widths = font
        data = b""
        for a in (args[-1:] if args else []):
            for item in (a if isinstance(a, list) else [a]):
                if isinstance(item, (bytes, str)):
                    data += item.get_original_bytes() if hasattr(item, "get_original_bytes") else \
                        (item if isinstance(item, bytes) else item.encode("latin-1", "replace"))
        codes = [int.from_bytes(data[k:k + step], "big") for k in range(0, len(data) - step + 1, step)]
        codes = [c for c in codes if not (step == 1 and c == 32)]
        return len(codes), sum(1 for c in codes if widths.get(c) == 0)

    def end_path():
        path["rects"], path["pts"], path["curved"] = [], [], False

    def visit(op, args, cm, tm):
        try:
            if op == b"q":
                stack.append(dict(state))
            elif op == b"Q" and stack:
                state.update(stack.pop())
            elif op in (b"BDC", b"BMC"):
                layers.append(op == b"BDC" and layer_hidden(args))
            elif op == b"EMC" and layers:
                layers.pop()
            elif op in (b"rg", b"g", b"k", b"sc", b"scn"):
                v = nums(args)
                if len(v) == 1:
                    state["fill"] = (v[0],) * 3
                elif len(v) == 3:
                    state["fill"] = tuple(v)
                elif len(v) == 4:
                    c, m, y, k = v
                    state["fill"] = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
            elif op == b"gs":
                gs = lookup("/ExtGState", args[0])
                gs = gs.get_object() if gs is not None else {}
                if "/ca" in gs:
                    state["alpha"] = float(gs["/ca"])
                if "/BM" in gs or "/ca" in gs:
                    state["opaque"] = state["alpha"] >= 0.99 and str(gs.get("/BM", "/Normal")) in ("/Normal", "/Compatible")
            elif op == b"Tr":
                state["tr"] = int(float(args[0]))
            elif op == b"Tz":
                state["tz"] = float(args[0])
            elif op == b"Tf":
                state["size"] = float(args[1])
                f = lookup("/Font", args[0])
                state["font"] = _font_widths(f) if f is not None else None
            elif op == b"re":
                x, y, w, h = nums(args)[:4]
                path["rects"].append(bbox([at(cm, x + dx, y + dy) for dx in (0, w) for dy in (0, h)]))
            elif op in (b"m", b"l", b"c", b"v", b"y"):
                v = nums(args)
                path["pts"] += [at(cm, v[k], v[k + 1]) for k in range(0, len(v) - 1, 2)]
                path["curved"] = True
            elif op in (b"W", b"W*"):
                if path["rects"] and not path["curved"]:  # a rectangle clip; other shapes: not followed (v2)
                    b = bbox([(r[0], r[1]) for r in path["rects"]] + [(r[2], r[3]) for r in path["rects"]])
                    c = state["clip"] or b
                    state["clip"] = (max(b[0], c[0]), max(b[1], c[1]), min(b[2], c[2]), min(b[3], c[3]))
            elif op in PDF_PAINT:
                if op in PDF_FILL:
                    for r in path["rects"]:
                        drawn.append(("fill", r, state["fill"], state["opaque"]))
                    if path["pts"]:  # another shape: under text it makes the colour unknown, never covers (v2)
                        drawn.append(("shape", bbox(path["pts"] + [(r[0], r[1]) for r in path["rects"]]), None, False))
                end_path()
            elif op == b"Do":
                xo = lookup("/XObject", args[0])
                xo = xo.get_object() if xo is not None else None
                if xo is not None and xo.get("/Subtype") == "/Image":
                    opaque = state["opaque"] and "/SMask" not in xo and "/Mask" not in xo and not xo.get("/ImageMask")
                    drawn.append(("image", bbox([at(cm, dx, dy) for dx in (0, 1) for dy in (0, 1)]), None, opaque))
            elif op in PDF_SHOW:
                fs = state["size"]
                trm = [tm[0] * cm[0] + tm[1] * cm[2], tm[0] * cm[1] + tm[1] * cm[3],
                       tm[2] * cm[0] + tm[3] * cm[2], tm[2] * cm[1] + tm[3] * cm[3]]
                eff = fs * abs(trm[0] * trm[3] - trm[1] * trm[2]) ** 0.5
                text_at = lambda x, y: at(cm, x * tm[0] + y * tm[2] + tm[4], x * tm[1] + y * tm[3] + tm[5])
                base, top = text_at(0.3 * fs, 0.15 * fs), text_at(0.3 * fs, 0.55 * fs)
                n, zero = zero_width(args)
                rec = {"why": None, "pts": (base, top), "n": len(drawn), "color": state["fill"], "size": eff,
                       "clip": state["clip"]}
                if any(layers):
                    rec["why"] = "išjungtas sluoksnis"
                elif state["tr"] in (3, 7):
                    rec["why"] = "nematomas tekstas"
                elif state["alpha"] <= 0.05:
                    rec["why"] = "permatomas tekstas"
                elif 0 <= eff <= 1.0:
                    rec["why"] = "mažas šriftas"
                elif not inside(box, base, 5):
                    rec["why"] = "už puslapio ribų"
                elif state["clip"] and not inside(state["clip"], top, 2) and not inside(state["clip"], base, 2):
                    rec["why"] = "apkirptas (nepiešiamas)"
                elif (n and zero == n) or abs(state["tz"]) <= 5:
                    rec["why"] = "nulinio pločio ženklai"
                shows.append(rec)
                if n and 3 <= zero < n:  # some characters take no space: the line is partly hidden
                    shows.append({"why": None, "pts": None})
                    rec["why"] = rec["why"] or "nulinio pločio ženklai"
        except Exception:  # an odd operator never stops the text
            pass

    def text_piece(text, cm, tm, font, size):
        if text.strip():
            pieces.append((text, shows[:]))
            shows.clear()
        else:
            pieces.append((text, []))

    text = page.extract_text(visitor_operand_before=visit, visitor_text=text_piece) or ""
    if "".join(t for t, _ in pieces) != text:  # not the pieces we expected: no findings rather than wrong ones
        return text, []
    for t, recs in pieces:  # covered by what is drawn later; colour against what is under it
        for r in recs:
            if r["why"] or not r.get("pts"):
                continue
            base, top = r["pts"]
            over = [d for d in drawn[r["n"]:] if d[3] and d[0] in ("fill", "image") and inside(d[1], base) and inside(d[1], top)]
            if over:
                r["why"] = "uždengtas paveikslu" if over[-1][0] == "image" else "uždengtas figūra"
                continue
            under = next((d for d in reversed(drawn[:r["n"]]) if inside(d[1], base)), None)
            if under is not None and under[0] != "fill":
                continue  # over a picture or another shape: the colour under the text is not known
            bg = under[2] if under else (1.0, 1.0, 1.0)
            dist = sum((a - b) ** 2 for a, b in zip(r["color"], bg)) ** 0.5
            if dist < 0.08:
                r["why"] = "balta ant balto" if min(bg) >= 0.96 else "teksto spalva kaip fono"
            elif dist < 0.18:
                r["why"] = PALE
    area = (box[2] - box[0]) * (box[3] - box[1]) or 1
    covered = sum(max(0, d[1][2] - d[1][0]) * max(0, d[1][3] - d[1][1]) for d in drawn if d[0] == "image")
    layer_chars = sum(len(t) for t, rs in pieces if rs and all(r["why"] in ("nematomas tekstas", "uždengtas paveikslu") for r in rs))
    if covered >= 0.5 * area and layer_chars >= 0.5 * max(1, sum(len(t) for t, _ in pieces if t.strip())):
        for _, rs in pieces:  # a scan's text layer
            for r in rs:
                if r["why"] in ("nematomas tekstas", "uždengtas paveikslu"):
                    r["why"] = None
    if PDF_DIAGNOSE:
        PDF_DIAGNOSE([(len(t), recs) for t, recs in pieces], drawn, box)
    hidden, pos = [], 0
    for t, recs in pieces:
        whys = [r["why"] for r in recs]
        hid = [w for w in whys if w and w != PALE]
        if hid and None not in whys and PALE not in whys:
            hidden.append((pos, pos + len(t), "pdf:" + hid[0]))
        elif hid:
            hidden.append((pos, pos + len(t), "pdf-mixed:" + hid[0]))
        elif PALE in whys:
            hidden.append((pos, pos + len(t), "pdf:" + PALE))
        pos += len(t)
    return text, hidden


def pdf_info(data):
    """(text, status, pages to OCR later, hidden). With Surya installed, scanned pages are only queued:
    the OCR worker reads them later (about 90 s a page), so an upload never waits for it."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        return "", "encrypted", [], []
    texts, spans, size, status = [], [], 0, "ok"
    layers_off = _pdf_layers_off(reader)
    for i, page in enumerate(reader.pages):
        if i >= MAX_PDF_PAGES or size > MAX_TEXT:
            status = "truncated"
            break
        t, hs = _pdf_page(page, layers_off)
        texts.append(t)
        spans.append(hs)
        size += len(t)
    joined, hidden = "", []
    for i, (t, hs) in enumerate(zip(texts, spans)):
        head = ("\n\n" if i else "") + f"[page {i + 1}]\n"
        hidden += [(len(joined) + len(head) + a, len(joined) + len(head) + b, w) for a, b, w in hs]
        joined += head + t
    # Scanned pages: the scanner's own text layer is often poor (47% real words on a test page).
    from maskcore.shared import ocr
    pages = [i + 1 for i, t in enumerate(texts) if ocr.needs_ocr(t)]
    if pages and ocr_ready():
        text, st, hidden = bounded_spans(joined, hidden, status)
        return text, ("ocr_pending" if st == "ok" else st), pages[:ocr.MAX_PAGES], hidden
    empty = sum(not t.strip() for t in texts)
    if empty == len(texts):
        return "", "needs_ocr", [], []
    if empty and status == "ok":
        status = "partial_needs_ocr"
    text, status, hidden = bounded_spans(joined, hidden, status)
    return text, status, [], hidden


# Hidden text in Word files is wrapped in private-use marker characters while a reader reworks the text
# (fields, table marks, blank lines); _unmark() then turns them into positions. Any such characters
# already in a document are removed first, so a document cannot forge them.
UNSURE = "balta, fonas nežinomas"  # white text where the reader cannot tell the background (.doc table cells)
WHY_WORD = ("slėpimo žymė", "balta ant balto", "mažas šriftas", "teksto spalva kaip fono", "blyškus tekstas", UNSURE)
OPEN = {w: chr(0xE010 + k) for k, w in enumerate(WHY_WORD)}
CLOSE = ""
MARKS = re.compile("[-]")


def _unmark(text):
    """(text without markers, [(start, end, why)]) from text with hidden parts wrapped in markers."""
    out, spans, open_at, why = [], [], None, None
    back = {v: k for k, v in OPEN.items()}
    n = 0
    for ch in text:
        if ch in back:
            if open_at is None:
                open_at, why = n, back[ch]
        elif ch == CLOSE:
            if open_at is not None and n > open_at:
                if spans and spans[-1][2] == why and not "".join(out[spans[-1][1]:open_at]).strip():
                    spans[-1] = (spans[-1][0], n, why)
                else:
                    spans.append((open_at, n, why))
            open_at = None
        else:
            out.append(ch)
            n += 1
    if open_at is not None and n > open_at:
        spans.append((open_at, n, why))
    text = "".join(out)
    tidy = []
    for a, b, w in spans:  # no blank-only findings; no leading or trailing blanks
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            tidy.append((a, b, w))
    return text, tidy


def _hex_rgb(v):
    v = (v or "").strip().lower()
    return tuple(int(v[k:k + 2], 16) for k in (0, 2, 4)) if re.fullmatch(r"[0-9a-f]{6}", v) else None


HIGHLIGHT = {"white": (255, 255, 255), "lightgray": (192, 192, 192), "yellow": (255, 255, 0), "green": (0, 255, 0),
             "cyan": (0, 255, 255)}


def _word_why(props, bg, bg_known=True):
    """Why a Word run is not visible (props: vanish, color, theme, sz), on background bg (None = white;
    with bg_known False, None means not known: white text is then UNSURE, wrapped rather than removed)."""
    if props.get("vanish"):
        return "slėpimo žymė"
    sz = props.get("sz")
    if sz is not None and sz <= 4:  # half-points: 2 pt or less
        return "mažas šriftas"
    color = props.get("color")
    if props.get("theme") in ("background1", "bg1", "light1"):
        color = (255, 255, 255)
    if color:
        if (bg is None or min(bg) >= 245) and min(color) >= 245:
            return "balta ant balto" if bg is not None or bg_known else UNSURE
        if bg is not None and sum((a - b) ** 2 for a, b in zip(color, bg)) < 400:
            return "teksto spalva kaip fono"
        if ((bg is None or min(bg) >= 245) and min(color) >= 230) or (bg is not None and sum((a - b) ** 2 for a, b in zip(color, bg)) < 2100):
            return PALE
    return None


def _rpr(el, w):
    """The character properties set in a w:rPr (or a style's), as a dict."""
    out = {}
    if el is None:
        return out
    v = el.find(w + "vanish")
    if v is not None:
        out["vanish"] = v.get(w + "val", "true").lower() not in ("0", "false", "off")
    c = el.find(w + "color")
    if c is not None:
        if c.get(w + "val", "").lower() == "auto":
            out["color"] = None
        else:
            out["color"] = _hex_rgb(c.get(w + "val"))
        if c.get(w + "themeColor"):
            out["theme"] = c.get(w + "themeColor").lower()
    z = el.find(w + "sz")
    if z is not None and (z.get(w + "val") or "").isdigit():
        out["sz"] = int(z.get(w + "val"))
    h = el.find(w + "highlight")
    if h is not None and h.get(w + "val", "none").lower() != "none":
        out["bg"] = HIGHLIGHT.get(h.get(w + "val").lower(), (0, 0, 0))
    sh = el.find(w + "shd")
    if sh is not None and _hex_rgb(sh.get(w + "fill")):
        out["bg"] = _hex_rgb(sh.get(w + "fill"))
    return out


def docx(data):
    """(text, status) of a DOCX file; hidden text (hidden property, white or tiny text, text the colour of
    its shading, set directly or by its style) wrapped in markers for _unmark()."""
    out, budget = [], MAX_XML
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if re.fullmatch(
            r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml", n)]
        if "word/document.xml" not in names:
            raise ValueError("not a DOCX file")

        def read(name):
            nonlocal budget
            with z.open(name) as f:
                xml = f.read(budget + 1)
            budget -= len(xml)
            if budget < 0:
                raise ValueError("DOCX expands beyond the size limit")
            # Word never emits DTDs; NULs mean UTF-16, which could hide one.
            if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml or b"\x00" in xml:
                raise ValueError("DOCX contains a forbidden XML construct")
            return ElementTree.fromstring(xml)
        styles, default = {}, {}
        if "word/styles.xml" in z.namelist():
            root = read("word/styles.xml")
            w = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            d = root.find(f"{w}docDefaults/{w}rPrDefault/{w}rPr")
            default = _rpr(d, w)
            for st in root.iter(w + "style"):
                based = st.find(w + "basedOn")
                styles[st.get(w + "styleId")] = (based.get(w + "val") if based is not None else None, _rpr(st.find(w + "rPr"), w))

        def style_props(sid, seen=()):
            if not sid or sid not in styles or sid in seen:
                return {}
            based, props = styles[sid]
            return style_props(based, seen + (sid,)) | props
        for name in sorted(names, key=lambda n: (n != "word/document.xml", n)):
            root = read(name)
            w = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            if name != "word/document.xml":
                out.append(f"\n[{name[5:-4]}]\n")
            parent = {c: p for p in root.iter() for c in p}

            def run_why(r):
                bg, pstyle, node = None, None, parent.get(r)
                while node is not None:  # paragraph style; shading of the paragraph or table cell
                    tag = node.tag.rsplit("}", 1)[-1]
                    if tag == "p" and pstyle is None:
                        ps = node.find(f"{w}pPr/{w}pStyle")
                        pstyle = ps.get(w + "val") if ps is not None else ""
                    if bg is None and tag in ("p", "tc"):
                        sh = node.find(f"{w}{'pPr' if tag == 'p' else 'tcPr'}/{w}shd")
                        if sh is not None and _hex_rgb(sh.get(w + "fill")):
                            bg = _hex_rgb(sh.get(w + "fill"))
                    node = parent.get(node)
                rpr = r.find(w + "rPr")
                rs = rpr.find(w + "rStyle") if rpr is not None else None
                props = default | style_props(pstyle) | style_props(rs.get(w + "val") if rs is not None else None) | _rpr(rpr, w)
                return _word_why(props, props.get("bg", bg))
            cache = {}
            for el in root.iter():
                tag = el.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    out.append("\n")
                elif tag == "tab":
                    out.append("\t")
                elif tag == "br":
                    out.append("\n")
                elif tag in ("t", "delText") and el.text:
                    text = MARKS.sub("", el.text)
                    r = parent.get(el)
                    if r is not None and r not in cache:
                        cache[r] = run_why(r)
                    why = cache.get(r)
                    text = text if tag == "t" else f"[deleted: {text}]"
                    out.append(OPEN[why] + text + CLOSE if why else text)
    return bounded("".join(out))


OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # Word 97-2003, and encrypted DOCX
MAX_PIECES = 100_000


def word_kind(data):
    """What a Word file really is, by its first bytes (a .doc may hold any of these)."""
    head = data[:2048].lstrip()
    if data.startswith(OLE):
        return "ole"
    if data.startswith(b"PK\x03\x04"):
        return "docx"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    low = head[:1024].lower()
    if low.startswith(b"mime-version:") or b"multipart/related" in low:
        return "mht"
    if low.startswith((b"<html", b"<!doctype html", b"<?xml")) or b"<html" in low:
        return "html"
    return None


def word97(data):
    """Text of a Word 97-2003 document (also what today's Word writes as .doc), read through the
    document's piece table: the main text, then footnotes, headers and footers, comments, endnotes
    and text boxes, as the DOCX reader does. Word 6/95 files are not read."""
    import struct

    import olefile
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if ole.exists("EncryptionInfo") or ole.exists("EncryptedPackage"):
            return "", "encrypted"  # a password-protected DOCX is an OLE container too
        if not ole.exists("WordDocument"):
            raise ValueError("not a Word document")
        wd = ole.openstream("WordDocument").read()
        u16 = lambda o: struct.unpack_from("<H", wd, o)[0]
        u32 = lambda o: struct.unpack_from("<I", wd, o)[0]
        if u16(0) != 0xA5EC:
            raise ValueError("not a Word document")
        if u16(2) < 0xC1:
            return "", "unsupported"  # Word 6/95
        flags = u16(0x0A)
        if flags & 0x0100:
            return "", "encrypted"
        table = "1Table" if flags & 0x0200 else "0Table"
        if not ole.exists(table):
            raise ValueError("table stream missing")
        tb = ole.openstream(table).read()
    pos = 32
    pos += 2 + u16(pos) * 2              # fibRgW
    lw = pos + 2                         # fibRgLw
    # FibRgLw97: ccpText, ccpFtn, ccpHdd, (macros), ccpAtn, ccpEdn, ccpTxbx, ccpHdrTxbx, in text order
    stories = [(name, u32(lw + 4 * k)) for name, k in (("", 3), ("footnotes", 4), ("headers", 5), ("macros", 6),
               ("comments", 7), ("endnotes", 8), ("text boxes", 9), ("header text boxes", 10))]
    pos = lw + u16(pos) * 4
    fc = pos + 2                         # fibRgFcLcb
    if u16(pos) < 34:
        raise ValueError("FIB too short")
    fc_clx, lcb_clx = u32(fc + 33 * 8), u32(fc + 33 * 8 + 4)
    try:  # which cell marks end a table row (from paragraph formatting); else guessed
        row_runs = _row_end_runs(wd, tb, u32(fc + 13 * 8), u32(fc + 13 * 8 + 4))
    except (struct.error, IndexError, ValueError):
        row_runs = None
    try:  # text hidden by character formatting (hidden, white, tiny); without it, none is marked
        char_runs = _char_hidden_runs(wd, tb, u32(fc + 12 * 8), u32(fc + 12 * 8 + 4))
    except (struct.error, IndexError, ValueError):
        char_runs = None
    whys = []
    clx = tb[fc_clx:fc_clx + lcb_clx]
    i = 0
    while i < len(clx) and clx[i] == 1:   # Prc: formatting, skipped
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 2:
        raise ValueError("piece table missing")
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5:i + 5 + lcb]
    n = (len(plc) - 4) // 12
    if n < 1 or n > MAX_PIECES:
        raise ValueError("bad piece table")
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    want, parts, total, ends = sum(n for _, n in stories), [], 0, set()
    for k in range(n):
        if total >= want:
            break
        a, b = cps[k], cps[k + 1]
        if b <= a:
            continue
        f = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        if f & 0x40000000:                # 8-bit text (Windows-1252)
            off, step = (f & ~0x40000000) // 2, 1
            chunk = wd[off:off + (b - a)].decode("cp1252", "replace")
        else:
            off, step = f, 2
            chunk = wd[f:f + 2 * (b - a)].decode("utf-16-le", "replace")
        chunk = MARKS.sub("\ufffd", chunk)  # a document cannot bring its own markers (same length kept)
        if row_runs is not None:
            for j, ch in enumerate(chunk):
                if ch == "\x07" and _in_runs(row_runs, off + j * step):
                    ends.add(total + j)
        if char_runs:
            whys += [_why_at(char_runs, off + j * step) for j in range(len(chunk))]
        parts.append(chunk)
        total += b - a
        if total > MAX_TEXT * 2:
            break
    raw, out, at = "".join(parts)[:want], [], 0
    if row_runs is not None:              # a row's end mark becomes a line end; other cell marks a tab
        raw = "".join(ROW_END if i in ends else c for i, c in enumerate(raw))
    else:                                 # guess: a row's end mark follows its last cell's (empty cells look the same)
        raw = raw.replace("\x07\x07", "\x07" + ROW_END)
    for name, n in stories:
        piece = raw[at:at + n]
        if char_runs:
            piece = _with_marks(piece, whys[at:at + n])
        part, at = _word_marks(piece), at + n
        if name == "macros" or not part.strip():
            continue
        part = re.sub(r"\n\s*\n+", "\n", part).strip() if name else part
        out.append(f"\n\n[{name}]\n{part}" if name else part)
    return bounded("".join(out))


ROW_END = "\ue000"  # private-use character standing for a table row's end mark
ICO = {1: (0, 0, 0), 2: (0, 0, 255), 3: (0, 255, 255), 4: (0, 255, 0), 5: (255, 0, 255), 6: (255, 0, 0),
       7: (255, 255, 0), 8: (255, 255, 255), 9: (0, 0, 128), 10: (0, 128, 128), 11: (0, 128, 0), 12: (128, 0, 128),
       13: (128, 0, 0), 14: (128, 128, 0), 15: (128, 128, 128), 16: (192, 192, 192)}  # Word's old colour numbers


def _char_props(grpprl):
    """Character properties of a CHPX (direct formatting): vanish, color, sz, bg."""
    import struct
    out, i = {}, 0
    while i + 2 <= len(grpprl):
        sprm = struct.unpack_from("<H", grpprl, i)[0]
        i += 2
        op = grpprl[i:i + 10]
        if sprm == 0x083C and op:                       # sprmCFVanish (1, or 0x81: opposite of the style)
            out["vanish"] = op[0] in (1, 0x81)
        elif sprm == 0x2A42 and op:                     # sprmCIco
            out["color"] = ICO.get(op[0]) if op[0] else None
        elif sprm == 0x6870 and len(op) >= 4:           # sprmCCv: COLORREF
            out["color"] = None if op[3] == 0xFF else (op[0], op[1], op[2])
        elif sprm == 0x4A43 and len(op) >= 2:           # sprmCHps: half-points
            out["sz"] = struct.unpack_from("<H", op)[0]
        elif sprm == 0x2A0C and op and op[0]:           # sprmCHighlight
            out["bg"] = ICO.get(op[0], (0, 0, 0))
        elif sprm == 0xCA71 and len(op) >= 9 and op[8] != 0xFF:  # sprmCShd: cb, cvFore, cvBack (not automatic), ipat
            out["bg"] = (op[5], op[6], op[7])
        spra = sprm >> 13
        if spra == 6:
            if i >= len(grpprl):
                break
            i += 1 + grpprl[i]
        else:
            i += SPRM_SIZE[spra]
    return out


def _char_hidden_runs(wd, tb, fc_plc, lcb_plc):
    """File ranges [(start, end, why)] of text hidden by character formatting (ChpxFkp pages)."""
    import struct
    if lcb_plc < 12 or (lcb_plc - 4) % 8:
        raise ValueError("no character formatting")
    n = (lcb_plc - 4) // 8
    if n > MAX_PIECES:
        raise ValueError("too many formatting pages")
    pns = struct.unpack_from(f"<{n}I", tb, fc_plc + 4 * (n + 1))
    runs = []
    for pn in pns:
        page = wd[(pn & 0x3FFFFF) * 512:(pn & 0x3FFFFF) * 512 + 512]
        if len(page) < 512:
            raise ValueError("formatting page outside the file")
        crun = page[511]
        fcs = struct.unpack_from(f"<{crun + 1}I", page, 0)
        for i in range(crun):
            bo = page[4 * (crun + 1) + i] * 2
            if not bo:
                continue
            props = _char_props(page[bo + 1:bo + 1 + page[bo]])
            why = _word_why(props, props.get("bg"), bg_known=False)  # cell and paragraph shading are not read
            if why:
                runs.append((fcs[i], fcs[i + 1], why))
    return sorted(runs)


def _why_at(runs, fc):
    import bisect
    i = bisect.bisect_right(runs, (fc, float("inf"), "")) - 1
    return runs[i][2] if i >= 0 and runs[i][0] <= fc < runs[i][1] else None


def _with_marks(text, whys):
    """The text with each hidden run wrapped in markers (whys: one reason or None per character)."""
    out, cur = [], None
    for ch, why in zip(text, whys):
        if why != cur:
            if cur:
                out.append(CLOSE)
            if why:
                out.append(OPEN[why])
            cur = why
        out.append(ch)
    if cur:
        out.append(CLOSE)
    return "".join(out) + text[len(whys):]


def _in_runs(runs, fc):
    import bisect
    i = bisect.bisect_right(runs, (fc, float("inf"))) - 1
    return i >= 0 and runs[i][0] <= fc < runs[i][1]


def _row_end_runs(wd, tb, fc_plc, lcb_plc):
    """File ranges [(start, end)] of paragraphs marked as a table row's end (sprmPFTtp, or
    sprmPFInnerTtp in a nested table), from the paragraph formatting pages (PapxFkp) of the file."""
    import struct
    if lcb_plc < 12 or (lcb_plc - 4) % 8:
        raise ValueError("no paragraph formatting")
    n = (lcb_plc - 4) // 8
    if n > MAX_PIECES:
        raise ValueError("too many formatting pages")
    pns = struct.unpack_from(f"<{n}I", tb, fc_plc + 4 * (n + 1))
    runs = []
    for pn in pns:
        page = wd[(pn & 0x3FFFFF) * 512:(pn & 0x3FFFFF) * 512 + 512]
        if len(page) < 512:
            raise ValueError("formatting page outside the file")
        crun = page[511]
        fcs = struct.unpack_from(f"<{crun + 1}I", page, 0)
        for i in range(crun):
            bo = page[4 * (crun + 1) + 13 * i] * 2
            if not bo:
                continue
            cb = page[bo]
            grp = page[bo + 1:bo + 2 * cb] if cb else page[bo + 2:bo + 2 + 2 * page[bo + 1]]
            if _has_ttp(grp[2:]):         # grpprl, after the 2-byte style index
                runs.append((fcs[i], fcs[i + 1]))
    return sorted(runs)


SPRM_SIZE = {0: 1, 1: 1, 2: 2, 3: 4, 4: 2, 5: 2, 7: 3}


def _has_ttp(grpprl):
    import struct
    i = 0
    while i + 2 <= len(grpprl):
        sprm = struct.unpack_from("<H", grpprl, i)[0]
        i += 2
        if sprm in (0x2417, 0x244C) and i < len(grpprl) and grpprl[i]:  # sprmPFTtp, sprmPFInnerTtp
            return True
        spra = sprm >> 13
        if spra == 6:                     # variable size
            if sprm == 0xD608:            # sprmTDefTable: 2-byte size
                i += 2 + struct.unpack_from("<H", grpprl, i)[0] - 1
            elif sprm == 0xC615 and grpprl[i] == 255:
                return False              # sprmPChgTabs' long form: stop reading this paragraph
            else:
                i += 1 + grpprl[i]
        else:
            i += SPRM_SIZE[spra]
    return False


def _word_marks(s):
    """Word's control characters: fields keep their shown result, not their code."""
    out, depth, code = [], 0, []
    for ch in s:
        if ch == "\x13":                  # field begins: its code follows
            depth += 1
            code.append(True)
        elif ch == "\x14" and code:       # separator: the shown result follows
            code[-1] = False
        elif ch == "\x15" and code:       # field ends
            code.pop()
            depth -= 1
        elif ch == CLOSE or ch in OPEN.values():  # hidden-text markers pass through, also in field codes
            out.append(ch)
        elif any(code):
            continue
        elif ch == "\r":
            out.append("\n")
        elif ch == "\x07":                # end of a table cell
            out.append("\t")
        elif ch == ROW_END:
            out.append("\n")
        elif ch in "\x0b\x0c\x0e":        # line, page and column breaks
            out.append("\n")
        elif ch == "\x1e":
            out.append("-")               # non-breaking hyphen
        elif ch == "\xa0":
            out.append(" ")
        elif ch in "\x01\x02\x03\x04\x05\x08\x1f":  # pictures, notes' anchors, soft hyphen
            continue
        else:
            out.append(ch)
    # the last cell's mark before the row's end (hidden-text markers may stand between them)
    return re.sub("\t([\ue00f-\ue01f]*)\n", "\\1\n", "".join(out))


RTF_CHARSET = {0: "cp1252", 161: "cp1253", 162: "cp1254", 177: "cp1255", 178: "cp1256",
               186: "cp1257", 204: "cp1251", 238: "cp1250"}
RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer",
            "headerl", "headerr", "headerf", "footerl", "footerr", "footerf", "listtable",
            "listoverridetable", "revtbl", "rsidtbl", "generator", "themedata", "colorschememapping",
            "datastore", "latentstyles", "xmlnstbl", "fldinst", "bkmkstart", "bkmkend", "pgdsctbl",
            "filetbl", "mmathPr", "wgrffmtfilter", "nonshppict", "shpinst"}
RTF_TOKEN = re.compile(rb"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|[\r\n]+|([^\\{}\r\n]+)", re.S)


def rtf(data):
    """Text of an RTF file: Unicode escapes, and 8-bit text in the code page of its font
    (Lithuanian files often say so per font: \\fcharset186)."""
    fonts, font, cpg = {}, None, "cp1252"
    m = re.search(rb"\\ansicpg(\d+)", data[:4096])
    if m and f"cp{int(m[1])}" in ("cp1250", "cp1251", "cp1252", "cp1253", "cp1254", "cp1257"):
        cpg = f"cp{int(m[1])}"
    for fm in re.finditer(rb"\\f(\d+)[^;{}]*?\\fcharset(\d+)", data[:200_000]):  # font table
        fonts[int(fm[1])] = RTF_CHARSET.get(int(fm[2]))
    colors = [None]  # colour table: index 0 is "automatic"
    m = re.search(rb"\\colortbl\s*([^}]*)\}", data[:200_000])
    if m:
        colors = []
        for entry in m[1].split(b";")[:-1] if m[1].rstrip().endswith(b";") else m[1].split(b";"):
            rgb = [re.search(rb"\\" + c + rb"(\d+)", entry) for c in (b"red", b"green", b"blue")]
            colors.append(tuple(min(255, int(x[1])) for x in rgb) if all(rgb) else None)
    out, stack, skip, uc, pending = [], [], False, 1, 0
    raw = bytearray()
    props, state = {"v": False, "cf": 0, "fs": 24, "bg": 0}, {"why": None}
    table = {"cells": [], "pending": 0, "cell": 0, "intbl": False, "para": 0}  # cell backgrounds of the row

    def why_now():
        color = colors[props["cf"]] if 0 < props["cf"] < len(colors) else None
        idx = props["bg"] or table["para"] or (table["cells"][table["cell"]] if table["intbl"] and table["cell"] < len(table["cells"]) else 0)
        bg = colors[idx] if 0 < idx < len(colors) else None
        return _word_why({"vanish": props["v"], "sz": props["fs"], "color": color}, bg)

    def put(text):  # hidden text is wrapped in markers for _unmark()
        text = MARKS.sub("", text)
        if not text:
            return
        why = why_now()
        if why != state["why"]:
            if state["why"]:
                out.append(CLOSE)
            if why:
                out.append(OPEN[why])
            state["why"] = why
        out.append(text)

    def flush():
        if raw:
            put(raw.decode((fonts.get(font) if font is not None else None) or cpg, "replace"))
            raw.clear()
    for t in RTF_TOKEN.finditer(data):
        word, num, hexb, sym, brace, txt = t.groups()
        if brace == b"{":
            stack.append((skip, font, uc, dict(props)))
            continue
        if brace == b"}":
            flush()
            if stack:
                skip, font, uc, props = stack.pop()
            continue
        if word is not None:
            w = word.decode()
            if pending and w != "u":
                pending = 0
            if skip:
                continue
            if w in RTF_SKIP:
                flush()
                skip = True
            elif w == "f" and num is not None:
                flush()
                font = int(num)
            elif w in ("trowd", "clcbpat", "cellx", "intbl", "pard", "cbpat", "row"):  # table cell and paragraph shading
                flush()
                if w == "trowd":
                    table.update(cells=[], pending=0, cell=0)
                elif w == "clcbpat" and num is not None:
                    table["pending"] = int(num)
                elif w == "cellx":
                    table["cells"].append(table["pending"])
                    table["pending"] = 0
                elif w == "intbl":
                    table["intbl"] = True
                elif w == "pard":
                    table.update(intbl=False, para=0)
                elif w == "cbpat" and num is not None:
                    table["para"] = int(num)
                elif w == "row":
                    table["cell"] = 0
                    put("\n")
            elif w in ("v", "cf", "fs", "highlight", "cb", "chcbpat", "plain"):  # hidden, colour, size, background
                flush()
                if w == "plain":
                    props.update(v=False, cf=0, fs=24, bg=0)
                elif w == "v":
                    props["v"] = num != b"0"
                elif num is not None:
                    props["bg" if w in ("highlight", "cb", "chcbpat") else w] = int(num)
            elif w == "uc" and num is not None:
                uc = int(num)
            elif w == "u" and num is not None:
                flush()
                put(chr(int(num) % 65536))
                pending = uc               # the next characters are a fallback for old readers
            elif w in ("par", "line", "row", "sect", "page"):
                flush()
                put("\n")
            elif w in ("tab", "cell"):
                flush()
                put("\t")
                if w == "cell":
                    table["cell"] += 1
            elif w in ("emdash", "endash"):
                flush()
                put("—" if w == "emdash" else "–")
            elif w in ("lquote", "rquote"):
                flush()
                put("‘" if w == "lquote" else "’")
            elif w in ("ldblquote", "rdblquote"):
                flush()
                put("“" if w == "ldblquote" else "”")
            continue
        if sym is not None:
            if sym == b"*":                 # an optional destination: not text
                flush()
                skip = True
            elif not skip and pending:
                pending -= 1
            elif not skip and sym in b"\r\n":   # "\" at a line end is a paragraph mark
                flush()
                put("\n")
            elif not skip and sym == b"_":
                flush()
                put("-")
            elif not skip and sym in b"\\{}":
                raw.extend(sym)
            elif not skip and sym == b"~":
                flush()
                put(" ")
            continue
        if skip:
            continue
        if hexb is not None:
            if pending:
                pending -= 1
            else:
                raw.append(int(hexb, 16))
            continue
        if txt is not None:
            if pending:
                k = min(pending, len(txt))
                pending -= k
                txt = txt[k:]
            raw.extend(txt)
    flush()
    if state["why"]:
        out.append(CLOSE)
    return bounded(re.sub("\t([\ue00f-\ue01f]*)\n", "\\1\n", "".join(out)))


def _mht_html(data):
    msg = message_from_bytes(data, policy=policy.default)
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            return part.get_content()
    raise ValueError("no HTML part")


def mht(data):
    """A Word "single file web page" saved as .doc: the HTML part, as text."""
    return bounded(html_text(_mht_html(data)))


def word_file(data):
    info = word_info(data)
    return info["text"], info["status"]


def word_info(data):
    """{"text", "status", "hidden"} of a Word file of any kind (by its bytes)."""
    kind = word_kind(data)
    if kind in ("html", "mht"):
        raw = decode(data) if kind == "html" else _mht_html(data)
        t, hs = html_parts(raw)
        text, status, hidden = bounded_spans(t, hs)
        return {"text": text, "status": status, "hidden": hidden}
    if kind == "ole":
        text, status = word97(data)
    elif kind == "docx":
        text, status = docx(data)
    elif kind == "rtf":
        text, status = rtf(data)
    else:
        return {"text": "", "status": "unsupported", "hidden": []}
    text, spans = _unmark(text)
    text, status, hidden = bounded_spans(text, [(a, b, "word:" + w) for a, b, w in spans], status)
    return {"text": text, "status": status, "hidden": hidden}


SMALL_IMAGE = 200_000  # pixels (about 450 x 450): logos and icons; a photo or scan of a page is far larger


def image_pixels(data):
    """Width x height from a PNG, JPEG or GIF header (nothing is decoded); None if unknown."""
    import struct
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return w * h
        if data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return w * h
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    return None
                marker, size = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # start of frame
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w * h
                i += 2 + size
    except struct.error:
        return None
    return None


def file_text(data, filename, mime=""):
    info = file_info(data, filename, mime)
    return info["text"], info["status"]


def file_info(data, filename, mime=""):
    """{"text", "status"} and, for scans queued for the OCR worker, "ocr_pages"."""
    if data[:1024].lstrip().startswith(b"%PDF-"):
        try:
            text, status, pages, hidden = pdf_info(data)
        except Exception:
            return {"text": "", "status": "failed"}
        return ({"text": text, "status": status} | ({"ocr_pages": pages} if pages else {})
                | ({"hidden": hidden} if hidden else {}))
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if mime.startswith("image/") or ext in ("png", "jpg", "jpeg", "tif", "tiff"):
        px = image_pixels(data)
        if px is not None and px < SMALL_IMAGE:  # kept; OCR only when the user asks for it
            return {"text": "", "status": "small_image", "keep": True}
        if ocr_ready():
            return {"text": "", "status": "ocr_pending", "ocr_pages": [1]}
    if ext in ("doc", "dot", "docx", "rtf") or mime in ("application/msword", "application/rtf", "text/rtf") \
            or mime.endswith("wordprocessingml.document"):  # by content, with its hidden text
        try:
            info = word_info(data)
        except Exception:
            return {"text": "", "status": "failed"}
        return {"text": info["text"], "status": info["status"]} | ({"hidden": info["hidden"]} if info["hidden"] else {})
    if ext in ("html", "htm") or mime == "text/html":  # with what its styling hides
        try:
            t, hs = html_parts(decode(data))
            text, status, hidden = bounded_spans(t, hs)
            return {"text": text, "status": status} | ({"hidden": hidden} if hidden else {})
        except Exception:
            return {"text": "", "status": "failed"}
    text, status = _file_text(data, filename, mime, ext)
    return {"text": text, "status": status}


def _file_text(data, filename, mime, ext):
    try:
        if ext in ("doc", "dot", "docx", "rtf") or mime in ("application/msword", "application/rtf", "text/rtf") \
                or mime.endswith("wordprocessingml.document"):
            return word_file(data)  # by content: a .doc may be Word 97-2003, DOCX, RTF or HTML
        if ext in ("html", "htm") or mime == "text/html":
            return bounded(html_text(decode(data)))
        if ext in ("txt", "csv", "md") or mime in ("text/plain", "text/csv"):
            return bounded(decode(data))
        if mime.startswith("image/") or ext in ("png", "jpg", "jpeg", "tif", "tiff"):
            return "", "needs_ocr"  # Surya not installed (with it, images are queued in file_info)
        return "", "unsupported"
    except Exception:
        return "", "failed"


def header(msg, name):
    """First header value, decoded. Never raises on malformed input."""
    value = msg.get(name)
    if value is None:
        return ""
    raw = str(value)
    try:
        raw = "".join(decode(p, cs) if isinstance(p, bytes) else p
                      for p, cs in decode_header(raw))
    except Exception:
        pass
    return clean(re.sub(r"\s+", " ", raw)).strip()


def addresses(msg, *names):
    out = []
    for n in names:
        values = [str(v) for v in msg.get_all(n, [])]
        for real, addr in getaddresses(values):
            try:
                real = "".join(decode(p, cs) if isinstance(p, bytes) else p
                               for p, cs in decode_header(real))
            except Exception:
                pass
            if addr or real:
                out.append(f"{real} <{addr}>" if real else addr)
    return clean(", ".join(out))


def part_name(part):
    try:
        name = part.get_filename() or ""
        name = "".join(decode(p, cs) if isinstance(p, bytes) else p
                       for p, cs in decode_header(name)) if name else ""
    except Exception:
        name = ""
    return clean(name).replace("/", "_").replace("\\", "_")[:255]


def email(data, skip_attachments=False):
    # compat32 is the parser mode that does not raise on broken headers.
    msg = message_from_bytes(data, policy=policy.compat32)
    plain, html, files = [], [], []
    state = {"encrypted": False, "dropped": 0}

    def walk(part, depth):
        ctype = part.get_content_type()
        if ctype in ("multipart/encrypted", "application/pkcs7-mime",
                     "application/x-pkcs7-mime"):
            # pkcs7-mime may be signed-only; either way the content is opaque to us.
            state["encrypted"] = True
        if ctype == "message/rfc822" and part.is_multipart():
            inner = part.get_payload(0)
            raw = inner.as_bytes()
            add(raw, part_name(part) or "message.eml", ctype, depth, inner)
            return
        if part.is_multipart():
            for p in part.get_payload():
                walk(p, depth)
            return
        body = part.get_payload(decode=True) or b""
        name = part_name(part)
        inline = not name and part.get_content_disposition() != "attachment"
        if inline and ctype in ("text/plain", "text/html"):
            (plain if ctype == "text/plain" else html).append(
                decode(body, part.get_content_charset()))
        elif body:
            add(body, name or "attachment", ctype, depth, None)

    def add(raw, name, ctype, depth, inner):
        if len(files) >= MAX_ATTACHMENTS:
            state["dropped"] += 1
            return
        item = {"filename": name, "mime": ctype, "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest()}
        files.append(item)
        if skip_attachments:
            item["text"], item["status"] = "", "failed"
        elif inner is not None or name.lower().endswith(".eml"):
            if depth >= MAX_DEPTH:
                item["text"], item["status"] = "", "too_deep"
                return
            sub = email_nested(raw, depth + 1)
            head = f"From: {sub['sender']}\nTo: {sub['recipients']}\nDate: {sub['sent_at'] or ''}\nSubject: {sub['subject']}\n\n"
            item["text"], item["status"], item["hidden"] = bounded_spans(
                head + sub["text"], [(a + len(head), b + len(head), w) for a, b, w in sub.get("hidden", [])], sub["status"])
            for f in sub["attachments"]:
                if len(files) < MAX_ATTACHMENTS:
                    files.append(f | {"filename": f"{name} > {f['filename']}"[:500]})
                else:
                    state["dropped"] += 1
        else:
            info = file_info(raw, name, ctype)
            item["text"], item["status"] = info["text"], info["status"]
            if info.get("hidden"):
                item["hidden"] = info["hidden"]
            if "ocr_pages" in info:  # queued for the OCR worker
                item["ocr_pages"] = info["ocr_pages"]
            if "ocr_pages" in info or info.get("keep"):  # kept, so it can be read later
                item["data"] = base64.b64encode(raw).decode()

    def email_nested(raw, depth):
        nonlocal plain, html, files, state
        saved = plain, html, files, state
        plain, html, files = [], [], []
        state = {"encrypted": False, "dropped": 0}
        try:
            return build(message_from_bytes(raw, policy=policy.compat32), depth)
        finally:
            plain, html, files, state = saved

    def build(m, depth):
        walk(m, depth)
        text, hidden = "\n".join(plain), []
        parts = [html_parts(h) for h in html]
        if not text.strip():  # HTML only: what its styling hides
            for t, hs in parts:
                base = len(text) + (1 if text else 0)
                hidden += [(base + a, base + b, w) for a, b, w in hs]
                text = (text + "\n" + t) if text else t
            text, status, hidden = bounded_spans(text, hidden)
        else:  # the AI reads the plain part; the reader usually sees the HTML one
            text, status = bounded(text)
            if parts:
                visible = " ".join(_without(t, [h for h in hs if h[2] != PALE]) for t, hs in parts)  # pale text is seen
                hidden = plain_only(text, visible)
        if state["encrypted"] and not text:
            status = "encrypted"
        elif state["dropped"]:
            status = "attachments_dropped"
        try:
            dt = parsedate_to_datetime(header(m, "Date"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            sent = dt.astimezone(timezone.utc).isoformat()
        except Exception:
            sent = None
        own = MSGID.findall(header(m, "Message-ID"))
        return {"subject": header(m, "Subject"), "sender": addresses(m, "From"),
                "recipients": addresses(m, "To", "Cc"), "sent_at": sent,
                "message_id": own[0] if own else None,
                "text": text, "status": status, "attachments": files, "hidden": hidden}

    return build(msg, 0)
