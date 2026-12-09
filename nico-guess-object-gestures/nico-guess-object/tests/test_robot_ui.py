"""UI fixtures explicitly test policy, not camera recognition accuracy."""
from argparse import Namespace
import os
import time
import tkinter as tk
from unittest.mock import MagicMock, patch
import unittest
import numpy as np
from nico_game.app import ROOT,load_config
from nico_game.paths import load_robot_config
from nico_game.catalog import Catalog
from nico_game.engine import State
from nico_game.scene import Detection
from nico_game.vision import Frame
from nico_game.robot_ui import RobotApplication
from nico_game.skeleton import SkeletonModel


class CameraZoomTests(unittest.TestCase):
    def test_zoom_crops_the_center_and_maps_clicks_to_full_frame(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        canvas = MagicMock()
        canvas.winfo_width.return_value = 640
        canvas.winfo_height.return_value = 480
        app = RobotApplication.__new__(RobotApplication)
        app.camera_canvases = [MagicMock(), canvas]
        app.camera_transforms = {}
        app.memory = SimpleNamespace(identifier=lambda class_id: class_id)
        app.tree = MagicMock()
        pixels = np.zeros((480, 640, 3), np.uint8)
        pixels[180:300, 240:400] = (0, 255, 0)
        with patch("PIL.ImageTk.PhotoImage", side_effect=lambda image: image):
            app.render_image(canvas, pixels, zoom=4)
        self.assertEqual(app.camera_transforms[1], (4., 0, 0, 240, 180, 640, 480))
        self.assertEqual(canvas._photo.getpixel((0, 0)), (0, 255, 0))
        detection = Detection("fixture", "mug", .9, (310, 230, 330, 250))
        app.scene = {"cameras": ({}, {"detections": (detection,)})}
        app.click_box(SimpleNamespace(x=320, y=240), index=1)
        self.assertEqual(app.selected_id, "mug")


@unittest.skipUnless(os.environ.get("NICO_UI_TESTS")=="1","Desktop required")
class AutonomousWindowTests(unittest.TestCase):
    def make(self, no_listen=True):
        root=tk.Tk();root.attributes("-alpha",0)
        args=Namespace(mode="simulator",no_audio=True,no_listen=no_listen,language=None,camera=None,
                       robot_profile=None,thriss_root=None,robot_config=None,no_extended=True)
        config=load_robot_config(load_config(ROOT/"configs/app.json",args),args)
        app=RobotApplication(root,Catalog.load(ROOT/"catalog/objects.json"),config,args,start_services=False)
        scene=dict(frame=Frame(np.zeros((480,640,3),np.uint8),1,time.monotonic()),
                   detections=tuple(Detection(f"fixture-{i}",key,.9,(20+140*i,100,130+140*i,350)) for i,key in enumerate(("mug","phone","book","bottle"))),
                   people=((0,0,100,400),),status="camera_live",detector="model_ready",dark=False,seconds=.1,generation=1)
        scene["memory_observations"] = ((scene["frame"], scene["detections"]),)
        app.scene=scene
        root.update()
        return root,app

    def pump(self,root,predicate,seconds=3):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            root.update()
            if predicate():return
            time.sleep(.01)
        self.fail("UI timed out")

    def test_voice_start_five_auto_rounds_language_pause_score_and_stop(self):
        with patch.object(tk,"Toplevel",side_effect=AssertionError("Extra window")):
            root,app=self.make()
            try:
                app.heard("yes")
                self.assertIsNone(app.session)
                with patch.object(app.robot,"gesture",wraps=app.robot.gesture) as start_motion:
                    app.heard("NICO, let's play")
                    start_motion.assert_any_call("greet",with_arm=True)
                self.assertEqual(app.phase,"study")
                app.study_deadline=time.monotonic()-1
                self.pump(root,lambda:app.engine.state==State.WAITING_ANSWER)
                self.assertFalse(app.views["observe"].winfo_ismapped())
                target=app.engine.object_id
                app.pause();self.pump(root,lambda:not app.speaking)
                self.assertIsNone(app.engine.deadline)
                app.resume();self.assertEqual(app.engine.object_id,target)
                app.language_var.set("en");app.change_language()
                for number in range(5):
                    if number:
                        app.study_deadline=time.monotonic()-1
                        self.pump(root,lambda:app.engine.state==State.WAITING_ANSWER)
                    with patch.object(app.robot,"gesture",wraps=app.robot.gesture) as answer_motion:
                        app.answer(app.catalog.cards[app.engine.object_id].answers["en"][0])
                        self.pump(root,lambda:app.engine.state==State.WON)
                        answer_motion.assert_any_call("success",with_arm=True)
                    app.advance_at=time.monotonic()-1
                    self.pump(root,lambda:app.phase==("study" if number<4 else "summary"))
                self.assertEqual(len(app.session.results),5)
                self.assertEqual(app.session.score,750)
                app.stop_robot();self.assertTrue(app.robot.halted)
                self.assertTrue(app.policy.paused)
                for view in app.views.values(): self.assertIs(view.winfo_toplevel(),root)
            finally: root.update_idletasks();app.close()

    def test_voice_button_submits_one_answer_with_automatic_listening_off(self):
        root,app=self.make(no_listen=False)
        try:
            app.config["microphone_enabled"] = False
            app.mode_var.set("classic")
            app.start_game()
            self.pump(root, lambda: str(app.voice_button["state"]) == "normal" and not app.speaking
                      and app.engine.state == State.WAITING_ANSWER and time.monotonic() >= app.listen_after)
            answer = "Myslím, že je to " + app.catalog.cards[app.engine.object_id].answers[app.language][0]
            listener = MagicMock()
            messages = []
            listener.poll.side_effect = lambda: [messages.pop(0)] if messages else []
            with patch("nico_game.robot_ui.OfflineListener", return_value=listener) as start:
                app.engine.deadline = time.monotonic() + 1
                app.voice_button.invoke()
                self.assertIsNone(app.engine.deadline)
                self.assertGreater(app.voice_deadline - time.monotonic(), 15)
                messages.append(("listener_ready",))
                self.pump(root, lambda: app.listener_ready)
                self.assertLessEqual(app.voice_deadline - time.monotonic(), 15)
                self.assertIsNone(app.engine.deadline)
                messages.append(("heard", 1, answer, app.language))
                self.pump(root, lambda: app.engine.state == State.WON and app.listener is None)
                start.assert_called_once()
            listener.stop.assert_called_once()
            self.assertEqual(len(app.session.results),1)
        finally:
            app.close()

    def test_audio_device_selectors_use_names_and_test_unsaved_microphone(self):
        root, app = self.make(no_listen=False)
        try:
            app.config["microphone_enabled"] = False
            names = ({0: "USB mic [Windows WASAPI]"}, ["USB speaker [Windows WASAPI]"])
            app.setting_vars["microphone"].set("0")
            with patch("nico_game.robot_ui.list_audio_devices", return_value=names):
                app.refresh_audio_devices()
            self.assertEqual(app.selected_audio("microphone"), names[0][0])
            self.assertIn(names[1][0], app.audio_boxes["speaker"]["values"])
            self.assertIsNone(app.selected_audio("speaker"))
            app.language_var.set("en")
            app.change_language()
            self.assertEqual(app.setting_vars["speaker"].get(), "System default")
            listener = MagicMock()
            listener.poll.side_effect = [[("listener_ready",)], [("heard", 1, "Hello", "en")]]
            with patch("nico_game.robot_ui.OfflineListener", return_value=listener) as start:
                app.test_microphone()
                self.pump(root, lambda: app.microphone_test is None)
            start.assert_called_once_with(app.config["whisper_model"], names[0][0])
            listener.stop.assert_called_once()
            self.assertEqual(app.microphone_status.get(), "Microphone heard: Hello")
        finally:
            app.close()

    def test_remembered_target_survives_removal_and_reset_cancels_round(self):
        root,app=self.make()
        try:
            app.mode_var.set("classic");app.start_game()
            self.pump(root,lambda:app.engine.state==State.WAITING_ANSWER)
            target=app.session.current
            app.scene=dict(app.scene,frame=None,detections=())
            app.target_missing_since=time.monotonic()-4
            self.pump(root,lambda:app.target_missing_since is None)
            self.assertFalse(app.policy.paused)
            self.assertEqual(app.session.current.id,target.id)
            self.assertIsNotNone(app.engine.deadline)
            self.assertEqual(len(app.camera_canvases),2)
            app.answer(app.catalog.cards[target.class_id].answers[app.language][0])
            self.pump(root,lambda:app.engine.state==State.WON)
            app.advance_at=None;app.advance()
            self.pump(root,lambda:app.engine.state==State.WAITING_ANSWER)
            self.assertEqual(app.session.started,2)
            app.reset_objects()
            self.assertIsNone(app.session)
            self.assertFalse(app.memory.objects)
            self.assertEqual(app.phase,"observe")
            self.assertIsNone(app.round_snapshot)
            self.assertEqual(app.game_data()["detections"],())
        finally:root.update_idletasks();app.close()

    def test_two_live_images_remain_visible_in_every_game_phase(self):
        root,app=self.make()
        try:
            first=np.full((480,640,3),(20,40,60),np.uint8)
            second=np.full((480,640,3),(80,100,120),np.uint8)
            base=dict(app.scene)
            app.scene=dict(base,cameras=(dict(base,frame=Frame(first,1,time.monotonic())),
                                         dict(base,frame=Frame(second,1,time.monotonic()))))
            app.start_game()
            self.assertEqual(app.phase,"study")
            app.begin_round()
            for phase in ("observe","study","game","summary"):
                app.show(phase);root.update_idletasks()
                app.render(time.monotonic())
                self.assertTrue(all(canvas.winfo_ismapped() for canvas in app.camera_canvases),phase)
                self.assertTrue(app.reset_memory_button.winfo_ismapped(),phase)
                for canvas,pixel in zip(app.camera_canvases,[(60,40,20),(120,100,80)]):
                    photo=canvas._photo._PhotoImage__photo
                    self.assertEqual(tuple(photo.get(photo.width()//2,photo.height()//2)),pixel)
            # Video refresh does not depend on recognizing or remembering any object.
            app.scene=dict(app.scene,cameras=tuple(dict(view,detections=()) for view in app.scene["cameras"]))
            app.render(time.monotonic())
            self.assertTrue(all(canvas._photo.width()>0 for canvas in app.camera_canvases))
        finally:root.update_idletasks();app.close()

    def test_real_urdf_renders_embedded_and_moves_with_head_pose(self):
        root,app=self.make()
        try:
            app.skeleton.model=SkeletonModel(app.config["clip_directory"]/"nico_upper_ukba.urdf")
            model=app.skeleton.model
            first=model.segments({"head_y":0,"head_z":0})
            second=model.segments({"head_y":-15,"head_z":10})
            self.assertGreater(len(first),20)
            self.assertTrue(any(not np.allclose(a[2],b[2]) for a,b in zip(first,second)))
            app.render(time.monotonic())
            self.assertGreater(len(app.skeleton_canvas.find_all()),100)
            self.assertIs(app.skeleton_canvas.winfo_toplevel(),root)
        finally: root.update_idletasks();app.close()
