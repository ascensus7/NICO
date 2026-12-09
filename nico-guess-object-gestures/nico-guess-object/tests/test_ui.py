import os
import time
import unittest
from argparse import Namespace
from unittest.mock import MagicMock, patch
import tkinter as tk
from nico_game.app import Application,ROOT,load_config
from nico_game.catalog import Catalog
from nico_game.engine import State


@unittest.skipUnless(os.environ.get("NICO_UI_TESTS") == "1","Set NICO_UI_TESTS=1 in a desktop session")
class WindowTests(unittest.TestCase):
    def test_hardware_error_survives_views_model_ready_and_language_change(self):
        args = Namespace(mode="nico",no_audio=True,voice=False,language=None,camera=None,object=None,
                         robot_profile=ROOT/"missing-profile.json",thriss_root=ROOT/"missing-thriss")
        root = tk.Tk(); root.withdraw()
        app = Application(root,Catalog.load(ROOT/"catalog/objects.json"),load_config(ROOT/"configs/app.json",args),args,load_models=False)
        try:
            self.assertEqual(app.hardware_errors,{"robot_error","bridge_error"})
            self.assertIsNone(getattr(app.robot,"motion",None))
            app.show("setup")
            app.handle(("model_ready",object()))
            self.assertIn(app.t("bridge_error"),app.hardware_status.get())
            app.language_var.set("en"); app.change_language()
            self.assertIn("Could not connect THRISS",app.hardware_status.get())
            self.assertIn("Robot interface reported",app.hardware_status.get())
        finally:
            root.update_idletasks()
            app.close()

    def test_box_selection_new_snapshot_stale_scan_and_inline_confirmation(self):
        args = Namespace(mode="demo",no_audio=True,language=None,camera=None,object="mug",robot_profile=None,thriss_root=None)
        root = tk.Tk(); root.attributes("-alpha",0)
        with patch.object(tk,"Toplevel",side_effect=AssertionError("Secondary window forbidden")):
            app = Application(root,Catalog.load(ROOT/"catalog/objects.json"),load_config(ROOT/"configs/app.json",args),args)
            try:
                root.update()
                snapshot = app.selection.snapshot
                app.render_canvas(app.camera_canvas,snapshot.image,snapshot.detections)
                scale,ox,oy = app.camera_transform
                d = snapshot.detections[2]
                x1,y1,x2,y2 = d.box
                app.click_box(Namespace(x=ox+(x1+x2)*scale/2,y=oy+(y1+y2)*scale/2))
                self.assertEqual(app.selection.selected_id,d.id)
                app.make_demo()
                self.assertIsNone(app.selection.selected_id)
                newer = app.selection.snapshot
                app.handle(("scene_ready",app.camera_generation-1,snapshot,1))
                self.assertIs(app.selection.snapshot,newer)
                app.mode_box.current(1); app.rounds_var.set("1")
                app.start_session()
                for _ in range(10): root.update(); time.sleep(.02)
                self.assertEqual(app.engine.state,State.WAITING_ANSWER)
                root.geometry("980x680")
                longest = max((h for card in app.catalog.cards.values() for lang in ("sk","en")
                               for level in ("easy","normal","hard") for h in card.hints_for(lang,level)),key=len)
                app.clue.set(longest)
                root.update()
                for widget in (app.entry,app.answer_button,app.game_bottom):
                    self.assertTrue(widget.winfo_ismapped())
                self.assertLessEqual(app.game_bottom.winfo_y()+app.game_bottom.winfo_height(),app.views["game"].winfo_height())
                answer = app.catalog.cards[app.engine.object_id].answers["sk"][0]
                listener = MagicMock()
                listener.poll.side_effect = [[("listener_ready",)], [("heard",1,answer,"sk")]]
                with patch("nico_game.ui.OfflineListener", return_value=listener):
                    app.voice_button.invoke()
                    app.poll_voice(time.monotonic())
                    listener.set_context.assert_called_once_with(("game", app.engine.round_id), "sk", True)
                    app.poll_voice(time.monotonic())
                listener.stop.assert_called_once()
                root.update()
                self.assertTrue(app.confirm_frame.winfo_ismapped())
                self.assertTrue(app.game_bottom.winfo_ismapped())
                self.assertLessEqual(app.confirm_frame.winfo_y()+app.confirm_frame.winfo_height(),app.views["game"].winfo_height())
                self.assertEqual(app.engine.attempts,0)
                app.confirm_voice()
                for _ in range(10): root.update(); time.sleep(.02)
                self.assertEqual(app.engine.state,State.WON)
            finally:
                app.close()

    def test_one_window_memory_language_scores_and_hidden_answers(self):
        args = Namespace(mode="demo",no_audio=True,voice=True,language=None,camera=None,object="mug",robot_profile=None,thriss_root=None)
        root = tk.Tk()
        root.withdraw()
        def until(predicate,seconds=5):
            end = time.monotonic()+seconds
            while time.monotonic()<end:
                root.update()
                if predicate(): return
                time.sleep(.01)
            self.fail("UI operation timed out")
        with patch.object(tk,"Toplevel",side_effect=AssertionError("Secondary window forbidden")):
            app = Application(root,Catalog.load(ROOT/"catalog/objects.json"),load_config(ROOT/"configs/app.json",args),args)
            try:
                app.tree.selection_set(app.selection.snapshot.detections[1].id)
                root.update()
                app.rounds_var.set("5")
                app.difficulty_var.set("hard")
                app.start_session()
                self.assertEqual(app.phase,"study")
                app.study_deadline = time.monotonic()-1
                until(lambda:app.engine.state == State.WAITING_ANSWER)
                self.assertEqual(app.phase,"game")
                self.assertEqual(app.engine.max_attempts,2)
                self.assertFalse(app.views["setup"].winfo_ismapped())
                target = app.engine.object_id
                deadline = app.engine.deadline
                app.language_var.set("en"); app.change_language()
                self.assertEqual(app.engine.object_id,target)
                self.assertEqual(app.engine.deadline,deadline)
                self.assertIn("What is it?",app.clue.get())
                for round_index in range(5):
                    app.answer(app.catalog.cards[app.engine.object_id].answers["en"][0])
                    until(lambda:app.engine.state == State.WON)
                    self.assertEqual(len(app.session.results),round_index+1)
                    app.advance()
                    if round_index<4:
                        app.study_deadline = time.monotonic()-1
                        until(lambda:app.engine.state == State.WAITING_ANSWER)
                self.assertEqual(app.phase,"summary")
                self.assertGreater(app.session.score,0)
                self.assertEqual(len(app.summary_table.get_children()),5)
                for frame in app.views.values():
                    self.assertIs(frame.winfo_toplevel(),root)
                app.language_var.set("sk"); app.change_language()
                self.assertIn("Skóre",app.summary_text.get())
                app.back_to_setup()
                self.assertEqual(app.phase,"setup")
            finally:
                app.close()
