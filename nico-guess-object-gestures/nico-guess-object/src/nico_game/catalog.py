from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import unicodedata


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", text))


@dataclass(frozen=True)
class ObjectCard:
    id: str
    visual_name: str
    names: dict[str, str]
    answers: dict[str, list[str]]
    hints: dict[str, list[str]]
    difficulty_hints: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    recognition_status: str = "experimental"
    coco_id: int | None = None

    def hints_for(self, language, difficulty="normal"):
        if difficulty not in {"easy", "normal", "hard"}:
            raise ValueError("Unknown hint difficulty")
        return self.difficulty_hints.get(difficulty, {}).get(language, self.hints[language])


class Catalog:
    def subset(self, ids):
        return Catalog([card for key, card in self.cards.items() if key in set(ids)])

    def __init__(self, cards: list[ObjectCard]):
        self.cards = {card.id: card for card in cards}
        if len(self.cards) != len(cards) or not cards:
            raise ValueError("Object IDs must be unique and the catalog cannot be empty")
        for language in ("sk", "en"):
            used = set()
            for card in cards:
                if not card.names.get(language) or len(card.hints.get(language, [])) != 4:
                    raise ValueError(f"{card.id}: missing name or four {language} hints")
                aliases = {normalize(a) for a in card.answers.get(language, [])}
                if not aliases or "" in aliases or used.intersection(aliases):
                    raise ValueError(f"{card.id}: empty or ambiguous {language} aliases")
                used.update(aliases)
                for difficulty in ("easy", "normal", "hard"):
                    hints = [normalize(h) for h in card.hints_for(language, difficulty)]
                    if len(hints) != 4 or len(set(hints)) != 4 or "" in hints:
                        raise ValueError(f"{card.id}: missing/repeated {difficulty} hint")
                    for hint in hints:
                        for alias in aliases:
                            if f" {alias} " in f" {hint} ":
                                raise ValueError(f"{card.id}: hint reveals an accepted answer")

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        data = json.loads(path.read_text(encoding="utf-8"))
        status_path = path.parent / "recognition_status.json"
        statuses = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        for card in data["objects"]:
            card["recognition_status"] = statuses.get(card["id"], {}).get("status", card.get("recognition_status", "experimental"))
        return cls([ObjectCard(**card) for card in data["objects"]])

