"""Prepare CLIP weights and tokenizer for an installation without THRISS."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from nico_game.app import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=Path, default=ROOT.parent / "THRISS" / "project")
    args = parser.parse_args()
    destination = args.destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    required = ["clip_image_model_vitb32.onnx", "clip_text_model_vitb32.onnx", "bpe_simple_vocab_16e6.txt.gz"]
    with tempfile.TemporaryDirectory(prefix="nico-models-") as temporary:
        work = Path(temporary)
        if not all((destination / name).is_file() for name in required):
            archive = work / "clip.zip"
            print("Downloading CLIP from the THRISS model host…", flush=True)
            with urllib.request.urlopen("https://www.agentspace.org/download/clip.zip", timeout=90) as response, archive.open("wb") as file:
                shutil.copyfileobj(response, file)
            with zipfile.ZipFile(archive) as zipped:
                for name in required:
                    candidates = [item for item in zipped.namelist() if Path(item).name == name]
                    if len(candidates) != 1:
                        raise ValueError(f"Expected exactly one {name} in CLIP archive")
                    with zipped.open(candidates[0]) as source, (destination / name).open("wb") as target:
                        shutil.copyfileobj(source, target)
        if not (destination / "tokenizer.py").is_file():
            checkout = work / "THRISS"
            subprocess.run(["git", "clone", "--depth", "1", "https://github.com/andylucny/THRISS.git", str(checkout)], check=True)
            shutil.copy2(checkout / "project" / "tokenizer.py", destination / "tokenizer.py")
            shutil.copy2(checkout / "LICENSE", destination / "THRISS-LICENSE.txt")
    print("CLIP is ready:", destination)


if __name__ == "__main__":
    main()
