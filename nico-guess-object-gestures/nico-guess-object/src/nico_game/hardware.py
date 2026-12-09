"""Bounded adapter to an existing robot driver environment, owned by this game."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading


class DriverMotion:
    def __init__(self, profile):
        self.profile = profile
        self.responses = queue.Queue()
        self.sequence = 0
        self.lock = threading.Lock()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1')
        env.pop('PYTHONPATH', None)
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        self.process = subprocess.Popen(
            [str(profile.driver_python), '-B', str(Path(__file__).with_name('hardware_worker.py')), str(profile.path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8', env=env, **options)
        threading.Thread(target=self._read, daemon=True).start()
        try:
            ready = self._response(15)
            if ready.get('error') or not ready.get('ready'):
                raise RuntimeError(ready.get('error', 'Robot driver failed to start'))
            self.joints = ready['joints']
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                self.responses.put(json.loads(line))
        except Exception as error:
            self.responses.put({'error': 'Driver protocol error: ' + str(error)})
        finally:
            self.responses.put({'error': 'Robot driver process stopped'})

    def _response(self, timeout=2):
        try:
            response = self.responses.get(timeout=timeout)
        except queue.Empty:
            self.process.kill()
            raise TimeoutError('Robot driver did not respond; connection stopped')
        return response

    def _call(self, method, *args):
        with self.lock:
            self.sequence += 1
            if self.process.poll() is not None:
                raise RuntimeError('Robot driver is not running')
            request = {'id': self.sequence, 'method': method, 'args': args}
            self.process.stdin.write(json.dumps(request) + '\n')
            self.process.stdin.flush()
            response = self._response()
            if response.get('error'):
                raise RuntimeError(response['error'])
            if response.get('id') != self.sequence:
                raise RuntimeError('Unexpected robot driver response')
            return response['result']

    def getJointNames(self):
        return list(self.joints)

    def getAngles(self, names):
        return self._call('getAngles', list(names))

    def getAngle(self, name):
        return self.getAngles([name])[name]

    def setAngle(self, name, angle, speed):
        return self._call('setAngle', name, angle, speed)

    def prepareArm(self, name):
        return self._call('prepareArm', name)

    def holdPosition(self, name):
        return self._call('holdPosition', name)

    def holdArm(self, name):
        return self._call('holdArm', name)

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.write(json.dumps({'id': 0, 'method': 'close', 'args': []}) + '\n')
                self.process.stdin.flush()
                self.process.wait(timeout=.5)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(timeout=.5)
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()
