"""Load probe.py by path: its folder name has a hyphen, so it is not importable."""
import importlib.util
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
PROBES_DIR = HERE.parent
REPO = PROBES_DIR.parent.parent
FACTS_DIR = REPO / "docs" / "harness-facts"


def load_probe():
    spec = importlib.util.spec_from_file_location("probe", PROBES_DIR / "probe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
