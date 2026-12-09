"""Deterministic interaction policy: presence, invitations, cooldown and voice intent."""
from .catalog import normalize

INTENTS = {
    "stop":{"stop","nico stop","stop nico","zastav","nico zastav","prestan","koniec","end game","stop game"},
    "pause":{"pause","nico pause","pockaj","pauza","nico pockaj"},
    "resume":{"resume","continue","pokracuj","nico pokracuj"},
    "start":{"start","start game","let s play","lets play","nico lets play","nico start game","play a game",
             "zacni hru","nico zacni hru","podme hrat","nico podme hrat","chcem hrat"},
    "yes":{"yes","yes please","sure","ano","jasne","podme","dobre"},
    "no":{"no","no thanks","not now","nie","teraz nie","nechcem"},
    "repeat":{"repeat","repeat please","say it again","zopakuj","zopakuj prosim"},
    "hint":{"hint","next hint","another hint","napoveda","dalsia napoveda","pomoz mi"},
    "giveup":{"give up","i give up","vzdavam sa","neviem"},
    "next":{"next round","next object","dalsie kolo","dalsi predmet"},
    "english":{"english","speak english","anglicky","hovor anglicky"},
    "slovak":{"slovak","speak slovak","slovensky","hovor slovensky"},
    "wake":{"nico","niko","hello nico","hi nico","ahoj nico","ahoj niko"},
}


def intent(text):
    value = normalize(text)
    for name,values in INTENTS.items():
        if value in values or value.removeprefix("nico ").removeprefix("niko ") in values:
            return name
    # Only STOP tolerates one transcription edit, favoring a harmless stop over
    # continued motion. Object answers and all other commands remain exact.
    word=value.removeprefix("nico ").removeprefix("niko ")
    def one_edit(a,b):
        if abs(len(a)-len(b))>1:return False
        if len(a)>len(b):a,b=b,a
        i=j=errors=0
        while i<len(a) and j<len(b):
            if a[i]!=b[j]:
                errors+=1
                if errors>1:return False
                if len(a)==len(b):i+=1
                j+=1
            else:i+=1;j+=1
        return errors+(len(b)-j)<=1
    if " " not in word and len(word)>=5 and any(one_edit(word,alias) for alias in INTENTS["stop"] if " " not in alias and len(alias)>=5):
        return "stop"
    return "answer"


def voice_answer(text,catalog,language):
    """Extract a single named class from conversational speech, never by target.

    Whole-word aliases only. Multiple classes and negative/alternative answers
    require clarification; ASR filler words do not make a named class wrong.
    """
    value=normalize(text)
    words=set(value.split())
    if not value or words.intersection({"not","no","nie","ne","neni","or","alebo"}):
        return None
    named={}
    for card in catalog.cards.values():
        for alias in card.answers[language]:
            if " "+normalize(alias)+" " in " "+value+" ":
                named[card.id]=alias
    if len(named)>1:return None
    return next(iter(named.values())) if named else None


class InteractionPolicy:
    def __init__(self,cooldown=60,presence_seconds=2,reply_timeout=20):
        self.cooldown,self.presence_seconds,self.reply_timeout = cooldown,presence_seconds,reply_timeout
        self.present_since = None
        self.last_present = None
        self.available_at = 0
        self.invited_at = None
        self.paused = False
        self.engaged = False

    def observe(self,present,now):
        if present:
            self.last_present = now
            if self.present_since is None:
                self.present_since = now
        elif self.last_present is None or now-self.last_present > 1.5:
            self.present_since = None

    def tick(self,now,classes,ready=True):
        if self.invited_at is not None and now-self.invited_at > self.reply_timeout:
            self.decline(now)
            return "invitation_expired"
        if self.engaged and not self.paused and self.last_present is not None and now-self.last_present > 15:
            self.paused = True
            return "player_left"
        if (ready and not self.paused and not self.engaged and self.invited_at is None
                and now >= self.available_at and self.present_since is not None
                and now-self.present_since >= self.presence_seconds and classes >= 3):
            self.invited_at = now
            return "invite"
        return None

    def accept(self):
        self.invited_at = None
        self.engaged = True
        self.paused = False

    def decline(self,now):
        self.invited_at = None
        self.engaged = False
        self.available_at = now+self.cooldown

    def finish(self,now):
        self.decline(now)
        self.paused = False

