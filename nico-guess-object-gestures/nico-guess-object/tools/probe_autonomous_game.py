"""Real-photo detection + real offline ASR files + automatic UI game (not a robot trial)."""
from argparse import Namespace,ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import cv2
from faster_whisper import WhisperModel
from nico_game.app import ROOT,load_config
from nico_game.paths import load_robot_config
from nico_game.catalog import Catalog
from nico_game.engine import State
from nico_game.fast_detector import FastDetector
from nico_game.live_scene import SceneTracker
from nico_game.robot_ui import RobotApplication
from nico_game.skeleton import SkeletonModel
from nico_game.vision import Frame
from nico_game.vision import ClipRecognizer
from nico_game.listening import language_prompt
from nico_game.speech import find_espeak,espeak_data_options


def main():
    parser=ArgumentParser();parser.add_argument("--image",type=Path,required=True);args=parser.parse_args()
    catalog=Catalog.load(ROOT/"catalog/objects.json")
    detector=FastDetector(ROOT/"assets/robot/yolo11n.onnx",catalog)
    detector.verifier=ClipRecognizer(ROOT.parent/"THRISS/project",catalog)
    image=cv2.imread(str(args.image))
    if image is None:raise FileNotFoundError(args.image)
    tracker=SceneTracker()
    observations=[]
    for i in range(3):
        observed=detector.observe(image,i)
        observations=tracker.update(observed.detections,time.monotonic())
    assert len({d.class_id for d in observations})>=3,"Photo must produce three distinct recognized objects"
    model=WhisperModel(str(ROOT/"assets/robot/whisper-small"),device="cpu",compute_type="int8",cpu_threads=2,local_files_only=True)
    options=Namespace(mode="simulator",no_audio=True,no_listen=True,language="en",camera=None,
                      robot_profile=None,thriss_root=ROOT.parent/"THRISS",robot_config=None,no_extended=True)
    config=load_robot_config(load_config(ROOT/"configs/app.json",options),options)
    root=tk.Tk();root.attributes("-alpha",0)
    app=RobotApplication(root,catalog,config,options,start_services=False)
    app.skeleton.model=SkeletonModel(ROOT.parent/"THRISS/project/nico_upper_ukba.urdf")
    app.scene=dict(frame=Frame(image,1,time.monotonic()),detections=observations,people=(),status="camera_live",
                   detector="model_ready",dark=False,seconds=observed.seconds,generation=1)
    root.update()
    report={"scope":"Real photo, eSpeak-generated ASR files, scripted shortened study waits; no physical NICO/microphone",
            "image":str(args.image),"detections":[asdict(d) for d in observations],"voice":[]}
    def until(predicate,timeout=45):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            root.update()
            if predicate():return
            time.sleep(.01)
        raise AssertionError("Timed out: "+app.phase+" "+app.engine.state.value+" "+app.status.get())
    try:
        with tempfile.TemporaryDirectory() as directory:
            def transcribe(text,language):
                out=queue.Queue()
                wave=Path(directory)/"utterance.wav"
                executable=find_espeak()
                subprocess.run([executable,*espeak_data_options(executable),"-v",language,"-b","1","-s","145","-w",str(wave),"--stdin"],
                               input=text.encode("utf-8"),check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                def work():
                    try:
                        segments,_=model.transcribe(str(wave),language=language,beam_size=3,vad_filter=True,
                                                   initial_prompt=language_prompt(language,app.phase=="game"),condition_on_previous_text=False)
                        out.put(" ".join(s.text.strip() for s in segments))
                    except Exception as error:out.put(error)
                threading.Thread(target=work,daemon=True).start()
                until(lambda:not out.empty())
                recognized=out.get()
                if isinstance(recognized,Exception):raise recognized
                report["voice"].append({"language":language,"synthesized":text,"recognized":recognized})
                print(json.dumps(report["voice"][-1],ensure_ascii=True),flush=True)
                (ROOT/"artifacts/autonomous-game-probe.json").write_text(json.dumps(dict(report,passed=False),indent=2),encoding="utf-8")
                return recognized
            app.heard(transcribe("Nico, let's play.","en"))
            assert app.phase=="study","Voice start did not enter memory mode"
            for number in range(5):
                app.study_deadline=time.monotonic()-1
                until(lambda:app.engine.state==State.WAITING_ANSWER)
                assert not app.views["observe"].winfo_ismapped()
                language="en" if number%2==0 else "sk"
                app.language_var.set(language);app.change_language()
                # Respect the same post-TTS drain window as the microphone process.
                until(lambda:time.monotonic()>=app.listen_after)
                card=catalog.cards[app.engine.object_id]
                name=card.names[language]
                variants=[("It is a " if language=="en" else "Je to ")+name+".",name+".",
                          ("My answer is " if language=="en" else "Myslím, že je to ")+name+"."]
                for text in variants:
                    until(lambda:time.monotonic()>=app.listen_after and not app.speaking)
                    recognized=transcribe(text,language)
                    app.heard(recognized)
                    until(lambda:not app.speaking)
                    if app.engine.state==State.WON:break
                assert app.engine.state==State.WON,"ASR did not recognize the target after clarification variants"
                app.advance_at=time.monotonic()-1
                until(lambda:app.phase==("study" if number<4 else "summary"))
            assert len(app.session.results)==5
            assert all(row["won"] for row in app.session.results)
            report.update(score=app.session.score,rounds=app.session.results,passed=True,
                          one_window=True,physical_nico_tested=False,microphone_tested=False)
            (ROOT/"artifacts/autonomous-game-probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
            print("PASS real detections -> offline voice start -> five spoken guesses SK/EN -> automatic result",flush=True)
    finally:
        root.update_idletasks();app.close()


if __name__=="__main__": main()
