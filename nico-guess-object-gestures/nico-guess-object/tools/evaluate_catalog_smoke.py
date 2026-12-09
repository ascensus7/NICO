"""Real COCO128 images + annotations. Smoke evidence, not a benchmark."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import time
import cv2
from nico_game.catalog import Catalog
from nico_game.scene import GroundingDetector, overlap

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--per-class", type=int, default=2)
    args = parser.parse_args()
    catalog = Catalog.load(ROOT / "catalog/objects.json")
    by_id = {c.coco_id:c.id for c in catalog.cards.values() if c.coco_id is not None}
    samples, candidates = {}, {key:[] for key in by_id.values()}
    for label in args.dataset.rglob("labels/train2017/*.txt"):
        image = args.dataset / "images/train2017" / (label.stem + ".jpg")
        if not image.is_file():
            continue
        rows = []
        for line in label.read_text().splitlines():
            cls, cx, cy, w, h = map(float, line.split())
            if int(cls) in by_id:
                key = by_id[int(cls)]
                rows.append((key, cx, cy, w, h))
                candidates[key].append((w*h, str(image)))
        samples[str(image)] = rows
    chosen = set()
    for key, rows in candidates.items():
        unique = []
        for area, path in sorted(rows, reverse=True):
            if path not in unique and area >= 0.008:
                unique.append(path)
            if len(unique) >= args.per_class:
                break
        chosen.update(unique)
    detector = GroundingDetector(ROOT / "assets/grounding-dino-tiny", catalog, threshold=0.30,
                                clip_directory=ROOT.parent / "THRISS/project")
    report = {"scope":"COCO128 image smoke only; annotations and at most two selected views per category, not deployment accuracy.",
              "source":"https://github.com/ultralytics/assets/releases/download/v0.0.0/coco128.zip", "images":[]}
    checked = {key:[] for key in catalog.cards}
    out = ROOT / "artifacts/catalog-image-smoke.json"
    for number, path in enumerate(sorted(chosen), 1):
        image = cv2.imread(path)
        h,w = image.shape[:2]
        start = time.monotonic()
        detections = detector.detect(image, number)
        matches = []
        for key,cx,cy,bw,bh in samples[path]:
            box = ((cx-bw/2)*w,(cy-bh/2)*h,(cx+bw/2)*w,(cy+bh/2)*h)
            def match(d):
                if d.class_id != key:
                    return False
                x1,y1,x2,y2 = d.box
                a,b,c,e = box
                area = (x2-x1)*(y2-y1)
                intersection = max(0,min(x2,c)-max(x1,a))*max(0,min(y2,e)-max(y1,b))
                # COCO sometimes annotates a whole fruit bunch as one region.
                contained = area >= 0.10*(c-a)*(e-b) and intersection >= 0.8*area
                return overlap(d.box,box) >= 0.35 or contained
            if any(match(d) for d in detections):
                matches.append(key)
                if Path(path).name not in checked[key]:
                    checked[key].append(Path(path).name)
        record = {"image":Path(path).name,"seconds":time.monotonic()-start,
                  "annotated_classes":sorted({row[0] for row in samples[path]}),"matched_classes":sorted(set(matches)),
                  "detections":[asdict(d) for d in detections]}
        report["images"].append(record)
        out.write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(number, "/",len(chosen),Path(path).name,"matched",sorted(set(matches)),flush=True)
    statuses = {key:{"status":"image_checked" if views else "experimental", "positive_images":views,
                     "scope":"Positive image smoke, not measured reliability"} for key,views in checked.items()}
    (ROOT / "catalog/recognition_status.json").write_text(json.dumps(statuses,indent=2),encoding="utf-8")
    print("Positive image checks:",sum(bool(v) for v in checked.values()),"of",len(checked),flush=True)


if __name__ == "__main__":
    main()
