"""What the masking app's window calls (pywebview's js_api): files, masking, the review, saving, unmask.

Everything stays on this computer: the files are read and written by the masking core's boxes (no network), the
window is a local page. Only public methods are reachable from the page; state is kept in private attributes.
`dialogs` opens the system's file dialogs (maskapp.__main__.Dialogs; a fake in tests).

The app keeps its memory in its own data folder (user, 2026-12-17; the user never handles it): the placeholders
and the original forms (the map, for unmask), the masks shown as real text, the masks looked at (ticks) and the
phrases the user hid. A new batch reuses all of it. The documents of the current batch are kept there too (user,
2026-12-17), each with its masked result: closing the app loses no work. "Pašalinti" removes one document;
"Ištrinti viską" (forget) erases the documents and the memory.
"""
import base64
import dataclasses
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

from maskcore import documents, mask, runner, sandbox, unmask

KINDS = "*.docx;*.pdf;*.adoc;*.doc;*.rtf;*.txt"  # no scans: this app has no OCR (user, 2026-12-17)
WAITING, DONE, OCR, FAILED, UNSUPPORTED = "laukia", "paruošta", "reikia OCR", "nepavyko", "netinkamas"
MASKING = "maskuojama"
TITLES = [("word/document.xml", "Tekstas"), ("page ", "Puslapis "), ("text", "Tekstas"), ("word/header", "Antraštė"),
          ("word/footer", "Poraštė"), ("word/footnotes", "Išnašos"), ("word/endnotes", "Galinės išnašos"),
          ("word/comments", "Komentarai"), ("word/charts", "Diagramos"), ("word/diagrams", "Schemos"),
          ("word/glossary", "Šablonų tekstai"), ("docProps", "Dokumento savybės"), ("customXml", "Papildomi duomenys"),
          ("word/_rels", "Nuorodos"), ("_rels", "Nuorodos")]  # in the order the review shows them


def with_suffix(path, suffix):
    """The path a save dialog gave, with the file's extension: Windows' dialog can return the name without it (the
    file then has no type: Notepad opens it). None stays None."""
    if not path or not suffix or Path(path).suffix.lower() == suffix.lower():
        return path
    return str(path) + suffix


def data_folder():
    """The app's own folder for its memory: Application Support (macOS), %APPDATA% (Windows), ~/.local/share."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "Maskavimas"


class Memory:
    """The app's memory in one JSON file, written whole after each change (it holds real values: owner only)."""
    EMPTY = {"version": 1, "mapping": {}, "forms": {}, "shown": [], "seen": [], "added": [], "help": True}

    def __init__(self, folder):
        self.path = Path(folder) / "atmintis.json"
        try:
            v = json.loads(self.path.read_text(encoding="utf-8"))
            self.v = v if isinstance(v, dict) and v.get("version") == 1 else dict(self.EMPTY)
        except (OSError, ValueError):
            self.v = json.loads(json.dumps(self.EMPTY))
        for k, d in self.EMPTY.items():
            self.v.setdefault(k, d if isinstance(d, (bool, int)) else type(d)())

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)  # the folder too: its names are nobody else's business
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.v, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def forget(self):
        self.v = json.loads(json.dumps(self.EMPTY))
        self.path.unlink(missing_ok=True)


def result_json(r):
    """A masked result as JSON (bytes as base64): kept on disk and passed back by the worker."""
    out = dataclasses.asdict(r)
    out["data"], out["source"] = base64.b64encode(r.data).decode(), base64.b64encode(r.source).decode()
    return out


def result_from(value):
    value = dict(value)
    value["data"], value["source"] = base64.b64decode(value["data"]), base64.b64decode(value["source"])
    return documents.Result(**value)


def name_segments(name, masker, mapping):
    """The file name's stem masked like the texts: (segments, mapping). Done with the file, so saving is quick.
    Underscores are read as spaces (user, 2026-12-18): with them a whole name like "dokumentas_galutinis" matched
    the code pattern and the saved file was called "[KODAS s9v]"; the visible parts keep their underscores."""
    stem = Path(name).stem
    spaced = stem.replace("_", " ")
    segs, mapping = mask.apply([spaced], masker.spans([spaced]), mapping)
    out, at = [], 0
    for x in segs[0]:
        n = len(x if isinstance(x, str) else x[0])
        out.append(stem[at:at + n] if isinstance(x, str) else x)
        at += n
    return out, mapping


class Batch:
    """The current batch's documents on disk: files/<id>/ holds the original, its details and its masked result."""

    def __init__(self, folder):
        self.root = Path(folder) / "failai"

    def _dir(self, fid):
        return self.root / str(int(fid))

    @staticmethod
    def _private(path):
        os.chmod(path, 0o700 if path.is_dir() else 0o600)

    def put(self, f):
        d = self._dir(f["id"])
        if not d.exists():
            d.mkdir(parents=True)
            self._private(self.root.parent)
            self._private(self.root)
            self._private(d)
        if not (d / "originalas").exists():
            (d / "originalas").write_bytes(f["data"])
            self._private(d / "originalas")
        self._write(d / "apie.json", {"name": f["name"], "status": WAITING if f["status"] == MASKING else f["status"],
                                      "name_segs": f.get("name_segs")})
        if f["result"] is not None:
            self._write(d / "rezultatas.json", result_json(f["result"]))

    def _write(self, path, value):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        self._private(tmp)
        os.replace(tmp, path)

    def load(self):
        out = []
        for d in sorted(self.root.glob("*"), key=lambda p: int(p.name) if p.name.isdigit() else 0):
            try:
                about = json.loads((d / "apie.json").read_text(encoding="utf-8"))
                f = {"id": int(d.name), "name": about["name"], "status": about["status"],
                     "data": (d / "originalas").read_bytes(), "result": None, "name_segs": about.get("name_segs")}
                if (d / "rezultatas.json").exists():
                    f["result"] = result_from(json.loads((d / "rezultatas.json").read_text(encoding="utf-8")))
                elif f["status"] == DONE:
                    f["status"] = WAITING  # its result is gone: mask it again
                out.append(f)
            except (OSError, ValueError, KeyError, TypeError):
                continue  # a broken entry is skipped, never shown half
        return out

    def drop(self, fid):
        shutil.rmtree(self._dir(fid), ignore_errors=True)

    def drop_all(self):
        shutil.rmtree(self.root, ignore_errors=True)


def _title(part):
    for prefix, name in TITLES:
        if part.startswith(prefix):
            return name + part[len(prefix):] if prefix == "page " else name
    return part


WORKER = [str(runner._console(Path(sys.executable))), "-I", "-m", "maskapp.worker"]  # python.exe, not pythonw.exe


def _kill(proc):
    """Stops a worker and everything it started: its process group, or on Windows its Job object."""
    try:
        if sys.platform == "win32":
            from maskcore.runner import windows
            windows.stop(proc.job)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


class Api:
    def __init__(self, dialogs=None, masker=None, folder=None, worker=None):
        """`masker`: mask in this process (tests); otherwise each file is masked by `worker` (a command), which can
        be stopped at once."""
        self._dialogs, self._masker, self._worker = dialogs, masker, worker or WORKER
        self._running = {}  # file id -> its worker process
        self._mem = Memory(folder or data_folder())
        self._batch = Batch(folder or data_folder())
        self._files = self._batch.load()
        self._next = max([f["id"] for f in self._files], default=0) + 1
        self._lock = threading.Lock()
        self._restored, self._next_restored = [], 1  # restored files (restore_files), in memory only

    def _remember(self, r):
        """A masked file's placeholders and original forms into the memory (the map)."""
        self._mem.v["mapping"] = dict(r.mapping)
        unmask.add({"forms": self._mem.v["forms"], "mapping": {}}, r)

    def _remember_name(self, segs):
        """A masked file name's placeholders, so unmask can give the restored file its real name."""
        for x in segs or []:
            if isinstance(x, list):
                c = self._mem.v["forms"].setdefault(x[1], {})
                c[x[0]] = c.get(x[0], 0) + 1

    # -- files and masking -------------------------------------------------------------------------------
    def _get_masker(self):
        if self._masker is None:
            self._masker = mask.Masker()
        return self._masker

    def add_files(self, paths=None):
        paths = paths if paths is not None else self._dialogs.open_files(KINDS)
        with self._lock:
            for p in paths or []:
                data = Path(p).read_bytes()
                kind = documents.kind_of(data, Path(p).name)
                f = {"id": self._next, "name": Path(p).name, "data": data, "result": None,
                     "status": WAITING if kind else UNSUPPORTED}
                self._files.append(f)
                self._next += 1
                if kind:
                    self._batch.put(f)  # kept until the user removes it
        return self.state()

    def remove_file(self, fid):
        """Removes one document from the list and from the disk; if it is being masked, that stops at once."""
        with self._lock:
            self._files = [f for f in self._files if f["id"] != fid]
            self._batch.drop(fid)
            proc = self._running.pop(fid, None)
        if proc:
            _kill(proc)
        return self.state()

    def forget(self):
        """Ištrinti viską (the only delete-all, user 2026-12-17): the documents and the whole memory (map, choices,
        ticks, added phrases) are erased."""
        with self._lock:
            self._files, self._restored = [], []
            self._batch.drop_all()
            self._mem.forget()
            running, self._running = list(self._running.values()), {}
        for proc in running:
            _kill(proc)
        return self.state()

    def mask_next(self):
        """Masks the next waiting file (one per call, so the page can show progress). The lock is held only for the
        bookkeeping, not while masking (which can take minutes): the user can remove files meanwhile, even this one,
        whose result is then thrown away."""
        with self._lock:
            f = next((x for x in self._files if x["status"] == WAITING), None)
            if f is None:
                return self.state()
            f["status"], mapping, added = MASKING, dict(self._mem.v["mapping"]), list(self._mem.v["added"])
        result, status, name_segs = None, DONE, None
        if self._masker is not None:  # in this process (tests)
            try:
                result = documents.mask_file(f["data"], f["name"], self._masker, mapping, use_ocr=False)
                if result is not None and added:
                    result, _ = documents.remask(result, added, result.mapping)
                if result is None:
                    status = UNSUPPORTED
                else:
                    name_segs, m = name_segments(f["name"], self._masker, result.mapping)
                    result = dataclasses.replace(result, mapping=m)
            except documents.NeedsOcr:
                status = OCR
            except (sandbox.ExtractionError, mask.MaskError, ValueError, OSError):
                status = FAILED  # the reason may quote the file: not shown
        else:
            result, status, name_segs = self._in_worker(f, mapping, added)
        with self._lock:
            if not any(x is f for x in self._files):
                return self.state()  # removed while it was being masked
            f["status"], f["name_segs"] = status, name_segs
            self._remember_name(name_segs)
            if result is not None:
                merged = dict(self._mem.v["mapping"])  # placeholders made meanwhile (an added mask) stay
                for k, v in result.mapping.items():
                    merged.setdefault(k, v)
                f["result"] = dataclasses.replace(result, mapping=merged)
                self._remember(f["result"])
                self._mem.save()
            self._batch.put(f)
        return self.state()

    def _in_worker(self, f, mapping, added):
        """(result, status, masked name segments) from a worker process; (None, FAILED, None) if it was stopped or
        broke."""
        job = json.dumps({"name": f["name"], "data": base64.b64encode(f["data"]).decode(), "mapping": mapping,
                          "added": added}).encode()
        if sys.platform == "win32":  # in a Job object: removing the file kills it with every box it started
            from maskcore.runner import windows
            h = windows.job()
            proc = windows.start(self._worker, h, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
            proc.job = h
        else:
            proc = subprocess.Popen(self._worker, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
        with self._lock:
            self._running[f["id"]] = proc
        try:
            out, _ = proc.communicate(job)
        finally:
            with self._lock:
                mine = self._running.pop(f["id"], None) is proc  # not taken by remove_file / forget
            if mine and sys.platform == "win32":
                from maskcore.runner import windows
                windows.close(proc.job)  # anything the worker left running dies with its Job
        try:
            answer = json.loads(out)
            return (result_from(answer["result"]) if answer.get("result") else None), answer["status"], answer.get("name")
        except (ValueError, KeyError, TypeError):
            return None, FAILED, None

    def state(self):
        """The list for the files screen: per file its status and number of masks; for the batch the masks
        (distinct placeholders) and how many of them the user has looked at."""
        labels, files = set(), []
        for f in self._files:
            places = [x[1] for s in f["result"].segments for x in s if isinstance(x, list)] if f["result"] else []
            labels |= set(places)
            files.append({"id": f["id"], "name": f["name"], "status": f["status"], "masks": len(set(places)),
                          "kind": Path(f["name"]).suffix.lower().lstrip("."),
                          "pictures": f["result"].pictures if f["result"] else 0})
        return {"files": files, "waiting": sum(f["status"] in (WAITING, MASKING) for f in self._files),
                "labels": len(labels), "seen": len(labels & set(self._mem.v["seen"])),
                "remembered": len(self._mem.v["forms"])}

    # -- review ------------------------------------------------------------------------------------------
    def _done(self):
        return [f for f in self._files if f["result"] is not None]

    def review(self):
        """Every masked file's texts as segments, and each placeholder's most frequent original form."""
        forms = {}
        for f in self._done():
            for s in f["result"].segments:
                for x in s:
                    if isinstance(x, list):
                        forms.setdefault(x[1], Counter())[x[0]] += 1
        def order(part):  # the document's text first, its properties and links last
            return next((i for i, (prefix, _) in enumerate(TITLES) if part[0].startswith(prefix)), len(TITLES))
        files = [{"id": f["id"], "name": f["name"],
                  "parts": [{"title": _title(p), "segs": s} for p, s in sorted(zip(f["result"].parts,
                            f["result"].segments), key=order) if any(isinstance(x, list) for x in s) or p == "word/document.xml"]}
                 for f in self._done()]
        return {"files": files, "names": {ph: c.most_common(1)[0][0] for ph, c in forms.items()},
                "shown": sorted(set(self._mem.v["shown"]) & set(forms)), "seen": sorted(set(self._mem.v["seen"]) & set(forms)),
                "help": bool(self._mem.v["help"])}

    def set_help(self, on):
        """Whether the review's help card is shown (remembered)."""
        self._mem.v["help"] = bool(on)
        self._mem.save()
        return self._mem.v["help"]

    def set_shown(self, labels):
        """The masks the user shows as real text (false masks), for these files and the next ones."""
        known = {x[1] for f in self._done() for s in f["result"].segments for x in s if isinstance(x, list)}
        keep = [label for label in self._mem.v["shown"] if label not in known]  # earlier batches' choices stay
        self._mem.v["shown"] = sorted(set(keep) | {label for label in labels if label in known})
        self._mem.save()
        return self._mem.v["shown"]

    def mark_seen(self, label):
        """A mask the user has looked at (its tick in the list), remembered for the next files."""
        if mask.PLACEHOLDER.fullmatch(str(label)) and label not in self._mem.v["seen"]:
            self._mem.v["seen"].append(label)
            self._mem.save()
        return True

    def add_mask(self, phrase, typ):
        """Hides a phrase the model missed in every file (wherever written the same way or in capitals), and in
        the next files too. Returns the review and the phrase's placeholder."""
        phrase = " ".join(str(phrase).split())
        if not (1 < len(phrase) <= 200) or typ not in mask.TYPES:
            return {"error": "Pažymėkite žodį ar frazę (iki 200 ženklų)."}
        with self._lock:
            added = self._mem.v["added"]
            if [phrase, typ] not in added:
                added.append([phrase, typ])
            for f in self._done():
                f["result"], m = documents.remask(f["result"], [(phrase, typ)], self._mem.v["mapping"])
                self._mem.v["mapping"] = m
                self._remember(f["result"])
                self._batch.put(f)
            self._mem.save()
        label = next((x[1] for f in self._done() for s in f["result"].segments for x in s
                      if isinstance(x, list) and phrase in " ".join(x[0].split())), None)
        return self.review() | {"label": label}

    # -- saving ------------------------------------------------------------------------------------------
    def _names(self):
        """Masked file names: the names are masked like the texts (with the batch's placeholders)."""
        done, shown = self._done(), set(self._mem.v["shown"])
        missing = [f for f in done if f.get("name_segs") is None]  # kept from before names were masked with the file
        for f in missing:
            f["name_segs"], self._mem.v["mapping"] = name_segments(f["name"], self._get_masker(), self._mem.v["mapping"])
            self._remember_name(f["name_segs"])
        segs = [f["name_segs"] for f in done]
        out, used = [], set()
        for f, s in zip(done, segs):
            stem = "".join(x if isinstance(x, str) else (x[0] if x[1] in shown else x[1]) for x in s)
            stem = "".join(c if c.isalnum() or c in " -_.,()[]" else "_" for c in stem).strip() or "dokumentas"
            name, k = stem + f["result"].ext, 2
            while name.lower() in used:
                name, k = f"{stem} ({k}){f['result'].ext}", k + 1
            used.add(name.lower())
            out.append(name)
        return out

    def save(self):
        """Writes the masked files (only them) into a folder the user picks. No leak-check warning here (user,
        2026-12-17): what it still finds after the consistency rounds is mostly other spellings and case forms of
        hidden values, i.e. false alarms; the review is where the user checks."""
        with self._lock:
            done = self._done()
            if not done:
                return {"error": "Nėra užmaskuotų failų."}
            names = self._names()
            folder = self._dialogs.choose_folder()  # first: the dialog appears at once
            if not folder:
                return {"cancelled": True}
            final = [documents.rewrite(f["result"], self._mem.v["shown"], leak_check=False) for f in done]
            folder = Path(folder)
            for name, r in zip(names, final):
                (folder / name).write_bytes(r.data)
            return {"saved": names, "folder": str(folder)}

    def save_one(self, fid):
        """Writes one masked file where the user picks (a save dialog with its masked name)."""
        with self._lock:
            done = self._done()
            i = next((k for k, f in enumerate(done) if f["id"] == fid), None)
            if i is None:
                return {"error": "Šis failas dar neužmaskuotas."}
            name = self._names()[i]
            path = with_suffix(self._dialogs.save_file(name), Path(name).suffix)  # first: the dialog appears at once
            if not path:
                return {"cancelled": True}
            Path(path).write_bytes(documents.rewrite(done[i]["result"], self._mem.v["shown"], leak_check=False).data)
            return {"saved": [Path(path).name], "folder": str(Path(path).parent)}

    # -- unmask ------------------------------------------------------------------------------------------
    def _current_map(self):
        return {"version": unmask.VERSION, "mapping": self._mem.v["mapping"], "forms": self._mem.v["forms"]} \
            if self._mem.v["forms"] else None

    # -- text size (Ctrl + / - / 0): kept between runs, in its own small file ----------------------------
    TEXT_SIZES = (14, 28, 18)  # smallest, largest, default (px)

    def text_size(self):
        try:
            v = int(json.loads((data_folder() / "nustatymai.json").read_text(encoding="utf-8"))["text_size"])
        except (OSError, ValueError, KeyError, TypeError):
            return self.TEXT_SIZES[2]
        return min(max(v, self.TEXT_SIZES[0]), self.TEXT_SIZES[1])

    def set_text_size(self, px):
        v = min(max(int(px), self.TEXT_SIZES[0]), self.TEXT_SIZES[1])
        folder = data_folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "nustatymai.json").write_text(json.dumps({"text_size": v}), encoding="utf-8")
        return v

    def map_info(self):
        return {"loaded": bool(self._mem.v["forms"]), "placeholders": len(self._mem.v["forms"])}

    def unmask_text(self, text, choices=None):
        m = self._current_map()
        if m is None:
            return {"error": "Pirmiausia užmaskuokite failus: programa dar neturi žymių."}
        out, rep = unmask.unmask_text(text, m, {int(k): v for k, v in (choices or {}).items()})
        return {"text": out, "segments": rep.segments, "places": rep.places, "unknown": rep.unknown}

    # Restoring files (user, 2026-12-18): like masking, files are added (dialog or dropped on the window), restored
    # at once and listed; the user downloads them when they want, one or all. Kept in memory only, until the program
    # closes, the file is removed or Pradėti iš naujo.
    RESTORABLE = "*.docx;*.txt"

    def _restore_one(self, path, m):
        name = Path(path).name
        f = {"id": self._next_restored, "name": name, "places": 0, "unknown": [], "data": None, "error": None}
        self._next_restored += 1
        ext = Path(name).suffix.lower()
        stem, _ = unmask.unmask_text(Path(name).stem, m)  # the real name back too
        stem = "".join(c if c.isalnum() or c in " -_.,()[]" else "_" for c in stem).strip() or "dokumentas"
        f["out"] = stem + " (atkurta)" + ext
        try:
            data = Path(path).read_bytes()
            if ext == ".docx":
                f["data"], rep = unmask.unmask_docx(data, m)
            elif ext == ".txt":
                text, rep = unmask.unmask_text(data.decode("utf-8-sig"), m)
                f["data"] = text.encode("utf-8")
            else:
                f["error"] = "Atkurti galima DOCX ir TXT failus (tokius, kokius išsaugo ši programa)."
                return f
        except (OSError, UnicodeDecodeError, sandbox.ExtractionError, ValueError):
            f["error"] = "Šio failo nepavyko perskaityti."
            return f
        f["places"], f["unknown"] = len(rep.places), rep.unknown
        return f

    def restored(self):
        """The restored files' list for the page (without their contents)."""
        return [{k: v for k, v in f.items() if k != "data"} for f in self._restored]

    def restore_files(self, paths=None):
        """Adds files to restore (a dialog, or paths dropped on the window) and restores them at once."""
        m = self._current_map()
        if m is None:
            return {"error": "Pirmiausia užmaskuokite failus: programa dar neturi žymių."}
        paths = paths if paths is not None else self._dialogs.open_files(self.RESTORABLE)
        with self._lock:
            self._restored += [self._restore_one(p, m) for p in paths or []]
        return {"files": self.restored()}

    def remove_restored(self, rid):
        with self._lock:
            self._restored = [f for f in self._restored if f["id"] != rid]
        return {"files": self.restored()}

    def save_restored(self, rid=None):
        """Downloads one restored file (a save dialog) or, with no id, all of them into a folder the user picks."""
        with self._lock:
            ready = [f for f in self._restored if f["data"] is not None and rid in (None, f["id"])]
            if not ready:
                return {"error": "Nėra atkurtų failų."}
            if rid is not None:
                f = ready[0]
                path = with_suffix(self._dialogs.save_file(f["out"]), Path(f["out"]).suffix)
                if not path:
                    return {"cancelled": True}
                Path(path).write_bytes(f["data"])
                return {"saved": [Path(path).name], "folder": str(Path(path).parent)}
            folder = self._dialogs.choose_folder()
            if not folder:
                return {"cancelled": True}
            names, used = [], set()
            for f in ready:
                name, k = f["out"], 2
                while name.lower() in used:
                    name, k = f"{Path(f['out']).stem} ({k}){Path(f['out']).suffix}", k + 1
                used.add(name.lower())
                (Path(folder) / name).write_bytes(f["data"])
                names.append(name)
            return {"saved": names, "folder": str(folder)}
