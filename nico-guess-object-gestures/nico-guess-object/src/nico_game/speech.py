"""Each utterance runs in a separate process and can be cancelled."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import tempfile
import wave


SPEECH_ASSETS = Path(__file__).resolve().parents[2] / "assets" / "speech"
SLOVAK_VOICE = SPEECH_ASSETS / "piper" / "sk_SK-lili-medium.onnx"


def find_piper_voice(language):
    if language == "sk" and SLOVAK_VOICE.is_file() and SLOVAK_VOICE.with_suffix(".onnx.json").is_file():
        return SLOVAK_VOICE
    return None


def find_espeak():
    bundled = SPEECH_ASSETS / "eSpeak NG" / "espeak-ng.exe"
    if os.name == "nt" and bundled.is_file():
        return str(bundled)
    executable = shutil.which("espeak-ng") or shutil.which("espeak")
    if executable is None and os.name == "nt":
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            candidate = Path(base) / "eSpeak NG" / "espeak-ng.exe"
            if candidate.is_file():
                return str(candidate)
    return executable


def espeak_data_options(executable):
    directory = Path(executable).resolve().parent
    return ["--path=" + str(directory)] if (directory / "espeak-ng-data").is_dir() else []


class SpeechOutput:
    def __init__(self, language, enabled=True, timeout=15.0, rate=150, volume=100):
        self.language, self.enabled, self.timeout = language, enabled, timeout
        self.rate, self.volume = rate, volume
        self.lock = threading.Lock()
        self.process = None
        self.generation = 0

    def cancel(self):
        with self.lock:
            self.generation += 1
            process = self.process
            if process is not None and process.poll() is None:
                process.terminate()

    def say(self, text, completed, *, speaker=None, force=False):
        with self.lock:
            generation = self.generation
            language = self.language
        if not self.enabled and not force:
            completed("")
            return
        def work():
            error = ""
            process = None
            try:
                options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
                environment = dict(os.environ, PYTHONIOENCODING="utf-8")

                def run(command, stage, payload=None):
                    nonlocal process
                    with self.lock:
                        if generation != self.generation:
                            return False
                        process = subprocess.Popen(command, stdin=subprocess.PIPE if payload is not None else None,
                                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                                   env=environment, **options)
                        self.process = process
                    try:
                        _, stderr = process.communicate(input=payload, timeout=self.timeout)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                        raise RuntimeError(f"{stage}: timed out") from None
                    if process.returncode:
                        detail = stderr.decode("utf-8", errors="replace").strip()[-500:]
                        raise RuntimeError(f"{stage}: {detail or f'exit code {process.returncode}'}")
                    return True

                worker = [sys.executable, str(Path(__file__).resolve())]
                voice = slovak_voice(language)
                payload = text.encode("utf-8")
                if voice is None:
                    executable = find_espeak()
                    if not executable:
                        if speaker:
                            raise RuntimeError("Speech synthesis: install eSpeak NG to use a selected speaker")
                        run([*worker, language, text], "Speech synthesis")
                        return

                    espeak = [executable, *espeak_data_options(executable), "-v", language, "-b", "1",
                              "-s", str(self.rate), "-a", str(self.volume)]
                    if os.name != "nt" and not speaker:
                        run([*espeak, "--stdin"], "eSpeak synthesis/playback", payload)
                        return

                # Both stages run in owned children so Stop can interrupt them.
                with tempfile.TemporaryDirectory(prefix="nico-tts-") as directory:
                    path = Path(directory) / "hint.wav"
                    if voice is not None:
                        command = [*worker, "--piper-wave", str(voice), str(path), str(self.volume)]
                        stage = "Piper Lili synthesis"
                    else:
                        command = [*espeak, "-w", str(path), "--stdin"]
                        stage = "eSpeak synthesis"
                    if not run(command, stage, payload):
                        return
                    if not path.is_file() or path.stat().st_size <= 44:
                        raise RuntimeError(f"{stage}: no audio in the generated WAV")
                    option = "--play-piper" if voice is not None else "--play"
                    player = [*worker, option, str(path)]
                    if speaker:
                        player.append(speaker)
                    run(player, "Audio playback")
            except Exception as exception:
                error = str(exception)
            finally:
                with self.lock:
                    current = generation == self.generation
                    if self.process is process:
                        self.process = None
                if current:
                    completed(error)
        threading.Thread(target=work, daemon=True).start()


def slovak_voice(language):
    model = find_piper_voice(language)
    if language == "sk" and model is None:
        raise FileNotFoundError("Piper Lili voice files are missing. Run tools/prepare_portable.py.")
    return model


def synthesize_piper(model, path, text, volume):
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(model)
    config = SynthesisConfig(volume=volume / 100)
    rate = voice.config.sample_rate
    sentence_pause = b"\x00\x00" * round(rate * 0.16)
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        for index, chunk in enumerate(voice.synthesize(text, syn_config=config)):
            if index:
                output.writeframesraw(sentence_pause)
            output.writeframesraw(chunk.audio_int16_bytes)


def speak_once(language, text):
    model = slovak_voice(language)
    if model is not None:
        with tempfile.TemporaryDirectory(prefix="nico-tts-") as directory:
            path = Path(directory) / "hint.wav"
            synthesize_piper(model, path, text, 100)
            play_piper_wave(path)
        return
    executable = find_espeak()
    if executable:
        command = [executable, *espeak_data_options(executable), "-v", language, "-b", "1", "-s", "150"]
        if os.name == "nt":
            with tempfile.TemporaryDirectory(prefix="nico-tts-") as directory:
                wave = Path(directory) / "hint.wav"
                subprocess.run(command + ["-w", str(wave), "--stdin"], input=text.encode("utf-8"), timeout=15, check=True)
                play_wave(str(wave))
        else:
            subprocess.run(command + ["--stdin"], input=text.encode("utf-8"), timeout=15, check=True)
        return
    import pyttsx3
    engine = pyttsx3.init()
    voices = engine.getProperty("voices")
    matches = []
    for voice in voices:
        languages = [s.decode(errors="ignore") if isinstance(s, bytes) else str(s) for s in voice.languages]
        code_match = any(s.lower().lstrip("\x00\x01\x02\x03\x04\x05").split("-")[0].split("_")[0] == language for s in languages)
        name_match = (language == "sk" and "slovak" in voice.name.lower()) or (language == "en" and "english" in voice.name.lower())
        if code_match or name_match:
            matches.append(voice)
    if not matches:
        engine.stop()
        raise RuntimeError(f"No {language} speech voice. Install eSpeak NG or use text / --language en.")
    engine.setProperty("voice", matches[0].id)
    engine.setProperty("rate", 150)
    engine.say(text)
    engine.runAndWait()
    engine.stop()


def audio_device_name(name):
    # Some Windows PortAudio builds decode UTF-8 device names as the ANSI code page.
    if not name or name.isascii():
        return name
    for encoding in ("cp1251", "cp1252"):
        try:
            return name.encode(encoding).decode("utf-8")
        except UnicodeError:
            pass
    return name


def audio_devices(audio, direction):
    devices = []
    for index in range(audio.get_device_count()):
        info = audio.get_device_info_by_index(index)
        if info[f"max{direction}Channels"]:
            host = audio.get_host_api_info_by_index(info["hostApi"])["name"]
            devices.append((f'{audio_device_name(info["name"])} [{host}]', info))
    return devices


def list_audio_devices():
    import pyaudio
    audio = pyaudio.PyAudio()
    try:
        return ({info["index"]: name for name, info in audio_devices(audio, "Input")},
                [name for name, _ in audio_devices(audio, "Output")])
    finally:
        audio.terminate()


def list_output_devices():
    return list_audio_devices()[1]


def play_wave(path, speaker=None):
    if not speaker and os.name == "nt":
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
        return

    import pyaudio
    audio = pyaudio.PyAudio()
    try:
        if speaker:
            matches = [info for name, info in audio_devices(audio, "Output") if name == audio_device_name(speaker)]
            if len(matches) != 1:
                reason = "unavailable" if not matches else "ambiguous"
                raise RuntimeError(f'Speaker "{speaker}" is {reason}. Select an available output in Robot settings.')
            device = matches[0]
        else:
            device = audio.get_default_output_device_info()

        with wave.open(str(path), "rb") as source:
            if source.getsampwidth() != 2 or source.getnchannels() != 1:
                raise ValueError("Expected 16-bit mono PCM from the speech engine")
            source_rate = source.getframerate()
            samples = source.readframes(source.getnframes())
        index = device["index"]
        output_format = pyaudio.paInt16
        # USB/WASAPI outputs often require their native sample rate and stereo.
        for rate in dict.fromkeys((source_rate, round(device["defaultSampleRate"]))):
            for channels in range(1, min(2, device["maxOutputChannels"]) + 1):
                try:
                    audio.is_format_supported(rate, output_device=index, output_channels=channels,
                                              output_format=output_format)
                    stream = audio.open(rate=rate, channels=channels, format=output_format,
                                        output=True, output_device_index=index)
                except (OSError, ValueError):
                    continue
                try:
                    stream.write(convert_pcm(samples, source_rate, rate, channels))
                    stream.stop_stream()
                finally:
                    stream.close()
                return
        raise RuntimeError(f'Could not open the audio output "{device["name"]}"')
    finally:
        audio.terminate()


def convert_pcm(samples, source_rate, rate, channels):
    if source_rate == rate and channels == 1:
        return samples
    import numpy as np
    mono = np.frombuffer(samples, dtype="<i2")
    if source_rate != rate and mono.size:
        positions = np.arange(round(mono.size * rate / source_rate)) * (source_rate / rate)
        mono = np.rint(np.interp(positions, np.arange(mono.size), mono)).astype("<i2")
    return mono.repeat(channels).tobytes()


def play_piper_wave(path, speaker=None):
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        play_wave(path, speaker)
        return

    device = None
    if speaker:
        host_apis = sd.query_hostapis()
        devices = sd.query_devices()
        matches = [index for index, info in enumerate(devices) if info["max_output_channels"]
                   and f'{audio_device_name(info["name"])} [{host_apis[info["hostapi"]]["name"]}]' == audio_device_name(speaker)]
        if len(matches) != 1:
            # The settings list is also used by legacy profiles and PyAudio.
            play_wave(path, speaker)
            return
        device = matches[0]
    info = sd.query_devices(device, "output")
    with wave.open(str(path), "rb") as source:
        source_rate = source.getframerate()
        samples = source.readframes(source.getnframes())
    # Some USB outputs only accept their native sample rate or stereo.
    for rate in dict.fromkeys((source_rate, round(info["default_samplerate"]))):
        for channels in range(1, min(2, info["max_output_channels"]) + 1):
            try:
                stream = sd.RawOutputStream(device=device, samplerate=rate, channels=channels,
                                            dtype="int16", latency="high")
            except sd.PortAudioError:
                continue
            with stream:
                stream.write(convert_pcm(samples, source_rate, rate, channels))
            return
    play_wave(path, speaker)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--play":
            play_wave(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        elif sys.argv[1] == "--piper-wave":
            synthesize_piper(sys.argv[2], sys.argv[3], sys.stdin.buffer.read().decode("utf-8"), float(sys.argv[4]))
        elif sys.argv[1] == "--play-piper":
            play_piper_wave(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        else:
            speak_once(sys.argv[1], sys.argv[2])
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
