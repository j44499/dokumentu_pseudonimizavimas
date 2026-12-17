"""Where things are: the project folder and the folders the masking core needs beside its code (models,
environments). The only module that computes them, so code can move between folders without breaking paths."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # the project folder (holds maskcore/, .models/, the environments)
# The models' folder; MASKCORE_MODELS chooses another (the Windows build: models\ beside the program, set by its
# launcher, with masking\ and lt-dict\ in it).
MODELS = Path(os.environ.get("MASKCORE_MODELS") or ROOT / ".models")


def python_in(env):
    """The Python of a virtual environment folder (Windows keeps it in Scripts)."""
    return Path(env) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# The masking box's environment and model; MASKCORE_MASK_PYTHON and MASKCORE_MASK_MODEL choose others (the ONNX
# build: deps/mask-onnx.lock and a folder with model.onnx).
MASK_PYTHON = Path(os.environ.get("MASKCORE_MASK_PYTHON") or python_in(ROOT / ".venv-mask314"))
MASK_MODEL = Path(os.environ.get("MASKCORE_MASK_MODEL") or MODELS / "masking")
SURYA_ENV = ROOT / ".venv-surya"  # OCR box environment (deps/ocr.lock)
SURYA_MODELS = MODELS / "surya"
LLAMA_CPP = MODELS / "llama-cpp"
LT_DICT = MODELS / "lt-dict"
CODE = Path(__file__).resolve().parent  # the masking core's code, wherever it is installed (no data here)
BOXES = CODE / "boxes"  # one folder per isolated worker
