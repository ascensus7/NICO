"""Local YOLO11 ONNX inference; no torch import, runtime download or fake labels."""
from dataclasses import dataclass
from pathlib import Path
import threading
import time
import numpy as np
from .scene import Detection


@dataclass(frozen=True)
class Perception:
    detections: tuple
    people: tuple
    seconds: float


class FastDetector:
    def __init__(self,path,catalog,threshold=.30,size=640,threads=2):
        import onnxruntime as ort
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. Run tools/prepare_robot_models.py")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path),options,providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.size,self.threshold = size,threshold
        self.classes = {c.coco_id:c.id for c in catalog.cards.values() if c.coco_id is not None}
        self.lock = threading.Lock()
        self.verifier = None
        self.verification_cache = []
        self.warmup_seconds = 0

    def warmup(self):
        start = time.monotonic()
        self.session.run(None,{self.input:np.zeros((1,3,self.size,self.size),np.float32)})
        self.warmup_seconds = time.monotonic()-start

    def detect(self,bgr,snapshot_id=0):
        return self.observe(bgr,snapshot_id).detections

    def observe(self,bgr,sequence=0):
        import cv2
        start = time.monotonic()
        h,w = bgr.shape[:2]
        scale = min(self.size/w,self.size/h)
        rw,rh = round(w*scale),round(h*scale)
        left,top = (self.size-rw)//2,(self.size-rh)//2
        padded = np.full((self.size,self.size,3),114,np.uint8)
        padded[top:top+rh,left:left+rw] = cv2.resize(bgr,(rw,rh))
        blob = np.ascontiguousarray(padded[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255
        with self.lock:
            output = self.session.run(None,{self.input:blob})[0]
        rows = np.asarray(output)[0]
        if rows.shape[0] == 84:
            rows = rows.T
        if rows.ndim != 2 or rows.shape[1] != 84:
            raise ValueError(f"Expected YOLO11 COCO output [1,84,N], got {output.shape}")
        labels = rows[:,4:].argmax(axis=1)
        scores = rows[np.arange(len(rows)),labels+4]
        selected = np.flatnonzero(scores >= self.threshold)
        objects,people = [],[]
        for cls in set(int(labels[i]) for i in selected):
            if cls != 0 and cls not in self.classes:
                continue
            indices = [i for i in selected if labels[i] == cls]
            boxes = [(float(rows[i,0]-rows[i,2]/2),float(rows[i,1]-rows[i,3]/2),
                      float(rows[i,2]),float(rows[i,3])) for i in indices]
            kept = cv2.dnn.NMSBoxes(boxes,[float(scores[i]) for i in indices],self.threshold,.5)
            for j in np.asarray(kept).reshape(-1):
                i = indices[int(j)]
                x,y,bw,bh = boxes[int(j)]
                box = (max(0,min(w,round((x-left)/scale))),max(0,min(h,round((y-top)/scale))),
                       max(0,min(w,round((x+bw-left)/scale))),max(0,min(h,round((y+bh-top)/scale))))
                if box[2]-box[0] < 8 or box[3]-box[1] < 8:
                    continue
                if cls == 0:
                    people.append(box)
                else:
                    # COCO nearest-class labels are not proof of a known object.
                    # Verify proposals against all catalog classes and negatives.
                    if self.verifier is None:
                        continue
                    x1,y1,x2,y2=box
                    pad=round(.05*max(x2-x1,y2-y1))
                    region=bgr[max(0,y1-pad):min(h,y2+pad),max(0,x1-pad):min(w,x2+pad)]
                    from .scene import overlap
                    sample=cv2.resize(region,(16,16)).astype(np.float32)
                    cached=next((row for row in self.verification_cache if row[0]==cls and overlap(row[1],box)>.7
                                 and time.monotonic()-row[2]<1.5 and float(np.mean(np.abs(row[3]-sample)))<12),None)
                    if cached is not None:
                        accepted=cached[4]
                    else:
                        accepted,_=self.verifier.verify_region(region,self.classes[cls])
                        self.verification_cache=[row for row in self.verification_cache if time.monotonic()-row[2]<1.5][-63:]
                        self.verification_cache.append((cls,box,time.monotonic(),sample,accepted))
                    if not accepted:
                        continue
                    objects.append(Detection(f"raw-{sequence}-{i}",self.classes[cls],float(scores[i]),box))
        return Perception(tuple(objects),tuple(people),time.monotonic()-start)

