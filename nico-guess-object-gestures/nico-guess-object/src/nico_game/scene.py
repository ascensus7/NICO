"""Multi-instance detection and selection tied to one immutable camera snapshot."""
from dataclasses import dataclass
import math
from pathlib import Path
import threading
from .catalog import normalize


@dataclass(frozen=True)
class Detection:
    id: str
    class_id: str
    score: float
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class SceneSnapshot:
    id: int
    image: object
    captured_at: float
    detections: tuple[Detection, ...]


def overlap(a, b):
    x1, y1, x2, y2 = a
    u1, v1, u2, v2 = b
    intersection = max(0, min(x2, u2) - max(x1, u1)) * max(0, min(y2, v2) - max(y1, v1))
    union = (x2 - x1) * (y2 - y1) + (u2 - u1) * (v2 - v1) - intersection
    return intersection / union if union > 0 else 0.0


def class_for_label(label, catalog):
    text = " " + normalize(label) + " "
    matches = {card.id for card in catalog.cards.values()
               if any(" " + normalize(alias) + " " in text
                      for alias in [card.visual_name, *card.answers["en"]])}
    return next(iter(matches)) if len(matches) == 1 else None


def clean_detections(rows, catalog, width, height, snapshot_id, minimum=0.35):
    """Discard ambiguous labels, invalid boxes and duplicate proposals."""
    candidates = []
    for label, score, raw_box in rows:
        class_id = class_for_label(label, catalog)
        if class_id is None or not math.isfinite(score) or not minimum <= score <= 1:
            continue
        if len(raw_box) != 4 or not all(math.isfinite(x) for x in raw_box):
            continue
        x1, y1, x2, y2 = raw_box
        box = (max(0, min(width, round(x1))), max(0, min(height, round(y1))),
               max(0, min(width, round(x2))), max(0, min(height, round(y2))))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            continue
        candidates.append((class_id, score, box))
    kept = []
    for class_id, score, box in sorted(candidates, key=lambda item: item[1], reverse=True):
        if any(old.class_id == class_id and overlap(box, old.box) > 0.75 for old in kept):
            continue
        kept.append(Detection(f"{snapshot_id}:{len(kept)}", class_id, score, box))
    return tuple(kept)


class SceneSelection:
    def __init__(self, max_age=120.0):
        self.max_age = max_age
        self.snapshot = None
        self.selected_id = None

    def update(self, snapshot):
        self.snapshot = snapshot
        self.selected_id = None

    def clear(self):
        self.snapshot = None
        self.selected_id = None

    def current(self, now):
        if self.snapshot is None or not 0 <= now - self.snapshot.captured_at <= self.max_age:
            return None
        return next((d for d in self.snapshot.detections if d.id == self.selected_id), None)

    def select(self, detection_id, now):
        if self.snapshot is None or not 0 <= now - self.snapshot.captured_at <= self.max_age:
            raise ValueError("Snapshot expired; take a new snapshot")
        detection = next((d for d in self.snapshot.detections if d.id == detection_id), None)
        if detection is None:
            raise ValueError("Detection does not belong to the current snapshot")
        self.selected_id = detection_id
        return detection

    def select_at(self, x, y, now):
        if self.snapshot is None:
            return None
        hits = [d for d in self.snapshot.detections if d.box[0] <= x <= d.box[2] and d.box[1] <= y <= d.box[3]]
        if not hits:
            return None
        # A small object on a larger object can still be selected by its box.
        candidate = min(hits, key=lambda d: (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]))
        return self.select(candidate.id, now)


class GroundingDetector:
    def __init__(self, directory: Path, catalog, threshold=0.30, text_threshold=0.25, clip_directory=None, verification_thresholds=None, prompt_batch_size=12):
        import torch
        from transformers import AutoProcessor, AutoTokenizer, AutoModelForZeroShotObjectDetection
        if not (directory / "model.safetensors").is_file():
            raise FileNotFoundError("Multi-object model missing; run python tools/prepare_detector.py")
        torch.set_num_threads(4)
        self.catalog = catalog
        self.inference_lock = threading.Lock()
        self.threshold, self.text_threshold = threshold, text_threshold
        self.processor = AutoProcessor.from_pretrained(str(directory), local_files_only=True, use_fast=False)
        self.processor.tokenizer = AutoTokenizer.from_pretrained(str(directory),local_files_only=True,use_fast=True)
        self.model = AutoModelForZeroShotObjectDetection.from_pretrained(
            str(directory), local_files_only=True, use_safetensors=True, disable_custom_kernels=True).eval()
        self.prompt = ". ".join(card.visual_name for card in catalog.cards.values()) + "."
        cards = list(catalog.cards.values())
        self.prompt_groups = [cards[i:i+prompt_batch_size] for i in range(0,len(cards),prompt_batch_size)]
        self.verifier = None
        self.verification_thresholds = {"similarity": 0.20, "negative_margin": 0.015, "alternative_margin": 0.03}
        if verification_thresholds is not None:
            self.verification_thresholds.update(verification_thresholds)
        if clip_directory is not None:
            from .vision import ClipRecognizer
            self.verifier = ClipRecognizer(clip_directory, catalog)

    def detect(self, bgr, snapshot_id):
        with self.inference_lock:
            return self._detect(bgr, snapshot_id)

    def _detect(self, bgr, snapshot_id):
        import cv2
        import torch
        from PIL import Image
        image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        rows = []
        for group in self.prompt_groups:
            prompt = ". ".join(card.visual_name for card in group) + "."
            inputs = self.processor(images=image,text=prompt,return_tensors="pt",size={"shortest_edge":480,"longest_edge":800})
            with torch.inference_mode():
                outputs = self.model(**inputs)
            # Official postprocessor converts all normalized boxes to pixels.
            result = self.processor.post_process_grounded_object_detection(outputs,inputs.input_ids,threshold=0.0,
                       text_threshold=self.text_threshold,target_sizes=[(image.height,image.width)])[0]
            probabilities = outputs.logits[0].sigmoid()
            offsets = self.processor.tokenizer(prompt,return_offsets_mapping=True)["offset_mapping"]
            phrase_scores, start = [], 0
            for card in group:
                end = start + len(card.visual_name)
                tokens = [i for i,(a,b) in enumerate(offsets) if b > start and a < end and b > a]
                phrase_scores.append(probabilities[:,tokens].max(dim=1).values)
                start = end + 2
            matrix = torch.stack(phrase_scores,dim=1)
            if len(result["boxes"]) != len(matrix):
                raise RuntimeError("Grounding box/token alignment changed")
            scores, labels = matrix.topk(min(2,len(group)),dim=1)
            for query_index in range(len(matrix)):
                for rank in range(scores.shape[1]):
                    score = float(scores[query_index,rank])
                    if score >= self.threshold and score >= float(scores[query_index,0])-0.08:
                        rows.append((group[int(labels[query_index,rank])].visual_name,score,result["boxes"][query_index].tolist()))
        detections = clean_detections(rows, self.catalog, image.width, image.height, snapshot_id, self.threshold)
        if self.verifier is None:
            return detections
        verified = []
        for detection in detections:
            x1, y1, x2, y2 = detection.box
            pad = round(0.10 * max(x2-x1, y2-y1))
            region = bgr[max(0,y1-pad):min(image.height,y2+pad), max(0,x1-pad):min(image.width,x2+pad)]
            thresholds = self.verification_thresholds
            accepted, similarity = self.verifier.verify_region(region, detection.class_id, thresholds["similarity"],
                                                               thresholds["negative_margin"], thresholds["alternative_margin"])
            if accepted:
                verified.append((detection, similarity))
        # Cross-class suppression happens after verification, so a false label
        # cannot erase the valid proposal before its crop is examined.
        final = []
        for detection, _ in sorted(verified, key=lambda pair: pair[1], reverse=True):
            if not any(overlap(detection.box, old.box) > 0.85 for old in final):
                final.append(detection)
        return tuple(final)
