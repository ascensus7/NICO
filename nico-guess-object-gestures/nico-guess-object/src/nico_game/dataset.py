import csv
import hashlib
from pathlib import Path

FIELDS = ["path", "class_id", "instance_id", "session_id", "camera_id", "split"]


def read_manifest(path: Path, class_ids, require_images=True):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"Manifest header must be {FIELDS}")
        rows = list(reader)
    if not rows:
        raise ValueError("The manifest is empty: collect actual object images first")
    seen, sessions, instances, hashes = set(), {}, {}, {}
    for row in rows:
        if not all(row.get(key) for key in FIELDS):
            raise ValueError("All manifest fields are required")
        if row["class_id"] not in class_ids or row["split"] not in {"train", "validation", "test"}:
            raise ValueError("Unknown class or split")
        resolved = (path.parent / row["path"]).resolve()
        if not resolved.is_relative_to(path.parent.resolve()):
            raise ValueError("Image path escapes the dataset directory")
        if resolved in seen:
            raise ValueError("Duplicate image path")
        seen.add(resolved)
        if require_images and not resolved.is_file():
            raise FileNotFoundError(resolved)
        if require_images:
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
            if hashes.setdefault(digest, row["split"]) != row["split"]:
                raise ValueError("Identical image content occurs in different splits")
        for mapping, key in ((sessions, row["session_id"]), (instances, (row["class_id"], row["instance_id"]))):
            previous = mapping.setdefault(key, row["split"])
            if previous != row["split"]:
                raise ValueError(f"Data leakage across splits: {key}")
        row["absolute_path"] = resolved
    return rows
