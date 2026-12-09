from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import numpy as np

from nico_game.catalog import Catalog
from nico_game.paths import ROOT
from nico_game.object_memory import ObjectMemory
from nico_game.scene import Detection


class ObjectMemoryTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.load(ROOT/'catalog/objects.json')

    def detection(self, key='mug', ident='live-1'):
        return Detection(ident,key,.9,(2,2,30,30))

    def test_same_class_from_two_eyes_is_saved_once_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'memory.json'
            memory=ObjectMemory(self.catalog,path)
            frame=np.full((40,40,3),80,np.uint8)
            memory.remember(frame,[self.detection()])
            memory.remember(frame,[self.detection(ident='other-eye')])
            self.assertEqual(len(memory.objects),1)
            restored=ObjectMemory(self.catalog,path)
            self.assertEqual(set(restored.objects),{'mug'})
            self.assertEqual(restored.scene('en').detections[0].class_id,'mug')

    def test_removed_objects_remain_in_playable_snapshot(self):
        memory=ObjectMemory(self.catalog)
        memory.remember(np.full((40,40,3),90,np.uint8),[self.detection()])
        first=memory.scene('en')
        memory.remember(None,())
        after=memory.scene('sk')
        self.assertEqual(first.detections[0].id,after.detections[0].id)
        self.assertEqual(after.image.shape[2],3)

    def test_reset_persists_empty_memory_and_new_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'memory.json'
            memory=ObjectMemory(self.catalog,path)
            frame=np.zeros((40,40,3),np.uint8)
            memory.remember(frame,[self.detection()])
            old=memory.scene().detections[0].id
            memory.clear()
            self.assertIsNone(ObjectMemory(self.catalog,path).scene())
            memory.remember(frame,[self.detection()])
            self.assertNotEqual(old,memory.scene().detections[0].id)

    def test_invalid_boxes_and_unknown_classes_are_not_saved(self):
        memory=ObjectMemory(self.catalog)
        memory.remember(np.zeros((40,40,3),np.uint8),[
            Detection('bad','mug',.9,(80,80,90,90)), self.detection('unknown')])
        self.assertFalse(memory.objects)


class TwoCameraTests(unittest.TestCase):
    def test_slow_detection_remembers_the_analyzed_frame_after_object_moves(self):
        from nico_game.sensors import SensorHub
        from nico_game.vision import Frame

        catalog = Catalog.load(ROOT / 'catalog/objects.json')
        events = []
        hub = SensorHub({'detector_directory': 'fixture'}, catalog, 'laptop', events.append)
        hub.first_frame_seconds = 0
        hub.model = hub.verifier = object()
        hub.verifier_ready.set()
        analyzed = np.full((40, 40, 3), 220, np.uint8)
        found = Detection('pen', 'pen', .85, (4, 4, 32, 32))

        def detect(image, frame_id):
            np.testing.assert_array_equal(image, analyzed)
            with hub.lock:
                hub.frame = Frame(np.zeros_like(analyzed), frame_id + 1, time.monotonic())
            return (found,)

        with patch('nico_game.scene.GroundingDetector') as model:
            model.return_value.detect.side_effect = detect
            worker = threading.Thread(target=hub.extended)
            hub.frame = Frame(analyzed, 1, time.monotonic())
            worker.start()
            try:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    snapshot = hub.snapshot()
                    if snapshot['memory_observations']:
                        break
                    time.sleep(.01)
                self.assertEqual(snapshot['detections'], ())
                [(frame, detections)] = snapshot['memory_observations']
                self.assertEqual(frame.frame_id, 1)
                memory = ObjectMemory(catalog)
                memory.remember(frame.image, detections)
                self.assertEqual(memory.objects['pen'].image.getpixel((0, 0)), (220, 220, 220))
                hub.reconnect()
                self.assertEqual(hub.snapshot()['memory_observations'], ())
            finally:
                hub.stop_event.set()
                worker.join(2)

    def test_both_eyes_capture_and_recognize_with_one_model_and_isolated_caches(self):
        from nico_game.camera_rig import CameraRig
        from nico_game.vision import Frame
        from nico_game.fast_detector import Perception
        sources=[]
        models=[]
        class Source:
            def __init__(self,source,*args):
                self.source,self.sequence,self.closed=source,0,False
                sources.append(self)
            def read(self):
                self.sequence+=1
                return Frame(np.full((40,40,3),30+self.source,np.uint8),self.sequence,time.monotonic())
            def stop(self):self.closed=True
        class Model:
            def __init__(self,*args,**kwargs):self.verification_cache=[];self.verifier=None;models.append(self)
            def warmup(self):pass
            def observe(self,image,sequence):
                pixel=int(image[0,0,0])
                if self.verification_cache and self.verification_cache[0]!=pixel:
                    raise AssertionError('Verifier cache crossed camera channels')
                self.verification_cache=[pixel]
                key='mug' if pixel==30 else 'book'
                return Perception((Detection('raw',key,.9,(2,2,30,30)),),(),.001)
        config={'camera':0,'camera_secondary':2,'extended_detection':False,'fast_model':'fixture',
                'clip_directory':'fixture','detection_interval':.005,'reconnect_seconds':.01}
        events=[]
        with patch('nico_game.vision.CameraSource',Source),patch('nico_game.fast_detector.FastDetector',Model),patch('nico_game.vision.ClipRecognizer',lambda *a:object()):
            rig=CameraRig(config,None,'nico',events.append)
            rig.start()
            try:
                deadline=time.monotonic()+3
                while time.monotonic()<deadline:
                    views=rig.snapshot()['cameras']
                    if all(view['detections'] for view in views):break
                    time.sleep(.01)
                self.assertEqual([{d.class_id for d in view['detections']} for view in views],[{'mug'},{'book'}])
                self.assertEqual(len(models),1)
                self.assertEqual({source.source for source in sources},{0,2})
                before=rig.snapshot()['generation']
                rig.reset_objects()
                self.assertNotEqual(rig.snapshot()['generation'],before)
                self.assertFalse(rig.snapshot()['cameras'][0]['detections'])
                self.assertFalse(rig.snapshot()['cameras'][1]['detections'])
            finally:rig.stop()
        self.assertTrue(all(source.closed for source in sources))
        self.assertFalse(any(event[:2]==('sensor_error','scan_error') for event in events))


if __name__=='__main__':unittest.main()
