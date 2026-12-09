"""Exercise real local speech processes and cancellation, without a microphone."""
import argparse
from array import array
import json
from math import pi, sin
from pathlib import Path
import tempfile
import threading
import time
import wave
from nico_game.catalog import Catalog
from nico_game.paths import ROOT
from nico_game.speech import SpeechOutput, find_espeak, list_output_devices, play_wave


def test_utterance(text, language, speaker):
    speech = SpeechOutput(language, timeout=30)
    done = threading.Event()
    errors = []
    start = time.monotonic()

    def completed(error):
        errors.append(error)
        done.set()

    speech.say(text, completed, speaker=speaker)
    if not done.wait(62):
        speech.cancel()
        raise TimeoutError("No response from the speech process")
    if errors[0]:
        raise RuntimeError(errors[0])
    return time.monotonic() - start


def test_tone(speaker):
    rate = 22050
    samples = array("h", (round(5000 * sin(2 * pi * 440 * i / rate)) for i in range(rate // 2)))
    with tempfile.TemporaryDirectory(prefix="nico-tone-") as directory:
        path = Path(directory) / "test.wav"
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            output.writeframes(samples.tobytes())
        play_wave(path, speaker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    check = parser.add_mutually_exclusive_group()
    check.add_argument("--list-outputs", action="store_true")
    check.add_argument("--tone", action="store_true", help="Test output without speech synthesis")
    check.add_argument("--language", choices=("sk", "en"), help="Play one test phrase")
    parser.add_argument("--speaker", help="Exact device label from --list-outputs (blank uses the system output)")
    args = parser.parse_args()
    if args.list_outputs:
        for device in list_output_devices():
            print(device)
        return
    if args.tone:
        test_tone(args.speaker)
        print("Test tone played. Confirm it was audible on the intended speaker.")
        return
    if args.language:
        text = {"sk": "Ahoj, som NICO. Čo je to?", "en": "Hello, I am NICO. What is it?"}
        test_utterance(text[args.language], args.language, args.speaker)
        print("Speech playback completed. Confirm it was audible on the intended speaker.")
        return

    card = Catalog.load(ROOT/"catalog/objects.json").cards["mug"]
    report = {"executable":find_espeak(),"utterances":[],"human_intelligibility_assessed":False}
    for language in ("sk","en"):
        seconds = test_utterance(card.hints_for(language,"hard")[0], language, args.speaker)
        report["utterances"].append({"language":language,"seconds":seconds,"completed_without_error":True})
    speech = SpeechOutput("sk",True,timeout=60)
    done = threading.Event()
    speech.say(" ".join([card.hints_for("sk","hard")[0]]*20),lambda error:done.set(),speaker=args.speaker)
    deadline = time.monotonic()+5
    process = None
    while time.monotonic()<deadline:
        with speech.lock:
            process = speech.process
        if process is not None and process.poll() is None:
            break
        time.sleep(.01)
    assert process is not None and process.poll() is None,"No live owned speech process"
    start = time.monotonic()
    speech.cancel()
    process.wait(timeout=3)
    assert not done.wait(.2),"Cancelled callback must not be accepted"
    report["cancellation"] = {"real_subprocess":True,"seconds":time.monotonic()-start,
                              "returncode":process.returncode,"stale_callback_suppressed":True}
    (ROOT/"artifacts/speech-probe.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2),flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error))
