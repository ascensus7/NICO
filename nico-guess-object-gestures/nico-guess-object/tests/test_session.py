import unittest
from pathlib import Path
from nico_game.session import GameSession, RULES
from nico_game.scene import Detection
from nico_game.catalog import Catalog
from nico_game.engine import RoundEngine,State
from nico_game.i18n import TEXT,tr

ROOT = Path(__file__).resolve().parents[1]


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.pool = [Detection(str(i),key,.9,(i*30,0,i*30+20,20)) for i,key in enumerate(["mug","mug","phone","book"])]

    def test_first_instance_and_no_immediate_class_repetition(self):
        game = GameSession(self.pool,10,"hard","memory",first_id="1",seed=7)
        previous = None
        for i in range(10):
            d = game.next()
            if i == 0:
                self.assertEqual(d.id,"1")
            self.assertNotEqual(previous,d.class_id)
            previous = d.class_id
            self.assertIsNone(game.next())
            game.record(str(i),True)
        self.assertTrue(game.complete)
        self.assertIsNone(game.next())

    def test_score_penalties_and_single_record_per_round(self):
        game = GameSession(self.pool,5,"normal","classic",seed=1)
        game.next()
        a = game.record("r1",True,elapsed=6)
        self.assertIsNone(game.record("r1",True))
        game.next()
        b = game.record("r2",True,wrong=1,extra_hints=1,elapsed=6)
        self.assertEqual(a["points"]-b["points"],55)
        game.next()
        self.assertEqual(game.record("r3",False)["points"],0)
        self.assertEqual(game.score,a["points"]+b["points"])

    def test_insufficient_scene_is_rejected(self):
        with self.assertRaises(ValueError):
            GameSession(self.pool[:2],5,mode="classic")
        with self.assertRaises(ValueError):
            GameSession(self.pool[:3],5,mode="memory")
        self.assertIsNotNone(GameSession(self.pool[:1],1,mode="classic").next())

    def test_difficulty_changes_actual_rules(self):
        self.assertGreater(RULES["easy"].attempts,RULES["hard"].attempts)
        self.assertGreater(RULES["easy"].study_seconds,RULES["hard"].study_seconds)
        self.assertLess(RULES["easy"].base_points,RULES["hard"].base_points)

    def test_memory_has_five_seconds_between_rounds_on_each_difficulty(self):
        for difficulty in RULES:
            with self.subTest(difficulty=difficulty):
                game = GameSession(self.pool, 2, difficulty, "memory")
                self.assertEqual(game.study_seconds, RULES[difficulty].study_seconds)
                game.next()
                game.record("r1", True)
                self.assertEqual(game.study_seconds, 5)


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.load(ROOT / "catalog/objects.json")

    def test_live_switch_preserves_target_attempts_and_deadline(self):
        e = RoundEngine(self.catalog)
        e.start(0); e.accepted("mug",e.round_id,0)
        e.speech_done(e.round_id,e.action_id,1)
        e.answer("telefon",e.round_id,2)
        e.speech_done(e.round_id,e.action_id,3)
        deadline = e.deadline
        rid = e.round_id
        e.set_language("en",4)
        self.assertEqual((e.object_id,e.round_id,e.attempts,e.deadline),("mug",rid,1,deadline))
        self.assertEqual(e.hint_text(),self.catalog.cards["mug"].hints_for("en")[1]+" What is it?")
        e.answer("cup",rid,5)
        self.assertEqual(e.after_speech,State.WON)

    def test_switch_during_speech_invalidates_old_completion(self):
        e = RoundEngine(self.catalog)
        e.start(0); e.accepted("mug",e.round_id,0)
        old = e.action_id
        e.set_language("en",1)
        self.assertNotEqual(old,e.action_id)
        self.assertEqual(e.speech_done(e.round_id,old,2),[])
        self.assertEqual(e.state,State.SPEAKING)

    def test_every_ui_key_has_both_languages(self):
        for key,values in TEXT.items():
            self.assertEqual(len(values),2,key)
            self.assertTrue(all(values),key)

    def test_catalog_long_hints_in_both_languages(self):
        self.assertEqual(len(self.catalog.cards),24)
        for card in self.catalog.cards.values():
            for lang in ("sk","en"):
                for level in RULES:
                    for hint in card.hints_for(lang,level):
                        self.assertGreaterEqual(len(hint.split()),18,(card.id,lang,level))
                        self.assertGreaterEqual(hint.count("."),2)

    def test_hard_attempt_limit(self):
        e = RoundEngine(self.catalog,difficulty="hard")
        e.configure(max_attempts=2)
        e.start(0); e.accepted("mug",e.round_id,0)
        for i in range(2):
            e.speech_done(e.round_id,e.action_id,i+1)
            e.answer("telefon",e.round_id,i+1)
        self.assertEqual(e.after_speech,State.LOST)
