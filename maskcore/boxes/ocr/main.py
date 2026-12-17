"""OCR box: page bytes in (stdin), JSON {page number: text} out (stdout). Runs with Surya's environment
(deps/ocr.lock), started by maskcore/surya.py inside the sandbox; Surya starts llama.cpp's server as its own child,
in the same box. Surya's raw output is read here, so it never reaches the main program.

    python -I main.py SUFFIX [PAGES]     PAGES: comma-separated page numbers from 1 (PDF only)

Model and server paths come from the environment the main program sets (SURYA_GGUF_*, LLAMA_CPP_BINARY).
"""
import html
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def html_text(s):
    s = re.sub(r"</t[dh]>", "\t", s)
    s = re.sub(r"<br\s*/?>|</p>|</li>|</tr>|</h\d>|</div>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return "\n".join(re.sub(r"[ \t]+", lambda m: "\t" if "\t" in m[0] else " ", line).strip()
                     for line in s.splitlines()).strip()


def main():
    suffix = sys.argv[1]
    pages = [int(p) for p in sys.argv[2].split(",")] if len(sys.argv) > 2 and sys.argv[2] else None
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", suffix):
        sys.exit(2)
    cli = Path(sys.executable).parent / "surya_ocr"
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
        tmp = Path(tmp)
        src = tmp / f"in{suffix}"
        src.write_bytes(sys.stdin.buffer.read())
        args = [str(cli), str(src), "--output_dir", str(tmp / "out")]
        if pages:
            args += ["--page_range", ",".join(str(p - 1) for p in pages)]  # Surya counts from 0
        p = subprocess.run(args, capture_output=True)  # its log may quote the text: never passed on
        found = list((tmp / "out").glob("**/results.json"))
        if p.returncode or not found:
            sys.exit(3)
        out = {}
        for i, page in enumerate(next(iter(json.loads(found[0].read_text()).values()), [])):
            n = page.get("page") or (pages[i] if pages and i < len(pages) else i + 1)  # Surya: from 1
            out[n] = "\n\n".join(html_text(b.get("html") or "") for b in page.get("blocks", [])
                                 if not b.get("skipped"))
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
