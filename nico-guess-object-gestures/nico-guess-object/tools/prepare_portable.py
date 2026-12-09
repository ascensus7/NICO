"""Restore the release models from an old project, its ZIP, or upstream."""
import argparse
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
CLIP_URL = "https://www.agentspace.org/download/clip.zip"
HUB_SOURCES = {
    "robot/whisper-small": "Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120",
    "grounding-dino-tiny": "IDEA-Research/grounding-dino-tiny/resolve/a2bb814dd30d776dcf7e30523b00659f4f141c71",
    "speech/piper": "rhasspy/piper-voices/resolve/ae9d8352b73c1b1750748843e753a504b00e05b0/sk/sk_SK/lili/medium",
}


def matches(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def store(stream, destination, expected):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as staged:
            temporary = Path(staged.name)
            shutil.copyfileobj(stream, staged, length=1024 * 1024)
        if not matches(temporary, expected):
            raise ValueError(f"SHA-256 mismatch for {destination.relative_to(ASSETS)}")
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def open_project_zip(project):
    archive = ZipFile(project)
    try:
        roots = [PurePosixPath(name).parent for name in archive.namelist()
                 if PurePosixPath(name).name == "pyproject.toml"
                 and len(PurePosixPath(name).parts) <= 2]
        if len(roots) != 1:
            raise ValueError("Expected a NICO project ZIP with pyproject.toml at its root")
    except Exception:
        archive.close()
        raise
    return archive, roots[0]


def restore(pending, project):
    with ExitStack() as stack:
        project_zip = clip_zip = None
        if project is not None and project.is_file():
            project_zip, prefix = open_project_zip(project)
            stack.enter_context(project_zip)
        for group, name, expected in pending:
            relative = Path("assets") / group / name
            print(f"Preparing {relative.as_posix()}", flush=True)
            archive_member = (prefix / relative.as_posix()).as_posix() if project_zip else None
            local_file = project / relative if project is not None and project_zip is None else None
            if archive_member and (group != "speech/piper" or archive_member in project_zip.namelist()):
                source = project_zip.open(archive_member)
            elif local_file and (group != "speech/piper" or local_file.is_file()):
                source = local_file.open("rb")
            elif group == "clip":
                if clip_zip is None:
                    raw = stack.enter_context(tempfile.TemporaryFile(dir=ASSETS))
                    with urlopen(CLIP_URL, timeout=90) as response:
                        shutil.copyfileobj(response, raw, length=1024 * 1024)
                    raw.seek(0)
                    clip_zip = stack.enter_context(ZipFile(raw))
                names = [item for item in clip_zip.namelist() if PurePosixPath(item).name == name]
                if len(names) != 1:
                    raise ValueError(f"Expected exactly one {name} in the THRISS model download")
                source = clip_zip.open(names[0])
            else:
                source = urlopen(f"https://huggingface.co/{HUB_SOURCES[group]}/{name}", timeout=90)
            with closing(source):
                store(source, ROOT / relative, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--from", dest="project", type=Path, help="Original project folder or ZIP")
    options.add_argument("--check", action="store_true", help="Check installed files without copying")
    args = parser.parse_args()
    if args.project is not None and not args.project.exists():
        parser.error(f"Original project not found: {args.project}")
    manifest = json.loads((ASSETS / "model-checksums.json").read_text(encoding="utf-8"))
    pending = [(group, name, expected)
               for group, files in manifest.items() for name, expected in files.items()
               if not matches(ASSETS / group / name, expected)]
    if args.check and pending:
        for group, name, _ in pending:
            print(f"Missing or changed: {group}/{name}")
        return 1
    if pending:
        try:
            restore(pending, args.project)
        except (OSError, KeyError, ValueError) as error:
            parser.exit(1, f"Model preparation failed: {error}\n"
                           "Use --from with the original NICO project folder or ZIP.\n")
    print("CLIP, Piper Lili, Whisper small and Grounding DINO are ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
