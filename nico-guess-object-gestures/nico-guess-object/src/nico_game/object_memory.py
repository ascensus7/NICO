"""Bounded, persistent class memory with real thumbnails from stable detections."""
import base64
from dataclasses import dataclass
import io
import json
import math
import os
from pathlib import Path
import time
import uuid

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from .scene import Detection, SceneSnapshot


@dataclass
class RememberedObject:
    class_id: str
    score: float
    image: object


class ObjectMemory:
    def __init__(self, catalog, path=None):
        self.catalog = catalog
        self.path = Path(path) if path else None
        self.epoch = uuid.uuid4().hex[:12]
        self.revision = 0
        self.objects = {}
        self._cache = None
        if self.path and self.path.is_file():
            self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            for row in data.get('objects', [])[:len(self.catalog.cards)]:
                key, score = row['class_id'], float(row['score'])
                if key not in self.catalog.cards or not math.isfinite(score) or not 0 <= score <= 1:
                    continue
                encoded = row['image']
                if len(encoded) > 300000:
                    continue
                with Image.open(io.BytesIO(base64.b64decode(encoded, validate=True))) as image:
                    if image.width > 320 or image.height > 320:
                        continue
                    self.objects[key] = RememberedObject(key, score, image.convert('RGB').copy())
            self.revision += 1
        except (OSError, ValueError, KeyError, TypeError):
            # A damaged local memory must not prevent camera/game startup.
            self.objects.clear()

    def save(self):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        for item in self.objects.values():
            buffer = io.BytesIO()
            item.image.save(buffer, format='PNG')
            rows.append(dict(class_id=item.class_id, score=item.score,
                             image=base64.b64encode(buffer.getvalue()).decode('ascii')))
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'version':1,'objects':rows}), encoding='utf-8')
        os.replace(temporary, self.path)

    def remember(self, image, detections):
        if image is None:
            return False
        height, width = image.shape[:2]
        changed = False
        for detection in detections:
            key = detection.class_id
            if key in self.objects or key not in self.catalog.cards:
                continue
            if not math.isfinite(detection.score) or not 0 <= detection.score <= 1:
                continue
            x1,y1,x2,y2 = detection.box
            x1,y1,x2,y2 = max(0,int(x1)),max(0,int(y1)),min(width,int(x2)),min(height,int(y2))
            if x2 <= x1 or y2 <= y1:
                continue
            crop = Image.fromarray(image[y1:y2,x1:x2,::-1].copy())
            crop.thumbnail((148,118))
            self.objects[key] = RememberedObject(key, float(detection.score), crop)
            changed = True
        if changed:
            self.revision += 1
            self._cache = None
            self.save()
        return changed

    def clear(self):
        self.objects.clear()
        self.epoch = uuid.uuid4().hex[:12]
        self.revision += 1
        self._cache = None
        self.save()

    def identifier(self, class_id):
        return f'memory-{self.epoch}-{class_id}'

    def scene(self, language='sk'):
        if not self.objects:
            return None
        key = (self.epoch, self.revision, language)
        if self._cache is None or self._cache[0] != key:
            columns = min(4, len(self.objects))
            rows = math.ceil(len(self.objects)/columns)
            board = Image.new('RGB', (columns*160, rows*160), '#eaf3f8')
            draw = ImageDraw.Draw(board)
            try:
                font = ImageFont.truetype('C:/Windows/Fonts/segoeui.ttf', 15)
            except OSError:
                font = ImageFont.load_default()
            detections = []
            for index, item in enumerate(self.objects.values()):
                x,y = (index%columns)*160,(index//columns)*160
                px,py = x+(160-item.image.width)//2,y+5+(118-item.image.height)//2
                board.paste(item.image, (px,py))
                label = self.catalog.cards[item.class_id].names[language]
                draw.text((x+7,y+131),label,font=font,fill='#16394e')
                detections.append(Detection(self.identifier(item.class_id),item.class_id,item.score,(x,y,x+160,y+160)))
            self._cache = (key, np.asarray(board)[:,:,::-1].copy(), tuple(detections))
        return SceneSnapshot(self.revision,self._cache[1],time.monotonic(),self._cache[2])
