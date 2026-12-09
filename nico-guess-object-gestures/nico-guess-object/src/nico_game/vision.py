"""Fresh camera frames, central ROI, CLIP baseline and trained MobileNet backend."""
from dataclasses import dataclass
import importlib.util
import multiprocessing as mp
from pathlib import Path
import queue
import time
import numpy as np
from .gate import Prediction


@dataclass
class Frame:
    image: np.ndarray
    frame_id: int
    timestamp: float


def _capture_worker(source, width, height, frames, stopping, backend_name="auto"):
    import cv2
    import os
    capture = None
    try:
        candidates = [cv2.CAP_ANY]
        if os.name == "nt" and isinstance(source, int):
            apis = {"dshow":cv2.CAP_DSHOW,"msmf":cv2.CAP_MSMF,"any":cv2.CAP_ANY}
            if backend_name not in ("auto",*apis):
                raise ValueError("Unknown camera backend: " + backend_name)
            candidates = [cv2.CAP_DSHOW,cv2.CAP_MSMF] if backend_name == "auto" else [apis[backend_name]]
        first = None
        for backend in candidates:
            if stopping.is_set():return
            capture = cv2.VideoCapture(source, backend)
            if capture.isOpened():
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                ok, first = capture.read()
                if ok and first is not None:break
            capture.release();capture = None
        if capture is None:
            raise RuntimeError(f"Camera {source} unavailable on {backend_name}; check device access and close other camera applications")
        sequence = 0
        while not stopping.is_set():
            if first is not None:
                ok, image, first = True, first, None
            else:
                ok, image = capture.read()
            if not ok or image is None:
                raise RuntimeError("Camera stopped providing frames")
            sequence += 1
            message = (image, sequence, time.monotonic())
            try:
                frames.put_nowait(message)
            except queue.Full:
                try:
                    frames.get_nowait()
                except queue.Empty:
                    pass
                try:
                    frames.put_nowait(message)
                except queue.Full:
                    pass
    except Exception as error:
        # Make space for an error without waiting on an unresponsive consumer.
        try:
            frames.get_nowait()
        except queue.Empty:
            pass
        try:
            frames.put((str(error), -1, time.monotonic()), timeout=0.5)
        except queue.Full:
            pass
    finally:
        if capture is not None:
            capture.release()
        frames.cancel_join_thread()


class CameraSource:
    """The native camera driver runs in a killable process, with a one-frame queue."""
    def __init__(self, source=0, width=640, height=480, backend="auto"):
        context = mp.get_context("spawn")
        self.frames = context.Queue(maxsize=1)
        self.stopping = context.Event()
        self.process = context.Process(target=_capture_worker, args=(source, width, height, self.frames, self.stopping, backend), daemon=True)
        self.process.start()

    def read(self):
        latest = None
        while True:
            try:
                latest = self.frames.get_nowait()
            except queue.Empty:
                break
        if latest is None:
            if not self.process.is_alive():
                raise RuntimeError("Camera process has stopped")
            return None
        image, sequence, timestamp = latest
        if sequence == -1:
            raise RuntimeError(image)
        return Frame(image, sequence, timestamp)

    def stop(self):
        self.stopping.set()
        self.process.join(timeout=0.7)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=0.7)
        self.frames.close()


def crop_and_check(frame, fraction, quality):
    import cv2
    image = frame.image
    if image is None or image.ndim != 3 or image.shape[2] != 3 or not 0 < fraction <= 1:
        raise ValueError("Expected a BGR frame and ROI fraction in (0, 1]")
    h, w = image.shape[:2]
    side = max(1, int(min(h, w) * fraction))
    x, y = (w - side) // 2, (h - side) // 2
    crop = image[y:y + side, x:x + side]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(gray.mean())
    reason = ""
    if sharpness < quality["min_blur_variance"]:
        reason = "Rozmazaný obraz / blurred image"
    elif not quality["min_brightness"] <= brightness <= quality["max_brightness"]:
        reason = "Uprav osvetlenie / adjust lighting"
    return crop, (x, y, side), reason


class ClipRecognizer:
    NEGATIVES = [
        "an empty table with no object", "a person's hand without an object", "a person's face",
        "a wall", "a floor", "an empty room", "a piece of cloth", "a shoe", "a plastic bag",
        "a lemon",
    ]

    def __init__(self, directory: Path, catalog):
        import onnxruntime as ort
        required = ["clip_image_model_vitb32.onnx", "clip_text_model_vitb32.onnx", "tokenizer.py", "bpe_simple_vocab_16e6.txt.gz"]
        missing = [name for name in required if not (directory / name).is_file()]
        if missing:
            raise FileNotFoundError(f"Missing CLIP files in {directory}: {missing}. Run tools/prepare_models.py.")
        specification = importlib.util.spec_from_file_location("nico_clip_tokenizer", directory / "tokenizer.py")
        module = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(module)
        tokenizer = module.Tokenizer(str(directory / "bpe_simple_vocab_16e6.txt.gz"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.image_model = ort.InferenceSession(str(directory / required[0]), options, providers=["CPUExecutionProvider"])
        self.text_model = ort.InferenceSession(str(directory / required[1]), options, providers=["CPUExecutionProvider"])
        self.class_ids = list(catalog.cards)
        descriptions = [f"a photo of a {c.visual_name}" for c in catalog.cards.values()] + [f"a photo of {s}" for s in self.NEGATIVES]
        self.text_features = self.text_model.run(None, {"TEXT": tokenizer.encode_text(descriptions)})[0]
        self.text_features /= np.linalg.norm(self.text_features, axis=1, keepdims=True)

    def similarities(self, bgr):
        import cv2
        h, w = bgr.shape[:2]
        side = max(h, w)
        square = cv2.copyMakeBorder(bgr, (side-h)//2, side-h-(side-h)//2,
                                   (side-w)//2, side-w-(side-w)//2, cv2.BORDER_REPLICATE)
        blob = cv2.dnn.blobFromImage(square, 1 / 255.0, (224, 224), swapRB=True, crop=False)
        blob -= np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(3, 1, 1)
        blob /= np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(3, 1, 1)
        feature = self.image_model.run(None, {"IMAGE": blob})[0]
        feature /= np.linalg.norm(feature, axis=1, keepdims=True)
        return (feature @ self.text_features.T)[0]

    def verify_region(self, bgr, class_id, minimum=0.20, negative_margin=0.015, alternative_margin=0.03):
        similarities = self.similarities(bgr)
        k = len(self.class_ids)
        target = float(similarities[self.class_ids.index(class_id)])
        other = float(similarities[k:].max())
        best = float(similarities[:k].max())
        return target >= minimum and target >= other + negative_margin and target >= best - alternative_margin, target

    def predict(self, bgr, frame_id, timestamp):
        similarities = self.similarities(bgr)
        k = len(self.class_ids)
        # Other is the strongest negative prompt, not a renormalization over known objects.
        grouped = np.concatenate([similarities[:k], [similarities[k:].max()]])
        logits = 100.0 * grouped
        probabilities = np.exp(logits - logits.max())
        probabilities /= probabilities.sum()
        indexes = np.argsort(probabilities)[::-1]
        first, second = indexes[:2]
        object_id = self.class_ids[first] if first < k else "other"
        return Prediction(object_id, float(probabilities[first]), float(probabilities[first] - probabilities[second]), frame_id, timestamp, float(grouped[first]))


class MobileNetRecognizer:
    def __init__(self, checkpoint: Path, catalog):
        import torch
        torch.set_num_threads(2)
        from torch import nn
        from torchvision.models import mobilenet_v3_small, MobileNet_V3_Small_Weights
        data = torch.load(checkpoint, map_location="cpu", weights_only=True)
        if data.get("architecture") != "mobilenet_v3_small" or data.get("preprocessing") != "MobileNet_V3_Small_Weights.IMAGENET1K_V1":
            raise ValueError("Unsupported checkpoint architecture/preprocessing")
        self.class_ids = data["class_ids"]
        if len(set(self.class_ids)) != len(self.class_ids) or set(self.class_ids) != set(catalog.cards) | {"other"}:
            raise ValueError("Checkpoint classes must match the catalog plus other")
        self.model = mobilenet_v3_small(weights=None)
        self.model.classifier[-1] = nn.Linear(self.model.classifier[-1].in_features, len(self.class_ids))
        self.model.load_state_dict(data["state_dict"])
        self.model.eval()
        self.preprocess = MobileNet_V3_Small_Weights.IMAGENET1K_V1.transforms()

    def predict(self, bgr, frame_id, timestamp):
        import cv2
        import torch
        from PIL import Image
        image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        with torch.inference_mode():
            probabilities = self.model(self.preprocess(image).unsqueeze(0)).softmax(1)[0]
        scores, indexes = probabilities.topk(2)
        return Prediction(self.class_ids[int(indexes[0])], float(scores[0]), float(scores[0] - scores[1]), frame_id, timestamp)
