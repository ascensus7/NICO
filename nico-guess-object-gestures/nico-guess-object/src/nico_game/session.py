"""Series, memory study time and scoring; no UI or hardware imports."""
from dataclasses import dataclass
import random


@dataclass(frozen=True)
class Rules:
    attempts: int
    study_seconds: int
    answer_seconds: int
    base_points: int


ROUND_BREAK_SECONDS = 5
RULES = {"easy": Rules(4, 15, 60, 100), "normal": Rules(3, ROUND_BREAK_SECONDS, 45, 150), "hard": Rules(2, 6, 30, 200)}


class GameSession:
    def __init__(self, detections, rounds=5, difficulty="normal", mode="memory", first_id=None, seed=None):
        if not 1 <= rounds <= 10 or difficulty not in RULES or mode not in {"classic", "memory"}:
            raise ValueError("Invalid session settings")
        self.pool = tuple(detections)
        classes = {d.class_id for d in self.pool}
        if not self.pool or (rounds > 1 and len(classes) < 2) or (mode == "memory" and len(classes) < 3):
            raise ValueError("Not enough distinct objects for this session")
        if first_id is not None and first_id not in {d.id for d in self.pool}:
            raise ValueError("Selected instance is not in the session snapshot")
        self.rounds, self.difficulty, self.mode = rounds, difficulty, mode
        self.rules = RULES[difficulty]
        self.random = random.Random(seed)
        self.first_id = first_id
        self.current = None
        self.used_classes = set()
        self.results = []
        self.started = 0
        self.recorded_ids = set()
        self.aborted = False

    @property
    def score(self):
        return sum(r["points"] for r in self.results)

    @property
    def study_seconds(self):
        return ROUND_BREAK_SECONDS if self.results else self.rules.study_seconds

    @property
    def complete(self):
        return self.aborted or len(self.results) >= self.rounds

    def next(self):
        if self.complete or self.started > len(self.results):
            return None
        candidates = [d for d in self.pool if self.current is None or d.class_id != self.current.class_id]
        fresh = [d for d in candidates if d.class_id not in self.used_classes]
        if fresh:
            candidates = fresh
        else:
            self.used_classes.clear()
        chosen = next((d for d in candidates if self.started == 0 and d.id == self.first_id), None)
        self.current = chosen or self.random.choice(candidates)
        self.used_classes.add(self.current.class_id)
        self.started += 1
        return self.current

    def record(self, round_id, won, wrong=0, extra_hints=0, elapsed=0.0):
        if round_id in self.recorded_ids or self.complete or self.current is None or self.started != len(self.results) + 1:
            return None
        self.recorded_ids.add(round_id)
        points = max(0, self.rules.base_points - 30 * wrong - 25 * extra_hints) if won else 0
        result = {"round_id": round_id, "object_id": self.current.class_id, "instance_id": self.current.id,
                  "won": bool(won), "points": points, "wrong": wrong, "extra_hints": extra_hints}
        self.results.append(result)
        return result
