"""Camera first, independent fast perception and optional slow vocabulary extension."""
import glob
import os
from pathlib import Path
import queue
import threading
import time
import numpy as np
from .live_scene import SceneTracker


def camera_source(config,mode):
    source = config.get("camera",0)
    if str(source) != "auto":
        return int(source) if str(source).isdigit() else source
    pattern = config.get("camera_name","See3CAM_CU135").casefold()
    order = int(config.get("camera_order",0))
    if order < 0:raise ValueError("Camera order must be nonnegative")
    matches = []
    if os.name == "nt":
        initialized=False
        try:
            import comtypes
            comtypes.CoInitialize();initialized=True
            from pygrabber.dshow_graph import FilterGraph
            matches = [i for i,name in enumerate(FilterGraph().get_input_devices()) if pattern in name.casefold()]
        except Exception:
            pass
        finally:
            if initialized:comtypes.CoUninitialize()
    else:
        for file in sorted(glob.glob("/sys/class/video4linux/video*/name")):
            if pattern in Path(file).read_text().casefold():
                matches.append("/dev/"+Path(file).parent.name)
    if len(matches) > order:
        return matches[order]
    if mode != "nico":
        return 0
    raise RuntimeError("Named NICO camera not found; configure camera index/path in robot config")


def signature(image,box=None):
    import cv2
    if box:
        x1,y1,x2,y2 = box
        image = image[y1:y2,x1:x2]
    if image.size == 0:
        return None
    return cv2.resize(image,(24,24)).astype(np.float32)


class SensorHub:
    def __init__(self,config,catalog,mode,post):
        self.config,self.catalog,self.mode,self.post = config,catalog,mode,post
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        self.frame = None
        self.generation = 0
        self.tracker = SceneTracker()
        self.extended_references = {}
        self.memory_frames = {}
        self.people = ()
        self.people_frame = None
        self.model = None
        self.verifier = None
        self.verifier_ready = threading.Event()
        self.status = "camera_opening"
        self.detector_status = "model_loading"
        self.source = config.get("camera",0)
        self.enabled = True
        self.started = time.monotonic()
        self.first_frame_seconds = None
        self.model_seconds = None
        self.inference_seconds = None
        self.last_inference = 0
        self.dark = False
        self.threads = []

    def start(self):
        for name,method in [("capture",self.capture),("live-detection",self.detect),("fruit-verification",self.load_verifier)]:
            thread = threading.Thread(target=method,name=name,daemon=True)
            self.threads.append(thread); thread.start()
        if self.config.get("extended_detection",True):
            thread = threading.Thread(target=self.extended,name="extended-vocabulary",daemon=True)
            self.threads.append(thread); thread.start()

    def reconnect(self,source=None):
        with self.lock:
            if source is not None:
                self.source = source
            self.generation += 1
            self.enabled = True
            self.frame = None
            self.people = ()
            self.people_frame = None
            self.tracker.clear()
            self.extended_references.clear()

    def disconnect(self):
        with self.lock:
            self.enabled = False
            self.generation += 1
            self.frame = None
            self.people = ()
            self.people_frame = None
            self.tracker.clear()
            self.extended_references.clear()
            self.status = "camera_off"

    def capture(self):
        from .vision import CameraSource
        camera,generation = None,-1
        opened = last_frame = time.monotonic()
        retry_at = 0
        try:
            while not self.stop_event.is_set():
                with self.lock:
                    current,enabled,source = self.generation,self.enabled,self.source
                if camera is not None and (current != generation or not enabled):
                    camera.stop(); camera = None
                if not enabled or time.monotonic() < retry_at:
                    self.stop_event.wait(.05); continue
                try:
                    if camera is None:
                        settings = dict(self.config,camera=source)
                        selected = camera_source(settings,self.mode)
                        camera = CameraSource(selected,self.config.get("width",640),self.config.get("height",480),self.config.get("camera_backend","auto"))
                        generation = current
                        opened = last_frame = time.monotonic()
                        self.status = "camera_opening"
                    frame = camera.read()
                    if frame is not None:
                        with self.lock:
                            if current == self.generation:
                                self.frame = frame
                                if self.first_frame_seconds is None:
                                    self.first_frame_seconds = time.monotonic()-self.started
                                    self.post(("camera_timing",self.first_frame_seconds,str(selected)))
                                self.status = "camera_live"
                        last_frame = time.monotonic()
                    elif time.monotonic()-last_frame > self.config.get("camera_stall_seconds",6):
                        raise TimeoutError("No fresh frames")
                except Exception as error:
                    if camera is not None:
                        camera.stop(); camera = None
                    with self.lock:
                        if current == self.generation:
                            self.generation += 1
                            self.frame = self.people_frame = None
                            self.people = ()
                            self.tracker.clear(); self.extended_references.clear()
                            self.status = "camera_error"
                    self.post(("sensor_error","camera_error",str(error)))
                    retry_at = time.monotonic()+self.config.get("reconnect_seconds",3)
                self.stop_event.wait(.02)
        finally:
            if camera is not None:
                camera.stop()

    def detect(self):
        try:
            from .fast_detector import FastDetector
            start = time.monotonic()
            model = FastDetector(self.config["fast_model"],self.catalog,
                                 threshold=self.config.get("fast_threshold",.30))
            model.warmup()
            model.verifier = self.verifier
            self.model_seconds = time.monotonic()-start
            self.model = model
            self.detector_status = "model_ready" if self.verifier is not None else "verification_loading"
            self.post(("fast_ready",self.model_seconds))
        except Exception as error:
            self.detector_status = "model_error"
            self.post(("sensor_error","model_error",str(error)))
            return
        channels = getattr(self,"channels",(self,))
        last_keys, caches = {}, {}
        while not self.stop_event.is_set():
            for channel in channels:
                with channel.lock:
                    frame,generation = channel.frame,channel.generation
                last_key = last_keys.get(channel)
                if frame is None or (generation,frame.frame_id) == last_key or time.monotonic()-frame.timestamp > .8:
                    continue
                if last_key is None or last_key[0]!=generation:
                    caches[channel] = []
                last_keys[channel] = (generation,frame.frame_id)
                # One model/session set serves both eyes; verifier caches stay camera-specific.
                model.verification_cache = caches[channel]
                try:
                    dark = float(frame.image.mean()) < 8
                    result = model.observe(frame.image,frame.frame_id)
                    caches[channel] = model.verification_cache
                    now = time.monotonic()
                    with channel.lock:
                        if generation != channel.generation or self.stop_event.is_set():
                            continue
                        channel.dark = dark
                        channel.people = result.people
                        channel.people_frame = frame if result.people else None
                        visible = channel.tracker.update(result.detections,now)
                        confirmed = tuple(d for d in visible if channel.tracker.tracks[d.id].last_seen == now)
                        if confirmed:
                            channel.memory_frames["fast"] = (generation, frame, confirmed)
                        valid = []
                        for key,(box,reference) in list(channel.extended_references.items()):
                            current = signature(frame.image,box)
                            if current is not None and float(np.mean(np.abs(current-reference))) < 18:
                                valid.append(key)
                            else:
                                channel.extended_references.pop(key,None)
                        channel.tracker.retain_extended(valid)
                        channel.inference_seconds = result.seconds
                        channel.last_inference = now
                except Exception as error:
                    channel.post(("sensor_error","scan_error",str(error)))
                    self.stop_event.wait(1)
            self.stop_event.wait(self.config.get("detection_interval",.15))

    def load_verifier(self):
        while all(channel.first_frame_seconds is None for channel in getattr(self,"channels",(self,))):
            if self.stop_event.wait(.1):return
        try:
            from .vision import ClipRecognizer
            verifier=ClipRecognizer(self.config["clip_directory"],self.catalog)
            self.verifier=verifier
            if self.model is not None:
                self.model.verifier=verifier
                self.detector_status="model_ready"
        except Exception as error:
            self.post(("sensor_error","verification_error",str(error)))
        finally:
            self.verifier_ready.set()

    def extended(self):
        # A separate worker never blocks the live detector or opening the camera.
        while all(channel.first_frame_seconds is None for channel in getattr(self,"channels",(self,))) or self.model is None:
            if self.stop_event.wait(.1):return
        if self.stop_event.wait(.5):return
        try:
            from .scene import GroundingDetector
            detector = GroundingDetector(self.config["detector_directory"],self.catalog,threshold=.30)
            while not self.verifier_ready.wait(.1):
                if self.stop_event.is_set(): return
            if self.verifier is None: return
            detector.verifier = self.verifier
            self.post(("extended_ready",))
        except Exception as error:
            self.post(("sensor_error","extended_error",str(error)))
            return
        while not self.stop_event.is_set():
            for channel in getattr(self,"channels",(self,)):
                with channel.lock:
                    frame,generation = channel.frame,channel.generation
                if frame is not None and time.monotonic()-frame.timestamp < .8:
                    image = frame.image.copy()
                    try:
                        found = tuple(detector.detect(image,frame.frame_id))
                        now = time.monotonic()
                        with channel.lock:
                            current = channel.frame
                            if generation == channel.generation and current is not None and not self.stop_event.is_set():
                                # Remember verified detections from the frame they came from. Only
                                # draw their boxes on live video if the object is still there.
                                if found:
                                    channel.memory_frames["extended"] = (generation, frame, found)
                                valid = [d for d in found if (signature(image,d.box) is not None
                                         and signature(current.image,d.box) is not None
                                         and float(np.mean(np.abs(signature(image,d.box)-signature(current.image,d.box)))) < 18)]
                                channel.tracker.update(valid,now,source="extended")
                                for key,t in channel.tracker.tracks.items():
                                    if t.source == "extended" and t.last_seen == now:
                                        channel.extended_references[key] = (t.box,signature(image,t.box))
                    except Exception as error:
                        channel.post(("sensor_error","extended_error",str(error)))
            self.stop_event.wait(self.config.get("extended_interval",10))

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            frame = self.frame
            fresh = frame is not None and now-frame.timestamp < 1.5
            people_frame = self.people_frame
            people_fresh = fresh and people_frame is not None and now-people_frame.timestamp < 1.5
            observations = tuple((observed, detections)
                                 for generation, observed, detections in self.memory_frames.values()
                                 if generation == self.generation)
            return {"frame":frame if fresh else None,"detections":self.tracker.visible(now) if fresh else (),
                    "memory_observations":observations,
                    "people":self.people if people_fresh else (),
                    "people_frame":people_frame if people_fresh and self.people else None,
                    "generation":self.generation,"status":self.status,"detector":self.detector_status,
                    "dark":self.dark,"seconds":self.inference_seconds,"inferred_at":self.last_inference}

    def stop(self):
        self.stop_event.set()
        with self.lock:
            self.generation += 1
            self.frame = None
            self.tracker.clear()
        # Never join native inference; capture owns and releases its child.
        if self.threads:
            self.threads[0].join(timeout=2)

