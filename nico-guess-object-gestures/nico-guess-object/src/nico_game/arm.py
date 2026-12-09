"""Elbow choreography and feedback checks shared by the game and driver."""
import math


ELBOW = "r_elbow_y"
LEFT_ELBOW = "l_elbow_y"
RIGHT_ARM_JOINTS = ("r_shoulder_z", "r_shoulder_y", "r_arm_x", ELBOW)
ARM_GROUPS = {
    ELBOW: ("right_arm_limits", RIGHT_ARM_JOINTS),
    LEFT_ELBOW: ("left_arm_limits", ("l_shoulder_z", "l_shoulder_y", "l_arm_x", LEFT_ELBOW)),
}
ARM_GESTURES = {
    "test": ({ELBOW: 10, LEFT_ELBOW: 10}, {}),
    "invite": ({LEFT_ELBOW: 11}, {}),
    "greet": ({ELBOW: 20}, {ELBOW: 7}, {ELBOW: 20}, {}),
    "ready": ({LEFT_ELBOW: 12}, {}),
    "encourage": ({ELBOW: 10}, {}, {LEFT_ELBOW: 9}, {}),
    "farewell": ({ELBOW: 13}, {ELBOW: 5}, {}),
    "success": ({ELBOW: 22, LEFT_ELBOW: 22}, {}),
}
ARM_MAX_SPEED = .015
ARM_MAX_TRAVEL = 24
ARM_PRIORITY = {"ready": 0, "invite": 0, "encourage": 1, "greet": 2, "farewell": 2, "success": 3}


def gesture_frames(name, origins, limits):
    beats = []
    fallback = next(iter(origins))
    for beat in ARM_GESTURES[name]:
        active = {}
        for elbow, lift in beat.items():
            joint = elbow if elbow in origins else fallback
            active[joint] = max(active.get(joint, 0), lift)
        beats.append(active)
    participants = {elbow for beat in beats for elbow in beat}
    frames = []
    for beat in beats:
        targets = {}
        for joint, original in origins.items():
            if joint in participants:
                low = limits[joint][joint][0] if limits else original - ARM_MAX_TRAVEL
                targets[joint] = max(low + 1, original - beat.get(joint, 0))
        frames.append(targets)
    return frames


class ArmPoseError(ValueError):
    """Valid feedback shows an arm is outside its movement range."""


def validate_arm_pose(pose, limits):
    for joint, (low, high) in limits.items():
        angle = pose.get(joint)
        if angle is None or not math.isfinite(angle):
            raise ValueError(f"No valid arm feedback for {joint}")
        if not low <= angle <= high:
            raise ArmPoseError(f"{joint}: {angle:.2f}°; allowed range {low:g}° to {high:g}°")
