import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_config(path, args):
    config = json.loads(path.read_text(encoding="utf-8"))
    for key, fallback in {"clip_directory":"../../THRISS/project", "detector_directory":"../assets/grounding-dino-tiny", "checkpoint":"../artifacts/model_state.pt"}.items():
        config[key] = (path.parent / config.get(key, fallback)).resolve()
    for key in ("language", "backend"):
        if getattr(args,key,None):
            config[key] = getattr(args,key)
    if getattr(args,"camera",None) is not None:
        value = str(args.camera)
        config["camera"] = int(value) if value.isdigit() else value
    if getattr(args,"checkpoint",None):
        config["checkpoint"] = args.checkpoint.resolve()
    return config


def load_robot_config(config,args):
    config = dict(config)
    for path in (ROOT/"configs/robot.json",getattr(args,"robot_config",None)):
        if path and Path(path).is_file():
            path = Path(path).resolve()
            values = json.loads(path.read_text(encoding="utf-8"))
            for key in ("fast_model","whisper_model","motor_profile","clip_directory","detector_directory"):
                if values.get(key):
                    values[key] = (path.parent/values[key]).resolve()
            config.update(values)
    for key in ("language","camera"):
        if getattr(args,key,None) is not None:
            config[key] = getattr(args,key)
    if getattr(args,"robot_profile",None):
        config["motor_profile"] = args.robot_profile.resolve()
    if getattr(args,"no_listen",False): config["microphone_enabled"] = False
    if getattr(args,"no_extended",False): config["extended_detection"] = False
    return config
