"""One file's masking in a process of its own: python -m maskapp.worker < job (JSON) > answer (JSON).

The app starts it in a new process group and kills the group when the user removes the file (or erases
everything) while it is being masked: the boxes it started (extraction, masking) stop with it, at once.
The free app reads no scans (no OCR: user, 2026-12-17).

    job:    {"name", "data" (base64), "mapping", "added"}
    answer: {"status", "result" (maskapp.api.result_json, or null), "name" (the file name's masked segments)}
"""
import base64
import json
import sys


def main(masker=None):
    import dataclasses

    from maskapp.api import DONE, FAILED, OCR, UNSUPPORTED, name_segments, result_json
    from maskcore import documents, mask, sandbox
    job = json.load(sys.stdin)
    try:
        r = documents.mask_file(base64.b64decode(job["data"]), job["name"], masker or mask.Masker(), job["mapping"],
                                use_ocr=False)
        if r is not None and job["added"]:
            r, _ = documents.remask(r, job["added"], r.mapping)
        name = None
        if r is not None:
            name, mapping = name_segments(job["name"], masker or mask.Masker(), r.mapping)
            r = dataclasses.replace(r, mapping=mapping)
        out = {"status": DONE if r is not None else UNSUPPORTED, "result": result_json(r) if r is not None else None,
               "name": name}
    except documents.NeedsOcr:
        out = {"status": OCR, "result": None}
    except (sandbox.ExtractionError, mask.MaskError, ValueError, OSError):
        out = {"status": FAILED, "result": None}  # the reason may quote the file: not passed on
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
