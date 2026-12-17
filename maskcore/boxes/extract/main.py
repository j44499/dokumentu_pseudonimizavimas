"""Isolated extraction process: bytes on stdin, JSON on stdout.

Kinds: email, email-no-attachments, any file (text); docx-texts, docx-write, leaks (maskcore.documents)."""
import base64
import json
import logging
import sys

from maskcore.boxes.extract import docxmask, extract


def main():
    logging.disable(logging.CRITICAL)  # parsers may log document content
    kind, filename = sys.argv[1:3]
    data = sys.stdin.buffer.read()
    if kind == "email":
        result = extract.email(data)
    elif kind == "email-no-attachments":
        result = extract.email(data, skip_attachments=True)
    elif kind == "docx-texts":
        result = docxmask.texts(data)
    elif kind == "docx-write":  # {"file": base64, "segments": [...]}
        job = json.loads(data)
        out, removed = docxmask.write(base64.b64decode(job["file"]), job["segments"])
        result = {"file": base64.b64encode(out).decode(), "removed": removed}
    elif kind == "leaks":  # {"file": base64, "values": [...]}
        job = json.loads(data)
        result = {"hits": docxmask.leaks_any(base64.b64decode(job["file"]), job["values"])}
    else:
        result = extract.file_info(data, filename)
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
