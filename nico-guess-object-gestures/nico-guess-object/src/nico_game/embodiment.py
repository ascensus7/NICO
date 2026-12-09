"""Serialized motor/LED ownership. Based on drawthispicture, with explicit startup.

See licenses/drawthispicture-MIT.txt. No upstream main/nicomover is imported:
their imports initialize hardware and their movement reader uses eval().
"""
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import threading
import time

from .arm import ARM_GROUPS, ARM_MAX_SPEED, ARM_PRIORITY, ArmPoseError, gesture_frames, validate_arm_pose

PRESETS = ("happiness","sadness","anger","disgust","surprise","fear","neutral","clear")
LED_BITMAPS = (
    "000C1020404040404040404020100C00","00201008080404040404040408182000",
    "00000078848444484848448484780000","002010081414141424242C3040408000",
    "00000000304884848484483000000000","00000000304824242424483000000000",
    "00000010301018181818181030100000","00000000000000000000000000000000")

NEUTRAL = {"head_z":0.,"head_y":0.,"l_shoulder_z":0.,"r_shoulder_z":0.,
           "l_shoulder_y":1.,"r_shoulder_y":1.,"l_arm_x":0.,"r_arm_x":0.,
           "l_elbow_y":91.,"r_elbow_y":91.,"l_wrist_z":-4.,"r_wrist_z":-5.,
           "l_wrist_x":-56.,"r_wrist_x":-56.}
for _side in ("l","r"):
    NEUTRAL.update({f"{_side}_thumb_z":-57.,f"{_side}_thumb_x":-180.,
                    f"{_side}_indexfinger_x":-180.,f"{_side}_middlefingers_x":-180.})

# Simulation-only social gestures. Hardware uses only the lab profile, never these angles.
SIM_GESTURES = {
    "greet":[(.5,{"head_y":-8.}), (1.,{"head_y":3.}), (1.5,{"head_y":0.})],
    "ready":[(.4,{"head_y":-4.})],
    "success":[(.3,{"head_y":-10.}),(.6,{"head_y":2.}),(.9,{"head_y":-8.}),(1.2,{"head_y":0.})],
    "encourage":[(.4,{"head_z":-6.}),(.8,{"head_z":6.}),(1.2,{"head_z":0.})],
    "idle":[(.6,{"head_z":0.,"head_y":0.})],
}

@dataclass
class ArmStroke:
    revision: int
    frames: list
    initial: dict
    testing: bool = False
    index: int = 0
    started: float = 0.
    duration: float = 0.
    moved: set = field(default_factory=set)


class MotionRejected(ValueError):
    """A requested movement cannot run from the current pose."""


class MotionProfile:
    def __init__(self,path):
        self.path = Path(path).resolve()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("approved") is not True:
            raise ValueError("Motor profile is not lab-approved")
        self.limits = data.get("limits",{})
        self.arm_limits = {}
        self.max_speed = float(data.get("max_speed",0))
        self.speed = float(data.get("speed",0))
        if not self.limits or not (0 < self.speed <= self.max_speed <= .2):
            raise ValueError("Explicit limits and speed <= 0.2 are required")
        bounds_by_joint = dict(self.limits)
        for elbow, (key, joints) in ARM_GROUPS.items():
            limits = data.get(key,{})
            if not limits:
                continue
            if set(limits) != set(joints) or set(limits).intersection(bounds_by_joint) or data.get("driver") != "pypot-process":
                raise ValueError("Arm limits require a pypot profile and all four sensor joints")
            self.arm_limits[elbow] = limits
            bounds_by_joint.update(limits)
        for joint,bounds in bounds_by_joint.items():
            if len(bounds)!=2 or not all(math.isfinite(x) for x in bounds) or bounds[0]>=bounds[1]:
                raise ValueError("Invalid joint limits: "+joint)
        self.envelope = data.get("head_envelope",[])
        if {"head_y","head_z"}.intersection(self.limits):
            if not {"head_y","head_z"}.issubset(self.limits) or len(self.envelope)<2:
                raise ValueError("Both head joints and a calibrated head_envelope are required")
            previous = -math.inf
            for pitch,yaw in self.envelope:
                if not all(math.isfinite(v) for v in (pitch,yaw)) or pitch<=previous or not 0<yaw<=180:
                    raise ValueError("Invalid head envelope")
                previous = pitch
        self.gestures = {}
        for name,rows in data.get("gestures",{}).items():
            if name not in SIM_GESTURES:
                raise ValueError("Unknown gesture: "+name)
            if isinstance(rows,dict):
                rows = [{"at":1.,"angles":rows}]
            sequence = []
            previous = 0.
            for row in rows:
                at = float(row["at"])
                if not math.isfinite(at) or not previous < at <= 10:
                    raise ValueError("Keyframe timestamps must increase and stay within 10 seconds")
                self.validate_pose(row["angles"])
                sequence.append((at,dict(row["angles"])))
                previous = at
            if not sequence:
                raise ValueError("Empty gesture")
            self.gestures[name] = sequence
        self.validate_pose(data.get("stop_pose",{}))
        self.stop_pose = data["stop_pose"]
        self.motor_config = (self.path.parent/data["motor_config"]).resolve()
        if not self.motor_config.is_file():
            raise FileNotFoundError(self.motor_config)
        self.allow_gaze = data.get("allow_gaze") is True
        self.driver = data.get("driver", "nicomotion")
        self.driver_python = None
        if self.driver == "pypot-process":
            self.driver_python = (self.path.parent/data["driver_python"]).resolve()
            if not self.driver_python.is_file():
                raise FileNotFoundError(self.driver_python)
            if not data.get("motor_port"):
                raise ValueError("Explicit motor port is required")
        elif self.driver != "nicomotion":
            raise ValueError("Unknown motor driver: " + self.driver)

    def validate_pose(self,pose):
        if not pose or not set(pose).issubset(self.limits):
            raise ValueError("Empty pose or unapproved joint")
        for key,value in pose.items():
            if not math.isfinite(value) or not self.limits[key][0] <= value <= self.limits[key][1]:
                raise ValueError("Angle outside approved limits: "+key)

    def head_yaw_limit(self, pitch):
        import numpy as np
        low, high = self.limits["head_y"]
        if not max(low, self.envelope[0][0]) <= pitch <= min(high, self.envelope[-1][0]):
            raise MotionRejected(f"Measured head pitch {pitch:.2f}° is outside the calibrated movement range")
        return float(np.interp(pitch, *zip(*self.envelope)))

    def gaze_pose(self, current, x, y):
        pitch, yaw = current["head_y"], current["head_z"]
        yaw_low, yaw_high = self.limits["head_z"]

        def yaw_range(start, end):
            pitches = [start, end]
            pitches.extend(point for point, _ in self.envelope if min(start, end) < point < max(start, end))
            bound = min(self.head_yaw_limit(point) for point in pitches)
            low, high = max(yaw_low, -bound), min(yaw_high, bound)
            if low > high:
                raise MotionRejected("Head yaw limits do not overlap the calibrated envelope")
            return low, high

        pitch_low, pitch_high = self.limits["head_y"]
        pitch_low = max(pitch_low, self.envelope[0][0])
        pitch_high = min(pitch_high, self.envelope[-1][0])
        margin = min(1., (pitch_high - pitch_low) / 4)
        edge_pitch = max(pitch_low, min(pitch, pitch_high))
        if abs(pitch - edge_pitch) > 1.:
            self.head_yaw_limit(pitch)

        # Recover one axis at a time if the head starts outside the gaze range.
        if pitch != edge_pitch:
            goal_pitch = pitch_low + margin if pitch < pitch_low else pitch_high - margin
            low, high = yaw_range(edge_pitch, goal_pitch)
            if not low <= yaw <= high:
                return {"head_z": max(low, min(0., high))}
            return {"head_y": goal_pitch}

        current_low, current_high = yaw_range(pitch, pitch)
        if not current_low <= yaw <= current_high:
            return {"head_z": max(current_low, min(0., current_high))}

        pitch_error = y - .5
        yaw_error = .5 - x
        goal_pitch = pitch
        if abs(pitch_error) > .04:
            increment = max(-4., min(4., pitch_error * 20))
            goal_pitch = max(pitch_low + margin, min(pitch + increment, pitch_high - margin))

        # Either axis can arrive first. Keep the whole yaw range safe during the pitch move.
        low, high = yaw_range(pitch, goal_pitch)
        goal_yaw = yaw + max(-6., min(6., yaw_error * 35)) if abs(yaw_error) > .04 else yaw
        goal_yaw = max(low, min(goal_yaw, high))
        target = {}
        if low <= yaw <= high and abs(goal_pitch - pitch) >= .2:
            target["head_y"] = goal_pitch
        if abs(goal_yaw - yaw) >= .2 or not low <= yaw <= high:
            target["head_z"] = goal_yaw
        if target:
            self.validate_transition(current, target)
        return target

    def validate_transition(self,current,target):
        self.validate_pose(target)
        if not self.envelope or not {"head_y","head_z"}.intersection(target):
            return
        if not {"head_y","head_z"}.issubset(current):
            raise MotionRejected("Head feedback required before motion")
        y0,z0 = current["head_y"],current["head_z"]
        y1,z1 = target.get("head_y",y0),target.get("head_z",z0)
        path = [(y0, z0), (y1, z1)]
        for pitch, _ in self.envelope:
            if min(y0, y1) < pitch < max(y0, y1):
                path.append((pitch, z0 + (z1 - z0) * (pitch - y0) / (y1 - y0)))
        low, high = self.limits["head_z"]
        for pitch, yaw in path:
            if not (low <= yaw <= high and abs(yaw) <= self.head_yaw_limit(pitch)):
                raise MotionRejected("Coupled head limit would be crossed")


class RobotController:
    def __init__(self,profile=None,led_port=None,post=lambda e:None,motion_factory=None):
        self.profile = MotionProfile(profile) if profile else None
        self.led_port,self.post,self.motion_factory = led_port,post,motion_factory
        self.lock = threading.RLock()
        self.closing = threading.Event()
        self.halted = False
        self.fault = False
        self.pose = dict(NEUTRAL)
        self.measured = {}
        self.measured_at = 0.
        self.arm_available = not self.profile
        self.arm_enabled = not self.profile
        self.arm_elbows = tuple(ARM_GROUPS) if not self.profile else ()
        self.arm_tested = self.arm_elbows
        self.arm_revision = 0
        self.arm_request = None
        self.arm_stroke = None
        self.arm_position = {}
        self.arm_measured_at = 0.
        self.state = "connecting" if self.profile else "simulated"
        self.led_state = "connecting" if led_port else "simulated"
        self.motion = None
        self.pending = None
        self.focus = None
        self.commanded_joints = set()
        self.emotion = "neutral"
        self.speaking = False
        self.last_led = None
        self.thread = threading.Thread(target=self.run,name="robot-output-owner",daemon=True)
        self.thread.start()

    def gesture(self,name,*,with_arm=False):
        with self.lock:
            gestures = self.profile.gestures if self.profile else SIM_GESTURES
            if self.halted or self.fault:
                return False
            head_queued = name in gestures
            if head_queued:
                self.pending = list(gestures[name])
            arm_queued = with_arm and self.arm_gesture(name)
            return head_queued or arm_queued

    def arm_gesture(self, name):
        with self.lock:
            if self.halted or self.fault or not self.arm_enabled or not self.arm_tested or name not in ARM_PRIORITY:
                return False
            if self.arm_request is not None:
                pending = self.arm_request[1]
                if pending == "test" or ARM_PRIORITY[name] < ARM_PRIORITY[pending]:
                    return False
            self.arm_request = (self.arm_revision, name)
            return True

    def set_arm_enabled(self, enabled):
        with self.lock:
            if enabled and (not self.arm_available or self.halted or self.fault):
                return False
            self.arm_enabled = enabled
            self.arm_tested = self.arm_elbows if self.profile is None else ()
            self.arm_revision += 1
            self.arm_request = (self.arm_revision, "test") if enabled else None
            return True

    def look(self, x, y, observed_at=None):
        with self.lock:
            if not self.halted:
                self.focus = (max(0., min(1., x)), max(0., min(1., y)),
                              time.monotonic() if observed_at is None else observed_at)

    def clear_focus(self):
        with self.lock:
            self.focus = None

    def move_pose(self,pose,duration=1.):
        if not math.isfinite(duration) or not .2<=duration<=10:
            raise ValueError("Invalid movement duration")
        if self.profile:
            self.profile.validate_pose(pose)
        elif not pose or not set(pose).issubset(NEUTRAL) or not all(math.isfinite(v) and -180<=v<=180 for v in pose.values()):
            raise ValueError("Invalid simulated pose")
        with self.lock:
            if self.halted or self.fault:
                return False
            self.pending=[(duration,dict(pose))]
            return True

    def set_emotion(self,preset,speaking=False):
        if preset not in PRESETS:
            raise ValueError("Unknown LED preset")
        with self.lock:
            self.emotion,self.speaking = preset,speaking

    def stop(self):
        with self.lock:
            self.halted = True
            self.pending = self.focus = None
            self.cancel_arm_gesture()
            self.speaking = False
            self.emotion = "neutral"

    def cancel_arm_gesture(self):
        with self.lock:
            self.arm_revision += 1
            self.arm_request = None
            if self.profile and not self.arm_tested:
                self.arm_enabled = False

    def resume(self):
        with self.lock:
            if not self.fault:
                self.halted = False

    def snapshot(self):
        with self.lock:
            pose = dict(self.measured if self.motion is not None else self.pose)
            if self.motion is not None and time.monotonic()-self.arm_measured_at < 1.:
                pose.update(self.arm_position)
            return {"pose":pose,
                    "measured_at":self.measured_at,"state":self.state,"halted":self.halted,
                    "emotion":self.last_led or self.emotion,"led":self.led_state,
                    "physical":self.motion is not None,"joints":tuple(pose) if self.motion is not None else (),
                    "arm_available":self.arm_available and not self.fault,
                    "arm_enabled":self.arm_enabled and not self.fault}

    def arm_is_current(self, revision):
        with self.lock:
            return (self.arm_enabled and self.arm_revision == revision and
                    not (self.halted or self.fault or self.closing.is_set()))

    def read_arm(self, elbow):
        limits = self.profile.arm_limits[elbow]
        pose = self.motion.getAngles(limits)
        validate_arm_pose(pose, limits)
        return pose[elbow]

    def arm_origins(self, testing):
        if self.motion is None:
            return {elbow: self.pose[elbow] for elbow in self.arm_elbows}
        origins = {}
        rejected = []
        for elbow in self.arm_elbows if testing else self.arm_tested:
            try:
                angle = self.read_arm(elbow)
                if angle - self.profile.arm_limits[elbow][elbow][0] < 8:
                    raise ValueError("Elbow is too close to the upper position: " + elbow)
                origins[elbow] = angle
            except ValueError as error:
                rejected.append(str(error))
        if not origins:
            raise ValueError(" / ".join(rejected) or "No elbow feedback")
        if testing and rejected:
            self.post(("arm_partial", " / ".join(rejected)))
        return origins

    def measure_arms(self, stroke, elbows):
        measured, rejected = {}, []
        for elbow in tuple(elbows):
            try:
                measured[elbow] = self.read_arm(elbow)
            except ArmPoseError as error:
                if elbow in stroke.moved:
                    self.motion.holdArm(elbow)
                    stroke.moved.remove(elbow)
                for frame in stroke.frames:
                    frame.pop(elbow, None)
                with self.lock:
                    self.arm_tested = tuple(joint for joint in self.arm_tested if joint != elbow)
                rejected.append(str(error))
        if rejected:
            detail = " / ".join(rejected)
            if not measured:
                raise ArmPoseError(detail)
            self.post(("arm_partial", detail))
        with self.lock:
            self.arm_position, self.arm_measured_at = measured, time.monotonic()
        return measured

    def cancel_arm(self):
        stroke, self.arm_stroke = self.arm_stroke, None
        if stroke and self.motion is not None:
            errors = []
            for elbow in sorted(stroke.moved):
                try:
                    self.motion.holdArm(elbow)
                except Exception as error:
                    errors.append(str(error))
            with self.lock:
                self.arm_position = {}
            if errors:
                raise RuntimeError(" / ".join(errors))

    def start_arm_beat(self, stroke, initial):
        target = stroke.frames[stroke.index]
        speed = min(self.profile.max_speed, ARM_MAX_SPEED) if self.profile else ARM_MAX_SPEED
        distance = max(abs(target[elbow]-initial[elbow]) for elbow in target)
        stroke.initial = initial
        stroke.duration = max(.45, distance/(1000 * speed) + .3)
        if self.motion is not None:
            for elbow, angle in target.items():
                if not self.arm_is_current(stroke.revision):
                    break
                if abs(angle-initial[elbow]) > .5:
                    stroke.moved.add(elbow)
                    self.motion.setAngle(elbow,angle,speed)
        stroke.started = time.monotonic()

    def step_arm(self, now, request):
        stroke = self.arm_stroke
        if stroke is not None and not self.arm_is_current(stroke.revision):
            self.cancel_arm()
            stroke = None
        if stroke is None:
            if request is None or not self.arm_is_current(request[0]):
                return
            revision, name = request
            origins = self.arm_origins(name == "test")
            limits = self.profile.arm_limits if self.profile else {}
            frames = gesture_frames(name, origins, limits)
            # Keep the support targets from the trial across successive gestures.
            if name == "test" and hasattr(self.motion, "prepareArm"):
                for elbow in frames[0]:
                    if not self.arm_is_current(revision):
                        return
                    origins[elbow] = self.motion.prepareArm(elbow)
                frames = gesture_frames(name, origins, limits)
            if self.arm_is_current(revision):
                self.arm_stroke = ArmStroke(revision, frames, origins, testing=name == "test")
                self.start_arm_beat(self.arm_stroke, origins)
            return

        target = stroke.frames[stroke.index]
        elapsed = now - stroke.started
        measured = target
        if self.motion is None:
            progress = max(0., min(1., elapsed / stroke.duration))
            for elbow, goal in target.items():
                start = stroke.initial[elbow]
                self.pose[elbow] = start + progress * (goal-start)
        elif elapsed >= stroke.duration or now - self.arm_measured_at >= .2:
            measured = self.measure_arms(stroke, target)
        if elapsed < stroke.duration:
            return
        if any(abs(measured[elbow]-goal) > 2. for elbow, goal in target.items()):
            if elapsed < stroke.duration + 1.5:
                return
            raise RuntimeError("Elbow did not reach the gesture position")
        stroke.index += 1
        if stroke.index == len(stroke.frames):
            if stroke.testing:
                with self.lock:
                    if self.arm_is_current(stroke.revision):
                        self.arm_tested = tuple(target)
            self.arm_stroke = None
        elif self.arm_is_current(stroke.revision):
            self.start_arm_beat(stroke, measured)

    def read_angles(self):
        names = list(self.profile.limits)
        if hasattr(self.motion,"getAngles"):
            values = self.motion.getAngles(names)
        else:
            values = {key:self.motion.getAngle(key) for key in names}
        if set(values) != set(names):
            raise ValueError("Incomplete motor feedback")
        return {key:float(value) for key,value in values.items()}

    def command_pose(self, target, speeds):
        for joint, angle in target.items():
            if self.halted or self.closing.is_set():
                break
            self.commanded_joints.add(joint)
            self.motion.setAngle(joint, float(angle), speeds[joint])

    def hold_pose(self):
        if not self.commanded_joints:
            return
        joints = sorted(self.commanded_joints)
        self.commanded_joints.clear()
        if hasattr(self.motion, "holdPosition"):
            errors = []
            for joint in joints:
                try:
                    self.motion.holdPosition(joint)
                except Exception as error:
                    errors.append(f"{joint}: {error}")
            if errors:
                raise RuntimeError(" / ".join(errors))
        else:
            current = self.read_angles()
            for joint in joints:
                if self.profile.limits[joint][0] <= current[joint] <= self.profile.limits[joint][1]:
                    self.motion.setAngle(joint, current[joint], self.profile.speed)

    def run(self):
        serial_port = None
        last_read = last_focus = last_led_time = 0.
        last_observation = None
        motion_rejection = None
        led_ready_at = 0.
        playing = None
        try:
            if self.profile:
                try:
                    if self.motion_factory is not None:
                        self.motion = self.motion_factory(motorConfig=str(self.profile.motor_config))
                    elif self.profile.driver == "pypot-process":
                        from .hardware import DriverMotion
                        self.motion = DriverMotion(self.profile)
                    else:
                        from nicomotion.Motion import Motion
                        self.motion = Motion(motorConfig=str(self.profile.motor_config))
                    names = set(self.motion.getJointNames())
                    if not set(self.profile.limits).issubset(names):
                        raise ValueError("Approved joints absent from robot")
                    self.measured = self.read_angles()
                    self.measured_at = time.monotonic()
                    if not all(math.isfinite(v) for v in self.measured.values()):
                        raise ValueError("Invalid motor feedback")
                    self.pose.update(self.measured)
                    self.arm_elbows = tuple(elbow for elbow, limits in self.profile.arm_limits.items() if set(limits).issubset(names))
                    self.arm_available = bool(self.arm_elbows)
                    self.state = "connected"
                    self.post(("robot_ready",dict(self.measured)))
                except Exception as error:
                    self.fault = self.halted = True; self.state = "fault"
                    self.post(("robot_error",str(error)))
            if self.led_port:
                try:
                    import serial
                    serial_port = serial.Serial(self.led_port,9600,timeout=.1,write_timeout=.2)
                    led_ready_at = time.monotonic()+1.
                    self.led_state = "connected"
                    self.post(("led_ready",self.led_port))
                except Exception as error:
                    self.led_state = "fault"
                    self.post(("led_error",str(error)))
            while not self.closing.wait(.04):
                now = time.monotonic()
                try:
                    with self.lock:
                        arm_request = None
                        if self.arm_stroke is None:
                            arm_request, self.arm_request = self.arm_request, None
                    try:
                        self.step_arm(now, arm_request)
                    except Exception as error:
                        with self.lock:
                            self.arm_enabled = False
                            self.arm_tested = ()
                            self.arm_request = None
                            self.arm_position = {}
                            self.arm_revision += 1
                        try:
                            self.cancel_arm()
                        except Exception as hold_error:
                            self.fault = self.halted = True
                            self.state = "fault"
                            self.post(("robot_error", str(hold_error)))
                        self.post(("arm_error", str(error)))
                    # Native SDK/serial calls are never made while holding the UI lock.
                    if self.motion is not None and not self.fault and now-last_read > .2:
                        measured = self.read_angles()
                        if not all(math.isfinite(v) for v in measured.values()):
                            raise ValueError("Motor feedback is not finite")
                        with self.lock:
                            self.measured,self.measured_at = measured,now
                        last_read = now
                    with self.lock:
                        halted,focus = self.halted,self.focus
                        pending,self.pending = self.pending,None
                    if halted:
                        playing = None
                        if not self.fault:
                            self.hold_pose()
                    else:
                        if pending is not None:
                            playing = (now,pending,0,dict(self.pose))
                        if playing:
                            start,rows,index,base = playing
                            at,target = rows[index]
                            if self.motion is not None:
                                if base is not None:
                                    self.profile.validate_transition(self.measured,target)
                                    duration = max(.1,at-(rows[index-1][0] if index else 0))
                                    degrees_per_second = 1000 if self.profile.driver == "pypot-process" else 1260
                                    speeds = {key: abs(value-self.measured[key])/(degrees_per_second*duration)
                                              for key, value in target.items()}
                                    if any(speed>self.profile.max_speed for speed in speeds.values()):
                                        raise MotionRejected("Gesture timing exceeds approved speed")
                                    speeds = {key: min(self.profile.max_speed, max(.001, speed))
                                              for key, speed in speeds.items()}
                                    self.command_pose(target, speeds)
                                    if motion_rejection:
                                        motion_rejection = None
                                        self.post(("motion_ready",))
                                    playing = (start,rows,index,None)
                            else:
                                previous_at = rows[index-1][0] if index else 0
                                alpha = min(1.,max(0.,(now-start-previous_at)/max(.01,at-previous_at)))
                                for key,value in target.items():
                                    self.pose[key] = base.get(key,0)+(value-base.get(key,0))*alpha
                            if now-start >= at:
                                self.pose.update(target)
                                index += 1
                                playing = (start,rows,index,dict(self.pose)) if index<len(rows) else None
                        elif (focus and 0 <= now-focus[2] < 1.5 and
                              focus[2] != last_observation and now-last_focus > .5):
                            x, y, last_observation = focus
                            last_focus = now
                            if self.profile and self.profile.allow_gaze and self.profile.envelope:
                                current = self.read_angles()
                                target = self.profile.gaze_pose(current, x, y)
                                self.command_pose(target, dict.fromkeys(target, self.profile.speed))
                                if motion_rejection:
                                    motion_rejection = None
                                    self.post(("motion_ready",))
                            elif not self.profile:
                                self.pose.update(head_z=(.5-x)*35, head_y=(y-.5)*20)
                    preset = ("surprise" if int(now*5)%2 else "neutral") if self.speaking else self.emotion
                    if preset != self.last_led and now-last_led_time >= .15 and now >= led_ready_at:
                        if serial_port:
                            try:
                                serial_port.write(preset.encode("utf-8"))
                            except Exception as error:
                                serial_port.close(); serial_port = None
                                self.led_state = "fault"
                                self.post(("led_error",str(error)))
                        self.last_led,last_led_time = preset,now
                except MotionRejected as error:
                    playing = None
                    if motion_rejection is None:
                        motion_rejection = str(error)
                        self.post(("motion_rejected", motion_rejection))
                except Exception as error:
                    with self.lock:
                        self.fault = self.halted = True; self.state = "fault"
                        self.pending = None
                    self.post(("robot_error",str(error)))
        finally:
            try:
                self.cancel_arm()
            except Exception as error:
                self.post(("arm_error", str(error)))
            finally:
                try:
                    if not self.fault:
                        self.hold_pose()
                except Exception as error:
                    self.post(("robot_error", str(error)))
                if serial_port:
                    serial_port.close()
                if self.motion is not None and hasattr(self.motion,"close"):
                    self.motion.close()

    def close(self):
        self.stop()
        self.closing.set()
        self.thread.join(timeout=3.)
        return not self.thread.is_alive()

