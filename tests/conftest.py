import os

# Tests do not depend on whether this machine has Surya; tests/test_ocr.py switches OCR on.
os.environ["MASKCORE_OCR"] = "off"
