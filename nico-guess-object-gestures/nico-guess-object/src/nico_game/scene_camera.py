"""Keep live capture independent of slow object detection."""
import queue
import threading
import time
from .scene import SceneSnapshot


class SceneCamera:
    def __init__(self, detector, source, width, height, preview, post, generation):
        self.detector, self.source, self.width, self.height = detector, source, width, height
        self.preview, self.post, self.generation = preview, post, generation
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.requests = queue.Queue(maxsize=1)
        self.capture_thread = threading.Thread(target=self.capture, daemon=True)
        self.detector_thread = threading.Thread(target=self.scan, daemon=True)

    def start(self):
        self.capture_thread.start()
        self.detector_thread.start()

    def capture(self):
        from .vision import CameraSource
        camera = None
        announced = False
        try:
            camera = CameraSource(self.source, self.width, self.height)
            while not self.stopping.is_set():
                frame = camera.read()
                if frame is not None:
                    with self.lock:
                        self.latest = frame
                    self.preview(frame)
                    if not announced:
                        announced = True
                        self.post(("scene_camera_ready", self.generation))
                self.stopping.wait(0.025)
        except Exception as error:
            if not self.stopping.is_set():
                self.post(("scene_camera_error", self.generation, str(error)))
            self.stopping.set()
        finally:
            if camera is not None:
                camera.stop()

    def request(self, request_id):
        with self.lock:
            frame = self.latest
        if self.stopping.is_set() or frame is None or not 0 <= time.monotonic() - frame.timestamp <= 0.8:
            raise ValueError("No fresh camera frame; wait or reopen the camera")
        self.requests.put_nowait((request_id, frame))
        return frame

    def scan(self):
        while not self.stopping.is_set():
            try:
                request_id, frame = self.requests.get(timeout=0.1)
            except queue.Empty:
                continue
            started = time.monotonic()
            try:
                image = frame.image.copy()
                detections = self.detector.detect(image, request_id)
                snapshot = SceneSnapshot(request_id, image, frame.timestamp, detections)
                if not self.stopping.is_set():
                    self.post(("scene_ready", self.generation, snapshot, time.monotonic() - started))
            except Exception as error:
                if not self.stopping.is_set():
                    self.post(("scene_scan_error", self.generation, request_id, str(error)))

    def stop(self):
        self.stopping.set()
        self.capture_thread.join(timeout=1.6)
        with self.lock:
            self.latest = None
