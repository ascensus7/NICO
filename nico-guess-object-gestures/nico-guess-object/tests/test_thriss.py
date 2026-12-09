import unittest
from pathlib import Path
from nico_game.thriss import ThrissBridge
from nico_game.robot import NicoRobotAdapter,SimulatorRobot
from nico_game.speech import SpeechOutput

ROOT = Path(__file__).resolve().parents[2] / "THRISS"


@unittest.skipUnless((ROOT/"project/agentspace.py").is_file(),"THRISS checkout is not present")
class ThrissTests(unittest.TestCase):
    def test_real_blackboard_commands_are_round_scoped_and_deduplicated(self):
        bridge = ThrissBridge(ROOT)
        bridge.publish("test",{"value":3})
        self.assertEqual(bridge.space["nicoGuess.test"],{"value":3})
        bridge.space["nicoGuess.answer"] = {"id":"test-round-command","round_id":"current","text":"cup"}
        self.assertIsNone(bridge.answer("old"))
        self.assertEqual(bridge.answer("current"),"cup")
        self.assertIsNone(bridge.answer("current"))

    def test_nico_default_does_not_create_motor_sdk(self):
        robot = NicoRobotAdapter(SpeechOutput("en",enabled=False))
        self.assertIsNone(robot.motion)
        robot.gesture("ready")
        robot.stop()

    def test_simulator_is_in_process_without_external_window(self):
        import numpy as np
        robot = SimulatorRobot(SpeechOutput("en",enabled=False),ROOT/"project")
        frame = robot.model.joint_map["head_y"].child
        base = robot.model.get_transform(frame).copy()
        robot.gesture("success")
        self.assertFalse(np.allclose(base,robot.model.get_transform(frame)))
        robot.stop()
        self.assertTrue(np.allclose(base,robot.model.get_transform(frame)))
        self.assertFalse(hasattr(robot,"process"))
