from collections import Counter, deque
from dataclasses import dataclass
import math
from statistics import median


@dataclass(frozen=True)
class Prediction:
    class_id: str
    score: float
    margin: float
    frame_id: int
    timestamp: float
    similarity: float = 1.0


class StabilityGate:
    def __init__(self, class_ids, window=8, votes=6, min_score=0.80, min_margin=0.20,
                 max_frame_age=0.8, max_gap=1.0, min_similarity=0.22):
        if not 1 <= votes <= window or not 0 <= min_score <= 1 or not 0 <= min_margin <= 1:
            raise ValueError("Invalid stability thresholds")
        self.class_ids = set(class_ids)
        self.window, self.votes = window, votes
        self.min_score, self.min_margin = min_score, min_margin
        self.max_frame_age, self.max_gap, self.min_similarity = max_frame_age, max_gap, min_similarity
        self.reset()

    def reset(self):
        self.history = deque(maxlen=self.window)
        self.last_id, self.last_time = -1, -1.0

    def push(self, prediction: Prediction, now: float):
        p = prediction
        numbers = (p.score, p.margin, p.timestamp, p.similarity)
        if not all(math.isfinite(n) for n in numbers) or not 0 <= p.score <= 1 or not 0 <= p.margin <= 1:
            self.reset()
            return None
        if p.frame_id <= self.last_id or p.timestamp <= self.last_time:
            return None  # repeated frames cannot vote twice
        if not 0 <= now - p.timestamp <= self.max_frame_age:
            self.history.clear()
            self.last_id, self.last_time = p.frame_id, p.timestamp
            return None
        if self.last_time >= 0 and p.timestamp - self.last_time > self.max_gap:
            self.history.clear()
        self.last_id, self.last_time = p.frame_id, p.timestamp
        self.history.append(p)
        if len(self.history) < self.window:
            return None
        winner, count = Counter(x.class_id for x in self.history).most_common(1)[0]
        if winner not in self.class_ids or count < self.votes:
            return None
        votes = [x for x in self.history if x.class_id == winner]
        if median(x.score for x in votes) < self.min_score or median(x.margin for x in votes) < self.min_margin:
            return None
        if median(x.similarity for x in votes) < self.min_similarity:
            return None
        return winner

