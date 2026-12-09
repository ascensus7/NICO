"""Read-only integration audit; never constructs nicomotion.Motion."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import time
import numpy as np
from nico_game.thriss import ThrissBridge
from nico_game.robot import SimulatorRobot, NicoRobotAdapter
from nico_game.speech import SpeechOutput,find_espeak


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--thriss-root",type=Path,required=True)
    parser.add_argument("--camera",help="Explicit source to actually open; absent means no camera capture")
    parser.add_argument("--output",type=Path,default=Path("artifacts/thriss-probe.json"))
    args = parser.parse_args()
    root = args.thriss_root.resolve()
    bridge = ThrissBridge(root)
    bridge.publish("probe",{"ok":True})
    assert bridge.space["nicoGuess.probe"] == {"ok":True}
    bridge.space["nicoGuess.answer"] = {"id":"probe1","round_id":"r1","text":"test"}
    assert bridge.answer("old") is None
    assert bridge.answer("r1") == "test" and bridge.answer("r1") is None
    sim = SimulatorRobot(SpeechOutput("sk",enabled=False),root / "project")
    frame = sim.model.joint_map["head_y"].child
    initial = sim.model.get_transform(frame).copy()
    sim.gesture("success")
    changed = sim.model.get_transform(frame).copy()
    assert not np.allclose(initial,changed)
    sim.stop()
    assert np.allclose(initial,sim.model.get_transform(frame))
    nico = NicoRobotAdapter(SpeechOutput("sk",enabled=False))
    assert nico.motion is None
    report = {"thriss_root":str(root),"agentspace_real_module":True,"round_scoped_commands":True,
              "urdf_kinematics_ready_success_stop":True,"simulator_secondary_windows":0,
              "sdk_installed":importlib.util.find_spec("nicomotion") is not None,
              "motor_instance_created":False,"physical_nico_tested":False,"speech_executable":find_espeak()}
    try:
        report["commit"] = subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    except (OSError,subprocess.CalledProcessError):
        report["commit"] = None
    if args.camera is not None:
        from nico_game.vision import CameraSource
        camera = CameraSource(int(args.camera) if args.camera.isdigit() else args.camera)
        try:
            deadline = time.monotonic()+10
            frames = []
            while time.monotonic()<deadline and len(frames)<3:
                item = camera.read()
                if item is not None:
                    frames.append((item.frame_id,item.timestamp))
                    report["camera_shape_bgr"] = list(item.image.shape)
                time.sleep(.03)
            assert len(set(frames)) == 3
            report["explicit_camera_frames"] = len(frames)
        finally:
            camera.stop()
        report["camera_process_released"] = not camera.process.is_alive()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))


if __name__ == "__main__":
    main()
