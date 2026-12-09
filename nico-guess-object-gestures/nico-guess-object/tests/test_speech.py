from pathlib import Path
import threading
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import wave
from nico_game.speech import SpeechOutput, convert_pcm, play_wave, synthesize_piper


class FakeProcess:
    def __init__(self):
        self.finished = threading.Event()
        self.returncode = None

    def communicate(self, timeout, input=None):
        self.input = input
        if not self.finished.wait(timeout):
            raise AssertionError("Test subprocess did not stop")
        return b"", b""

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -1
        self.finished.set()


class SpeechTests(unittest.TestCase):
    def test_stop_cancels_the_actual_espeak_process(self):
        process = FakeProcess()
        started = threading.Event()
        finished = threading.Event()
        calls = []
        def popen(command, **kwargs):
            calls.append(command)
            started.set()
            return process
        with patch("nico_game.speech.find_piper_voice", return_value=None), \
             patch("nico_game.speech.find_espeak", return_value="espeak-ng"), \
             patch("nico_game.speech.subprocess.Popen", side_effect=popen):
            speech = SpeechOutput("en")
            speech.say("Test", lambda error: finished.set())
            self.assertTrue(started.wait(2))
            speech.cancel()
            self.assertTrue(process.finished.wait(2))
            self.assertFalse(finished.wait(0.1))
        self.assertEqual(calls[0][0], "espeak-ng")
        self.assertEqual(calls[0][-1], "--stdin")
        self.assertEqual(process.input, b"Test")

    def test_text_fallback_completes_immediately(self):
        results = []
        SpeechOutput("sk", enabled=False).say("Hint", results.append)
        self.assertEqual(results, [""])

    def test_test_phrase_uses_selected_speaker_while_game_audio_is_off(self):
        done = threading.Event()
        results = []
        speaker = "USB speakers [Windows WASAPI]"

        def popen(command, **kwargs):
            if "--piper-wave" in command:
                Path(command[command.index("--piper-wave") + 2]).write_bytes(b"w" * 50)
            process = FakeProcess()
            process.returncode = 0
            process.finished.set()
            return process

        def complete(error):
            results.append(error)
            done.set()

        with patch("nico_game.speech.find_piper_voice", return_value=Path("lili.onnx")), \
             patch("nico_game.speech.subprocess.Popen", side_effect=popen) as player:
            speech = SpeechOutput("sk", enabled=False)
            speech.say("Čo je to?", complete, speaker=speaker, force=True)
            self.assertTrue(done.wait(2))
        self.assertEqual(results, [""])
        self.assertFalse(speech.enabled)
        self.assertEqual(player.call_count, 2)
        self.assertIn("--piper-wave", player.call_args_list[0].args[0])
        self.assertIn("--play-piper", player.call_args.args[0])
        self.assertEqual(player.call_args.args[0][-1], speaker)

    def test_piper_preserves_full_text_and_adds_pcm_silence_between_sentences(self):
        piper = MagicMock()
        voice = piper.PiperVoice.load.return_value
        voice.config.sample_rate = 22050
        first, second = b"\x01\x00", b"\x02\x00"
        voice.synthesize.return_value = [MagicMock(audio_int16_bytes=first), MagicMock(audio_int16_bytes=second)]
        phrase = "Dobrý deň. Čo je to?"
        with tempfile.TemporaryDirectory() as directory, patch.dict("sys.modules", {"piper": piper}):
            path = Path(directory) / "speech.wav"
            synthesize_piper("lili.onnx", path, phrase, 80)
            with wave.open(str(path), "rb") as audio:
                self.assertEqual((audio.getframerate(), audio.getsampwidth(), audio.getnchannels()), (22050, 2, 1))
                self.assertEqual(audio.readframes(audio.getnframes()), first + b"\0\0" * 3528 + second)
        voice.synthesize.assert_called_once_with(phrase, syn_config=piper.SynthesisConfig.return_value)
        piper.SynthesisConfig.assert_called_once_with(volume=.8)

    def test_missing_selected_speaker_does_not_play_on_default(self):
        audio = MagicMock()
        audio.get_device_count.return_value = 0
        fake_pyaudio = MagicMock()
        fake_pyaudio.PyAudio.return_value = audio
        with patch.dict("sys.modules", {"pyaudio": fake_pyaudio}):
            with self.assertRaisesRegex(RuntimeError, "USB speakers.*unavailable"):
                play_wave("unused.wav", "USB speakers [Windows WASAPI]")
        audio.get_default_output_device_info.assert_not_called()
        audio.open.assert_not_called()
        audio.terminate.assert_called_once()

    def test_pcm_conversion_can_use_output_native_rate_and_stereo(self):
        samples = b"\x00\x00\x02\x00"
        self.assertEqual(convert_pcm(samples, 22050, 44100, 2),
                         b"\x00\x00\x00\x00\x01\x00\x01\x00\x02\x00\x02\x00\x02\x00\x02\x00")
