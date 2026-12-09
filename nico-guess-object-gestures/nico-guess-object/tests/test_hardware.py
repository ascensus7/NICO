import io
import json
from pathlib import Path
import tempfile
import unittest

from nico_game.hardware_worker import DynamixelMotion, serve
from nico_game.arm import ARM_GROUPS, ELBOW, LEFT_ELBOW


class FakeBus:
    def __init__(self, *args, **kwargs):
        self.calls = []
        self.closed = False

    def scan(self, ids):
        return ids

    def get_present_position(self, ids):
        return [30. for _ in ids]

    def get_angle_limit(self, ids):
        return [(-90., 90.) for _ in ids]

    def set_moving_speed(self, values): self.calls.append(('speed', values))
    def set_goal_position(self, values): self.calls.append(('goal', values))
    def enable_torque(self, ids): self.calls.append(('torque', ids))
    def close(self): self.closed = True


class HardwareTests(unittest.TestCase):
    def setup_driver(self, directory, orientation='direct', offset=0.):
        path = Path(directory)/'motors.json'
        path.write_text(json.dumps({'motors':{'head_z':{'id':19,'type':'MX-64',
                            'orientation':orientation,'offset':offset,'angle_limit':[-90,90]}}}))
        profile = {'motor_config':str(path),'motor_port':'COM99','limits':{'head_z':[-40,40]},'max_speed':.02}
        return DynamixelMotion(profile, io_factory=FakeBus)

    def test_offset_and_orientation_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.setup_driver(directory, 'indirect', 10.)
            self.assertEqual(driver.getAngle('head_z'), -40.)
            driver.setAngle('head_z', -40., .01)
            self.assertEqual(driver.io.calls, [('speed',{19:10.}),('goal',{19:30.}),('torque',[19])])
            driver.close()
            self.assertTrue(driver.io.closed)

    def test_bad_commands_write_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.setup_driver(directory)
            for args in [('arm',0,.01),('head_z',41,.01),('head_z',0,0),('head_z',0,.03),('head_z',float('nan'),.01)]:
                with self.assertRaises(ValueError): driver.setAngle(*args)
            self.assertEqual(driver.io.calls, [])
            driver.close()

    def test_actual_device_limit_is_checked_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.setup_driver(directory)
            driver.io.get_angle_limit = lambda ids:[(-5.,5.)]
            with self.assertRaises(ValueError): driver.setAngle('head_z',10,.01)
            self.assertEqual(driver.io.calls, [])
            driver.close()

    def test_missing_feedback_is_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.setup_driver(directory)
            driver.io.get_present_position = lambda ids:[]
            with self.assertRaises(RuntimeError): driver.getAngles(['head_z'])
            driver.close()

    def test_worker_never_dispatches_arbitrary_methods(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)/'profile.json'
            profile.write_text(json.dumps({'approved':True,'motor_config':'motors.json'}))
            class Motion:
                def __init__(self, profile): pass
                def getJointNames(self): return ['head_z']
                def close(self): pass
            output=io.StringIO()
            result=serve(str(profile),io.StringIO('{"id":1,"method":"disableTorqueAll","args":[]}\n'),output,Motion)
            replies=[json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(result,0)
            self.assertTrue(replies[0]['ready'])
            self.assertEqual(replies[1]['id'],1)
            self.assertIn('Unsupported',replies[1]['error'])

    def test_disabled_profile_never_opens_hardware(self):
        with tempfile.TemporaryDirectory() as directory:
            profile=Path(directory)/'profile.json'
            profile.write_text('{"approved":false,"motor_config":"motors.json"}')
            output=io.StringIO()
            result=serve(str(profile),io.StringIO(''),output,lambda p:self.fail('Opened hardware'))
            self.assertEqual(result,1)
            self.assertIn('disabled',json.loads(output.getvalue())['error'])

    def arm_driver(self, directory, available=True, left=False):
        profile = {
            "motor_config": str(Path(directory) / "arm-motors.json"),
            "motor_port": "COM99", "limits": {"head_z": [-20, 20]},
            "speed": .01, "max_speed": .02,
            "right_arm_limits": {"r_shoulder_z": [-5, 5], "r_shoulder_y": [-4, 6],
                                 "r_arm_x": [-5, 5], ELBOW: [64, 106]},
        }
        names = ("head_z", *profile["right_arm_limits"])
        ids = (19, 21, 1, 3, 5)
        motors = {name: {"id": ident, "type": "MX-64", "orientation": "direct",
                         "offset": -136 if name == ELBOW else 0, "angle_limit": [-90, 90]}
                  for name, ident in zip(names, ids)}
        if left:
            key, joints = ARM_GROUPS[LEFT_ELBOW]
            profile[key] = {name: [64, 106] if name == LEFT_ELBOW else [-5, 5] for name in joints}
            motors.update({name: {"id": ident, "type": "MX-64", "orientation": "indirect",
                                  "offset": -136 if name == LEFT_ELBOW else 0, "angle_limit": [-90, 90]}
                           for name, ident in zip(joints, (22, 2, 4, 6))})
        Path(profile["motor_config"]).write_text(json.dumps({"motors": motors}))

        class ArmBus(FakeBus):
            positions = {19: 0., 21: 0., 1: 1., 3: 0., 5: -45., 22: 0., 2: -1., 4: 0., 6: 45.}

            def scan(self, ids):
                return [ident for ident in ids if available or ident != 5]

            def get_present_position(self, ids):
                return [self.positions[ident] for ident in ids]

        return DynamixelMotion(profile, io_factory=ArmBus)

    def test_prepare_arm_holds_measured_support_joints_only_after_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.arm_driver(directory)
            try:
                driver.io.positions[3] = 7.
                with self.assertRaisesRegex(ValueError, "r_arm_x"):
                    driver.prepareArm(ELBOW)
                self.assertEqual(driver.io.calls, [])
                driver.io.positions[3] = 2.
                self.assertEqual(driver.prepareArm(ELBOW), 91.)
                self.assertEqual(driver.io.calls, [
                    ("speed", {21: 10., 1: 10., 3: 10.}),
                    ("goal", {21: 0., 1: 1., 3: 2.}),
                    ("torque", [21, 1, 3]),
                ])
            finally:
                driver.close()

    def test_optional_elbow_checks_guards_speed_and_raw_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.arm_driver(directory)
            try:
                self.assertEqual(driver.getAngle(ELBOW), 91.)
                for joint, angle, speed in (("r_shoulder_y", 2., .01), (ELBOW, 65., .01),
                                             (ELBOW, 79., .02), (ELBOW, 111., .01)):
                    with self.assertRaises(ValueError):
                        driver.setAngle(joint, angle, speed)
                self.assertEqual(driver.io.calls, [])
                driver.setAngle(ELBOW, 79., .01)
                self.assertIn(("goal", {5: -57.}), driver.io.calls)
                driver.io.calls.clear()
                driver.io.positions[1] = 30.
                with self.assertRaisesRegex(ValueError, "r_shoulder_y"):
                    driver.setAngle(ELBOW, 79., .01)
                self.assertEqual(driver.io.calls, [])
                driver.holdArm()
                self.assertEqual(driver.io.calls, [("speed", {5: 15.}), ("goal", {5: -45.})])
            finally:
                driver.close()

    def test_left_elbow_uses_its_inverse_calibration_when_right_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.arm_driver(directory, available=False, left=True)
            try:
                self.assertNotIn(ELBOW, driver.getJointNames())
                self.assertEqual(driver.getAngle(LEFT_ELBOW), 91.)
                driver.setAngle(LEFT_ELBOW, 69., .015)
                self.assertEqual(driver.io.calls, [("speed", {6: 15.}), ("goal", {6: 67.}), ("torque", [6])])
            finally:
                driver.close()

    def test_missing_optional_arm_leaves_head_control_available(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.arm_driver(directory, available=False)
            try:
                self.assertEqual(driver.getJointNames(), ["head_z"])
                driver.setAngle("head_z", 2., .01)
                self.assertIn(("goal", {19: 2.}), driver.io.calls)
            finally:
                driver.close()


class CameraBackendTests(unittest.TestCase):
    def test_backend_fallback_releases_failed_api_and_keeps_device(self):
        from unittest.mock import patch
        import queue
        import threading
        import numpy as np
        import cv2
        from nico_game.vision import _capture_worker
        stopped=threading.Event()
        calls=[]
        class Frames(queue.Queue):
            def put_nowait(self, message):
                super().put_nowait(message)
                stopped.set()
            def cancel_join_thread(self): pass
        class Capture:
            def __init__(self, source, backend):
                self.source,self.backend,self.released=source,backend,False
                calls.append(self)
            def isOpened(self): return self.backend==cv2.CAP_MSMF
            def set(self,*args): pass
            def read(self): return True,np.zeros((8,8,3),dtype=np.uint8)
            def release(self): self.released=True
        frames=Frames()
        with patch('cv2.VideoCapture',Capture),patch('os.name','nt'):
            _capture_worker(2,640,480,frames,stopped,'auto')
        self.assertEqual([c.source for c in calls],[2,2])
        self.assertTrue(all(c.released for c in calls))
        self.assertEqual(frames.get_nowait()[1],1)


if __name__ == '__main__': unittest.main()
