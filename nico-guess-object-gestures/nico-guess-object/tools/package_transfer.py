"""Build the compact NICO transfer ZIP from the current project."""
import argparse
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ("artifacts", "catalog", "configs", "data", "deployment", "docs",
               "licenses", "src", "tests", "tools")
ASSETS = ("assets/model-checksums.json", "assets/robot/asr-provenance.json",
          "assets/robot/detector-provenance.json", "assets/robot/yolo11n.onnx")
IGNORED = {"__pycache__", ".cache", ".pytest_cache", "images"}


def transferable():
    candidates = [ROOT / name for name in (".gitignore", "README.md", "pyproject.toml",
                                           "requirements-windows.lock.txt", *ASSETS)]
    for pattern in ("*.bat", "*.vbs", "*.fish"):
        candidates.extend(ROOT.glob(pattern))
    for directory in (*DIRECTORIES, "assets/speech/eSpeak NG", "assets/speech/piper"):
        candidates.extend(path for path in (ROOT / directory).rglob("*") if path.is_file())
    candidates.extend(path for path in (ROOT / "assets/clip").rglob("*")
                      if path.is_file() and path.suffix != ".onnx")
    for path in sorted(set(candidates)):
        relative = path.relative_to(ROOT)
        if any(part in IGNORED or part.endswith(".egg-info") or ".local." in part for part in relative.parts):
            continue
        if path.suffix in {".pyc", ".pt", ".zip"}:
            continue
        yield path, relative


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", type=Path, default=ROOT.parent / "nico-guess-object-compact.zip")
    destination = parser.parse_args().destination.resolve()
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".zip", delete=False) as stream:
            staged = Path(stream.name)
        with ZipFile(staged, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for path, relative in transferable():
                archive.write(path, (Path("nico-guess-object") / relative).as_posix())
        with ZipFile(staged) as archive:
            damaged = archive.testzip()
            if damaged:
                raise IOError(f"Archive integrity check failed for {damaged}")
            count = len(archive.infolist())
        staged.replace(destination)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    print(f"{destination} ({count} files, {destination.stat().st_size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
