import unittest
from pathlib import Path
from nico_game.catalog import Catalog
from nico_game.scene import Detection, SceneSnapshot, SceneSelection, clean_detections, class_for_label
from nico_game.engine import RoundEngine, State

ROOT = Path(__file__).resolve().parents[1]


class SceneTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.load(ROOT / "catalog/objects.json")
        self.first = Detection("1:0", "mug", 0.8, (10, 10, 80, 80))
        self.second = Detection("1:1", "mug", 0.7, (110, 10, 180, 80))
        self.selection = SceneSelection(max_age=60)
        self.selection.update(SceneSnapshot(1, None, 10, (self.first, self.second)))

    def test_two_instances_of_same_class_remain_separate(self):
        rows = [("mug", 0.8, self.first.box), ("mug", 0.7, self.second.box)]
        detections = clean_detections(rows, self.catalog, 200, 100, 1)
        self.assertEqual(len(detections), 2)
        self.assertNotEqual(detections[0].id, detections[1].id)

    def test_specific_instance_selected_by_click(self):
        selected = self.selection.select_at(150, 40, 11)
        self.assertEqual(selected.id, self.second.id)
        self.assertEqual(self.selection.current(11), self.second)

    def test_click_outside_all_boxes_keeps_selection(self):
        self.selection.select(self.first.id, 11)
        self.assertIsNone(self.selection.select_at(90, 90, 11))
        self.assertEqual(self.selection.current(11), self.first)

    def test_updated_snapshot_invalidates_selection_and_old_ids(self):
        self.selection.select(self.first.id, 11)
        self.selection.update(SceneSnapshot(2, None, 12, (Detection("2:0", "phone", 0.8, (0, 0, 90, 90)),)))
        self.assertIsNone(self.selection.current(12))
        with self.assertRaises(ValueError):
            self.selection.select(self.first.id, 12)

    def test_stale_and_future_snapshots_cannot_be_selected(self):
        for now in (9, 71):
            with self.assertRaises(ValueError):
                self.selection.select(self.first.id, now)
            self.assertIsNone(self.selection.current(now))

    def test_duplicate_boxes_and_ambiguous_labels_rejected(self):
        rows = [("mug", 0.8, (0, 0, 80, 80)), ("mug", 0.7, (1, 1, 80, 80)),
                ("mug bottle", 0.9, (110, 10, 180, 80)), ("elephant", 0.9, (0, 0, 200, 90))]
        self.assertEqual(len(clean_detections(rows, self.catalog, 200, 100, 1)), 1)

    def test_invalid_boxes_and_scores_do_not_become_choices(self):
        rows = [("mug", float("nan"), (0, 0, 80, 80)), ("mug", 0.9, (0, 0, float("inf"), 80)),
                ("mug", 0.9, (0, 0, 2, 2)), ("mug", 0.3, (0, 0, 80, 80)),
                ("mug", 1.2, (0, 0, 80, 80))]
        self.assertEqual(clean_detections(rows, self.catalog, 200, 100, 1), ())

    def test_all_visual_prompt_names_map_to_game_classes(self):
        for card in self.catalog.cards.values():
            self.assertEqual(class_for_label(card.visual_name, self.catalog), card.id)

    def test_selected_class_is_frozen_in_round(self):
        chosen = self.selection.select(self.second.id, 11)
        game = RoundEngine(self.catalog)
        game.start(11)
        game.accepted(chosen.class_id, game.round_id, 11)
        self.selection.clear()
        self.assertEqual(game.object_id, "mug")
        self.assertEqual(game.accepted("phone", game.round_id, 11.1), [])


class DifficultyTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.load(ROOT / "catalog/objects.json")

    def test_all_cards_have_three_distinct_hint_sets_in_both_languages(self):
        for card in self.catalog.cards.values():
            for language in ("sk", "en"):
                sets = [tuple(card.hints_for(language, level)) for level in ("easy", "normal", "hard")]
                self.assertEqual(len(set(sets)), 3, card.id)
                self.assertTrue(all(len(hints) == 4 for hints in sets))

    def test_difficulty_selects_actual_text_and_question(self):
        for level in ("easy", "normal", "hard"):
            game = RoundEngine(self.catalog, difficulty=level)
            game.start(0)
            effects = game.accepted("mug", game.round_id, 0)
            self.assertEqual(effects[0].value, self.catalog.cards["mug"].hints_for("sk", level)[0] + " Čo je to?")

    def test_settings_locked_and_repeat_keeps_current_level(self):
        game = RoundEngine(self.catalog, difficulty="hard")
        game.start(0)
        game.accepted("mug", game.round_id, 0)
        with self.assertRaises(ValueError):
            game.configure(difficulty="easy")
        first = game.hint_text()
        game.speech_done(game.round_id, game.action_id, 1)
        self.assertEqual(game.answer("repeat", game.round_id, 1.1)[0].value, first)
        self.assertEqual(game.attempts, 0)
        game.cancel()
        game.configure(difficulty="easy", answer_timeout=90)
        self.assertEqual((game.difficulty, game.answer_timeout), ("easy", 90))

    def test_answer_deadline_uses_selected_timeout(self):
        game = RoundEngine(self.catalog)
        game.configure(answer_timeout=60)
        game.start(0)
        game.accepted("mug", game.round_id, 0)
        game.speech_done(game.round_id, game.action_id, 1)
        self.assertEqual(game.deadline, 61)
        game.tick(40)
        self.assertFalse(game.reminded)
