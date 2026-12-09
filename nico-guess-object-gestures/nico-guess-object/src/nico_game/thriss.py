"""Use the actual THRISS agentspace, without importing its motor-starting main."""
from collections import deque
import importlib.util
from pathlib import Path
import sys
import time


class ThrissBridge:
    def __init__(self, root):
        self.root = Path(root).resolve()
        file = self.root / "project/agentspace.py"
        if not file.is_file():
            raise FileNotFoundError(file)
        existing = sys.modules.get("agentspace")
        if existing is not None and Path(existing.__file__).resolve() != file:
            raise ValueError("Another agentspace module is already loaded")
        if existing is None:
            spec = importlib.util.spec_from_file_location("agentspace",file)
            existing = importlib.util.module_from_spec(spec)
            sys.modules["agentspace"] = existing
            spec.loader.exec_module(existing)
        self.space = existing.space
        self.last_frame = 0
        self.seen_commands = deque(maxlen=128)

    def publish(self,key,value):
        self.space(validity=2.0)["nicoGuess."+key] = value

    def frame(self,image):
        now = time.monotonic()
        if now-self.last_frame >= 0.1:
            self.last_frame = now
            self.space(validity=0.5)["nicoGuess.frame"] = image

    def answer(self,round_id):
        value = self.space["nicoGuess.answer"]
        if not isinstance(value,dict) or value.get("round_id") != round_id or not isinstance(value.get("text"),str):
            return None
        command_id = value.get("id")
        if not isinstance(command_id,str) or not command_id or command_id in self.seen_commands:
            return None
        self.seen_commands.append(command_id)
        return value["text"]
