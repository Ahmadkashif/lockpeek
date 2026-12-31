"""Keep the measurements of our own statements in the repo, in a small form, for the tests. Usage: record.py"""
import json
from pathlib import Path

from study import truth

ROOT = Path(__file__).parent.parent
out = {}
for v in (17, 18):
    rows = [f for f in json.load(open(ROOT / f"data/dev{v}.json")) if f["file"] == "types"] + json.load(open(ROOT / f"data/shop{v}.json"))
    out[v] = {f["file"]: [[s["sql"], *(truth(s)[:3] if s["ran"] else (None, None, None))] for s in f["statements"] if s["ran"] or s["unmeasured"]] for f in rows}
(ROOT / "tests/measured.json").write_text(json.dumps(out, separators=(",", ":")) + "\n")
