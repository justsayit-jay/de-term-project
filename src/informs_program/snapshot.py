import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "data/raw/program/informs_2026_program_20261121T175658225Z.json"


def read_snapshot(manifest):
    meta = json.loads(manifest.read_text("utf-8-sig"))
    source = manifest.with_name(meta["filename"]).read_bytes()
    if len(source) != meta["bytes"] or hashlib.sha256(source).hexdigest() != meta["sha256"]:
        raise ValueError("The HTML bytes do not match the snapshot manifest")
    return meta, source
