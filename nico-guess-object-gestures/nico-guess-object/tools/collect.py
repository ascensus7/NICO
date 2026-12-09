"""Explicit image collection. This is the only tool that saves camera images."""
import argparse
import csv
from pathlib import Path
import time
import uuid
import cv2
from nico_game.app import ROOT
from nico_game.catalog import Catalog
from nico_game.dataset import FIELDS, read_manifest
from nico_game.vision import CameraSource, crop_and_check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--class-id", required=True)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--split", choices=["train", "validation", "test"], required=True)
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--camera-id", default="laptop_camera")
    parser.add_argument("--manifest", type=Path, default=ROOT / "data" / "manifest.csv")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    classes = set(Catalog.load(ROOT / "catalog" / "objects.json").cards) | {"other"}
    if args.class_id not in classes or args.count < 1 or args.interval < 0.2:
        parser.error("Invalid class, count or interval (minimum 0.2 seconds)")
    for field in (args.instance, args.session, args.camera_id):
        if not field.replace("-", "").replace("_", "").isalnum():
            parser.error("Instance, session and camera IDs must use letters, digits, '-' or '_'")
    manifest = args.manifest.resolve()
    manifest.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if manifest.exists() and manifest.stat().st_size:
        with manifest.open(encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != FIELDS:
                parser.error("Existing manifest has an invalid header")
            if len(list(reader)):
                existing = read_manifest(manifest, classes)
    for row in existing:
        same_group = row["session_id"] == args.session or (row["class_id"] == args.class_id and row["instance_id"] == args.instance)
        if same_group and row["split"] != args.split:
            parser.error("This session or object instance already belongs to another split")
    camera = CameraSource(args.camera)
    saved, last_saved = 0, -1.0
    deadline = time.monotonic() + max(30, args.count * args.interval * 5)
    print("Recording ROI images into the dataset. Move/rotate the object; Esc stops collection.")
    header_needed = not manifest.exists() or manifest.stat().st_size == 0
    try:
        with manifest.open("a", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            if header_needed:
                writer.writeheader()
            while saved < args.count and time.monotonic() < deadline:
                frame = camera.read()
                if frame is None:
                    time.sleep(0.02)
                    continue
                crop, _, reason = crop_and_check(frame, 0.7, {"min_blur_variance": 20, "min_brightness": 20, "max_brightness": 235})
                if not args.headless:
                    cv2.imshow("Dataset collection — saved images", crop)
                    if cv2.waitKey(1) & 0xFF == 27:
                        break
                if reason or frame.timestamp - last_saved < args.interval:
                    continue
                relative = Path("images") / args.class_id / (args.session + "_" + uuid.uuid4().hex + ".jpg")
                target = manifest.parent / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(target), crop):
                    raise RuntimeError("Could not save the collected image")
                writer.writerow(dict(zip(FIELDS, [relative.as_posix(), args.class_id, args.instance, args.session, args.camera_id, args.split])))
                file.flush()
                saved += 1
                last_saved = frame.timestamp
                print(f"Saved {saved}/{args.count}")
    finally:
        camera.stop()
        cv2.destroyAllWindows()
    if saved == 0:
        raise RuntimeError("No usable images were collected")


if __name__ == "__main__":
    main()
