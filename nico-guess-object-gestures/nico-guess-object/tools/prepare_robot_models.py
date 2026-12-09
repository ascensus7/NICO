"""One-time local preparation. Runtime never downloads models or imports YOLO/torch."""
import argparse
import hashlib
import json
from pathlib import Path
from nico_game.paths import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--whisper",choices=["base","small"],default="small")
    parser.add_argument("--skip-detector",action="store_true")
    parser.add_argument("--skip-speech",action="store_true")
    args = parser.parse_args()
    directory = ROOT/"assets/robot"
    directory.mkdir(parents=True,exist_ok=True)
    if not args.skip_detector:
        import urllib.request
        weights = directory/"yolo11n.pt"
        url = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt"
        if not weights.is_file():
            urllib.request.urlretrieve(url,weights)
        output = directory/"yolo11n.onnx"
        if not output.is_file():
            from ultralytics import YOLO
            YOLO(str(weights)).export(format="onnx",imgsz=640,opset=17,simplify=False,dynamic=False,device="cpu")
        (directory/"detector-provenance.json").write_text(json.dumps({"source":url,"license":"AGPL-3.0 / Ultralytics terms",
            "format":"YOLO11 COCO ONNX, 640, opset17, no NMS","sha256":hashlib.sha256(output.read_bytes()).hexdigest()},indent=2),encoding="utf-8")
        print("Detector ready:",output,flush=True)
    if not args.skip_speech:
        from huggingface_hub import snapshot_download
        repo = "Systran/faster-whisper-"+args.whisper
        path = directory/("whisper-"+args.whisper)
        snapshot_download(repo_id=repo,local_dir=str(path))
        print("Offline speech ready:",path,flush=True)


if __name__ == "__main__":
    main()
