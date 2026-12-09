"""Additional real-photo and annotated-crop diagnostics; no accuracy claim."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import cv2
import numpy as np
from nico_game.catalog import Catalog
from nico_game.scene import GroundingDetector

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--photos",type=Path,required=True)
    p.add_argument("--dataset",type=Path,required=True)
    args = p.parse_args()
    catalog = Catalog.load(ROOT/"catalog/objects.json")
    cases = []
    for item in json.loads(args.photos.read_text()):
        if item["class_id"] == "key":
            continue  # Search returned a sculpture, not a usable ordinary-key photo.
        cases.append((item["class_id"],cv2.imread(item["file"]),"commons:"+item["class_id"],item))
    for card in catalog.cards.values():
        if card.recognition_status != "experimental" or card.coco_id is None:
            continue
        best = None
        for label in args.dataset.rglob("labels/train2017/*.txt"):
            for line in label.read_text().splitlines():
                cls,cx,cy,w,h = map(float,line.split())
                if int(cls) == card.coco_id and (best is None or w*h > best[0]):
                    best = (w*h,label.stem,cx,cy,w,h)
        if best:
            _,name,cx,cy,bw,bh = best
            image = cv2.imread(str(args.dataset/"images/train2017"/(name+".jpg")))
            h,w = image.shape[:2]
            # Actual annotated object with context, not a generated object image.
            box = (max(0,int((cx-bw*.75)*w)),max(0,int((cy-bh*.75)*h)),min(w,int((cx+bw*.75)*w)),min(h,int((cy+bh*.75)*h)))
            crop = image[box[1]:box[3],box[0]:box[2]].copy()
            cases.append((card.id,crop,"crop:"+name,{"image":name,"crop":box,"scope":"annotated object crop with context"}))
    cases.append(("plate",cv2.imread(str(args.dataset/"images/train2017/000000000092.jpg")),"manual:000000000092.jpg",
                  {"scope":"Plate presence visually inspected; no COCO plate annotation"}))
    ball = cv2.imread(str(ROOT.parent/"THRISS/6-clip/ball.jpg"))
    cases.append(("ball",ball,"THRISS:ball.jpg",{"scope":"THRISS real photo"}))
    cases.append(("ball",np.concatenate([ball,ball],axis=1),"THRISS:two-photo-composite",{"scope":"Explicit diagnostic composition of two real-photo copies","expected_count":2}))
    cases.append((None,np.zeros((480,640,3),np.uint8),"blank",{"scope":"empty synthetic control, not an object photo"}))
    detector = GroundingDetector(ROOT/"assets/grounding-dino-tiny",catalog,clip_directory=ROOT.parent/"THRISS/project")
    report = []
    statuses = json.loads((ROOT/"catalog/recognition_status.json").read_text())
    for i,(expected,image,name,source) in enumerate(cases,1):
        if image is None or image.size == 0:
            continue
        found = detector.detect(image,100+i)
        count = sum(d.class_id == expected for d in found)
        passed = count >= source.get("expected_count",1) if expected is not None else not found
        row = {"case":name,"expected":expected,"passed":passed,"source":source,"detections":[asdict(d) for d in found]}
        report.append(row)
        (ROOT/"artifacts/additional-image-smoke.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(i,"/",len(cases),name,"expected",expected,"passed",passed,flush=True)
        if passed and expected:
            statuses[expected]["status"] = "image_checked"
            if name not in statuses[expected]["positive_images"]:
                statuses[expected]["positive_images"].append(name)
    (ROOT/"catalog/recognition_status.json").write_text(json.dumps(statuses,indent=2),encoding="utf-8")
    print("Image-positive classes:",sum(v["status"] == "image_checked" for v in statuses.values()),flush=True)


if __name__ == "__main__": main()
