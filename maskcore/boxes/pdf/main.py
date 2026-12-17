"""PDF box: a PDF on stdin, JSON on stdout. Runs with the program's own Python (it has pdfium), in its box.

    python -I main.py texts < PDF   -> {"pages": [...]}
    python -I main.py adoc < ADOC   -> the same for the PDF inside (signatures and metadata are not read)
"""
import json
import logging
import os
import sys


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import pdfmask
    read = {"texts": pdfmask.texts, "adoc": pdfmask.adoc_texts}.get(sys.argv[1])
    if read is None:
        sys.exit(2)
    json.dump(read(sys.stdin.buffer.read()), sys.stdout)


if __name__ == "__main__":
    main()
