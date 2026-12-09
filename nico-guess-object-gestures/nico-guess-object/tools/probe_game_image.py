"""Real-image inference -> instance selection -> five UI rounds, no fixture boxes.

Keyboard answers and shortened study waits are scripted for software validation.
This does not test a physical camera, human play, or the robot's speakers/motors.
"""
import argparse
from argparse import Namespace
from dataclasses import asdict
import json
import time
import tkinter as tk
import cv2
from nico_game.app import Application,ROOT,load_config
from nico_game.catalog import Catalog
from nico_game.engine import State
from nico_game.scene import GroundingDetector,SceneSnapshot


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image",required=True)
    args = parser.parse_args()
    options = Namespace(mode="simulator",no_audio=True,voice=False,language=None,camera=None,
                        object=None,robot_profile=None,thriss_root=ROOT.parent/"THRISS")
    catalog = Catalog.load(ROOT/"catalog/objects.json")
    config = load_config(ROOT/"configs/app.json",options)
    image = cv2.imread(args.image)
    if image is None:
        raise FileNotFoundError(args.image)
    detector = GroundingDetector(config["detector_directory"],catalog,clip_directory=config["clip_directory"])
    detected = detector.detect(image,900)
    assert len({d.class_id for d in detected}) >= 3,"Image needs three detected classes for memory mode"
    root = tk.Tk(); root.withdraw()
    app = Application(root,catalog,config,options,load_models=False)
    def until(predicate):
        deadline = time.monotonic()+5
        while time.monotonic()<deadline:
            root.update()
            if predicate():
                return
            time.sleep(.01)
        raise AssertionError("UI timed out")
    try:
        app.model = detector
        app.accept_scene(SceneSnapshot(900,image,time.monotonic(),detected))
        app.tree.selection_set(detected[0].id)
        root.update()
        assert app.selection.selected_id == detected[0].id
        app.rounds_var.set("5")
        app.start_session()
        for number in range(5):
            assert app.phase == "study"
            app.study_deadline = time.monotonic()-1  # exercise transition without sleeping 50 seconds
            until(lambda:app.engine.state == State.WAITING_ANSWER)
            assert app.phase == "game" and not app.views["setup"].winfo_ismapped()
            if number == 0:
                assert app.session.current.id == detected[0].id
                wrong = next(card for key,card in catalog.cards.items() if key != app.engine.object_id)
                app.answer(wrong.answers[app.language][0])
                until(lambda:app.engine.state == State.WAITING_ANSWER)
                assert app.engine.wrong_answers == 1 and app.engine.attempts == 1
                app.answer("repeat")
                until(lambda:app.engine.state == State.WAITING_ANSWER)
                assert app.engine.attempts == 1
                app.answer("next")
                until(lambda:app.engine.state == State.WAITING_ANSWER)
                assert app.engine.extra_hints == 1 and app.engine.attempts == 2
            target,deadline = app.engine.object_id,app.engine.deadline
            app.language_var.set("en" if number%2 == 0 else "sk"); app.change_language()
            assert (app.engine.object_id,app.engine.deadline) == (target,deadline)
            app.answer(catalog.cards[target].answers[app.language][0])
            until(lambda:app.engine.state == State.WON)
            app.advance()
        assert app.phase == "summary" and len(app.session.results) == 5
        assert app.session.score == 695,"One wrong answer and one extra hint must subtract 55 points"
        classes = [row["object_id"] for row in app.session.results]
        assert all(a != b for a,b in zip(classes,classes[1:]))
        report = {"scope":"Real-photo inference plus scripted UI play; separate from physical camera testing",
                  "image":args.image,"detections":[asdict(d) for d in detected],
                  "rounds":app.session.results,"score":app.session.score,"languages":["sk","en"],
                  "urdf_simulation":True,"physical_nico":False,"audio":False}
        (ROOT/"artifacts/game-image-probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print("PASS: real-photo detections -> selected instance -> memory -> five rounds -> summary",flush=True)
    finally:
        root.update_idletasks()
        app.close()


if __name__ == "__main__":
    main()
