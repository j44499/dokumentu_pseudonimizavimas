"""The masking app's side the window calls (maskapp/api.py), with fake file dialogs and the fake masker."""
import os
import shutil
from maskapp.api import Api
from maskcore.boxes.extract import extract

from test_documents import Fake, make


class Dialogs:
    def __init__(self, tmp):
        self.tmp, self.picks = tmp, []

    def open_files(self, kinds):
        return self.picks.pop(0)

    def open_file(self, kinds):
        return self.picks.pop(0)

    def choose_folder(self):
        (self.tmp / "out").mkdir(exist_ok=True)
        return str(self.tmp / "out")

    def save_file(self, name):
        return str(self.tmp / (name if not getattr(self, "drop_ext", False) else name.rsplit(".", 1)[0]))


def app(tmp_path, names=("Sutartis Jonas Petraitis.docx", "laiskas.txt", "paveikslas.gif")):
    (tmp_path / "Sutartis Jonas Petraitis.docx").write_bytes(make())
    (tmp_path / "laiskas.txt").write_text("Rasa Petrauskienė rašė Jonui Petraičiui. Tel. 861234567. Pareiškėja Ona.",
                                          encoding="utf-8")
    (tmp_path / "paveikslas.gif").write_bytes(b"GIF89a....")
    d = Dialogs(tmp_path)
    a = Api(d, Fake(), tmp_path / "data")
    d.picks.append([str(tmp_path / n) for n in names])
    a.add_files()
    while a.mask_next()["waiting"]:
        pass
    return a, d


def label_of(review, original):
    return next(x[1] for f in review["files"] for p in f["parts"] for x in p["segs"] if isinstance(x, list) and x[0] == original)


def test_mask_review_show_a_false_mask_and_save_only_the_masked_files(tmp_path):
    a, d = app(tmp_path)
    assert [f["status"] for f in a.state()["files"]] == ["paruošta", "paruošta", "netinkamas"]
    r = a.review()
    company = label_of(r, "Debesėlis")
    assert a.set_shown([company, "[ASMUO zzz]"]) == [company]  # unknown labels are ignored
    out = a.save()
    assert "hits" not in out and len(out["saved"]) == 2
    names = sorted(p.name for p in (tmp_path / "out").iterdir())
    assert len(names) == 2 and not [n for n in names if "Petrait" in n]  # only the masked files, names masked too
    text, _ = extract.docx((tmp_path / "out" / next(n for n in names if n.endswith(".docx"))).read_bytes())
    assert "Debesėlis" in text and "Jonas Petraitis" not in text


def test_the_app_remembers_map_choices_and_ticks_for_the_next_session(tmp_path):
    a, d = app(tmp_path)
    r = a.review()
    person, company = label_of(r, "Jonas Petraitis"), label_of(r, "Debesėlis")
    a.set_shown([company])
    a.mark_seen(person)
    b = Api(d, Fake(), tmp_path / "data")  # the app started again
    assert b.unmask_text(f"Sutiko {person}.")["text"] == "Sutiko Jonas Petraitis."
    d.picks.append([str(tmp_path / "laiskas.txt"), str(tmp_path / "Sutartis Jonas Petraitis.docx")])
    b.add_files()
    while b.mask_next()["waiting"]:
        pass
    r2 = b.review()
    assert label_of(r2, "Jonas Petraitis") == person  # the same placeholder as last time
    assert company in r2["shown"] and person in r2["seen"]
    if os.name != "nt":  # Unix permission bits; Windows keeps the folder private by the user profile
        assert (tmp_path / "data" / "atmintis.json").stat().st_mode & 0o077 == 0  # owner only: it holds real values


def test_adding_a_mask_hides_it_everywhere_and_in_the_next_files(tmp_path):
    a, d = app(tmp_path)
    r = a.add_mask("Pareiškėja", "ASMUO")
    assert r["label"] and r["label"].startswith("[ASMUO ")
    assert not [x for f in r["files"] for p in f["parts"] for x in p["segs"] if isinstance(x, str) and "Pareiškėja" in x]
    assert a.add_mask("x", "ASMUO")["error"] and a.add_mask("Ona", "NETIPAS")["error"]
    b = Api(d, Fake(), tmp_path / "data")
    d.picks.append([str(tmp_path / "laiskas.txt")])
    b.add_files()
    b.mask_next()
    visible = [x for p in b.review()["files"][0]["parts"] for x in p["segs"] if isinstance(x, str)]
    assert not [x for x in visible if "Pareiškėja" in x]  # remembered for new files


def test_forget_erases_the_memory(tmp_path):
    a, d = app(tmp_path)
    assert a.state()["remembered"] > 0
    assert a.forget()["remembered"] == 0 and not (tmp_path / "data" / "atmintis.json").exists()
    assert a.unmask_text("x")["error"]


def test_restore_files_are_listed_then_downloaded(tmp_path):
    """User, 2026-12-18: files to restore are added like files to mask, restored at once and listed; one save dialog
    only when the user downloads (one file or all)."""
    a, d = app(tmp_path)
    a.save()
    masked = sorted(p for p in (tmp_path / "out").iterdir() if p.suffix in (".docx", ".txt"))
    (tmp_path / "kitas.pdf").write_bytes(b"%PDF-1.4")
    d.picks.append([str(p) for p in masked] + [str(tmp_path / "kitas.pdf")])
    files = a.restore_files()["files"]
    assert [f["error"] is None for f in files] == [True, True, False]
    docx = next(f for f in files if f["name"].endswith(".docx"))
    assert docx["out"] == "Sutartis Jonas Petraitis (atkurta).docx" and docx["places"] and not docx["unknown"]
    assert "data" not in docx  # contents stay in Python
    shutil.rmtree(tmp_path / "out")
    saved = a.save_restored()["saved"]  # all: into a folder
    assert sorted(saved) == ["Sutartis Jonas Petraitis (atkurta).docx", "laiskas (atkurta).txt"]
    assert "Rasa Petrauskienė" in (tmp_path / "out" / "laiskas (atkurta).txt").read_text(encoding="utf-8")
    assert a.save_restored(docx["id"])["saved"] == ["Sutartis Jonas Petraitis (atkurta).docx"]  # one: a save dialog
    assert len(a.remove_restored(docx["id"])["files"]) == 2
    a.forget()
    assert a.restored() == []


def test_restore_needs_masked_files_first(tmp_path):
    a = Api(Dialogs(tmp_path), Fake(), tmp_path / "data")
    assert a.restore_files([])["error"]


def test_only_methods_are_reachable_from_the_page():
    assert [n for n in vars(Api(None, None, "/nonexistent")) if not n.startswith("_")] == []


def test_the_batch_stays_after_a_restart_until_removed(tmp_path):
    a, d = app(tmp_path)
    person = label_of(a.review(), "Jonas Petraitis")
    d.picks.append([str(tmp_path / "laiskas.txt")])
    a.add_files()  # added, not masked yet
    a.add_mask("Pareiškėja", "ASMUO")
    b = Api(d, Fake(), tmp_path / "data")  # the app started again
    files = b.state()["files"]
    assert [f["status"] for f in files] == ["paruošta", "paruošta", "laukia"]  # the unsupported one was never kept
    r = b.review()
    assert label_of(r, "Jonas Petraitis") == person
    assert not [x for f in r["files"] for p in f["parts"] for x in p["segs"] if isinstance(x, str) and "Pareiškėja" in x]
    assert "saved" in b.save() and b.mask_next()["waiting"] == 0
    folder = tmp_path / "data" / "failai"
    if os.name != "nt":  # Unix permission bits; Windows keeps the folder private by the user profile
        assert all(p.stat().st_mode & 0o077 == 0 for p in folder.rglob("*"))  # owner only
    b.remove_file(files[0]["id"])
    assert len(Api(d, Fake(), tmp_path / "data").state()["files"]) == 2 and len(list(folder.iterdir())) == 2
    b.forget()  # Ištrinti viską: the documents and the memory
    c = Api(d, Fake(), tmp_path / "data")
    assert c.state()["files"] == [] and not folder.exists() and c.unmask_text("x")["error"]


class Slow(Fake):
    """A masker that waits until told to go on: masking that takes a while."""
    def __init__(self):
        import threading
        self.started, self.go = threading.Event(), threading.Event()

    def spans(self, texts):
        self.started.set()
        self.go.wait(10)
        return super().spans(texts)


def test_files_can_be_removed_while_one_is_being_masked(tmp_path):
    import threading
    import time
    (tmp_path / "a.txt").write_text("Rašo Jonas Petraitis.", encoding="utf-8")
    (tmp_path / "b.txt").write_text("Rašo Rasa Petrauskienė.", encoding="utf-8")
    d, slow = Dialogs(tmp_path), Slow()
    a = Api(d, slow, tmp_path / "data")
    d.picks.append([str(tmp_path / "a.txt"), str(tmp_path / "b.txt")])
    ids = [f["id"] for f in a.add_files()["files"]]
    t = threading.Thread(target=a.mask_next)
    t.start()
    assert slow.started.wait(5)
    assert a.state()["files"][0]["status"] == "maskuojama"
    t0 = time.time()
    left = a.remove_file(ids[0])["files"]  # the one being masked
    assert time.time() - t0 < 1 and [f["id"] for f in left] == [ids[1]]
    slow.go.set()
    t.join(5)
    assert [f["id"] for f in a.state()["files"]] == [ids[1]]  # its result was thrown away
    assert not (tmp_path / "data" / "failai" / str(ids[0])).exists()
    assert a.mask_next()["files"][0]["status"] == "paruošta"


def test_delete_all_while_masking(tmp_path):
    import threading
    (tmp_path / "a.txt").write_text("Rašo Jonas Petraitis.", encoding="utf-8")
    d, slow = Dialogs(tmp_path), Slow()
    a = Api(d, slow, tmp_path / "data")
    d.picks.append([str(tmp_path / "a.txt")])
    a.add_files()
    t = threading.Thread(target=a.mask_next)
    t.start()
    assert slow.started.wait(5)
    assert a.forget()["files"] == []
    slow.go.set()
    t.join(5)
    assert a.state()["files"] == [] and a.state()["remembered"] == 0
    if os.name != "nt":  # Unix permission bits; Windows keeps the folder private by the user profile
        assert (tmp_path / "data").stat().st_mode & 0o077 == 0 or not (tmp_path / "data").exists()


def test_scans_are_not_read_in_this_app(tmp_path, monkeypatch):
    from maskcore import surya
    monkeypatch.setattr(surya, "available", lambda: True)  # even with Surya installed
    (tmp_path / "skenas.png").write_bytes(b"\x89PNG\r\n\x1a\n....")
    d = Dialogs(tmp_path)
    a = Api(d, Fake(), tmp_path / "data")
    d.picks.append([str(tmp_path / "skenas.png")])
    a.add_files()
    assert a.mask_next()["files"][0]["status"] == "reikia OCR"


def worker_cmd():
    import sys
    from pathlib import Path
    return [sys.executable, str(Path(__file__).parent / "fake_worker.py")]


def test_masking_runs_in_a_worker(tmp_path):
    (tmp_path / "a.txt").write_text("Rašo Jonas Petraitis.", encoding="utf-8")
    d = Dialogs(tmp_path)
    a = Api(d, None, tmp_path / "data", worker_cmd())
    d.picks.append([str(tmp_path / "a.txt")])
    a.add_files()
    a._masker = None
    files = a.mask_next()["files"]
    assert files[0]["status"] == "paruošta" and files[0]["masks"] == 1


def test_removing_the_file_stops_its_worker_at_once(tmp_path, monkeypatch):
    import threading
    import time
    monkeypatch.setenv("FAKE_WORKER_SLEEP", "30")
    (tmp_path / "a.txt").write_text("Rašo Jonas Petraitis.", encoding="utf-8")
    d = Dialogs(tmp_path)
    a = Api(d, None, tmp_path / "data", worker_cmd())
    d.picks.append([str(tmp_path / "a.txt")])
    fid = a.add_files()["files"][0]["id"]
    t = threading.Thread(target=a.mask_next)
    t.start()
    for _ in range(100):
        if a._running:
            break
        time.sleep(0.05)
    proc = a._running[fid]
    t0 = time.time()
    a.remove_file(fid)
    t.join(5)
    assert not t.is_alive() and time.time() - t0 < 3  # the page is not kept waiting
    assert proc.wait(3) is not None and a.state()["files"] == []


def test_download_one_file_from_the_review(tmp_path):
    a, d = app(tmp_path)
    fid = a.state()["files"][1]["id"]  # laiskas.txt
    out = a.save_one(fid)
    assert out["saved"] == ["laiskas.txt"] and (tmp_path / "laiskas.txt").read_text(encoding="utf-8").startswith("[ASMUO")
    assert a.save_one(999)["error"]
    d.drop_ext = True  # Windows' save dialog: the name comes back without its extension
    out = a.save_one(fid)
    assert out["saved"] == ["laiskas.txt"] and (tmp_path / "laiskas.txt").exists() and not (tmp_path / "laiskas").exists()


def test_text_size_is_remembered_within_limits(tmp_path, monkeypatch):
    import maskapp.api as api
    monkeypatch.setattr(api, "data_folder", lambda: tmp_path / "data")
    a = Api(dialogs=Dialogs(tmp_path))
    assert a.text_size() == 18
    assert a.set_text_size(22) == 22 and a.text_size() == 22
    assert a.set_text_size(99) == 28 and a.set_text_size(2) == 14


def test_file_name_with_underscores_is_masked_by_words():
    """User, 2026-12-18: "dokumentas_galutinis_v2" became "[KODAS …]" as one code; underscores are read as spaces
    and the visible parts keep them."""
    from maskapp.api import name_segments
    segs, _ = name_segments("Ieskinys_Jonas_Petraitis_galutinis_v2.docx", Fake(), {})
    text = "".join(x if isinstance(x, str) else x[1] for x in segs)
    assert text.startswith("Ieskinys_[ASMUO ") and "_galutinis_[KODAS " in text
    assert [x[0] for x in segs if not isinstance(x, str)] == ["Jonas Petraitis", "v2"]
