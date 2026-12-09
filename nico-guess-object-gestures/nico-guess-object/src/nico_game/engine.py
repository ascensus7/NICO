"""Deterministic round logic: no cameras, speech engines or robot SDK imports."""
from dataclasses import dataclass
from enum import Enum
import uuid
from .catalog import Catalog, normalize


class State(str, Enum):
    IDLE = "IDLE"
    OBSERVING = "OBSERVING"
    SPEAKING = "SPEAKING"
    WAITING_ANSWER = "WAITING_ANSWER"
    WON = "WON"
    LOST = "LOST"
    CANCELLED = "CANCELLED"
    ERROR = "ERROR"
    STOPPED = "STOPPED"


PHRASES = {
    "sk": {
        "observe": "Ukáž predmet kamere. Hráč sa zatiaľ nepozerá.",
        "unknown": "Nevidím predmet dosť dobre. Posuň ho do stredu a skús nový pokus.",
        "wrong": "Nie celkom. Skús ďalšiu nápovedu.",
        "confirm": "Povedz iba jeden názov predmetu, bez záporu.",
        "win": "Správne! Odpoveď je: {name}.", "lose": "Správna odpoveď: {name}.",
        "cancel": "Kolo je zrušené.", "remind": "Skús odpovedať alebo požiadaj o ďalšiu nápovedu.",
        "question": "Čo je to?",
    },
    "en": {
        "observe": "Show the object to the camera. The player should look away.",
        "unknown": "I cannot identify it clearly. Move it to the centre and try a new round.",
        "wrong": "Not quite. Here is another hint.",
        "confirm": "Please give one object name, without a negative phrase.",
        "win": "Correct! The answer is: {name}.", "lose": "The answer was: {name}.",
        "cancel": "Round cancelled.", "remind": "Please answer or ask for another hint.",
        "question": "What is it?",
    },
}

COMMANDS = {
    "repeat": {"repeat", "zopakuj", "zopakovat", "opakuj", "повтори"},
    "next": {"next", "hint", "napoveda", "dalsia", "dalsia napoveda", "este", "ещё", "еще"},
    "give_up": {"give up", "vzdavam sa", "vzdavam", "neviem", "сдаюсь"},
    "cancel": {"cancel", "zrusit", "zrus", "отмена"},
    "stop": {"stop", "koniec", "стоп"},
}


def match_answer(text: str, aliases: list[str]) -> str:
    value = normalize(text)
    words = set(value.split())
    if not value or words.intersection({"nie", "ne", "not", "no", "neni", "не", "alebo", "or", "или"}):
        return "confirm"
    for prefix in ("je to ", "myslim ze je to ", "it is a ", "it is an ", "it is ", "это "):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return "match" if value in {normalize(a) for a in aliases} else "wrong"


@dataclass(frozen=True)
class Effect:
    kind: str
    round_id: str
    value: str = ""
    action_id: str = ""


class RoundEngine:
    def __init__(self, catalog: Catalog, language="sk", observe_timeout=10.0, answer_timeout=30.0, difficulty="normal"):
        if language not in PHRASES:
            raise ValueError("Supported languages: sk, en")
        if observe_timeout <= 0 or answer_timeout <= 0:
            raise ValueError("Timeouts must be positive")
        self.catalog, self.language = catalog, language
        self.observe_timeout, self.answer_timeout = observe_timeout, answer_timeout
        self.state = State.IDLE
        self.round_id = ""
        self.object_id = None
        self.attempts = 0
        self.hint_index = 0
        self.deadline = None
        self.reminded = False
        self.action_id = ""
        self.after_speech = State.WAITING_ANSWER
        self.difficulty = difficulty
        self.current_hints = ()
        self.max_attempts = 4
        self.wrong_answers = self.extra_hints = 0
        self.configure(difficulty=difficulty)

    def configure(self, difficulty=None, answer_timeout=None, max_attempts=None):
        if self.state in {State.OBSERVING, State.SPEAKING, State.WAITING_ANSWER, State.STOPPED}:
            raise ValueError("Round settings cannot change during a round")
        if difficulty is not None:
            if difficulty not in {"easy", "normal", "hard"}:
                raise ValueError("Unknown hint difficulty")
            self.difficulty = difficulty
        if answer_timeout is not None:
            if not 5 <= answer_timeout <= 300:
                raise ValueError("Answer timeout must be 5–300 seconds")
            self.answer_timeout = float(answer_timeout)
        if max_attempts is not None:
            if not 1 <= max_attempts <= 4:
                raise ValueError("Attempts must be 1–4")
            self.max_attempts = int(max_attempts)

    def set_language(self, language, now):
        if language not in PHRASES:
            raise ValueError("Supported languages: sk, en")
        self.language = language
        if self.object_id is not None:
            self.current_hints = tuple(self.catalog.cards[self.object_id].hints_for(language, self.difficulty))
        target = self.after_speech if self.state == State.SPEAKING else self.state
        if target in {State.WON, State.LOST}:
            text = self.phrase("win" if target == State.WON else "lose").format(name=self.catalog.cards[self.object_id].names[language])
        elif self.object_id is not None:
            text = self.hint_text()
        else:
            return []
        if self.state == State.SPEAKING:
            return self.say(text, target)
        return [self.effect("message", text)]

    def hint_text(self):
        return self.current_hints[self.hint_index] + " " + self.phrase("question")

    def effect(self, kind, value="", action_id=""):
        return Effect(kind, self.round_id, value, action_id)

    def phrase(self, key):
        return PHRASES[self.language][key]

    def start(self, now: float) -> list[Effect]:
        if self.state in {State.STOPPED, State.OBSERVING, State.SPEAKING, State.WAITING_ANSWER}:
            return []
        self.round_id = uuid.uuid4().hex
        self.object_id = None
        self.current_hints = ()
        self.attempts = self.hint_index = 0
        self.wrong_answers = self.extra_hints = 0
        self.reminded = False
        self.action_id = ""
        self.state = State.OBSERVING
        self.deadline = now + self.observe_timeout
        return [self.effect("observe"), self.effect("message", self.phrase("observe"))]

    def say(self, text, target=State.WAITING_ANSWER) -> list[Effect]:
        self.state = State.SPEAKING
        self.deadline = None
        self.after_speech = target
        self.action_id = uuid.uuid4().hex
        return [self.effect("speak", text, self.action_id)]

    def accepted(self, object_id, round_id, now) -> list[Effect]:
        if round_id != self.round_id or self.state != State.OBSERVING:
            return []
        if self.deadline is not None and now >= self.deadline:
            return self.tick(now)
        if object_id not in self.catalog.cards:
            return []
        self.object_id = object_id
        self.current_hints = tuple(self.catalog.cards[object_id].hints_for(self.language, self.difficulty))
        return self.say(self.hint_text())

    def speech_done(self, round_id, action_id, now) -> list[Effect]:
        if round_id != self.round_id or action_id != self.action_id or self.state != State.SPEAKING:
            return []
        self.state = self.after_speech
        self.action_id = ""
        self.deadline = now + self.answer_timeout if self.state == State.WAITING_ANSWER else None
        return [self.effect("ready")]

    def finish(self, won=False) -> list[Effect]:
        name = self.catalog.cards[self.object_id].names[self.language]
        target = State.WON if won else State.LOST
        message = self.phrase("win" if won else "lose").format(name=name)
        return [self.effect("result", "won" if won else "lost")] + self.say(message, target)

    def answer(self, text, round_id, now) -> list[Effect]:
        if round_id != self.round_id or self.state == State.STOPPED:
            return []
        value = normalize(text)
        command = next((name for name, aliases in COMMANDS.items() if value in aliases), None)
        if command == "stop":
            return self.stop()
        if command == "cancel":
            return self.cancel()
        if self.state != State.WAITING_ANSWER:
            return []
        self.reminded = False
        self.deadline = now + self.answer_timeout
        card = self.catalog.cards[self.object_id]
        if command == "repeat":
            return self.say(self.hint_text())
        if command == "give_up":
            return self.finish()
        result = "wrong" if command == "next" else match_answer(text, card.answers[self.language])
        if command is None:
            named_classes = {c.id for c in self.catalog.cards.values() if any(f" {normalize(a)} " in f" {value} " for a in c.answers[self.language])}
            if len(named_classes) > 1:
                result = "confirm"
        if result == "confirm":
            return [self.effect("message", self.phrase("confirm"))]
        if result == "match":
            return self.finish(won=True)
        self.attempts += 1
        self.extra_hints += int(command == "next")
        self.wrong_answers += int(command != "next")
        if self.attempts >= self.max_attempts:
            return self.finish()
        self.hint_index += 1
        prefix = "" if command == "next" else self.phrase("wrong") + " "
        return self.say(prefix + self.hint_text())

    def cancel(self) -> list[Effect]:
        if self.state == State.STOPPED:
            return []
        self.state, self.deadline, self.action_id = State.CANCELLED, None, ""
        return [self.effect("cancel_actions"), self.effect("message", self.phrase("cancel"))]

    def error(self, text, round_id) -> list[Effect]:
        if round_id != self.round_id or self.state != State.OBSERVING:
            return []
        self.state, self.deadline = State.ERROR, None
        return [self.effect("cancel_actions"), self.effect("message", text)]

    def stop(self) -> list[Effect]:
        self.state, self.deadline, self.action_id = State.STOPPED, None, ""
        return [self.effect("cancel_actions")]

    def tick(self, now) -> list[Effect]:
        if self.deadline is None or now < self.deadline:
            return []
        if self.state == State.OBSERVING:
            self.state, self.deadline = State.IDLE, None
            return [self.effect("cancel_actions"), self.effect("message", self.phrase("unknown"))]
        if self.state == State.WAITING_ANSWER:
            if not self.reminded:
                self.reminded = True
                self.deadline = now + self.answer_timeout
                return [self.effect("message", self.phrase("remind"))]
            return self.cancel()
        return []
