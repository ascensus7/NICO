"""Private JSON-line driver process. Compatible with the robot's Python 3.8.

Uses the installed pypot driver without modifying its files or motor EEPROM.
Only volatile speed, goal position and torque-enable registers are written.
"""
import contextlib
import json
import math
import sys

if __package__:
    from .arm import ARM_GROUPS, ARM_MAX_SPEED, ARM_MAX_TRAVEL, ELBOW, validate_arm_pose
else:
    from arm import ARM_GROUPS, ARM_MAX_SPEED, ARM_MAX_TRAVEL, ELBOW, validate_arm_pose


class DynamixelMotion:
    def __init__(self, profile, io_factory=None):
        self.profile = profile
        with open(profile['motor_config'], encoding='utf-8') as stream:
            self.config = json.load(stream)
        self.motors = self.config['motors']
        self.allowed = profile['limits']
        self.max_speed = float(profile['max_speed'])
        self.arm_limits = {}
        if io_factory is None:
            from pypot.dynamixel import DxlIO
            io_factory = DxlIO
        self.io = io_factory(profile['motor_port'], baudrate=profile.get('baudrate', 1000000), timeout=.1)
        try:
            ids = [self.motors[name]['id'] for name in self.allowed]
            if set(self.io.scan(ids)) != set(ids):
                raise RuntimeError('Configured motors did not answer on ' + profile['motor_port'])
            for name in self.allowed:
                if self.motors[name]['type'] not in ('MX-64', 'MX-106', 'MX-28', 'AX-12', 'AX-18'):
                    raise ValueError('Unsupported controlled motor: ' + name)
            for elbow, (field, names) in ARM_GROUPS.items():
                limits = self.find_arm(profile.get(field, {}), names)
                if limits:
                    self.arm_limits[elbow] = limits
        except Exception:
            self.io.close()
            raise

    def find_arm(self, limits, names):
        if set(limits) != set(names) or set(limits).intersection(self.getJointNames()):
            return {}
        motors = [self.motors.get(name, {}) for name in limits]
        if any(motor.get('type') != 'MX-64' for motor in motors):
            return {}
        ids = [motor['id'] for motor in motors]
        if len(set(ids)) != len(ids) or set(ids).intersection(self.motors[name]['id'] for name in self.getJointNames()):
            return {}
        try:
            if set(self.io.scan(ids)) == set(ids):
                return limits
        except Exception as error:
            print('Arm unavailable: ' + str(error), file=sys.stderr)
        return {}

    def getJointNames(self):
        return [*self.allowed, *(joint for limits in self.arm_limits.values() for joint in limits)]

    def getAngles(self, names):
        if not set(names).issubset(self.getJointNames()):
            raise ValueError('Unconfigured joint requested')
        raw = self.io.get_present_position([self.motors[name]['id'] for name in names])
        if len(raw) != len(names):
            raise RuntimeError('Incomplete motor feedback')
        result = {}
        for name, value in zip(names, raw):
            motor = self.motors[name]
            sign = 1 if motor['orientation'] == 'direct' else -1
            angle = sign * float(value) - motor['offset']
            if not math.isfinite(angle):
                raise RuntimeError('Invalid motor feedback')
            result[name] = angle
        return result

    def getAngle(self, name):
        return self.getAngles([name])[name]

    def setAngle(self, name, angle, speed):
        if not math.isfinite(angle) or not math.isfinite(speed):
            raise ValueError('Invalid motor command')
        max_speed = self.max_speed
        if name in self.arm_limits:
            limits = self.arm_limits[name]
            starting = self.getAngles(list(limits))
            validate_arm_pose(starting, limits)
            if abs(angle - starting[name]) > ARM_MAX_TRAVEL:
                raise ValueError('Elbow travel exceeds the gesture limit')
            low, high = limits[name]
            max_speed = min(max_speed, ARM_MAX_SPEED)
        elif name in self.allowed:
            low, high = self.allowed[name]
        else:
            raise ValueError('Unconfigured motor command')
        if not low <= angle <= high or not 0 < speed <= max_speed:
            raise ValueError('Motor command outside configured limits')
        self.write_position(name, angle, speed)

    def prepareArm(self, name):
        """Hold the support joints at their measured angles before moving an elbow."""
        if name not in self.arm_limits:
            raise ValueError('Arm is unavailable')
        limits = self.arm_limits[name]
        pose = self.getAngles(list(limits))
        validate_arm_pose(pose, limits)
        if pose[name] - limits[name][0] < 8:
            raise ValueError('Elbow is too close to the upper position: ' + name)
        positions = dict(self.checked_goal(joint, angle) for joint, angle in pose.items()
                         if joint != name)
        speed = min(float(self.profile['speed']), ARM_MAX_SPEED)
        self.io.set_moving_speed(dict.fromkeys(positions, max(1., 1000. * speed)))
        self.io.set_goal_position(positions)
        self.io.enable_torque(list(positions))
        return pose[name]

    def holdPosition(self, name):
        if name not in self.allowed:
            raise ValueError('Unconfigured motor command')
        self.write_position(name, self.getAngle(name), float(self.profile['speed']), enable_torque=False)

    def holdArm(self, name=ELBOW):
        if name not in self.arm_limits:
            raise ValueError('Arm is unavailable')
        speed = min(self.max_speed, ARM_MAX_SPEED)
        self.write_position(name, self.getAngle(name), speed, enable_torque=False)

    def checked_goal(self, name, angle):
        motor = self.motors[name]
        sign = 1 if motor['orientation'] == 'direct' else -1
        raw = sign * (angle + motor['offset'])
        if not min(motor['angle_limit']) <= raw <= max(motor['angle_limit']):
            raise ValueError('Command outside original motor calibration')
        # Read existing limits; never change the motor's stored configuration.
        limits = self.io.get_angle_limit([motor['id']])[0]
        if not min(limits) <= raw <= max(limits):
            raise ValueError('Command outside actual device limits')
        return motor['id'], raw

    def write_position(self, name, angle, speed, *, enable_torque=True):
        ident, raw = self.checked_goal(name, angle)
        self.io.set_moving_speed({ident: max(1., 1000. * speed)})
        self.io.set_goal_position({ident: raw})
        if enable_torque:
            self.io.enable_torque([ident])

    def close(self):
        self.io.close()


def serve(profile_path, source=None, output=None, factory=DynamixelMotion):
    source, output = source or sys.stdin, output or sys.stdout
    motion = None
    try:
        with open(profile_path, encoding='utf-8') as stream:
            profile = json.load(stream)
        from pathlib import Path
        profile['motor_config'] = str((Path(profile_path).resolve().parent / profile['motor_config']).resolve())
        if profile.get('approved') is not True:
            raise ValueError('Motor profile is disabled')
        with contextlib.redirect_stdout(sys.stderr):
            motion = factory(profile)
        output.write(json.dumps({'ready': True, 'joints': motion.getJointNames()}) + '\n')
        output.flush()
        for line in source:
            request = json.loads(line)
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    method = request['method']
                    if method == 'getAngles':
                        value = motion.getAngles(request['args'][0])
                    elif method == 'setAngle':
                        value = motion.setAngle(*request['args'])
                    elif method == 'prepareArm':
                        value = motion.prepareArm(*request['args'])
                    elif method == 'holdArm':
                        value = motion.holdArm(*request['args'])
                    elif method == 'holdPosition':
                        value = motion.holdPosition(*request['args'])
                    elif method == 'close':
                        break
                    else:
                        raise ValueError('Unsupported hardware operation')
                reply = {'id': request['id'], 'result': value}
            except Exception as error:
                reply = {'id': request['id'], 'error': str(error)}
            output.write(json.dumps(reply) + '\n')
            output.flush()
    except Exception as error:
        output.write(json.dumps({'error': str(error)}) + '\n')
        output.flush()
        return 1
    finally:
        if motion is not None:
            motion.close()
    return 0


if __name__ == '__main__':
    sys.exit(serve(sys.argv[1]))
