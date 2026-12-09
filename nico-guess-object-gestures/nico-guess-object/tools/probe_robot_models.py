"""Real image/ASR diagnostics; synthesized speech is explicitly identified."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import cv2
import numpy as np
from nico_game.autonomy import intent
from nico_game.catalog import Catalog
from nico_game.fast_detector import FastDetector
from nico_game.paths import ROOT
from nico_game.speech import find_espeak,espeak_data_options


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--dataset",type=Path,required=True)
    parser.add_argument("--skip-asr",action="store_true")
    parser.add_argument("--whisper",choices=["base","small"],default="small")
    args=parser.parse_args()
    catalog=Catalog.load(ROOT/"catalog/objects.json")
    start=time.monotonic()
    detector=FastDetector(ROOT/"assets/robot/yolo11n.onnx",catalog)
    detector.warmup()
    from nico_game.vision import ClipRecognizer
    detector.verifier=ClipRecognizer(ROOT.parent/"THRISS/project",catalog)
    report={"scope":"Real photos; generated speech separately labeled, no physical NICO test",
            "load_and_warmup_seconds":time.monotonic()-start,"images":[],"speech":[]}
    names=[r["image"] for r in json.loads((ROOT/"artifacts/catalog-image-smoke.json").read_text())["images"]]
    for i,name in enumerate(names):
        image=cv2.imread(str(args.dataset/"images/train2017"/name))
        observed=detector.observe(image,i)
        row={"image":name,"seconds":observed.seconds,"detections":[asdict(d) for d in observed.detections],"people":len(observed.people)}
        report["images"].append(row)
        print(name,round(observed.seconds,3),[d.class_id for d in observed.detections],flush=True)
    report["median_inference_seconds"]=statistics.median(row["seconds"] for row in report["images"])
    report["max_inference_seconds"]=max(row["seconds"] for row in report["images"])
    unknown=cv2.imread(str(ROOT.parent/"THRISS/5-dino/sample.jpg"))
    report["lemon_mixed_scene"]=[asdict(d) for d in detector.detect(unknown)]
    if not args.skip_asr:
        from faster_whisper import WhisperModel
        from nico_game.listening import language_prompt
        model=WhisperModel(str(ROOT/("assets/robot/whisper-"+args.whisper)),device="cpu",compute_type="int8",cpu_threads=2,local_files_only=True)
        cases=[("en","Nico, let's play.","start"),("en","Repeat please.","repeat"),("en","Stop.","stop"),
               ("sk","Niko, poďme hrať.","start"),("sk","Zopakuj prosím.","repeat"),("sk","Zastav.","stop")]
        with tempfile.TemporaryDirectory() as directory:
            for i,(lang,text,wanted) in enumerate(cases):
                wave=Path(directory)/(str(i)+".wav")
                executable=find_espeak()
                subprocess.run([executable,*espeak_data_options(executable),"-v",lang,"-b","1","-s","145","-w",str(wave),"--stdin"],
                               input=text.encode("utf-8"),check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                start=time.monotonic()
                segments,_=model.transcribe(str(wave),language=lang,beam_size=3,vad_filter=True,condition_on_previous_text=False,
                                            initial_prompt=language_prompt(lang))
                result=" ".join(s.text.strip() for s in segments)
                row={"source":"eSpeak synthesized command, not human microphone speech","language":lang,"spoken":text,
                     "recognized":result,"expected_intent":wanted,"actual_intent":intent(result),
                     "passed":intent(result)==wanted,"seconds":time.monotonic()-start}
                report["speech"].append(row)
                print(json.dumps(row,ensure_ascii=True),flush=True)
    report["whisper_model"]=args.whisper
    out=ROOT/"artifacts/robot-model-probe.json"
    out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print("Report:",out,flush=True)


if __name__=="__main__": main()
