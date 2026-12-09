import unittest
from pathlib import Path
from nico_game.catalog import Catalog, normalize
from nico_game.engine import RoundEngine, State, match_answer
from nico_game.gate import Prediction, StabilityGate

ROOT = Path(__file__).resolve().parents[1]


class GameTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog.load(ROOT / "catalog" / "objects.json")
        self.game = RoundEngine(self.catalog)
        self.now = 0

    def speak_done(self):
        self.now += 0.1
        self.game.speech_done(self.game.round_id, self.game.action_id, self.now)

    def start(self, object_id="mug"):
        self.game.start(self.now)
        self.game.accepted(object_id, self.game.round_id, self.now)
        self.speak_done()

    def answer(self, text):
        effects = self.game.answer(text, self.game.round_id, self.now)
        if self.game.state == State.SPEAKING:
            self.speak_done()
        return effects

    def test_all_cards_win_with_diacritics_and_aliases(self):
        for card in self.catalog.cards.values():
            for alias in card.answers["sk"]:
                with self.subTest(card=card.id, answer=alias):
                    self.game = RoundEngine(self.catalog)
                    self.start(card.id)
                    self.answer("Je to " + normalize(alias))
                    self.assertEqual(self.game.state, State.WON)

    def test_four_mistakes_reveal_after_four_distinct_hints(self):
        self.start()
        hints = [self.game.hint_index]
        for _ in range(3):
            self.answer("telefón")
            hints.append(self.game.hint_index)
            self.assertEqual(self.game.state, State.WAITING_ANSWER)
        effects = self.answer("telefón")
        self.assertEqual(hints, [0, 1, 2, 3])
        self.assertEqual(self.game.state, State.LOST)
        self.assertIn("hrnček", next(e.value for e in effects if e.kind == "speak"))

    def test_repeat_costs_no_attempt_and_next_costs_one(self):
        self.start()
        self.answer("repeat")
        self.assertEqual((self.game.attempts, self.game.hint_index), (0, 0))
        self.answer("ďalšia nápoveda")
        self.assertEqual((self.game.attempts, self.game.hint_index), (1, 1))

    def test_negative_multiple_and_empty_need_confirmation(self):
        self.start()
        for answer in ["nie je to hrnček", "hrnček alebo fľaša", "hrnček fľaša", "", "not a mug"]:
            self.answer(answer)
            self.assertEqual(self.game.attempts, 0)
            self.assertEqual(self.game.state, State.WAITING_ANSWER)

    def test_substring_is_not_a_correct_answer(self):
        self.assertEqual(match_answer("hrncek je na stole", ["hrnček"]), "wrong")

    def test_object_cannot_change_in_middle_of_round(self):
        self.start()
        self.assertEqual(self.game.accepted("phone", self.game.round_id, self.now), [])
        self.assertEqual(self.game.object_id, "mug")

    def test_late_answer_and_late_speech_are_discarded(self):
        self.start()
        old_round = self.game.round_id
        self.game.cancel()
        self.now += 1
        self.game.start(self.now)
        self.assertEqual(self.game.answer("hrnček", old_round, self.now), [])
        self.assertEqual(self.game.speech_done(old_round, "old", self.now), [])
        self.assertEqual(self.game.state, State.OBSERVING)

    def test_stale_speech_completion_in_same_round(self):
        self.start()
        self.game.answer("repeat", self.game.round_id, self.now)
        action = self.game.action_id
        self.assertEqual(self.game.speech_done(self.game.round_id, "obsolete", self.now), [])
        self.assertEqual(self.game.state, State.SPEAKING)
        self.game.speech_done(self.game.round_id, action, self.now)
        self.assertEqual(self.game.state, State.WAITING_ANSWER)

    def test_answers_do_not_arrive_while_robot_speaks(self):
        self.game.start(0)
        self.game.accepted("mug", self.game.round_id, 0.1)
        self.assertEqual(self.game.answer("hrnček", self.game.round_id, 0.2), [])
        self.assertEqual(self.game.attempts, 0)

    def test_unknown_timeout_costs_no_attempt(self):
        self.game.start(0)
        self.game.tick(10.1)
        self.assertEqual(self.game.state, State.IDLE)
        self.assertEqual(self.game.attempts, 0)
        self.assertIsNone(self.game.object_id)

    def test_accept_after_observation_deadline_is_rejected(self):
        self.game.start(0)
        self.game.accepted("mug", self.game.round_id, 11)
        self.assertIsNone(self.game.object_id)

    def test_answer_timeout_reminds_once_then_cancels(self):
        self.start()
        self.game.tick(31)
        self.assertEqual(self.game.state, State.WAITING_ANSWER)
        self.game.tick(62)
        self.assertEqual(self.game.state, State.CANCELLED)

    def test_give_up_reveals_without_another_guess(self):
        self.start()
        self.answer("vzdávam sa")
        self.assertEqual(self.game.state, State.LOST)
        self.assertEqual(self.game.attempts, 0)

    def test_twenty_consecutive_rounds(self):
        for _ in range(20):
            self.start()
            self.answer("hrnček")
            self.assertEqual(self.game.state, State.WON)
            self.now += 1

    def test_stop_in_every_state(self):
        for state in State:
            self.game.state = state
            effects = self.game.stop()
            self.assertEqual(self.game.state, State.STOPPED)
            self.assertEqual(effects[0].kind, "cancel_actions")
            self.assertEqual(self.game.start(0), [])

    def test_camera_failure_can_retry(self):
        self.game.start(0)
        self.game.error("Camera disconnected", self.game.round_id)
        self.assertEqual(self.game.state, State.ERROR)
        self.game.start(1)
        self.assertEqual(self.game.state, State.OBSERVING)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.gate = StabilityGate({"mug", "phone"})

    def prediction(self, i, cls="mug", score=0.95, margin=0.8, timestamp=None):
        return Prediction(cls, score, margin, i, i * 0.1 if timestamp is None else timestamp, 0.3)

    def test_six_of_eight_votes_accept(self):
        result = None
        for i, cls in enumerate(["phone", "mug", "mug", "mug", "phone", "mug", "mug", "mug"], 1):
            result = self.gate.push(self.prediction(i, cls), i * 0.1)
        self.assertEqual(result, "mug")

    def test_repeated_timestamp_and_frame_cannot_vote(self):
        for _ in range(20):
            self.assertIsNone(self.gate.push(self.prediction(1), 0.1))
        self.assertEqual(len(self.gate.history), 1)

    def test_stale_frame_resets_votes(self):
        for i in range(1, 8):
            self.gate.push(self.prediction(i), i * 0.1)
        self.assertIsNone(self.gate.push(self.prediction(8), 4))
        self.assertEqual(len(self.gate.history), 0)

    def test_other_low_confidence_unstable_and_low_similarity_reject(self):
        for scenario in ("other", "low_score", "low_margin", "alternating", "low_similarity"):
            self.gate.reset()
            for i in range(1, 9):
                p = self.prediction(i, "other" if scenario == "other" else "phone" if scenario == "alternating" and i % 2 else "mug",
                                    0.4 if scenario == "low_score" else 0.95, 0.05 if scenario == "low_margin" else 0.8)
                if scenario == "low_similarity":
                    p = Prediction(p.class_id, p.score, p.margin, p.frame_id, p.timestamp, 0.1)
                self.assertIsNone(self.gate.push(p, i * 0.1), scenario)

    def test_large_time_gap_resets_votes(self):
        for i in range(1, 8):
            self.gate.push(self.prediction(i), i * 0.1)
        self.gate.push(self.prediction(8, timestamp=5), 5)
        self.assertEqual(len(self.gate.history), 1)

    def test_nan_and_future_frame_reject(self):
        self.assertIsNone(self.gate.push(self.prediction(1, score=float("nan")), 0.1))
        self.assertIsNone(self.gate.push(self.prediction(2), 0.1))


if __name__ == "__main__":
    unittest.main()
