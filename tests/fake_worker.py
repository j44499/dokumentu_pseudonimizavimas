"""The masking app's worker with the fake masker, for tests; FAKE_WORKER_SLEEP makes it hang first."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_documents import Fake  # noqa: E402

from maskapp import worker  # noqa: E402

time.sleep(float(os.environ.get("FAKE_WORKER_SLEEP", "0")))
worker.main(Fake())
