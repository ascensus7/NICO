"""Stable instance identities for continuous, asynchronous observations."""
from dataclasses import dataclass
import math
from .scene import Detection,overlap


@dataclass
class Track:
    id: str
    class_id: str
    box: tuple
    score: float
    first_seen: float
    last_seen: float
    hits: int = 1
    source: str = "fast"


class SceneTracker:
    def __init__(self,min_hits=3,ttl=1.5,extended_ttl=20.0):
        self.min_hits,self.ttl,self.extended_ttl = min_hits,ttl,extended_ttl
        self.tracks = {}
        self.sequence = 0
        self.generation = 0
        self.last_observed = {}
        self.clock = -math.inf

    def clear(self):
        self.tracks.clear()
        self.last_observed.clear()
        self.clock = -math.inf
        self.generation += 1

    def update(self,detections,now,source="fast"):
        if not math.isfinite(now):
            raise ValueError("Invalid observation time")
        if now < self.last_observed.get(source,-math.inf):
            return self.visible(self.last_observed[source])
        self.last_observed[source] = now
        self.clock = max(self.clock,now)
        rows = list(detections)
        candidates = []
        for i,d in enumerate(rows):
            for key,t in self.tracks.items():
                if t.class_id == d.class_id:
                    iou = overlap(t.box,d.box)
                    if iou >= .20:
                        candidates.append((iou,i,key))
        assigned_rows,assigned_tracks = set(),set()
        for _,i,key in sorted(candidates,reverse=True):
            if i in assigned_rows or key in assigned_tracks:
                continue
            t,d = self.tracks[key],rows[i]
            # Reject out-of-order observations from an older slow inference.
            if now < t.last_seen:
                assigned_rows.add(i)
                continue
            t.box,t.score,t.last_seen = d.box,.65*d.score+.35*t.score,now
            t.hits += 1
            if source=="fast" and t.source=="extended":
                t.source="fast"
                t.hits=max(t.hits,self.min_hits)
            assigned_rows.add(i); assigned_tracks.add(key)
        for i,d in enumerate(rows):
            if i not in assigned_rows:
                self.sequence += 1
                key = f"live-{self.generation}-{self.sequence}"
                self.tracks[key] = Track(key,d.class_id,d.box,d.score,now,now,source=source)
        self.expire(self.clock)
        return self.visible(self.clock)

    def expire(self,now):
        for key,t in list(self.tracks.items()):
            age = now-t.last_seen
            if age < 0 or age > (self.extended_ttl if t.source == "extended" else max(8.,self.ttl)):
                self.tracks.pop(key,None)

    def visible(self,now):
        now=max(now,self.clock)
        self.expire(now)
        return tuple(Detection(t.id,t.class_id,t.score,t.box) for t in self.tracks.values()
                     if t.hits >= (1 if t.source == "extended" else self.min_hits)
                     and now-t.last_seen <= (self.extended_ttl if t.source == "extended" else self.ttl))

    def retain_extended(self,valid_ids):
        for key,t in list(self.tracks.items()):
            if t.source == "extended" and key not in valid_ids:
                self.tracks.pop(key,None)

