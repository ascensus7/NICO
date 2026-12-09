"""Cancellable offline ASR process with half-duplex audio and epoch-scoped results."""
from contextlib import contextmanager
from functools import lru_cache
import multiprocessing as mp
from pathlib import Path
import queue
from .speech import audio_device_name, audio_devices

VOICE_ANSWER_TIMEOUT = 15.0
VOICE_STARTUP_TIMEOUT = 45.0

ASR_PROMPTS = {
    "sk":"NICO. Hra hádania predmetov. Povely: poďme hrať, áno, nie, zopakuj prosím, ďalšia nápoveda, zastav, pauza, pokračuj, anglicky, slovensky.",
    "en":"NICO. Object guessing game. Commands: let's play, yes, no, repeat please, next hint, stop, pause, continue, English, Slovak.",
}


@lru_cache(maxsize=4)
def language_prompt(language,answering=False):
    if not answering:return ASR_PROMPTS[language]
    import json
    from .paths import ROOT
    data=json.loads((ROOT/"catalog/objects.json").read_text(encoding="utf-8"))
    names=", ".join(card["names"][language] for card in data["objects"])
    return ("Hádanie predmetov. Odpoveď je názov predmetu. Predmety: " if language=="sk" else
            "Object guessing game. The answer names an object. Objects: ")+names+"."


def microphone_selection(value):
    if value is None or str(value).strip().lower() in ("", "auto", "default"):
        return None
    return int(value) if str(value).isdigit() else audio_device_name(value)


def microphone_index(selection):
    import pyaudio

    selection = microphone_selection(selection)
    if selection is None:
        return None
    audio = pyaudio.PyAudio()
    try:
        inputs = audio_devices(audio, "Input")
        matches = [info["index"] for name, info in inputs if selection in (name, info["index"])]
        if len(matches) == 1:
            return matches[0]
        reason = "unavailable" if not matches else "ambiguous"
        raise RuntimeError(f'Microphone "{selection}" is {reason}. Select an available input in Robot settings.')
    finally:
        audio.terminate()


@contextmanager
def open_microphone(sr, selection):
    source = sr.Microphone(device_index=microphone_index(selection))
    source.__enter__()
    if source.stream is None:
        raise RuntimeError(f'Could not open microphone "{selection or "system default"}". Check input access or choose another device.')
    try:
        yield source
    finally:
        source.__exit__(None, None, None)


class CaptureCancelled(Exception):
    pass


class CaptureStream:
    def __init__(self, stream, enabled, stopping, epoch):
        self.stream, self.enabled, self.stopping, self.epoch = stream, enabled, stopping, epoch
        self.token = None

    def read(self, size):
        samples = self.stream.read(size)
        if self.token is not None and (not self.enabled.is_set() or self.stopping.is_set() or self.epoch.value != self.token):
            raise CaptureCancelled
        return samples


def transcribe_phrase(model, audio, language, mode):
    import numpy as np

    samples = np.frombuffer(audio.get_raw_data(convert_rate=16000, convert_width=2), np.int16).astype(np.float32) / 32768
    segments, _ = model.transcribe(samples, language=language, beam_size=3, vad_filter=mode == 0,
                                   condition_on_previous_text=False, temperature=0,
                                   initial_prompt=language_prompt(language, mode == 1) if mode < 2 else None)
    return " ".join(s.text.strip() for s in segments if s.no_speech_prob < .65).strip()


def _listen_worker(model_path,device,enabled,stopping,epoch,language,capture_mode,results):
    def put(message):
        try:
            results.put(message,timeout=.2)
        except queue.Full:
            pass
    try:
        import speech_recognition as sr
        from faster_whisper import WhisperModel
        model = WhisperModel(str(model_path),device="cpu",compute_type="int8",cpu_threads=2,
                             num_workers=1,local_files_only=True)
        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 250
        recognizer.dynamic_energy_threshold = True
        recognizer.pause_threshold = .6
        recognizer.non_speaking_duration = .3
        # Capture at the device's native rate, then resample for Whisper.
        with open_microphone(sr, device) as source:
            recognizer.adjust_for_ambient_noise(source, duration=.4)
            original_stream = source.stream
            stream = CaptureStream(original_stream, enabled, stopping, epoch)
            put(("listener_ready",))
            while not stopping.is_set():
                if not enabled.is_set():
                    # Drain input while the robot speaks; do not transcribe its buffered tail.
                    original_stream.read(source.CHUNK)
                    continue
                token = epoch.value
                lang = "sk" if language.value == 0 else "en"
                mode = capture_mode.value
                if not enabled.is_set() or epoch.value != token:
                    continue
                recognizer.phrase_threshold = .12 if mode else .3
                stream.token = token
                source.stream = stream
                try:
                    audio = recognizer.listen(source,timeout=.7,phrase_time_limit=7)
                except (sr.WaitTimeoutError, CaptureCancelled):
                    continue
                finally:
                    source.stream = original_stream
                if not enabled.is_set() or epoch.value != token or stopping.is_set():
                    continue
                text = transcribe_phrase(model, audio, lang, mode)
                if enabled.is_set() and epoch.value == token and text:
                    put(("heard",token,text,lang))
    except Exception as error:
        put(("listener_error",str(error)))


class OfflineListener:
    def __init__(self,model_path,device=None):
        if not (Path(model_path)/"model.bin").is_file():
            raise FileNotFoundError("Offline ASR weights missing; run tools/prepare_robot_models.py")
        ctx = mp.get_context("spawn")
        self.enabled,self.stopping = ctx.Event(),ctx.Event()
        self.epoch,self.language = ctx.Value("i",0),ctx.Value("i",0)
        self.capture_mode = ctx.Value("i",0)
        self.results = ctx.Queue(maxsize=8)
        self.process = ctx.Process(target=_listen_worker,args=(str(model_path),device,self.enabled,
                                    self.stopping,self.epoch,self.language,self.capture_mode,self.results),daemon=True)
        self.process.start()
        self.context = None
        self.ready = False

    def set_context(self,key,language,allow):
        context = (key,language,bool(allow))
        if self.context != context:
            self.enabled.clear()
            with self.epoch.get_lock():
                self.epoch.value += 1
            self.language.value = 0 if language == "sk" else 1
            mode = key[0] if isinstance(key, tuple) else key
            self.capture_mode.value = {"game": 1, "mic_test": 2}.get(mode, 0)
            self.context = context
        if allow:
            self.enabled.set()
        else:
            self.enabled.clear()

    def is_current(self, event):
        return event[1] == self.epoch.value and self.enabled.is_set()

    def poll(self):
        messages = []
        while True:
            try:
                event = self.results.get_nowait()
            except queue.Empty:
                break
            if event[0] == "listener_ready":
                self.ready = True
            if event[0] != "heard" or self.is_current(event):
                messages.append(event)
        if not self.process.is_alive() and not any(e[0] == "listener_error" for e in messages):
            messages.append(("listener_error","ASR process stopped"))
        return messages

    def stop(self):
        self.enabled.clear(); self.stopping.set()
        self.process.join(timeout=.5)
        if self.process.is_alive():
            self.process.terminate(); self.process.join(timeout=.8)
        self.results.close()

