# Masking core: what runs where

Reads documents and masks Lithuanian text: names, companies, places, addresses and codes are replaced with
placeholders. Programs are built on top of it (the masking app, `maskapp/`); it imports none of them.

```
maskcore/
  mask.py       masking rules and placeholders: Masker starts the masking box, apply() turns its spans into
                placeholders and the map; keep lists, units, dates
  mask-*.txt    the masking lists (keep, public bodies, units)
  documents.py  masked documents: the user's file in, the same file out with placeholders, the map, the leak
                check: DOCX in place, plain text; PDF, DOC/RTF and scans as a plain DOCX of the masked text;
                files are read only in boxes. No emails or web pages (user, 2026-12-17)
  unmask.py     the map file (every placeholder with the original forms seen) and unmask: real values back into
                an AI's text or DOCX, with every place listed so the user can pick the right grammatical form
  sandbox.py    starts the extraction box for one file
  surya.py      starts the OCR box (Surya) for scanned pages and images
  boxes/        ONE FOLDER = ONE ISOLATED WORKER. Code in a box folder runs only inside that box.
    extract/    untrusted file (email, PDF, Word ...) in, text out; one short-lived process per file. Also
                writes masked DOCX (docxmask.py), runs the leak check
    mask/       texts in, spans to hide out; PyTorch and our private model live only here
    pdf/        PDF in, the text of each page out (pdfium, from the OCR environment); no network
    ocr/        page images in, text out; Surya + llama.cpp (llama-server runs as Surya's child, same box)
  runner/       HOW A BOX IS STARTED: the only operating-system-specific code
    macos.py    box.toml -> macOS sandbox profile + limits
    plain.py    limits only (Linux, where the container isolates)
    (windows.py later: Job objects + AppContainer)
  shared/       plain functions used by both sides (no processes, no network): text-layer scoring
  paths.py      the only place that knows where the project folders are
```

## The boxes

Each box folder holds `main.py` (the program the box runs) and `box.toml` (what the box may do). Every box is
bytes in, text or JSON out. The main program treats a box's answer as untrusted and checks it.

| `box.toml` setting | Meaning |
|---|---|
| `environment` | which Python and packages: `app` (deps/app.lock), `mask` (deps/mask.lock), `ocr` (deps/ocr.lock) |
| `start` | `module = "..."` (run as a module of the core) or `script = "main.py"` (run by path) |
| `cpu_seconds`, `file_size_mb`, `memory_mb` | process limits (memory: Linux only on Unix systems) |
| `network` | `none`, or `loopback` (this computer only: Surya <-> llama-server) |
| `read` | folders the box may read besides its environment and its own folder (names from `paths.py`) |
| `write` | system folders it may write besides its own temporary folder |
| `sandbox`, `reads_only_listed` | macOS: run under the sandbox; user files unreadable except the folders above |

No crash dumps in any box (a dump would hold document text). The rules are tested in `tests/test_runner.py`,
including attempts to escape: read the user's files, write outside the box's folder, reach the internet. A program
built on the core treats a box's answer as untrusted and checks it.

## Rules for changes

- `maskcore/` imports no program built on it. Box code imports only its own folder and `maskcore.shared`:
  what a box needs, the program passes when it starts it.
- A new folder a box must read goes into `paths.py` and the box's `read` list, not into the box code.
- Packaging (Windows, later): each box becomes its own folder with its own `.exe`; `runner/windows.py` turns the
  same `box.toml` into Job objects and an AppContainer.
- The masking box's detection code is `boxes/mask/detect.py`; the date rules are `dates.py`. Both list the cases
  each rule was written for; the tests check them. Add the case that made you change a rule, with its date.
