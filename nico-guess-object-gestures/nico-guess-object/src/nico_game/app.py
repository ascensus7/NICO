"""CLI kept separate from the one-window application."""
import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from .catalog import Catalog
from .engine import RoundEngine
from .gate import Prediction, StabilityGate
from .paths import ROOT, load_config,load_robot_config
from .ui import Application


def replay(catalog,config,input_path):
    engine = RoundEngine(catalog,config["language"])
    gate = StabilityGate(catalog.cards,**config["gate"])
    now = 0.0
    for line in input_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        now = float(event.get("time",now+0.1))
        name = event["event"]
        rid = event.get("round_id",engine.round_id)
        if name == "start":
            gate.reset()
            effects = engine.start(now)
        elif name == "prediction":
            winner = gate.push(Prediction(**event["prediction"]),now)
            effects = engine.accepted(winner,rid,now) if winner else []
        elif name == "accepted":
            effects = engine.accepted(event["object_id"],rid,now)
        elif name == "answer":
            effects = engine.answer(event["text"],rid,now)
        elif name == "tick":
            effects = engine.tick(now)
        elif name == "cancel":
            effects = engine.cancel()
        elif name == "stop":
            effects = engine.stop()
        else:
            raise ValueError(name)
        for effect in effects:
            print(json.dumps(asdict(effect),ensure_ascii=True))
            if effect.kind == "speak":
                engine.speech_done(effect.round_id,effect.action_id,now)
    print(json.dumps({"final_state":engine.state.value,"attempts":engine.attempts}))
    return 0


@contextmanager
def windows_robot_instance():
    if sys.platform != "win32":
        yield True
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, r"Local\NicoGuessObjectHardware")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(handle)


def main():
    parser = argparse.ArgumentParser(description="NICO Guess the Object — one window")
    parser.add_argument("--mode",choices=["laptop","nico","simulator","demo","replay"],default="laptop")
    parser.add_argument("--config",type=Path,default=ROOT / "configs/app.json")
    parser.add_argument("--camera",help="Explicit OpenCV index, /dev/video path or stream URL")
    parser.add_argument("--language",choices=["sk","en"])
    parser.add_argument("--thriss-root",type=Path)
    parser.add_argument("--robot-profile",type=Path)
    parser.add_argument("--robot-config",type=Path,default=ROOT/"configs/robot.local.json")
    parser.add_argument("--manual",action="store_true",help="Legacy snapshot/manual interface")
    parser.add_argument("--no-listen",action="store_true",help="Disable offline microphone listener")
    parser.add_argument("--no-extended",action="store_true",help="Run only the fast 19-class COCO detector")
    parser.add_argument("--no-audio",action="store_true")
    parser.add_argument("--voice",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--object",default="mug",help="First fixture class in explicit DEMO mode")
    parser.add_argument("--input",type=Path)
    parser.add_argument("--host",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--selection",choices=["scene","auto"],default="scene",help=argparse.SUPPRESS)
    parser.add_argument("--backend",choices=["clip","mobilenet"],help=argparse.SUPPRESS)
    parser.add_argument("--checkpoint",type=Path,help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.backend == "mobilenet":
        parser.error("The v2 multi-object game uses Grounding DINO + CLIP. MobileNet training/evaluation remains in tools/train.py and tools/evaluate.py.")
    if args.robot_profile and args.mode != "nico":
        parser.error("--robot-profile requires --mode nico")
    config = load_config(args.config.resolve(),args)
    if args.thriss_root:
        config["clip_directory"] = args.thriss_root.resolve() / "project"
    catalog = Catalog.load(ROOT / "catalog/objects.json")
    if args.mode == "replay":
        if args.input is None:
            parser.error("--input is required")
        return replay(catalog,config,args.input)
    instance = windows_robot_instance() if args.mode == "nico" else nullcontext(True)
    with instance as available:
        if not available:
            print("NICO is already running in this Windows session.", flush=True)
            return 0
        return run_window(catalog, config, args)


def run_window(catalog, config, args):
    window = tk.Tk()
    try:
        if not args.manual and args.mode != "demo":
            from .robot_ui import RobotApplication
            config = load_robot_config(config,args)
            app = RobotApplication(window,catalog,config,args)
        else:
            robot_config = load_robot_config(config,args)
            config = dict(config, whisper_model=robot_config["whisper_model"],
                          microphone=robot_config.get("microphone"))
            app = Application(window,catalog,config,args)
        window.mainloop()
    except KeyboardInterrupt:
        if "app" in locals():
            app.close()
    except Exception:
        window.destroy()
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
