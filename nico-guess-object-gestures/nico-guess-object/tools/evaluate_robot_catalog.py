"""Diagnostic evidence for v3 backends. Full photos, crops and controls stay distinct."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import cv2
import numpy as np
from nico_game.catalog import Catalog
from nico_game.fast_detector import FastDetector
from nico_game.paths import ROOT
from nico_game.scene import GroundingDetector,overlap
from nico_game.vision import ClipRecognizer


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--dataset",type=Path,required=True)
    args=parser.parse_args()
    catalog=Catalog.load(ROOT/"catalog/objects.json")
    fast=FastDetector(ROOT/"assets/robot/yolo11n.onnx",catalog)
    fast.verifier=ClipRecognizer(ROOT.parent/"THRISS/project",catalog)
    report={"scope":"Small diagnostic selection; positive examples are not deployment accuracy", "cases":[]}
    status={key:{"status":"experimental","fast_capable":card.coco_id is not None,"positive_examples":[]}
            for key,card in catalog.cards.items()}
    old=json.loads((ROOT/"artifacts/catalog-image-smoke.json").read_text())
    image_dir=args.dataset/"images/train2017"
    label_dir=args.dataset/"labels/train2017"
    mapping={card.coco_id:card.id for card in catalog.cards.values() if card.coco_id is not None}
    def record(name,image,expected,detector,scope,boxes=None):
        if image is None or image.size==0:raise ValueError(name)
        found=detector.detect(image,len(report["cases"])+1)
        matched=[]
        for key in expected:
            if any(d.class_id==key and (not boxes or any(overlap(d.box,b)>.35 for b in boxes.get(key,[]))) for d in found):
                matched.append(key)
                status[key]["status"]="image_checked"
                status[key]["positive_examples"].append({"case":name,"scope":scope,"backend":"fast" if detector is fast else "extended"})
        report["cases"].append({"name":name,"scope":scope,"expected":expected,"matched":matched,"detections":[asdict(d) for d in found]})
        (ROOT/"artifacts/robot-catalog-probe.json").write_text(json.dumps(dict(report,complete=False),indent=2),encoding="utf-8")
        print(name,"matched",matched,flush=True)
    for row in old["images"]:
        image=cv2.imread(str(image_dir/row["image"]))
        h,w=image.shape[:2];boxes={}
        for line in (label_dir/(Path(row["image"]).stem+".txt")).read_text().splitlines():
            cid,cx,cy,bw,bh=map(float,line.split())
            if int(cid) in mapping:
                key=mapping[int(cid)]
                boxes.setdefault(key,[]).append(((cx-bw/2)*w,(cy-bh/2)*h,(cx+bw/2)*w,(cy+bh/2)*h))
        record(row["image"],image,list(boxes),fast,"full COCO128 image, annotated box overlap",boxes)
    extended=GroundingDetector(ROOT/"assets/grounding-dino-tiny",catalog,threshold=.30)
    extended.verifier=fast.verifier
    for row in old["images"]:
        missing=[key for key in row["matched_classes"] if status[key]["status"]!="image_checked"]
        if missing:
            record("extended:"+row["image"],cv2.imread(str(image_dir/row["image"])),missing,extended,
                   "full COCO128 image, class-presence recheck; previous box evidence separate")
    previous=json.loads((ROOT/"artifacts/additional-image-smoke.json").read_text())
    for row in previous:
        source=row["source"];name=row["case"];expected=row["expected"]
        if name.startswith("commons:"):
            image=cv2.imread(source["file"]);scope="real Wikimedia photo; class presence only"
        elif name.startswith("crop:"):
            image=cv2.imread(str(image_dir/(source["image"]+".jpg")))
            x1,y1,x2,y2=source["crop"];image=image[y1:y2,x1:x2];scope="annotated real-photo crop with context"
        elif name.startswith("manual:"):
            image=cv2.imread(str(image_dir/"000000000092.jpg"));scope="full photo; plate presence visually checked"
        elif name=="THRISS:ball.jpg":
            image=cv2.imread(str(ROOT.parent/"THRISS/6-clip/ball.jpg"));scope="real THRISS photo"
        else:continue
        detector=extended if catalog.cards[expected].coco_id is None or status[expected]["status"]!="image_checked" else fast
        record(name,image,[expected],detector,scope)
    ball=cv2.imread(str(ROOT.parent/"THRISS/6-clip/ball.jpg"))
    two=extended.detect(np.concatenate([ball,ball],axis=1),900)
    blank=fast.detect(np.zeros((480,640,3),np.uint8))
    report["controls"]={"two_real_photo_copies_ball_count":sum(d.class_id=="ball" for d in two),"blank_detections":len(blank),
                        "scope":"Explicit synthetic composition/blank controls, not a live multi-object camera test"}
    report["positive_classes"]=sum(s["status"]=="image_checked" for s in status.values())
    report["complete"]=True
    (ROOT/"catalog/runtime_status.json").write_text(json.dumps(status,indent=2),encoding="utf-8")
    (ROOT/"artifacts/robot-catalog-probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print("Positive classes",report["positive_classes"],flush=True)


if __name__=="__main__":main()
