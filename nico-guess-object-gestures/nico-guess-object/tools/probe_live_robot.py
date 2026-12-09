"""Explicit local camera/microphone lifecycle trial, with motor creation disabled."""
from argparse import ArgumentParser,Namespace
import json
import time
import tkinter as tk
from nico_game.app import ROOT,load_config
from nico_game.paths import load_robot_config
from nico_game.catalog import Catalog
from nico_game.robot_ui import RobotApplication


def main():
    parser=ArgumentParser();parser.add_argument("--camera",default="0");args=parser.parse_args()
    options=Namespace(mode="laptop",no_audio=True,no_listen=False,language=None,camera=args.camera,
                      robot_profile=None,thriss_root=ROOT.parent/"THRISS",robot_config=None,no_extended=True)
    config=load_robot_config(load_config(ROOT/"configs/app.json",options),options)
    config["motor_profile"]=None;config["led_port"]=None;config["auto_invite"]=False
    root=tk.Tk();root.withdraw()
    app=RobotApplication(root,Catalog.load(ROOT/"catalog/objects.json"),config,options)
    def until(predicate,seconds=30):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            root.update()
            if predicate():return
            time.sleep(.01)
        raise AssertionError("Timed out: "+app.errors.get())
    try:
        until(lambda:app.sensor.first_frame_seconds is not None and app.sensor.last_inference>0 and app.listener_ready)
        report={"camera_source":args.camera,"first_frame_seconds":app.sensor.first_frame_seconds,
                "fast_load_seconds":app.sensor.model_seconds,"inference_seconds":app.sensor.inference_seconds,
                "microphone_opened_offline":app.listener_ready,"initial_objects":len(app.scene["detections"]),
                "physical_motors_created":app.robot.motion is not None,"physical_nico_tested":False}
        app.sensor.reconnect("999")
        until(lambda:app.sensor.status=="camera_error",15)
        app.sensor.reconnect(args.camera)
        until(lambda:app.sensor.snapshot()["frame"] is not None)
        report["invalid_source_and_reconnect"]=True
        until(lambda:app.sensor.model.lock.locked(),10)
        start=time.monotonic()
        app.sensor.stop()
        report["stop_during_real_inference_seconds"]=time.monotonic()-start
        until(lambda:not app.sensor.threads[0].is_alive(),5)
        for _ in range(30):root.update();time.sleep(.02)
        assert app.sensor.snapshot()["frame"] is None
        assert not app.sensor.snapshot()["detections"]
        report["late_result_discarded"]=True
        (ROOT/"artifacts/live-robot-probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,indent=2),flush=True)
    finally:app.close()


if __name__=="__main__":main()
