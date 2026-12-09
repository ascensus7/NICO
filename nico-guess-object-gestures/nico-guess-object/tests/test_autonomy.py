import queue
import tempfile
import json
import sys
import time
from pathlib import Path
import unittest
from nico_game.autonomy import InteractionPolicy,intent,voice_answer
from nico_game.arm import ARM_GROUPS, ELBOW, LEFT_ELBOW, gesture_frames
from nico_game.live_scene import SceneTracker
from nico_game.scene import Detection
from nico_game.embodiment import MotionProfile,RobotController
from nico_game.listening import OfflineListener


def detection(key="mug",box=(10,10,60,80),ident="raw"):
    return Detection(ident,key,.8,box)


class TrackingTests(unittest.TestCase):
    def test_two_instances_keep_ids_when_detector_order_changes(self):
        tracker=SceneTracker(min_hits=2)
        a,b=detection(),detection(box=(110,10,160,80))
        self.assertEqual(tracker.update([a,b],0),())
        before=tracker.update([b,a],.2)
        ids={d.box:d.id for d in before}
        after=tracker.update([a,b],.4)
        self.assertEqual(ids,{d.box:d.id for d in after})
        self.assertEqual(len(set(ids.values())),2)

    def test_absence_hides_object_then_short_reappearance_reuses_identity(self):
        tracker=SceneTracker(min_hits=1)
        first=tracker.update([detection()],0)[0]
        self.assertEqual(tracker.update([],2),())
        back=tracker.update([detection(box=(12,10,62,80))],3)[0]
        self.assertEqual(first.id,back.id)
        tracker.clear()
        newer=tracker.update([detection()],4)[0]
        self.assertNotEqual(first.id,newer.id)

    def test_background_extended_observation_is_not_kept_after_region_change(self):
        tracker=SceneTracker(min_hits=3)
        self.assertEqual(len(tracker.update([detection("pen")],1,source="extended")),1)
        tracker.retain_extended([])
        self.assertEqual(tracker.visible(2),())

    def test_old_observation_does_not_overwrite_current_track(self):
        tracker=SceneTracker(min_hits=1)
        first=tracker.update([detection()],5)[0]
        tracker.update([detection(box=(11,10,61,80))],6)
        tracker.update([detection()],5.5)
        self.assertEqual(tracker.visible(6)[0].box,(11,10,61,80))

    def test_fast_and_extended_observations_share_one_instance(self):
        tracker=SceneTracker(min_hits=3)
        first=tracker.update([detection()],1,source="extended")[0]
        second=tracker.update([detection(box=(12,10,62,80))],1.1,source="fast")
        self.assertEqual(len(second),1)
        self.assertEqual(second[0].id,first.id)

    def test_scene_change_guard_keeps_color_information(self):
        import numpy as np
        from nico_game.sensors import signature
        red=np.full((20,20,3),(0,0,255),np.uint8)
        other=np.full((20,20,3),(255,80,0),np.uint8)
        # These colors have nearly equal grayscale brightness, but must not reuse a semantic label.
        self.assertGreater(float(np.mean(np.abs(signature(red)-signature(other)))),18)


class PolicyTests(unittest.TestCase):
    def test_presence_stability_invitation_timeout_and_cooldown(self):
        policy=InteractionPolicy(cooldown=60)
        policy.observe(True,0)
        self.assertIsNone(policy.tick(1,3))
        self.assertEqual(policy.tick(2,3),"invite")
        self.assertIsNone(policy.tick(3,3))
        self.assertEqual(policy.tick(23,3),"invitation_expired")
        self.assertIsNone(policy.tick(30,3))
        policy.observe(True,84)
        self.assertEqual(policy.tick(84,3),"invite")

    def test_player_leaves_pauses_once(self):
        policy=InteractionPolicy()
        policy.observe(True,0); policy.accept()
        self.assertEqual(policy.tick(16,3),"player_left")
        self.assertIsNone(policy.tick(17,3))

    def test_voice_intents_both_languages(self):
        for text,wanted in [("NICO, let's play!","start"),("Niko poďme hrať","start"),
                            ("zastav","stop"),("NICO stop","stop"),("ďalšia nápoveda","hint"),
                            ("speak English","english"),("pokračuj","resume"),("hrnček","answer")]:
            self.assertEqual(intent(text),wanted,text)

    def test_stop_tolerates_one_edit_but_guesses_are_not_fuzzily_corrected(self):
        self.assertEqual(intent("mastav"),"stop")
        self.assertEqual(intent("mouse"),"answer")
        self.assertEqual(intent("start"),"start")

    def test_voice_answer_uses_whole_words_and_clarifies_unknown_multiple_or_negative(self):
        from nico_game.catalog import Catalog
        from nico_game.paths import ROOT
        catalog=Catalog.load(ROOT/"catalog/objects.json")
        self.assertIn(voice_answer("It's in a spoon.",catalog,"en"),catalog.cards["spoon"].answers["en"])
        self.assertIn(voice_answer("Myslim ze lyzica",catalog,"sk"),catalog.cards["spoon"].answers["sk"])
        self.assertIsNone(voice_answer("not a spoon",catalog,"en"))
        self.assertIsNone(voice_answer("book or mug",catalog,"en"))
        self.assertIsNone(voice_answer("nonsense",catalog,"en"))

    def test_named_camera_does_not_fall_back_to_laptop_in_robot_mode(self):
        import os
        if os.name!="nt":self.skipTest("Windows enumeration fixture")
        from unittest.mock import patch
        from types import SimpleNamespace
        from nico_game.sensors import camera_source
        modules={"comtypes":SimpleNamespace(CoInitialize=lambda:None,CoUninitialize=lambda:None),
                 "pygrabber.dshow_graph":SimpleNamespace(FilterGraph=lambda:SimpleNamespace(get_input_devices=lambda:["Laptop camera"]))}
        with patch.dict("sys.modules",modules):
            with self.assertRaises(RuntimeError):camera_source({"camera":"auto"},"nico")
            self.assertEqual(camera_source({"camera":"auto"},"laptop"),0)

    def test_camera_generation_reconnect_and_release_with_explicit_driver_fixture(self):
        from unittest.mock import patch
        import threading
        import numpy as np
        from nico_game.sensors import SensorHub
        from nico_game.vision import Frame
        instances=[]
        class Source:
            def __init__(self,source,*args):self.source=source;self.released=False;instances.append(self)
            def read(self):
                if self.source==999:raise RuntimeError("Fixture unavailable source")
                return Frame(np.zeros((48,64,3),np.uint8),1,time.monotonic())
            def stop(self):self.released=True
        hub=SensorHub({"camera":0,"reconnect_seconds":.02},None,"laptop",lambda e:None)
        def wait_for(predicate):
            deadline=time.monotonic()+2
            while time.monotonic()<deadline:
                if predicate():return
                time.sleep(.005)
            self.fail("Camera fixture lifecycle timed out")
        with patch("nico_game.vision.CameraSource",Source):
            thread=threading.Thread(target=hub.capture);hub.threads=[thread];thread.start()
            try:
                wait_for(lambda:hub.frame is not None)
                old_generation=hub.generation
                hub.reconnect("999");wait_for(lambda:hub.status=="camera_error")
                self.assertGreater(hub.generation,old_generation)
                hub.reconnect("0");wait_for(lambda:hub.snapshot()["frame"] is not None)
            finally:hub.stop()
        self.assertTrue(all(item.released for item in instances))
        self.assertIsNone(hub.snapshot()["frame"])

    def test_old_transcript_is_discarded_after_new_question(self):
        import multiprocessing as mp
        ctx=mp.get_context("spawn")
        listener=OfflineListener.__new__(OfflineListener)
        listener.enabled,listener.stopping=ctx.Event(),ctx.Event()
        listener.epoch,listener.language=ctx.Value("i",0),ctx.Value("i",0)
        listener.capture_mode=ctx.Value("i",0)
        listener.context=None; listener.ready=True
        listener.results=queue.Queue()
        listener.process=type("Alive",(),{"is_alive":lambda self:True})()
        listener.set_context("question-1","sk",True)
        listener.results.put(("heard",listener.epoch.value,"hrncek","sk"))
        listener.set_context("question-2","en",False)
        self.assertEqual(listener.poll(),[])
        self.assertFalse(listener.enabled.is_set())

    def test_microphone_open_failure_keeps_actionable_device_error(self):
        from nico_game.listening import open_microphone
        from unittest.mock import MagicMock

        sr = MagicMock()
        microphone = sr.Microphone.return_value
        microphone.stream = None
        with self.assertRaisesRegex(RuntimeError, "Could not open microphone.*system default"):
            with open_microphone(sr, None):
                self.fail("The failed microphone must not be used")
        microphone.__exit__.assert_not_called()


class MotorTests(unittest.TestCase):
    def profile(self,directory,approved=True):
        directory=Path(directory)
        (directory/"motor.json").write_text("{}")
        data={"approved":approved,"motor_config":"motor.json","speed":.02,"max_speed":.04,
              "limits":{"head_y":[-30,20],"head_z":[-40,40]},
              "head_envelope":[[-30,5],[0,35],[20,40]],"stop_pose":{"head_y":0,"head_z":0},
              "gestures":{"greet":[{"at":.3,"angles":{"head_y":-4,"head_z":0}},
                                    {"at":.6,"angles":{"head_y":0,"head_z":0}}]}}
        path=directory/"profile.json"; path.write_text(json.dumps(data))
        return path,data

    def test_unapproved_profile_is_rejected_before_sdk_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.profile(directory,False)
            with self.assertRaises(ValueError): RobotController(path,motion_factory=lambda **kw:self.fail("SDK started"))

    def test_coupled_head_limit_rejects_transition(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.profile(directory)
            profile=MotionProfile(path)
            with self.assertRaises(ValueError): profile.validate_transition({"head_y":0,"head_z":30},{"head_y":-30})
            profile.validate_transition({"head_y":0,"head_z":0},{"head_y":-20,"head_z":0})

    def test_gaze_recovers_outside_yaw_without_faulting_and_follows_fresh_frames(self):
        class Motion:
            def __init__(self, **options):
                self.pose = {"head_y": 14.9, "head_z": 35.3}
                self.calls = []

            def getJointNames(self):
                return list(self.pose)

            def getAngles(self, names):
                return {key: self.pose[key] for key in names}

            def setAngle(self, joint, angle, speed):
                self.pose[joint] = angle
                self.calls.append((joint, angle))

        def until(predicate):
            deadline = time.monotonic() + 2
            while not predicate() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(predicate())

        with tempfile.TemporaryDirectory() as directory:
            path, data = self.profile(directory)
            data.update(allow_gaze=True, limits={"head_y": [-15, 15], "head_z": [-20, 20]},
                        head_envelope=[[-15, 20], [15, 20]])
            path.write_text(json.dumps(data))
            events = []
            robot = RobotController(path, motion_factory=Motion, post=events.append)
            try:
                until(lambda: robot.state == "connected")
                robot.gesture("greet")
                until(lambda: any(event[0] == "motion_rejected" for event in events))
                self.assertEqual(robot.motion.calls, [])
                robot.look(.5, .5)
                until(lambda: robot.motion.calls == [("head_z", 0.)])
                observed_at = time.monotonic()
                robot.look(.8, .5, observed_at)
                until(lambda: robot.motion.calls[-1] == ("head_z", -6.))
                robot.look(.8, .5, observed_at)
                time.sleep(.55)
                self.assertEqual(len(robot.motion.calls), 2)
                robot.look(.8, .5)
                until(lambda: robot.motion.calls[-1] == ("head_z", -12.))
                self.assertEqual(robot.state, "connected")
                self.assertEqual(robot.profile.gaze_pose({"head_y": -15.16, "head_z": 0.}, .5, .5),
                                 {"head_y": -14.})
                with self.assertRaises(ValueError):
                    robot.profile.gaze_pose({"head_y": -18., "head_z": 0.}, .5, .5)
            finally:
                robot.close()

    def test_owner_serializes_validated_motions_and_stop_latches(self):
        class Motion:
            def __init__(self,**kwargs): self.pose={"head_y":0.,"head_z":0.};self.calls=[]
            def getJointNames(self): return list(self.pose)
            def getAngle(self,key): return self.pose[key]
            def setAngle(self,key,value,speed): self.calls.append((key,value,speed));self.pose[key]=value
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.profile(directory)
            robot=RobotController(path,motion_factory=Motion)
            try:
                deadline=time.monotonic()+2
                while robot.state=="connecting" and time.monotonic()<deadline: time.sleep(.01)
                self.assertEqual(robot.state,"connected")
                robot.gesture("greet");time.sleep(.2)
                self.assertTrue(robot.motion.calls)
                robot.stop();time.sleep(.12)
                count=len(robot.motion.calls)
                self.assertFalse(robot.gesture("greet"));time.sleep(.1)
                self.assertEqual(len(robot.motion.calls),count)
                self.assertTrue(all(0<s<=.04 for _,_,s in robot.motion.calls))
            finally: robot.close()

    def test_blocking_motor_read_does_not_block_stop_or_snapshot(self):
        import threading
        blocked=threading.Event();release=threading.Event()
        class Motion:
            def __init__(self,**kwargs): pass
            def getJointNames(self): return ["head_y","head_z"]
            def getAngle(self,key): blocked.set();release.wait(3);return 0.
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.profile(directory)
            robot=RobotController(path,motion_factory=Motion)
            try:
                self.assertTrue(blocked.wait(1))
                start=time.monotonic();robot.stop();robot.snapshot()
                self.assertLess(time.monotonic()-start,.1)
            finally: release.set();robot.close()

    def test_two_arms_return_from_test_and_stop_holds_both_in_celebration(self):
        class Motion:
            def __init__(self, **options):
                self.pose = {"head_y": 0., "head_z": 0.}
                for elbow, (_, joints) in ARM_GROUPS.items():
                    self.pose.update(dict.fromkeys(joints, 0.))
                    self.pose[elbow] = 91.
                self.arm_commands = []
                self.holds = []

            def getJointNames(self):
                return list(self.pose)

            def getAngles(self, names):
                return {name: self.pose[name] for name in names}

            def setAngle(self, name, angle, speed):
                self.pose[name] = angle
                if name in ARM_GROUPS:
                    self.arm_commands.append((name, angle))

            def holdArm(self, name):
                self.holds.append((name,self.pose[name]))

        def until(predicate, seconds=3):
            deadline = time.monotonic() + seconds
            while not predicate() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(predicate())

        with tempfile.TemporaryDirectory() as directory:
            path, profile = self.profile(directory)
            profile.update(driver="pypot-process", driver_python=sys.executable, motor_port="COM99")
            profile["gestures"]["success"] = profile["gestures"]["greet"]
            for elbow, (key, joints) in ARM_GROUPS.items():
                profile[key] = {name: [64, 106] if name == elbow else [-5, 5] for name in joints}
            path.write_text(json.dumps(profile))
            robot = RobotController(path, motion_factory=Motion)
            try:
                until(lambda: robot.snapshot()["arm_available"])
                self.assertFalse(robot.snapshot()["arm_enabled"])
                self.assertFalse(robot.arm_gesture("invite"))
                robot.gesture("greet", with_arm=True)
                time.sleep(.12)
                self.assertEqual(robot.motion.arm_commands, [])
                self.assertTrue(robot.set_arm_enabled(True))
                test_moves = [(ELBOW,81.),(LEFT_ELBOW,81.),(ELBOW,91.),(LEFT_ELBOW,91.)]
                until(lambda: robot.motion.arm_commands == test_moves)
                until(lambda: robot.arm_stroke is None)
                robot.gesture("greet")
                time.sleep(.12)
                self.assertEqual(robot.motion.arm_commands, test_moves)
                head = robot.snapshot()["pose"]["head_y"]
                self.assertTrue(robot.arm_gesture("invite"))
                invitation = test_moves + [(LEFT_ELBOW, 80.), (LEFT_ELBOW, 91.)]
                until(lambda: robot.motion.arm_commands == invitation)
                until(lambda: robot.arm_stroke is None)
                self.assertEqual(robot.snapshot()["pose"]["head_y"], head)
                robot.gesture("success", with_arm=True)
                celebration = invitation + [(ELBOW,69.),(LEFT_ELBOW,69.)]
                until(lambda: robot.motion.arm_commands == celebration)
                robot.stop()
                until(lambda: robot.motion.holds == [(LEFT_ELBOW,69.),(ELBOW,69.)])
                self.assertFalse(robot.gesture("greet", with_arm=True))
                self.assertEqual(robot.motion.arm_commands, celebration)
            finally:
                robot.close()

    def test_gesture_frames_wave_twice_and_fall_back_to_tested_arm(self):
        origins = {ELBOW: 91., LEFT_ELBOW: 91.}
        wave = gesture_frames("greet", origins, {})
        self.assertEqual([frame[ELBOW] for frame in wave], [71., 84., 71., 91.])
        self.assertTrue(all(LEFT_ELBOW not in frame for frame in wave))
        self.assertEqual(gesture_frames("ready", {ELBOW: 91.}, {}), [{ELBOW:79.},{ELBOW:91.}])
        self.assertEqual(gesture_frames("encourage", origins, {}), [
            {ELBOW: 81., LEFT_ELBOW: 91.}, origins,
            {ELBOW: 91., LEFT_ELBOW: 82.}, origins,
        ])
