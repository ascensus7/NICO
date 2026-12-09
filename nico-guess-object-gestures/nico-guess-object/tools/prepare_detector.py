"""Explicit, pinned download. Runtime uses local files only."""
from pathlib import Path
import json
from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
MODEL = "IDEA-Research/grounding-dino-tiny"
REVISION = "a2bb814dd30d776dcf7e30523b00659f4f141c71"

if __name__ == "__main__":
    directory = ROOT / "assets" / "grounding-dino-tiny"
    snapshot_download(MODEL, revision=REVISION, local_dir=str(directory),
                      allow_patterns=["*.json", "*.txt", "model.safetensors", "README.md"], max_workers=2)
    (directory / "source.json").write_text(json.dumps({"model": MODEL, "revision": REVISION}, indent=2), encoding="utf-8")
    print("Detector prepared:", directory)
