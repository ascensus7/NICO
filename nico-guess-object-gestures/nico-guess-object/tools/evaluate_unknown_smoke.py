"""Small, explicitly scoped real-photo check of out-of-catalog rejection."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import cv2
from nico_game.catalog import Catalog
from nico_game.scene import GroundingDetector
from nico_game.paths import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset",type=Path,required=True)
    args = parser.parse_args()
    detector = GroundingDetector(ROOT/"assets/grounding-dino-tiny",Catalog.load(ROOT/"catalog/objects.json"),
                                 clip_directory=ROOT.parent/"THRISS/project")
    # This mixed scene really contains glasses as well as a lemon. Accepting
    # glasses is correct; calling the lemon an orange is the false acceptance.
    samples = [(ROOT.parent/"THRISS/5-dino/sample.jpg","lemon plus valid glasses",{"glasses"})]
    for label in sorted(args.dataset.rglob("labels/train2017/*.txt")):
        classes = {int(line.split()[0]) for line in label.read_text().splitlines()}
        if classes and classes.issubset({1,2,3,4,5,6,7,8}):
            samples.append((args.dataset/"images/train2017"/(label.stem+".jpg"),"vehicle-only annotated scene",set()))
        if len(samples)>=3:
            break
    report = []
    for i,(path,scope,allowed) in enumerate(samples):
        image = cv2.imread(str(path))
        if image is None:
            raise FileNotFoundError(path)
        found = detector.detect(image,800+i)
        unexpected = [asdict(d) for d in found if d.class_id not in allowed]
        row = {"image":path.name,"scope":scope,"allowed_known_classes":sorted(allowed),
               "accepted":[asdict(d) for d in found],"unexpected_detections":unexpected,"passed":not unexpected}
        report.append(row)
        print(json.dumps(row),flush=True)
    (ROOT/"artifacts/unknown-smoke.json").write_text(json.dumps(report,indent=2),encoding="utf-8")


if __name__ == "__main__":
    main()
