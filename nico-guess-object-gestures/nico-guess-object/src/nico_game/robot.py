"""Laptop output, THRISS simulator and explicit, profile-controlled lab integration."""
import json
from pathlib import Path
from .speech import SpeechOutput


class DummyRobot:
    def __init__(self, speech: SpeechOutput):
        self.speech = speech

    def speak(self, text, completed):
        self.speech.say(text, completed)

    def gesture(self, name):
        # The laptop adapter intentionally has no motor dependency.
        return None

    def stop(self):
        self.speech.cancel()

    def close(self):
        self.stop()


class SimulatorRobot(DummyRobot):
    def __init__(self, speech, directory):
        super().__init__(speech)
        from yourdfpy import URDF
        self.model = URDF.load(str(Path(directory) / "nico_upper_ukba.urdf"),load_meshes=False)
        self.pose = {"head_y":0.0,"head_z":0.0}

    def gesture(self, name):
        if name not in {"ready", "success"}:
            raise ValueError("Unknown simulated gesture")
        import math
        self.pose = {"head_y":-12.0 if name == "success" else 0.0,"head_z":0.0}
        self.model.update_cfg({"head_y":math.radians(-self.pose["head_y"]),"head_z":0.0})

    def stop(self):
        super().stop()
        self.pose = {"head_y":0.0,"head_z":0.0}
        self.model.update_cfg(self.pose)

    def close(self):
        self.stop()


class NicoRobotAdapter(DummyRobot):
    """Speech on the robot host. Motors require a validated lab profile and SDK.

    No Motion instance is created unless a motor profile is explicitly provided.
    Only the known Motion.setAngle/getJointNames methods from THRISS are used.
    """
    def __init__(self, speech, profile: Path | None = None):
        super().__init__(speech)
        self.motion = None
        self.profile = None
        self.disabled = False
        if profile is not None:
            data = json.loads(profile.read_text(encoding="utf-8"))
            if data.get("approved") is not True:
                raise ValueError("The motor profile must be approved in the laboratory")
            if data.get("gestures") or data.get("limits"):
                # Static, short poses only. Stop sends a lab-defined hold pose;
                # it never changes torque. Validate every pose before SDK init.
                self._validate(data)
                from nicomotion.Motion import Motion
                config = (profile.parent / data["motor_config"]).resolve()
                if not config.is_file():
                    raise FileNotFoundError(config)
                self.motion = Motion(motorConfig=str(config))
                if not set(data["limits"]).issubset(set(self.motion.getJointNames())):
                    self.disabled = True
                    raise ValueError("Profile references joints absent from this robot")
                self.profile = data

    @staticmethod
    def _validate(data):
        import math
        limits = data["limits"]
        gestures = data["gestures"]
        if not limits or not gestures or not data.get("stop_pose"):
            raise ValueError("Approved limits, gesture poses and a stop pose are required")
        if not set(gestures).issubset({"ready", "success"}):
            raise ValueError("Only ready/success gestures are supported")
        speed = data["speed"]
        if not math.isfinite(speed) or not 0 < speed <= data["max_speed"] <= 1:
            raise ValueError("Invalid approved speed")
        for pose in list(gestures.values()) + [data["stop_pose"]]:
            if not pose or not set(pose).issubset(limits):
                raise ValueError("Unknown joint or empty pose")
            for joint, angle in pose.items():
                bounds = limits[joint]
                if len(bounds) != 2 or not all(math.isfinite(x) for x in [angle, *bounds]) or not bounds[0] <= angle <= bounds[1]:
                    raise ValueError(f"Pose outside approved limits: {joint}")

    def gesture(self, name):
        if self.motion is None or self.disabled:
            return
        if name not in self.profile["gestures"]:
            return
        try:
            for joint, angle in self.profile["gestures"][name].items():
                self.motion.setAngle(joint, angle, self.profile["speed"])
        except Exception:
            self.disabled = True
            raise

    def stop(self):
        super().stop()
        if self.motion is not None and not self.disabled:
            self.disabled = True  # recovery never replays the last motion
            for joint, angle in self.profile["stop_pose"].items():
                self.motion.setAngle(joint, angle, self.profile["speed"])

